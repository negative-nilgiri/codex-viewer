"""The phone listener's process (docs/phone-api.md, "Which process runs the listener"). It listens on
no port: it dials the relay's /v1/mac with the Mac secret, opens the pair's session there, and
answers the request frames the relay forwards. After a drop it reopens the same session with the
same token, so the app needs no new scan (F2939).

Run it with `python -m session_viewer_backend.phone`; scripts/run_phone.sh does, for run_viewer.sh.
"""

import asyncio
import json
import logging
import math
import os
import re
import signal
import sys
import time
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from . import wire
from .app import MAX_FRAME, OncePerMinute, PhoneApp
from .key import read_app_key
from .secret import SecretError, read_mac_secret
from .sources import Lcs, Sources

logger = logging.getLogger(__name__)
# websockets' own logger: its debug lines hold the Authorization header and every frame.
handshake_logger = logging.getLogger(__name__ + ".websockets")
handshake_logger.setLevel(logging.INFO)

# wss:// and a host name with an optional port, nothing after it; ws://127.0.0.1 only for tests.
RELAY = re.compile(r"(?:wss://[A-Za-z0-9.-]+|ws://127\.0\.0\.1)(?::([0-9]{1,5}))?")
# v0.6's limit_concurrency (docs/phone-api.md, "Which process runs the listener").
IN_FLIGHT = 16
# Marchu's Mac waits these seconds before each reconnect in a row (relay-link.ts:12).
WAITS = (0.5, 1, 2, 5, 10)
# The relay waits as long for the open frame (conn.rs OPEN_WAIT); the same for its answer.
OPEN_SECONDS = 10
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
REFUSED = {
    401: "the relay refused the Mac secret.",
    429: "the relay refused this Mac's address for too many connections or requests.",
}


def relay_address(value):
    """VIEWER_PHONE_RELAY's /v1/mac address, or ValueError saying what is wrong."""
    match = RELAY.fullmatch(value)
    if not match or (match[1] and not 1 <= int(match[1]) <= 65535):
        raise ValueError(
            "VIEWER_PHONE_RELAY must be wss:// and the relay's host name, with an optional :port"
            " and nothing after it (ws://127.0.0.1 only for tests)."
        )
    return value + "/v1/mac"


def pairing(app_key):
    """The relay session id and the phone token, derived from the app key (docs/phone-api.md,
    "Pairing"): 16 bytes as a 26-digit Crockford base32 ULID, and 32 bytes in base64url."""
    number = int.from_bytes(wire.derive(app_key, b"phone-api v1 relay session", 16))
    session = "".join(CROCKFORD[(number >> 5 * i) & 31] for i in reversed(range(26)))
    return session, wire.b64(wire.derive(app_key, b"phone-api v1 relay token"))


def write_state(path, text):
    """A hint for just health, never proof: a killed listener leaves `serving` behind (N1)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text + "\n")
    os.replace(temporary, path)


def parsed(message):
    """The frame's JSON object, or None."""
    try:
        frame = json.loads(message)
    except ValueError:
        return None
    return frame if isinstance(frame, dict) else None


class Link:
    def __init__(self, app, address, secret, session, token, state):
        self.app, self.address, self.state = app, address, state
        self.headers = {"Authorization": f"Bearer {secret}"}
        self.open_frame = wire.dumps(
            {"type": "open", "session": session, "phone_token": token}
        )
        self.log_dropped = OncePerMinute()

    async def run(self):
        """Dials for ever, with growing waits between tries; the waits start over once a link opens."""
        tries, last = 0, None
        while True:
            opened, why = await self.once()
            write_state(self.state, f"not serving: {why}")
            tries = 0 if opened else tries
            if opened or why != last:
                logger.warning("Not serving: %s Dialing again until it opens.", why)
            last = why
            await asyncio.sleep(WAITS[min(tries, len(WAITS) - 1)])
            tries += 1

    async def once(self):
        """One link, from the dial to its end: (whether it opened, why it ended)."""
        opened = False
        try:
            async with connect(
                self.address,
                additional_headers=self.headers,
                # Frames go out as they are: the 1 MiB limit counts their bytes (conn.rs:25).
                compression=None,
                max_size=MAX_FRAME,
                open_timeout=OPEN_SECONDS,
                logger=handshake_logger,
            ) as socket:
                await socket.send(self.open_frame, text=True)
                async with asyncio.timeout(OPEN_SECONDS):
                    while (parsed(await socket.recv()) or {}).get("type") != "opened":
                        pass
                opened = True
                write_state(self.state, f"serving {os.getpid()}")
                logger.info("Serving: the relay opened the session.")
                await self.serve(socket)
        except InvalidStatus as refusal:
            status = refusal.response.status_code
            return opened, REFUSED.get(status, f"the relay answered HTTP {status}.")
        except ConnectionClosed as closed:
            # Only the current link is ever read, so a 4000 here is never from a link already left.
            if closed.rcvd and closed.rcvd.code == 4000:
                logger.warning(
                    "The relay replaced this Mac (close code 4000): another holder of the Mac secret opened the session."
                )
                return opened, "another holder of the Mac secret took the session."
            return opened, "the link to the relay closed."
        except TimeoutError:
            return opened, "the relay did not answer in time."
        except (OSError, WebSocketException):
            return opened, "the relay is unreachable."
        return opened, "the link to the relay closed."

    async def serve(self, socket):
        """Reads frames until the link drops. Each request runs as its own task, at most IN_FLIGHT
        at once; one writer sends the answers. Requests still in flight then go unanswered."""
        answers = asyncio.Queue()
        tasks = set()

        async def answer(frame):
            response = await self.app.answer(frame)
            if response is not None:
                answers.put_nowait(response)

        async def write():
            while True:
                await socket.send(await answers.get(), text=True)

        writer = asyncio.create_task(write())
        try:
            while True:
                message = await socket.recv()
                frame = parsed(message) if isinstance(message, str) else None
                kind = frame.get("type") if frame is not None else None
                if kind == "request" and len(tasks) < IN_FLIGHT:
                    task = asyncio.create_task(answer(frame))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                elif kind == "request":
                    self.dropped(f"a request: {IN_FLIGHT} are in flight")
                elif frame is None:
                    binary = isinstance(message, bytes)
                    self.dropped("a binary frame" if binary else "a frame that is no JSON object")
                elif kind not in ("opened", "relay"):
                    self.dropped("a frame of an unknown type")
        finally:
            for task in (writer, *tasks):
                task.cancel()
            await asyncio.gather(writer, *tasks, return_exceptions=True)

    def dropped(self, what):
        if self.log_dropped(what):
            logger.warning("Dropped %s (logged at most once a minute)", what)


def main():
    # The start (docs/phone-api.md, "Signed and sealed messages"): taken first, before the link opens.
    start = math.ceil(time.time())
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s phone %(levelname)s %(message)s"
    )
    # In the viewer's private run folder, so no worker can forge the PID just health trusts.
    state = Path(
        os.environ.get("VIEWER_PHONE_STATE")
        or Path.home() / ".hive" / "viewer" / "phone.state"
    )
    try:
        address = relay_address(os.environ.get("VIEWER_PHONE_RELAY", ""))
        secret, _lock = read_mac_secret(Path.home())
    except (ValueError, SecretError) as failure:
        logger.error("The phone listener refuses to start: %s", failure)
        write_state(state, f"not serving: {failure}")
        return 2
    app_key = read_app_key()
    if app_key is None:
        # Without the key there is no session id or token: nothing to dial (docs/phone-api.md, "Framing").
        why = "the app key is missing from the keychain: run just phone-key, then just restart."
        logger.error("The phone listener refuses to start: %s", why)
        write_state(state, f"not serving: {why}")
        return 2
    session, token = pairing(app_key)
    app = PhoneApp(
        wire.Keys.from_app_key(app_key),
        Sources.from_environment(Lcs.from_settings()),
        start,
    )
    link = Link(app, address, secret, session, token, state)

    async def run():
        # run_phone.sh stops the listener with TERM: end the link, then say so in the state.
        asyncio.get_running_loop().add_signal_handler(
            signal.SIGTERM, asyncio.current_task().cancel
        )
        await link.run()

    try:
        asyncio.run(run())
    except asyncio.CancelledError, KeyboardInterrupt:
        pass
    finally:
        write_state(state, "not serving: stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
