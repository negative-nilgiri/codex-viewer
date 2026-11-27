"""The phone listener's process: configuration, the fail-closed bind of both families, and the
accept-time drop of unpinned peers, with a real uvicorn on loopback.

Loopback stands in for the tailnet: the listener binds 127.0.0.1 and ::1, the phone is pinned at
::1, and connections from 127.0.0.1 play a local worker's (docs/phone-api.md, N2 and S2)."""

import errno
import hashlib
import hmac
import http.client
import ipaddress
import os
import socket
import threading
import time

import pytest
import uvicorn
from test_phone_app import APP_KEY, SIGN, FakeSources
from test_phone_vector import b64

from session_viewer_backend.phone import wire
from session_viewer_backend.phone.app import PhoneApp
from session_viewer_backend.phone.server import (
    BindError,
    ConfigurationError,
    bind_both,
    configuration,
    server_config,
)

LOOPBACK = (ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1"))
# Made-up addresses inside Tailscale's ranges.
GOOD = {
    "VIEWER_PHONE_BIND": "100.101.0.1",
    "VIEWER_PHONE_BIND6": "fd7a:115c:a1e0::1",
    "VIEWER_PHONE_PEER": "100.101.0.2",
    "VIEWER_PHONE_PEER6": "fd7a:115c:a1e0::2",
}


def test_a_good_configuration():
    config = configuration({**GOOD, "VIEWER_PHONE_PORT": "41890"})
    assert (
        str(config.bind),
        str(config.bind6),
        str(config.peer),
        str(config.peer6),
        config.port,
    ) == (
        "100.101.0.1",
        "fd7a:115c:a1e0::1",
        "100.101.0.2",
        "fd7a:115c:a1e0::2",
        41890,
    )
    assert configuration(GOOD).port == 41732


@pytest.mark.parametrize(
    "change, message",
    [
        ({"VIEWER_PHONE_BIND": None}, "VIEWER_PHONE_BIND is not set"),
        ({"VIEWER_PHONE_BIND": "127.0.0.1"}, "VIEWER_PHONE_BIND is outside"),
        ({"VIEWER_PHONE_BIND": "0.0.0.0"}, "VIEWER_PHONE_BIND is outside"),
        ({"VIEWER_PHONE_BIND": "192.168.1.5"}, "VIEWER_PHONE_BIND is outside"),
        ({"VIEWER_PHONE_BIND": "fd7a:115c:a1e0::1"}, "VIEWER_PHONE_BIND is outside"),
        ({"VIEWER_PHONE_BIND6": "::1"}, "VIEWER_PHONE_BIND6 is outside"),
        ({"VIEWER_PHONE_BIND6": "::"}, "VIEWER_PHONE_BIND6 is outside"),
        ({"VIEWER_PHONE_BIND6": "fd7a:115c:a1e1::1"}, "VIEWER_PHONE_BIND6 is outside"),
        ({"VIEWER_PHONE_PEER": "100.128.0.1"}, "VIEWER_PHONE_PEER is outside"),
        ({"VIEWER_PHONE_PEER6": "100.101.0.2"}, "VIEWER_PHONE_PEER6 is outside"),
        (
            {"VIEWER_PHONE_PEER": "100.101.0.1"},
            "VIEWER_PHONE_PEER is one of the Mac's own bind addresses",
        ),
        (
            {"VIEWER_PHONE_PEER6": "fd7a:115c:a1e0::1"},
            "VIEWER_PHONE_PEER6 is one of the Mac's own bind addresses",
        ),
        (
            {"VIEWER_PHONE_BIND6": "FD7A:115C:A1E0:0:0:0:0:1"},
            "VIEWER_PHONE_BIND6 must be written fd7a:115c:a1e0::1",
        ),
        ({"VIEWER_PHONE_PEER": " 100.101.0.2"}, "VIEWER_PHONE_PEER is not set"),
        ({"VIEWER_PHONE_PORT": "0"}, "VIEWER_PHONE_PORT"),
        ({"VIEWER_PHONE_PORT": "65536"}, "VIEWER_PHONE_PORT"),
        ({"VIEWER_PHONE_PORT": "http"}, "VIEWER_PHONE_PORT"),
    ],
)
def test_configuration_refusals(change, message):
    environ = {**GOOD, **change}
    environ = {name: value for name, value in environ.items() if value is not None}
    with pytest.raises(ConfigurationError, match=message):
        configuration(environ)


def free_port():
    """A port free on both loopback addresses now (never the viewer's 41730-41732)."""
    while True:
        with socket.socket(socket.AF_INET6) as probe:
            probe.bind(("::1", 0))
            port = probe.getsockname()[1]
        try:
            with socket.socket(socket.AF_INET) as probe:
                probe.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue


def test_a_second_bind_on_either_address_fails_whatever_its_options():
    port = free_port()
    held = bind_both(LOOPBACK, port, attempts=1)
    try:
        for address in LOOPBACK:
            family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
            for options in (
                (),
                (socket.SO_REUSEADDR,),
                (socket.SO_REUSEPORT,),
                (socket.SO_REUSEADDR, socket.SO_REUSEPORT),
            ):
                with socket.socket(family, socket.SOCK_STREAM) as squatter:
                    for option in options:
                        squatter.setsockopt(socket.SOL_SOCKET, option, 1)
                    with pytest.raises(OSError) as refused:
                        squatter.bind((str(address), port))
                    assert refused.value.errno == errno.EADDRINUSE, (address, options)
        for sock in held:
            assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT) == 0
        assert held[1].getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY) == 1
    finally:
        for sock in held:
            sock.close()


def test_a_held_port_fails_closed_after_the_retries_with_neither_family_bound():
    port = free_port()
    squatter = socket.socket(socket.AF_INET6)
    squatter.bind(("::1", port))
    squatter.listen()
    started = time.monotonic()
    try:
        with pytest.raises(BindError, match="the port is held"):
            bind_both(LOOPBACK, port, attempts=3, interval=0.2)
        assert time.monotonic() - started >= 0.4
        # The IPv4 side it bound at each try was let go: it never serves one family alone.
        with socket.socket(socket.AF_INET) as free:
            free.bind(("127.0.0.1", port))
    finally:
        squatter.close()


def test_a_missing_address_is_named():
    with pytest.raises(BindError, match="the address is missing"):
        bind_both((ipaddress.ip_address("192.0.2.1"),), free_port(), attempts=1)


def test_a_port_freed_during_the_retries_is_taken():
    port = free_port()
    squatter = socket.socket(socket.AF_INET)
    squatter.bind(("127.0.0.1", port))
    squatter.listen()
    threading.Timer(0.3, squatter.close).start()
    held = bind_both(LOOPBACK, port, attempts=10, interval=0.2)
    for sock in held:
        sock.close()


class Running:
    """The listener's own uvicorn configuration on loopback, in a thread."""

    def __init__(self, config=None):
        self.port = free_port()
        self.sockets = bind_both(LOOPBACK, self.port, attempts=1)
        app = PhoneApp(wire.Keys.from_app_key(APP_KEY), ["::1"], FakeSources())
        self.server = uvicorn.Server(
            config or server_config(app, [ipaddress.ip_address("::1")])
        )
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": self.sockets}, daemon=True
        )
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert self.server.started

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)
        for sock in self.sockets:
            sock.close()


def signed_overview(port, timeout=5):
    nonce = b64(os.urandom(16))
    stamp = str(int(time.time()))
    request = (
        f"GET\n/phone/v1/overview\n{stamp}\n{nonce}\n{hashlib.sha256(b'').hexdigest()}"
    )
    signature = b64(hmac.digest(SIGN, request.encode(), "sha256"))
    connection = http.client.HTTPConnection("::1", port, timeout=timeout)
    try:
        connection.request(
            "GET",
            "/phone/v1/overview",
            headers={
                "X-Phone-Time": stamp,
                "X-Phone-Nonce": nonce,
                "X-Phone-Signature": signature,
            },
        )
        response = connection.getresponse()
        return response.status, response.getheader("x-phone-signature"), response.read()
    finally:
        connection.close()


def silent(address, port, count):
    connections = []
    for _ in range(count):
        connection = socket.create_connection((address, port), timeout=5)
        connections.append(connection)
    return connections


def closed_by_peer(connection, wait):
    """Whether the server closes the connection within wait seconds. Bytes still in flight, such
    as the rest of an answer read in part, are read past."""
    deadline = time.monotonic() + wait
    try:
        while (left := deadline - time.monotonic()) > 0:
            connection.settimeout(left)
            if connection.recv(4096) == b"":
                return True
        return False
    except ConnectionResetError:
        return True
    except TimeoutError:
        return False


def test_unpinned_peers_are_closed_at_accept_and_cannot_lock_the_phone_out():
    running = Running()
    workers = silent("127.0.0.1", running.port, 20)
    try:
        time.sleep(0.2)
        status, signature, _ = signed_overview(running.port)
        assert status == 200
        assert signature
        assert all(closed_by_peer(connection, 2) for connection in workers)
        assert len(running.server.server_state.connections) <= 1
    finally:
        for connection in workers:
            connection.close()
        running.stop()


def test_without_the_drop_16_silent_connections_do_lock_the_phone_out():
    """The same test against uvicorn's own h11 protocol: what N2 fixes (F2339)."""
    app = PhoneApp(wire.Keys.from_app_key(APP_KEY), ["::1"], FakeSources())
    config = server_config(app, [ipaddress.ip_address("::1")])
    config.http = "h11"
    running = Running(config)
    workers = silent("127.0.0.1", running.port, 16)
    try:
        time.sleep(0.2)
        status, signature, _ = signed_overview(running.port)
        assert status == 503
        assert signature is None
    finally:
        for connection in workers:
            connection.close()
        running.stop()


def test_a_connection_without_a_request_head_is_closed_after_5_seconds():
    running = Running()
    quiet = silent("::1", running.port, 1)[0]
    half = silent("::1", running.port, 1)[0]
    half.sendall(b"GET /phone/v1/overview HTTP/1.1\r\nHost: x\r\n")
    # A kept-alive connection that starts a second head and stops is closed the same way.
    again = silent("::1", running.port, 1)[0]
    again.sendall(b"GET /phone/v1/overview HTTP/1.1\r\nHost: x\r\n\r\n")
    assert b"401" in again.recv(4096).split(b"\r\n")[0]
    again.sendall(b"GET /phone/v1/overview HTTP/1.1\r\n")
    started = time.monotonic()
    try:
        assert not closed_by_peer(quiet, 4.0)
        assert closed_by_peer(quiet, 2.5)
        assert closed_by_peer(half, 0.5)
        assert closed_by_peer(again, 1.5)
        assert 4.0 <= time.monotonic() - started <= 7.5
    finally:
        for connection in (quiet, half, again):
            connection.close()
        running.stop()


def test_stalled_bodies_from_the_pinned_address_are_closed_and_cannot_lock_the_phone_out():
    """F2438: well-formed headers need no key, so anything at the phone's address could hold 15 of
    the 16 slots with bodies that never finish, before any signature check, and the phone's own
    request would make the 16th."""
    running = Running()
    head = (
        "POST /phone/v1/send HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
        f"X-Phone-Time: {int(time.time())}\r\nX-Phone-Signature: {b64(bytes(32))}\r\n"
        "Content-Length: 1000\r\n"
    )
    stalled = silent("::1", running.port, 15)
    for connection in stalled:
        nonce = f"X-Phone-Nonce: {b64(os.urandom(16))}\r\n\r\n"
        connection.sendall((head + nonce).encode() + b'{"sealed":"')
    try:
        time.sleep(0.3)
        # The test can fail: while they stall, the phone is locked out.
        status, signature, _ = signed_overview(running.port)
        assert (status, signature) == (503, None)
        assert all(closed_by_peer(connection, 6) for connection in stalled)
        status, signature, _ = signed_overview(running.port)
        assert status == 200
        assert signature
    finally:
        for connection in stalled:
            connection.close()
        running.stop()


def unread_pipeline(port):
    """A connection that pipelines keyless GETs with a tiny receive buffer and never reads the
    answers, until the server stops reading its requests: uvicorn's writes then wait on flow
    control, with the requests already received (F2455)."""
    connection = socket.socket(socket.AF_INET6)
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    connection.connect(("::1", port))
    connection.settimeout(0.2)
    request = b"GET /phone/v1/overview HTTP/1.1\r\nHost: x\r\n\r\n" * 500
    try:
        for _ in range(400):
            connection.sendall(request)
    except TimeoutError, OSError:
        pass
    return connection


def held_with_writes_paused(server, connection, seconds=10):
    """Whether the server counts this connection, its writes paused by flow control because its
    answers go unread: the state the write deadline must end. Polled from the test's thread, so
    the set may change while it is copied."""
    port = connection.getsockname()[1]
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            protocols = list(server.server_state.connections)
        except RuntimeError:
            continue
        if any(p.client and p.client[1] == port and p.flow.write_paused for p in protocols):
            return True
        time.sleep(0.01)
    return False


def test_a_client_that_never_reads_its_answers_is_dropped_and_cannot_lock_the_phone_out():
    running = Running()
    stuck = []
    held = 0
    try:
        for _ in range(15):
            stuck.append(unread_pipeline(running.port))
            # Each one as soon as it is set up: on a loaded Mac, setting up all 15 outlasts the
            # 5 s write deadline, which may already have dropped the first ones (F2530). When none
            # has been dropped yet, the last ones are refused at the concurrency limit instead.
            held += held_with_writes_paused(running.server, stuck[-1])
        assert held >= 10
        # The test can fail: without the write deadline these stay counted for minutes.
        deadline = time.monotonic() + 8
        while running.server.server_state.connections and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not running.server.server_state.connections
        status, signature, _ = signed_overview(running.port)
        assert status == 200
        assert signature
    finally:
        for connection in stuck:
            connection.close()
        running.stop()
