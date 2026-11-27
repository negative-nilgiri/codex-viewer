"""The phone listener's process (docs/phone-api.md, "Which process runs the listener"): it checks its
configuration, binds the Mac's two tailnet addresses itself or exits, and drops unpinned peers as
soon as they connect.

Run it with `python -m session_viewer_backend.phone`; scripts/run_phone.sh does, for run_viewer.sh.
"""

import errno
import ipaddress
import logging
import os
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import h11
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import wire
from .app import OncePerMinute, PhoneApp
from .key import read_app_key
from .sources import Lcs, Sources

logger = logging.getLogger(__name__)

TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
REQUEST_SECONDS = 5
BIND_ATTEMPTS = 30


class ConfigurationError(Exception):
    pass


class BindError(Exception):
    pass


@dataclass(frozen=True)
class Configuration:
    bind: ipaddress.IPv4Address
    bind6: ipaddress.IPv6Address
    peer: ipaddress.IPv4Address
    peer6: ipaddress.IPv6Address
    port: int


def configuration(environ):
    """The listener's settings from VIEWER_PHONE_*, or ConfigurationError saying what is wrong."""
    values = {}
    for name, network in (
        ("VIEWER_PHONE_BIND", TAILSCALE_V4),
        ("VIEWER_PHONE_BIND6", TAILSCALE_V6),
        ("VIEWER_PHONE_PEER", TAILSCALE_V4),
        ("VIEWER_PHONE_PEER6", TAILSCALE_V6),
    ):
        try:
            address = ipaddress.ip_address(environ.get(name, ""))
        except ValueError:
            raise ConfigurationError(f"{name} is not set to an IP address.") from None
        # check_phone.sh compares these with lsof's text, so only one spelling is accepted.
        if str(address) != environ[name]:
            raise ConfigurationError(f"{name} must be written {address}.")
        # Tailscale's ranges exclude loopback and the wildcard address too.
        if address.version != network.version or address not in network:
            raise ConfigurationError(f"{name} is outside Tailscale's {network} range.")
        values[name] = address
    binds = (values["VIEWER_PHONE_BIND"], values["VIEWER_PHONE_BIND6"])
    for name in ("VIEWER_PHONE_PEER", "VIEWER_PHONE_PEER6"):
        # A local process connects from the Mac's own address: pinning it lets every worker in (M1).
        if values[name] in binds:
            raise ConfigurationError(f"{name} is one of the Mac's own bind addresses.")
    port = environ.get("VIEWER_PHONE_PORT", "41732")
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ConfigurationError("VIEWER_PHONE_PORT is not a port number.")
    return Configuration(*values.values(), int(port))


def listening_socket(address, port):
    """A listening socket on exactly this address. SO_REUSEADDR as uvicorn sets it, never
    SO_REUSEPORT, which would let a worker bind the same address and port (S2)."""
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((str(address), port))
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    return sock


def bind_both(addresses, port, attempts=BIND_ATTEMPTS, interval=1.0):
    """Both sockets, or BindError after the attempts: never one family without the other."""
    for attempt in range(attempts):
        held = []
        try:
            for address in addresses:
                held.append(listening_socket(address, port))
            return held
        except OSError as failure:
            for sock in held:
                sock.close()
            reason = {
                errno.EADDRINUSE: "the port is held",
                errno.EADDRNOTAVAIL: "the address is missing",
            }.get(failure.errno, "the bind failed")
            logger.warning(
                "Bind attempt %s of %s failed: %s", attempt + 1, attempts, reason
            )
        if attempt + 1 < attempts:
            time.sleep(interval)
    raise BindError(reason)


def pinned_protocol(peers, request_seconds=REQUEST_SECONDS):
    """uvicorn's h11 protocol, closing an unpinned peer's connection as soon as it is accepted,
    before uvicorn counts it toward limit_concurrency (N2), and any connection whose request, head
    and body, has not fully arrived within request_seconds of the connection or of the last
    response: a stalled body would otherwise hold a slot before any signature check (F2438).
    A connection whose answers have not been read for request_seconds (writes paused by flow
    control) is dropped too: a client that never reads would otherwise hold its slot (F2455)."""
    allowed = frozenset(peers)
    log_refusal = OncePerMinute()

    class PinnedH11Protocol(H11Protocol):
        dropped = False
        request_timer = None
        write_timer = None

        def connection_made(self, transport):
            peer = (transport.get_extra_info("peername") or ("",))[0]
            try:
                known = ipaddress.ip_address(peer) in allowed
            except ValueError:
                known = False
            if not known:
                self.dropped = True
                transport.abort()
                if log_refusal(peer):
                    logger.warning(
                        "Closed a connection from %s at accept (logged at most once a minute)",
                        peer,
                    )
                return
            super().connection_made(transport)
            self.arm_request_timer()

        def connection_lost(self, exc):
            if self.dropped:
                return
            for timer in (self.request_timer, self.write_timer):
                if timer is not None:
                    timer.cancel()
            super().connection_lost(exc)

        def pause_writing(self):
            super().pause_writing()
            if self.write_timer is None:
                self.write_timer = self.loop.call_later(
                    request_seconds, self.write_late
                )

        def resume_writing(self):
            super().resume_writing()
            if self.write_timer is not None:
                self.write_timer.cancel()
                self.write_timer = None

        def write_late(self):
            # abort, not close: close would wait for the unread answers to drain, which never do.
            self.transport.abort()

        def on_response_complete(self):
            super().on_response_complete()
            self.arm_request_timer()

        def arm_request_timer(self):
            if self.request_timer is not None:
                self.request_timer.cancel()
            self.request_timer = self.loop.call_later(
                request_seconds, self.request_late
            )

        def request_late(self):
            # IDLE: no head yet; SEND_BODY: a body still arriving. DONE: the app is answering,
            # which may take a whole overview build, so it is left alone.
            late = self.conn.their_state in (h11.IDLE, h11.SEND_BODY)
            if late and not self.transport.is_closing():
                self.transport.close()

    return PinnedH11Protocol


def server_config(app, peers):
    return uvicorn.Config(
        app,
        http=pinned_protocol(peers),
        ws="none",
        lifespan="off",
        proxy_headers=False,
        server_header=False,
        # uvicorn's access log names every client's address; the app logs its own line.
        access_log=False,
        limit_concurrency=16,
        timeout_keep_alive=5,
        h11_max_incomplete_event_size=16 * 1024,
    )


def write_state(path, text):
    """A hint for just health, never proof: a killed listener leaves `serving` behind (N1)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text + "\n")
    os.replace(temporary, path)


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s phone %(levelname)s %(message)s"
    )
    # In the viewer's private socket folder, so no worker can forge the PID just health trusts.
    state = Path(
        os.environ.get("VIEWER_PHONE_STATE")
        or Path.home() / ".hive" / "viewer" / "phone.state"
    )
    try:
        config = configuration(os.environ)
    except ConfigurationError as failure:
        logger.error("The phone listener refuses to start: %s", failure)
        write_state(state, f"not serving: {failure}")
        return 2
    app_key = read_app_key()
    if app_key is None:
        logger.error(
            "The app key is missing from the keychain: every request gets 503 until just phone-key and a restart."
        )
    keys = wire.Keys.from_app_key(app_key) if app_key else None
    peers = (config.peer, config.peer6)
    app = PhoneApp(keys, peers, Sources.from_environment(Lcs.from_settings()))
    try:
        sockets = bind_both((config.bind, config.bind6), config.port)
    except BindError as failure:
        logger.error(
            "The phone listener gave up binding port %s: %s", config.port, failure
        )
        write_state(state, f"not serving: {failure}")
        return 1
    write_state(state, f"serving {os.getpid()}")
    try:
        uvicorn.Server(server_config(app, peers)).run(sockets=sockets)
    finally:
        write_state(state, "not serving: stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
