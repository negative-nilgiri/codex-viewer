import os
import shutil
import signal
import socketserver
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
TOKEN = "justfile-test-token-0123456789"


def recording_handler(received, status, headers):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(str(self.headers))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass

    return Handler


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def folder():
    # Short, so the socket path stays under macOS's 104-byte limit (pytest's tmp_path is longer).
    path = Path(tempfile.mkdtemp(prefix="viewer-"))
    (path / "token").write_text(TOKEN + "\n")
    yield path
    shutil.rmtree(path)


def squatter(status, headers):
    """A server on a TCP port, as a worker could run while the viewer is down (F2382)."""
    received = []
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), recording_handler(received, status, headers)
    )
    return serve(server), received


def backend_socket(path):
    """A backend answering 200 on the Unix socket; skips where Unix sockets are refused (F2072)."""
    received = []
    try:
        server = socketserver.ThreadingUnixStreamServer(
            str(path), recording_handler(received, 200, {})
        )
    except PermissionError as error:
        pytest.skip(f"this environment refuses Unix sockets ({error})")
    return serve(server), received


def health(folder, port):
    return subprocess.run(
        ["just", "--justfile", str(REPOSITORY / "justfile"), "health"],
        cwd=REPOSITORY,
        env={
            **os.environ,
            "VIEWER_PORT": str(port),
            "VIEWER_TOKEN_FILE": str(folder / "token"),
            "VIEWER_API_SOCKET": str(folder / "api.sock"),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )


def stop(*servers):
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "answer", [(401, {"WWW-Authenticate": "Bearer"}), (200, {})]
)
def test_health_sends_nothing_to_a_port_the_viewer_does_not_hold(folder, answer):
    server, received = squatter(*answer)
    try:
        result = health(folder, server.server_address[1])
    finally:
        stop(server)
    assert result.returncode != 0
    assert "The viewer isn't up" in result.stderr
    assert received == []


def test_a_squatter_asking_for_the_token_fails_health_while_the_backend_answers(
    folder,
):
    backend, _ = backend_socket(folder / "api.sock")
    server, received = squatter(401, {"WWW-Authenticate": "Bearer"})
    # The PID file names some other process as the viewer's vite preview.
    (folder / "vite.pid").write_text(f"{os.getppid()}\n")
    try:
        result = health(folder, server.server_address[1])
    finally:
        stop(server, backend)
    assert result.returncode != 0
    assert f"held by process {os.getpid()}, not by this viewer's vite preview" in (
        result.stderr
    )
    assert received == []


def test_health_passes_when_the_viewer_holds_its_port_and_sends_the_token_only_over_the_socket(
    folder,
):
    backend, backend_received = backend_socket(folder / "api.sock")
    # This process plays the viewer's vite preview: it holds the port and is named in the PID file.
    server, received = squatter(401, {"WWW-Authenticate": "Bearer"})
    (folder / "vite.pid").write_text(f"{os.getpid()}\n")
    try:
        result = health(folder, server.server_address[1])
    finally:
        stop(server, backend)
    assert result.returncode == 0, result.stderr
    assert len(received) == 1
    assert TOKEN not in received[0]
    assert "authorization" not in received[0].lower()
    assert "cookie" not in received[0].lower()
    assert len(backend_received) == 1
    assert f"Authorization: Bearer {TOKEN}" in backend_received[0]


def test_health_fails_without_the_backend_even_when_the_viewer_holds_its_port(folder):
    server, received = squatter(401, {"WWW-Authenticate": "Bearer"})
    (folder / "vite.pid").write_text(f"{os.getpid()}\n")
    try:
        result = health(folder, server.server_address[1])
    finally:
        stop(server)
    assert result.returncode != 0
    assert "The backend isn't answering" in result.stderr
    assert len(received) == 1
    assert TOKEN not in received[0]


def test_run_viewer_refuses_a_socket_folder_that_is_not_private(folder):
    """The socket and vite.pid are trusted only because no one else can write their folder."""
    shared = folder / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    result = subprocess.run(
        [str(REPOSITORY / "scripts" / "run_viewer.sh")],
        cwd=REPOSITORY,
        env={
            **os.environ,
            "VIEWER_PORT": "1",
            "VIEWER_TOKEN_FILE": str(folder / "token"),
            "VIEWER_API_SOCKET": str(shared / "api.sock"),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert "must be yours with mode 0700" in result.stderr
    assert list(shared.iterdir()) == []


def test_up_does_not_trust_a_decoy_that_looks_like_the_viewer(folder):
    """A worker's 'bash .../scripts/run_viewer.sh' holding the port must not make just up exit 0."""
    probe = subprocess.run(["pgrep", "-f", "pytest"], capture_output=True, text=True)
    if probe.returncode > 1:
        pytest.skip(f"pgrep cannot list processes here: {probe.stderr.strip()}")
    decoy_script = folder / "scripts" / "run_viewer.sh"
    decoy_script.parent.mkdir()
    # bash stays the parent of sleep, so its command line keeps matching just's pgrep pattern.
    decoy_script.write_text("sleep 60\n")
    # The port is held too, by a server that asks for the token like Vite.
    server, _ = squatter(401, {"WWW-Authenticate": "Bearer"})
    decoy = subprocess.Popen(["bash", str(decoy_script)], start_new_session=True)
    try:
        matches = subprocess.run(
            ["pgrep", "-f", "bash .*scripts/[r]un_viewer.sh"],
            capture_output=True,
            text=True,
        ).stdout.split()
        assert str(decoy.pid) in matches
        result = subprocess.run(
            # --no-deps: setup would write .env and config/ into the repository.
            ["just", "--justfile", str(REPOSITORY / "justfile"), "--no-deps", "up"],
            cwd=REPOSITORY,
            env={
                **os.environ,
                "VIEWER_PORT": str(server.server_address[1]),
                "VIEWER_TOKEN_FILE": str(folder / "token"),
                "VIEWER_API_SOCKET": str(folder / "api.sock"),
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
    finally:
        os.killpg(decoy.pid, signal.SIGKILL)
        decoy.wait()
        stop(server)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "already running" not in result.stdout
    assert "looks like the viewer" in result.stderr
