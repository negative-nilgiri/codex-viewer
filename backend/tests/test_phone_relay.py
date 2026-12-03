"""The phone listener's link to the relay (docs/phone-api.md, "Which process runs the listener"),
its Mac secret and its start.

The link tests run against the real relay, phone-relay, as a stand-in on loopback: set
PHONE_RELAY_BINARY to its built binary (`cargo build --release` in phone-relay/), or they skip.
Every secret here is made up for the test; the real one is never read."""

import asyncio
import json
import logging
import math
import os
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_phone_app import APP_KEY, FakeSources, opened, request_frame
from test_phone_key import fake_bin
from test_phone_vector import b64
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from session_viewer_backend.phone import app as phone_app
from session_viewer_backend.phone import relay, wire
from session_viewer_backend.phone import secret as mac_secret
from session_viewer_backend.phone.app import PhoneApp
from session_viewer_backend.phone.secret import SecretError, read_mac_secret, write_mac_secret

REPOSITORY = Path(__file__).resolve().parents[2]
OVERVIEW = "/phone/v1/overview"
SESSION, TOKEN = relay.pairing(APP_KEY)
GUARDS = ("CLAUDECODE", "HIVE_RUN_ID")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class StandIn:
    """phone-relay on a loopback port of its own, with a made-up Mac secret."""

    def __init__(self, binary, folder):
        self.binary, self.log = binary, folder / "relay.log"
        self.secret = secrets.token_urlsafe(32)
        self.port = free_port()
        self.url = f"ws://127.0.0.1:{self.port}"
        self.start()

    def start(self):
        offset = self.log.stat().st_size if self.log.exists() else 0
        with self.log.open("a") as log:
            self.process = subprocess.Popen(
                [self.binary],
                env={
                    **os.environ,
                    "PHONE_RELAY_ADDR": f"127.0.0.1:{self.port}",
                    "PHONE_RELAY_MAC_SECRET": self.secret,
                },
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 10
        while "listening on" not in self.log.read_text()[offset:]:
            assert self.process.poll() is None, self.log.read_text()
            assert time.monotonic() < deadline, "the stand-in relay did not start"
            time.sleep(0.05)

    def stop(self):
        self.process.terminate()
        self.process.wait(10)

    def lines(self, text):
        return self.log.read_text().count(text)


@pytest.fixture
def stand_in(tmp_path):
    binary = os.environ.get("PHONE_RELAY_BINARY")
    if not binary:
        pytest.skip("set PHONE_RELAY_BINARY to a built phone-relay to run the link tests")
    relay_process = StandIn(binary, tmp_path)
    yield relay_process
    relay_process.stop()


def link_to(stand_in, folder, sources=None, secret=None, start=None):
    app = PhoneApp(
        wire.Keys.from_app_key(APP_KEY),
        sources or FakeSources(),
        # A listener started a while ago, unless said: the first second after a start refuses.
        start or int(time.time()) - 60,
    )
    return relay.Link(
        app,
        relay.relay_address(stand_in.url),
        secret or stand_in.secret,
        SESSION,
        TOKEN,
        folder / "phone.state",
    )


def phone(stand_in):
    """The app's side: its WebSocket, which admits a frame of exactly 1 MiB and no more."""
    return connect(
        f"{stand_in.url}/v1/phone?session={SESSION}",
        additional_headers={"Authorization": f"Bearer {TOKEN}"},
        compression=None,
        max_size=1 << 20,
    )


async def ask(socket, method="GET", target=OVERVIEW, **options):
    """Sends a request frame stamped now, and returns (the response frame, its size, its nonce)."""
    frame, nonce = request_frame(
        method, target, time=options.pop("time", int(time.time())), **options
    )
    await socket.send(json.dumps(frame))
    async with asyncio.timeout(10):
        while True:
            message = await socket.recv()
            response = json.loads(message)
            if response.get("type") == "response" and response["nonce"] == nonce:
                return response, len(message.encode()), nonce


async def state_says(folder, prefix, seconds=20):
    path = folder / "phone.state"
    async with asyncio.timeout(seconds):
        while not (path.exists() and path.read_text().startswith(prefix)):
            await asyncio.sleep(0.05)
    return path.read_text()


async def stopped(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


# The link, against the stand-in relay.


def test_the_link_opens_only_with_the_mac_secret_which_is_never_logged(
    stand_in, tmp_path, caplog
):
    caplog.set_level(logging.DEBUG)

    async def scenario():
        refused = asyncio.create_task(
            link_to(stand_in, tmp_path, secret=secrets.token_urlsafe(32)).run()
        )
        await state_says(tmp_path, "not serving: the relay refused the Mac secret.")
        # No Mac holds the session, so the app is refused too.
        with pytest.raises(InvalidStatus) as refusal:
            async with phone(stand_in):
                pass
        assert refusal.value.response.status_code == 401
        await stopped(refused)

        serving = asyncio.create_task(link_to(stand_in, tmp_path).run())
        assert await state_says(tmp_path, "serving") == f"serving {os.getpid()}\n"
        async with phone(stand_in) as socket:
            response, _, nonce = await ask(socket)
        assert response["status"] == 200
        assert opened(response, nonce)["needs"] == []
        await stopped(serving)

    asyncio.run(scenario())
    assert stand_in.lines(f"session={SESSION} side=mac connected") == 1
    # The listener's own lines, websockets' included: the test's phone logs its token at debug.
    logged = "\n".join(
        r.getMessage() for r in caplog.records if r.name.startswith("session_viewer_backend")
    )
    assert "Serving: the relay opened the session." in logged
    assert stand_in.secret not in logged
    assert TOKEN not in logged


def test_after_a_drop_the_same_session_and_token_are_reopened(stand_in, tmp_path):
    """The relay restarts and forgets every session; the listener reopens the same one, and the
    app gets back in with the token it already has (F2939)."""

    async def scenario():
        link = asyncio.create_task(link_to(stand_in, tmp_path).run())
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            response, _, _ = await ask(socket)
            assert response["status"] == 200
            stand_in.stop()
            with pytest.raises(ConnectionClosed):
                await socket.recv()
        await state_says(tmp_path, "not serving: ")
        stand_in.start()
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            response, _, _ = await ask(socket)
            assert response["status"] == 200
        await stopped(link)

    asyncio.run(scenario())
    assert stand_in.lines(f"session={SESSION} side=mac connected") == 2
    assert stand_in.lines(f"session={SESSION} side=phone connected") == 2


def overview_of(length):
    """An overview whose plaintext is exactly `length` bytes."""
    empty = len(wire.dumps({"at": "x", "needs": [], "projects": [], "warnings": [""]}))
    return {"at": "x", "needs": [], "projects": [], "warnings": ["w" * (length - empty)]}


def test_a_frame_of_exactly_1_mib_is_sent_and_one_byte_more_never_is(
    stand_in, tmp_path, monkeypatch
):
    """No real seal reaches 1 MiB (test_phone_app.py: padding stops the largest response frame at
    1,048,422 bytes), so this lifts the envelope cap and the padding, to make frames of any size:
    the frame check alone stands between them and the relay, which closes a Mac that sends more
    than 1,048,576 bytes (conn.rs:25, :133-135)."""
    monkeypatch.setattr(phone_app, "MAX_ENVELOPE", 4 << 20)
    monkeypatch.setattr(wire, "padded", lambda plaintext: plaintext)
    keys = wire.Keys.from_app_key(APP_KEY)
    app = PhoneApp(keys, FakeSources(), 0)
    nonce = "A" * 22
    # The plaintext length whose frame is exactly 1 MiB (statuses are all 3 digits).
    length = next(
        n
        for n in range(786_000, 787_000)
        if len(app.frame(200, b"x" * n, nonce)) == 1 << 20
    )
    sizes = iter((length, length + 1, 10))
    sources = FakeSources()

    def overview():
        sources.record("overview")
        return overview_of(next(sizes))

    sources.overview = overview
    link = link_to(stand_in, tmp_path, sources)

    async def scenario():
        task = asyncio.create_task(link.run())
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            got = []
            for _ in range(3):
                link.app.overview_cache = None
                response, size, nonce = await ask(socket)
                got.append((response["status"], size, opened(response, nonce, padded=False)))
        await stopped(task)
        return got

    (exact, over, after) = asyncio.run(scenario())
    assert exact[:2] == (200, 1 << 20)
    assert len(wire.dumps(exact[2])) == length
    assert over[0] == 502
    assert over[2]["error"] == "source_failed"
    # The link was never closed: the relay saw no frame over its limit.
    assert after[0] == 200
    assert stand_in.lines(f"session={SESSION} side=mac connected") == 1
    # Closed once only, when the test stopped the link.
    assert stand_in.lines("side=mac closed") == 1


def test_a_request_signed_before_the_listeners_start_is_refused(stand_in, tmp_path):
    start = math.ceil(time.time())

    async def scenario():
        task = asyncio.create_task(link_to(stand_in, tmp_path, start=start).run())
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            before, _, before_nonce = await ask(socket, time=start - 1)
            at, _, _ = await ask(socket, time=start)
        await stopped(task)
        return before, before_nonce, at

    before, nonce, at = asyncio.run(scenario())
    assert before["status"] == 401
    assert opened(before, nonce)["error"] == "nonce_reused"
    assert at["status"] == 200


def test_every_4000_on_the_current_link_is_logged(stand_in, tmp_path, caplog):
    """Another holder of the Mac secret opens the session: the relay closes the listener's link
    with 4000, and the listener's reconnect closes the other one in turn."""

    async def scenario():
        task = asyncio.create_task(link_to(stand_in, tmp_path).run())
        await state_says(tmp_path, "serving")
        async with connect(
            f"{stand_in.url}/v1/mac",
            additional_headers={"Authorization": f"Bearer {stand_in.secret}"},
        ) as other:
            await other.send(
                json.dumps({"type": "open", "session": SESSION, "phone_token": TOKEN})
            )
            await state_says(tmp_path, "not serving: another holder of the Mac secret")
            await state_says(tmp_path, "serving")
            with pytest.raises(ConnectionClosed) as closed:
                async with asyncio.timeout(10):
                    while True:
                        await other.recv()
            assert closed.value.rcvd.code == 4000
        await stopped(task)

    asyncio.run(scenario())
    assert caplog.text.count("The relay replaced this Mac (close code 4000)") == 1


def test_at_most_16_requests_are_in_flight_and_the_rest_dropped(stand_in, tmp_path, caplog):
    release = threading.Event()
    sources = FakeSources()

    def overview():
        release.wait(10)
        return {"at": "x", "needs": [], "projects": [], "warnings": []}

    sources.overview = overview

    async def scenario():
        task = asyncio.create_task(link_to(stand_in, tmp_path, sources).run())
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            nonces = set()
            for _ in range(20):
                frame, nonce = request_frame("GET", OVERVIEW, time=int(time.time()))
                nonces.add(nonce)
                await socket.send(json.dumps(frame))
            async with asyncio.timeout(10):
                while "16 are in flight" not in caplog.text:
                    await asyncio.sleep(0.05)
            release.set()
            answered = []
            try:
                async with asyncio.timeout(3):
                    while True:
                        response = json.loads(await socket.recv())
                        if response.get("type") == "response":
                            answered.append(response["nonce"])
            except TimeoutError:
                pass
        await stopped(task)
        return nonces, answered

    nonces, answered = asyncio.run(scenario())
    assert len(answered) == 16
    assert set(answered) < nonces
    assert caplog.text.count("Dropped a request: 16 are in flight") == 1


def test_frames_it_cannot_answer_are_dropped_and_logged(stand_in, tmp_path, caplog):
    async def scenario():
        task = asyncio.create_task(link_to(stand_in, tmp_path).run())
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            for frame in ("not json", "[1]", b"\x00binary", '{"type":"hello"}'):
                await socket.send(frame)
            response, _, _ = await ask(socket, fields={"extra": True})
        await stopped(task)
        return response

    assert asyncio.run(scenario())["status"] == 200
    for line in (
        "Dropped a frame that is no JSON object",
        "Dropped a binary frame",
        "Dropped a frame of an unknown type",
    ):
        assert line in caplog.text


def test_the_process_reads_its_secret_file_dials_and_stops_on_term(stand_in, tmp_path):
    """The whole start: the secret from ~/.config/phone-relay/mac-secret, the app key from the
    keychain (a fake security), the link to the stand-in, then TERM: `not serving: stopped`."""
    secret_file(tmp_path, stand_in.secret + "\n")
    folder = fake_bin(tmp_path, security_answer=b64(APP_KEY) + "\n")
    state = tmp_path / "run" / "phone.state"
    listener = subprocess.Popen(
        [sys.executable, "-m", "session_viewer_backend.phone"],
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("LCS_")},
            "HOME": str(tmp_path),
            "PATH": f"{folder}:{os.environ['PATH']}",
            "VIEWER_PHONE_RELAY": stand_in.url,
            "VIEWER_PHONE_STATE": str(state),
        },
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 20
        while not (state.exists() and state.read_text().startswith("serving")):
            assert listener.poll() is None, listener.stderr.read()
            assert time.monotonic() < deadline, "the listener never served"
            time.sleep(0.05)
        assert state.read_text() == f"serving {listener.pid}\n"
        assert stand_in.lines(f"session={SESSION} side=mac connected") == 1
        listener.terminate()
        _, stderr = listener.communicate(timeout=10)
    finally:
        listener.kill()
    assert listener.returncode == 0
    assert state.read_text() == "not serving: stopped\n"
    assert "Serving: the relay opened the session." in stderr
    assert stand_in.secret not in stderr


def test_a_deeply_nested_frame_is_dropped_and_the_listener_keeps_serving(stand_in, tmp_path, caplog):
    """B1: json.loads raises RecursionError, not ValueError, on deep nesting; anything on the
    relay's path could send one and stop the listener before any signature check."""
    nested = "[" * 200_000
    with pytest.raises(RecursionError):
        json.loads(nested)
    assert relay.parsed(nested) is None
    assert relay.parsed('{"a":' * 200_000) is None

    async def scenario():
        task = asyncio.create_task(link_to(stand_in, tmp_path).run())
        await state_says(tmp_path, "serving")
        async with phone(stand_in) as socket:
            await socket.send(nested)
            response, _, _ = await ask(socket)
        assert not task.done()
        await stopped(task)
        return response

    assert asyncio.run(scenario())["status"] == 200
    assert "Dropped a frame that is no JSON object" in caplog.text
    assert stand_in.lines(f"session={SESSION} side=mac connected") == 1


def test_a_crash_is_told_apart_from_a_stop_in_the_state_file(tmp_path, monkeypatch):
    secret_file(tmp_path)
    monkeypatch.setattr(relay, "read_app_key", lambda: APP_KEY)

    async def crash(self):
        raise RuntimeError("text a frame carried")

    monkeypatch.setattr(relay.Link, "run", crash)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("VIEWER_PHONE_RELAY", "wss://relay.example.net")
    monkeypatch.setenv("VIEWER_PHONE_STATE", str(tmp_path / "run" / "phone.state"))
    assert relay.main() == 1
    assert (tmp_path / "run" / "phone.state").read_text() == (
        "not serving: the listener crashed (RuntimeError); its log says why.\n"
    )


class StalledRelay:
    """A relay that forwards request frames as fast as they are read and never takes an answer:
    each send waits for ever, as on a socket whose reader stopped."""

    def __init__(self, frames):
        self.frames = frames

    async def recv(self):
        if not self.frames:
            await asyncio.Future()
        await asyncio.sleep(0)
        return self.frames.pop()

    async def send(self, message, text=None):
        await asyncio.Future()


def test_answers_never_pile_up_under_a_relay_that_reads_slowly(tmp_path, caplog):
    """Security S1: a relay that floods requests and stops reading the answers. The answers wait
    in a queue of IN_FLIGHT; the tasks then hold their slots, and new requests are dropped."""
    frames = [
        json.dumps(request_frame("GET", OVERVIEW, signing_key=bytes(32))[0])
        for _ in range(1000)
    ]
    answered = []
    app = PhoneApp(wire.Keys.from_app_key(APP_KEY), FakeSources(), 0)
    real = app.answer

    async def counted(frame):
        response = await real(frame)
        answered.append(len(response))
        return response

    app.answer = counted
    link = relay.Link(app, "ws://127.0.0.1:1/v1/mac", "s", SESSION, TOKEN, Path("unused"))

    async def scenario():
        relay_socket = StalledRelay(frames)
        task = asyncio.create_task(link.serve(relay_socket))
        while relay_socket.frames:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)
        await stopped(task)

    asyncio.run(scenario())
    # One answer taken by the writer, IN_FLIGHT waiting in the queue, IN_FLIGHT tasks waiting
    # to queue theirs; every other request was dropped.
    assert len(answered) == 2 * relay.IN_FLIGHT + 1
    assert "Dropped a request: 16 are in flight" in caplog.text


def test_the_reconnect_waits_grow_and_start_over_only_after_a_steady_link(monkeypatch):
    """0.5, 1, 2, 5, then 10 s (relay-link.ts:12); a link that stayed open STEADY_SECONDS starts
    them over, one that opened and closed at once does not (security m2)."""
    steady = relay.STEADY_SECONDS
    results = iter(
        [(None, "the relay is unreachable.")] * 6
        + [(steady, "the link to the relay closed.")]
        + [(None, "the relay is unreachable.")] * 2
        + [(steady - 1, "the link to the relay closed.")] * 3
    )
    waits = []

    async def once(self):
        return next(results)

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 12:
            raise asyncio.CancelledError

    monkeypatch.setattr(relay.Link, "once", once)
    monkeypatch.setattr(relay.asyncio, "sleep", sleep)
    link = relay.Link(None, "ws://127.0.0.1:1/v1/mac", "s", SESSION, TOKEN, Path("unused"))
    monkeypatch.setattr(relay, "write_state", lambda path, text: None)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(link.run())
    assert waits == [0.5, 1, 2, 5, 10, 10, 0.5, 1, 2, 5, 10, 10]


# The relay address.


@pytest.mark.parametrize(
    "value",
    [
        "wss://relay.example.net",
        "wss://phone-relay.shelltief.space:443",
        "ws://127.0.0.1:8787",
        "ws://127.0.0.1",
    ],
)
def test_a_relay_address(value):
    assert relay.relay_address(value) == value + "/v1/mac"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "ws://relay.example.net",
        "http://relay.example.net",
        "wss://relay.example.net/",
        "wss://relay.example.net/v1/mac",
        "wss://relay.example.net?x=1",
        "wss://user@relay.example.net",
        "wss://relay.example.net:0",
        "wss://relay.example.net:65536",
        "ws://localhost:8787",
        "ws://127.0.0.2:8787",
        "WSS://relay.example.net",
        " wss://relay.example.net",
    ],
)
def test_a_relay_address_other_than_wss_or_the_local_test_relay_is_refused(value):
    with pytest.raises(ValueError, match="VIEWER_PHONE_RELAY must be wss://"):
        relay.relay_address(value)


# The Mac secret.


def secret_file(home, text="a-made-up-secret\n", folder_mode=0o700, file_mode=0o600):
    folder = home / ".config" / "phone-relay"
    folder.mkdir(parents=True)
    path = folder / "mac-secret"
    path.write_text(text)
    path.chmod(file_mode)
    folder.chmod(folder_mode)
    return path


def test_the_secret_is_read_with_its_final_newline_trimmed(tmp_path):
    secret_file(tmp_path, "a-made-up-secret \n")
    secret, descriptor = read_mac_secret(tmp_path)
    os.close(descriptor)
    assert secret == "a-made-up-secret "


@pytest.mark.parametrize(
    "change, says",
    [
        ({"folder_mode": 0o755}, "must be your folder, with mode 700"),
        ({"folder_mode": 0o710}, "must be your folder, with mode 700"),
        ({"file_mode": 0o644}, "must be your file, with mode 600"),
        ({"file_mode": 0o400}, "must be your file, with mode 600"),
        ({"text": ""}, "is empty"),
        ({"text": "\n"}, "is empty"),
    ],
)
def test_a_secret_file_that_is_not_private_or_holds_nothing_is_refused(
    tmp_path, change, says
):
    secret_file(tmp_path, **change)
    with pytest.raises(SecretError, match=says) as refusal:
        read_mac_secret(tmp_path)
    assert "a-made-up-secret" not in str(refusal.value)


def test_a_missing_or_linked_secret_file_is_refused(tmp_path):
    with pytest.raises(SecretError, match="there is no"):
        read_mac_secret(tmp_path)
    path = secret_file(tmp_path)
    target = tmp_path / "elsewhere"
    path.rename(target)
    path.symlink_to(target)
    with pytest.raises(SecretError, match="cannot be opened"):
        read_mac_secret(tmp_path)
    path.unlink()
    path.parent.rename(tmp_path / "folder")
    path.parent.symlink_to(tmp_path / "folder")
    with pytest.raises(SecretError, match="must be your folder"):
        read_mac_secret(tmp_path)


def test_a_second_listener_on_the_mac_is_refused_while_the_first_holds_the_secret(
    tmp_path,
):
    """The lock is on the open file, so it goes with the process, a SIGKILL included."""
    secret_file(tmp_path)
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys, time\n"
            "from pathlib import Path\n"
            "from session_viewer_backend.phone.secret import read_mac_secret\n"
            "read_mac_secret(Path(sys.argv[1]))\n"
            "print('held', flush=True)\n"
            "time.sleep(60)\n",
            str(tmp_path),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline() == "held\n"
        with pytest.raises(SecretError, match="another phone listener already runs"):
            read_mac_secret(tmp_path)
    finally:
        holder.kill()
        holder.wait()
    _, descriptor = read_mac_secret(tmp_path)
    os.close(descriptor)


def test_the_secret_is_written_private(tmp_path):
    write_mac_secret(tmp_path, "a-made-up-secret")
    folder, path = tmp_path / ".config" / "phone-relay", tmp_path / ".config" / "phone-relay" / "mac-secret"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == "a-made-up-secret\n"
    # A file left from before with another mode is made private before it is written.
    path.chmod(0o644)
    write_mac_secret(tmp_path, "another-made-up-secret")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    secret, descriptor = read_mac_secret(tmp_path)
    os.close(descriptor)
    assert secret == "another-made-up-secret"


def test_the_secret_is_not_written_into_a_folder_others_can_read(tmp_path):
    folder = tmp_path / ".config" / "phone-relay"
    folder.mkdir(parents=True, mode=0o755)
    folder.chmod(0o755)
    with pytest.raises(SecretError, match="must be your folder"):
        write_mac_secret(tmp_path, "a-made-up-secret")
    assert not (folder / "mac-secret").exists()


@pytest.mark.parametrize(
    "extra, says",
    [
        ({"CLAUDECODE": "1"}, "inside Claude Code"),
        ({"HIVE_RUN_ID": "1312"}, "inside a hive run"),
        ({}, "only on a terminal"),
    ],
)
def test_phone_relay_secret_refuses_through_an_agent_or_without_a_terminal(
    tmp_path, extra, says
):
    clean = {name: value for name, value in os.environ.items() if name not in GUARDS}
    done = subprocess.run(
        [sys.executable, "-m", "session_viewer_backend.phone.secret"],
        env={**clean, "HOME": str(tmp_path), **extra},
        input="a-made-up-secret-of-more-than-32-characters\n",
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 1
    assert says in done.stderr
    assert "just phone-relay-secret" in done.stderr
    assert not (tmp_path / ".config").exists()


def test_just_phone_relay_secret_refuses_without_a_terminal(tmp_path):
    clean = {name: value for name, value in os.environ.items() if name not in GUARDS}
    done = subprocess.run(
        ["just", "--justfile", str(REPOSITORY / "justfile"), "phone-relay-secret"],
        cwd=REPOSITORY,
        env={**clean, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode != 0
    assert "only on a terminal" in done.stderr
    assert not (tmp_path / ".config").exists()


def terminal(monkeypatch, tmp_path, typed):
    for name in GUARDS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(mac_secret.getpass, "getpass", lambda prompt: typed)


def test_phone_relay_secret_writes_what_was_typed_and_never_shows_it(
    tmp_path, monkeypatch, capsys
):
    typed = secrets.token_urlsafe(32)
    terminal(monkeypatch, tmp_path, typed + "\n")
    assert mac_secret.main() == 0
    secret, descriptor = read_mac_secret(tmp_path)
    os.close(descriptor)
    assert secret == typed
    shown = capsys.readouterr()
    assert typed not in shown.out + shown.err


def test_phone_relay_secret_refuses_a_secret_the_relay_would_refuse(
    tmp_path, monkeypatch, capsys
):
    terminal(monkeypatch, tmp_path, "x" * 31)
    assert mac_secret.main() == 1
    assert "at least 32 characters" in capsys.readouterr().err
    assert not (tmp_path / ".config").exists()


# The process.


def start_main(monkeypatch, tmp_path, relay_url="wss://relay.example.net"):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("VIEWER_PHONE_RELAY", relay_url)
    monkeypatch.setenv("VIEWER_PHONE_STATE", str(tmp_path / "run" / "phone.state"))

    def never(*arguments, **options):
        raise AssertionError("the listener dialed")

    monkeypatch.setattr(relay, "connect", never)
    return relay.main(), (tmp_path / "run" / "phone.state").read_text()


def test_without_the_app_key_the_listener_does_not_dial(tmp_path, monkeypatch):
    secret_file(tmp_path)
    monkeypatch.setattr(relay, "read_app_key", lambda: None)
    status, state = start_main(monkeypatch, tmp_path)
    assert status == 2
    assert state == (
        "not serving: the app key is missing from the keychain: run just phone-key, then just restart.\n"
    )


def test_a_relay_address_other_than_wss_is_refused_at_start(tmp_path, monkeypatch):
    secret_file(tmp_path)
    monkeypatch.setattr(relay, "read_app_key", lambda: APP_KEY)
    status, state = start_main(monkeypatch, tmp_path, "ws://relay.example.net")
    assert status == 2
    assert state.startswith("not serving: VIEWER_PHONE_RELAY must be wss://")


def test_a_second_listener_says_why_it_does_not_start(tmp_path, monkeypatch):
    secret_file(tmp_path)
    monkeypatch.setattr(relay, "read_app_key", lambda: APP_KEY)
    _, held = read_mac_secret(tmp_path)
    try:
        status, state = start_main(monkeypatch, tmp_path)
    finally:
        os.close(held)
    assert status == 2
    assert state == "not serving: another phone listener already runs on this Mac.\n"
