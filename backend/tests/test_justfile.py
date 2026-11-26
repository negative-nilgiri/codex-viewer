import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
TOKEN = "justfile-test-token-0123456789"


@pytest.mark.parametrize(
    "squatter_answer",
    [
        # Looks like Vite asking for the token, so health goes on to the socket.
        (401, {"WWW-Authenticate": "Bearer"}),
        (200, {}),
    ],
)
def test_health_sends_no_credential_to_the_tcp_port(tmp_path, squatter_answer):
    """A worker may listen on VIEWER_PORT while the viewer is down (F2382)."""
    status, headers = squatter_answer
    received = []

    class Squatter(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(str(self.headers))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Squatter)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    token_path = tmp_path / "token"
    token_path.write_text(TOKEN + "\n")
    try:
        result = subprocess.run(
            ["just", "--justfile", str(REPOSITORY / "justfile"), "health"],
            cwd=REPOSITORY,
            env={
                **os.environ,
                "VIEWER_PORT": str(server.server_address[1]),
                "VIEWER_TOKEN_FILE": str(token_path),
                # No backend listens here, so health must fail.
                "VIEWER_API_SOCKET": str(tmp_path / "api.sock"),
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
    finally:
        server.shutdown()
        server.server_close()
    assert result.returncode != 0
    assert "isn't answering" in result.stderr
    assert len(received) == 1
    assert TOKEN not in received[0]
    assert "authorization" not in received[0].lower()
    assert "cookie" not in received[0].lower()
