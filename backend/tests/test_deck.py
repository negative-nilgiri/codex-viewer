import json
import logging
import stat

import pytest
from fastapi.testclient import TestClient

from session_viewer_backend.api import create_app
from session_viewer_backend.config import Settings

SESSIONS = {"sessions": [{"harness": "codex", "session_id": "abc", "title": ""}]}
NOW = {"minutes": 15, "at": "2026-11-18T21:20:00.000Z", "sessions": [], "mid_turn": []}


def make_client(tmp_path, body, deck=None, timeout=10.0):
    """body is the fake deck's python source; it records its arguments."""
    if deck is None:
        deck = tmp_path / "deck"
        deck.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            f"open({str(tmp_path / 'args.json')!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
            + body
        )
        deck.chmod(deck.stat().st_mode | stat.S_IXUSR)
    settings = Settings(
        tmp_path / "viewer.sqlite3",
        tmp_path / "sources.toml",
        tmp_path / "session_metadata.json",
        deck_command=str(deck),
        deck_timeout_seconds=timeout,
        token_path=tmp_path / "token",
    )
    settings.token_path.write_text("deck-test-token")
    return TestClient(
        create_app(settings),
        base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer deck-test-token"},
    )


def prints(value):
    return f"print(json.dumps({value!r}))\n"


def arguments(tmp_path):
    return json.loads((tmp_path / "args.json").read_text())


def test_sessions_and_now_return_deck_json(tmp_path):
    with make_client(tmp_path, prints(SESSIONS)) as client:
        response = client.get("/api/deck/sessions")
    assert response.json() == SESSIONS
    assert arguments(tmp_path) == ["list", "--json"]
    with make_client(tmp_path, prints(NOW)) as client:
        response = client.get("/api/deck/now")
    assert response.json() == NOW
    assert arguments(tmp_path) == ["now", "--json"]


def test_filters_reach_deck_as_single_arguments(tmp_path):
    with make_client(tmp_path, prints(SESSIONS)) as client:
        client.get(
            "/api/deck/sessions",
            params={
                "all": "true",
                "harness": "claude_code",
                "since": "2026-11-01",
                "search": "--all; rm -rf x",
            },
        )
        assert arguments(tmp_path) == [
            "list",
            "--all",
            "--harness=claude_code",
            "--since=2026-11-01",
            "--search=--all; rm -rf x",
            "--json",
        ]
        client.get("/api/deck/sessions", params={"all": "false", "since": "7d"})
        assert arguments(tmp_path) == ["list", "--since=7d", "--json"]
    with make_client(tmp_path, prints(NOW)) as client:
        client.get("/api/deck/now", params={"minutes": 1440})
    assert arguments(tmp_path) == ["now", "--minutes=1440", "--json"]


@pytest.mark.parametrize(
    "path, params",
    [
        ("sessions", {"harness": "gemini"}),
        ("sessions", {"since": "last week"}),
        ("sessions", {"since": "--all"}),
        ("sessions", {"since": "2026-11-1"}),
        ("sessions", {"search": ""}),
        ("sessions", {"search": "x" * 201}),
        ("sessions", {"search": "a\x00b"}),
        ("sessions", {"all": "maybe"}),
        ("now", {"minutes": 0}),
        ("now", {"minutes": 1441}),
        ("now", {"minutes": "soon"}),
    ],
)
def test_bad_values_are_422_and_deck_is_not_run(tmp_path, path, params):
    with make_client(tmp_path, prints(SESSIONS)) as client:
        response = client.get(f"/api/deck/{path}", params=params)
    assert response.status_code == 422
    assert not (tmp_path / "args.json").exists()


@pytest.mark.parametrize(
    "body, timeout",
    [
        ("sys.stderr.write('SECRET'); sys.exit(3)\n", 10.0),
        ("print('not json')\n", 10.0),
        (prints([]), 10.0),
        (prints({"sessions": "x"}), 10.0),
        ("import time; time.sleep(30)\n", 0.5),
    ],
    ids=["failing", "non-json", "wrong-type", "wrong-shape", "timeout"],
)
def test_deck_failures_are_502_without_output(tmp_path, caplog, body, timeout):
    with make_client(tmp_path, body, timeout=timeout) as client:
        with caplog.at_level(logging.ERROR):
            response = client.get("/api/deck/sessions")
    assert response.status_code == 502
    assert "SECRET" not in response.text
    assert response.json()["detail"].startswith("deck ")


def test_now_without_mid_turn_list_is_502(tmp_path):
    with make_client(tmp_path, prints({"minutes": 15, "sessions": []})) as client:
        response = client.get("/api/deck/now")
    assert response.status_code == 502
    assert response.json()["detail"] == "deck printed an unexpected shape"


def test_failing_deck_stderr_is_logged(tmp_path, caplog):
    with make_client(tmp_path, "sys.stderr.write('SECRET'); sys.exit(3)\n") as client:
        with caplog.at_level(logging.ERROR):
            client.get("/api/deck/now")
    assert "SECRET" in caplog.text


def test_missing_deck_is_502(tmp_path):
    with make_client(tmp_path, "", deck=tmp_path / "nowhere") as client:
        response = client.get("/api/deck/now")
    assert response.status_code == 502
    assert str(tmp_path) not in response.text


def test_foreign_host_is_refused(tmp_path):
    with make_client(tmp_path, prints(SESSIONS)) as client:
        response = client.get(
            "/api/deck/sessions", headers={"Host": "192.168.1.20"}
        )
    assert response.status_code == 400
