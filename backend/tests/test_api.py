import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from session_viewer_backend.api import create_app
from session_viewer_backend.config import Settings
from session_viewer_backend.sources import load_sources
from session_viewer_backend.sync import sync_session


SESSION_ID = "019fdbaf-c2ea-7e50-ae8f-8fa79e733904"
TOKEN = "test-token-0123456789"


def make_client(tmp_path, message_count=4, messages=None):
    texts = (
        messages
        if messages is not None
        else [f"Message {index}" for index in range(message_count)]
    )
    sessions_root = tmp_path / "sessions"
    rollout = (
        sessions_root
        / "codex_2"
        / "2026"
        / "08"
        / "30"
        / f"rollout-test-{SESSION_ID}.jsonl"
    )
    rollout.parent.mkdir(parents=True)
    events = [
        {
            "timestamp": "2026-08-30T07:59:59Z",
            "type": "session_meta",
            "payload": {"id": SESSION_ID, "cwd": "/workspace/api-test"},
        },
        *[
            {
                "timestamp": f"2026-08-30T08:00:{index:02d}Z",
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": text,
                },
            }
            for index, text in enumerate(texts)
        ],
    ]
    rollout.write_text("".join(json.dumps(item) + "\n" for item in events))
    sources_path = tmp_path / "sources.toml"
    sources_path.write_text(
        '[[sources]]\nid = "codex_2"\nadapter = "codex"\n'
        f"path = {json.dumps(str(sessions_root / 'codex_2'))}\n"
    )
    metadata_path = tmp_path / "session_metadata.json"
    metadata_path.write_text("{}")
    documents_path = tmp_path / "documents"
    documents_path.mkdir()
    token_path = tmp_path / "token"
    token_path.write_text(TOKEN + "\n")
    settings = Settings(
        tmp_path / "viewer.sqlite3",
        sources_path,
        metadata_path,
        tmp_path / "bookmarks",
        tmp_path / "archives",
        documents_path,
        token_path=token_path,
    )
    sync_session(
        settings.database_path,
        load_sources(settings.sources_path),
        "codex_2",
        SESSION_ID,
        metadata_path,
    )
    return TestClient(
        create_app(settings),
        base_url="http://127.0.0.1",
        headers={"X-Viewer-Write": "1", "Authorization": f"Bearer {TOKEN}"},
    )


def test_health_list_detail_and_bounded_pagination(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        sessions = client.get("/api/sessions").json()["items"]
        assert len(sessions) == 1
        assert sessions[0]["message_count"] == 4

        detail = client.get(f"/api/sessions/codex_2/{SESSION_ID}")
        assert detail.status_code == 200
        page = client.get(
            f"/api/sessions/codex_2/{SESSION_ID}/messages",
            params={"start": 1, "limit": 2},
        )
        assert page.status_code == 200
        assert page.json()["total"] == 4
        assert [item["message_index"] for item in page.json()["items"]] == [2, 3]


def test_api_rejects_page_larger_than_limit(tmp_path):
    with make_client(tmp_path) as client:
        response = client.get(
            f"/api/sessions/codex_2/{SESSION_ID}/messages",
            params={"limit": 101},
        )
        assert response.status_code == 422


def test_search_finds_message_indexes_case_insensitively(tmp_path):
    with make_client(tmp_path) as client:
        response = client.get(
            f"/api/sessions/codex_2/{SESSION_ID}/search",
            params={"q": "mESSAGE 2"},
        )

        assert response.status_code == 200
        assert response.json() == {
            "query": "mESSAGE 2",
            "total": 1,
            "message_indexes": [3],
        }


def test_session_title_can_be_edited_and_reset_without_rescanning(tmp_path):
    with make_client(tmp_path) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/title"
        updated = client.put(path, json={"title": "  A clearer   session title  "})

        assert updated.status_code == 200
        assert updated.json()["title"] == "A clearer session title"
        assert updated.json()["title_overridden"] is True
        assert client.get("/api/sessions").json()["items"][0]["title"] == (
            "A clearer session title"
        )
        metadata = json.loads((tmp_path / "session_metadata.json").read_text())
        assert metadata[SESSION_ID]["title"] == "A clearer session title"

        blank = client.put(path, json={"title": "   "})
        assert blank.status_code == 422

        reset = client.delete(path)
        assert reset.status_code == 200
        assert reset.json()["title"] == "Message 0"
        assert reset.json()["title_overridden"] is False
        assert json.loads((tmp_path / "session_metadata.json").read_text()) == {}


def test_session_can_be_hidden_and_restored_without_removing_it(tmp_path):
    with make_client(tmp_path) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/visibility"

        hidden = client.put(path, json={"hidden": True})
        assert hidden.status_code == 200
        assert hidden.json()["hidden"] is True
        listed = client.get("/api/sessions").json()["items"]
        assert len(listed) == 1
        assert listed[0]["hidden"] is True
        metadata = json.loads((tmp_path / "session_metadata.json").read_text())
        assert metadata[SESSION_ID] == {"hidden": True}

        restored = client.put(path, json={"hidden": False})
        assert restored.status_code == 200
        assert restored.json()["hidden"] is False
        assert json.loads((tmp_path / "session_metadata.json").read_text()) == {}


def test_bookmark_backup_export_overwrites_and_restore_reads_snapshot(tmp_path):
    with make_client(tmp_path) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/bookmarks"
        first = client.put(
            path,
            json={
                "bookmarks": [
                    {"message_index": 4, "title": "Fourth"},
                    {"message_index": 2, "title": "Second"},
                ]
            },
        )
        assert first.status_code == 200
        assert [item["message_index"] for item in first.json()["bookmarks"]] == [2, 4]

        replacement = client.put(
            path,
            json={"bookmarks": [{"message_index": 3, "title": "Only bookmark"}]},
        )
        assert replacement.status_code == 200

        restored = client.get(path)
        assert restored.status_code == 200
        assert restored.json()["bookmarks"] == [
            {"message_index": 3, "title": "Only bookmark"}
        ]
        backup = json.loads((tmp_path / "bookmarks" / f"{SESSION_ID}.json").read_text())
        assert backup["bookmarks"] == restored.json()["bookmarks"]


def test_archive_endpoint_exports_current_index_without_syncing(tmp_path):
    with make_client(tmp_path, message_count=3) as client:
        response = client.post(f"/api/sessions/codex_2/{SESSION_ID}/archive")

        assert response.status_code == 200
        assert response.json()["message_count"] == 3
        archive = tmp_path / "archives" / f"{SESSION_ID}.jsonl"
        assert archive.is_file()
        assert json.loads(archive.read_text().splitlines()[-1])["message_count"] == 3


def test_documents_are_listed_recursively_and_read_directly(tmp_path):
    client = make_client(tmp_path)
    documents = tmp_path / "documents"
    (documents / "notes").mkdir()
    (documents / "notes" / "diagram.md").write_text(
        "```markdown\n# Not the title\n```\n\n# Actual title\n\n```mermaid\nA --> B\n```\n"
    )
    (documents / "other.md").write_text("Fallback content")

    with client:
        response = client.get("/api/documents")
        assert response.status_code == 200
        items = response.json()["items"]
        assert [(item["path"], item["title"]) for item in items] == [
            ("notes/diagram.md", "Actual title"),
            ("other.md", "other"),
        ]

        document = client.get(f"/api/documents/{items[0]['id']}")
        assert document.status_code == 200
        assert document.headers["content-type"].startswith("text/markdown")
        assert "```mermaid" in document.text
        assert document.headers["etag"]

        unchanged = client.get(
            f"/api/documents/{items[0]['id']}",
            headers={"If-None-Match": document.headers["etag"]},
        )
        assert unchanged.status_code == 304

        assert client.get("/api/documents/not-valid!").status_code == 404


def test_message_annotations_are_persistent_editable_and_deletable(tmp_path):
    with make_client(tmp_path) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/annotations"
        created = client.post(
            path,
            json={
                "message_index": 2,
                "start_line": 1,
                "end_line": 1,
                "selected_text": "Message 1",
                "prefix": "",
                "suffix": "",
                "note": "  Ask why this matters.  ",
            },
        )

        assert created.status_code == 201
        annotation = created.json()
        assert annotation["target_type"] == "message"
        assert annotation["message_index"] == 2
        assert annotation["note"] == "Ask why this matters."
        assert len(annotation["content_hash"]) == 64
        assert client.get(path).json()["items"] == [annotation]

        edited = client.patch(
            f"/api/annotations/{annotation['id']}",
            json={"note": "A better reminder"},
        )
        assert edited.status_code == 200
        assert edited.json()["note"] == "A better reminder"

        removed = client.delete(f"/api/annotations/{annotation['id']}")
        assert removed.status_code == 204
        assert client.get(path).json()["items"] == []

        invalid_range = client.post(
            path,
            json={
                "message_index": 2,
                "start_line": 2,
                "end_line": 1,
                "selected_text": "Message 1",
                "note": "Invalid range",
            },
        )
        assert invalid_range.status_code == 422


def test_document_annotations_keep_document_identity_and_validate_lines(tmp_path):
    client = make_client(tmp_path)
    document_path = tmp_path / "documents" / "notes.md"
    document_path.write_text("# Notes\n\nA useful sentence.\n")

    with client:
        document = client.get("/api/documents").json()["items"][0]
        path = f"/api/documents/{document['id']}/annotations"
        created = client.post(
            path,
            json={
                "start_line": 3,
                "end_line": 3,
                "selected_text": "useful sentence",
                "prefix": "A ",
                "suffix": ".",
                "note": "Reuse this later",
            },
        )

        assert created.status_code == 201
        assert created.json()["document_path"] == "notes.md"
        assert client.get(path).json()["items"][0]["note"] == "Reuse this later"

        invalid = client.post(
            path,
            json={
                "start_line": 30,
                "end_line": 30,
                "selected_text": "missing",
                "note": "Impossible line",
            },
        )
        assert invalid.status_code == 400


HEADED_MESSAGE = (
    "## Heading\n### Subheading\nsome-text with **bold**\n\n"
    "$$\nx = \\frac{1}{2}\n$$\n"
)


def annotation_payload(start_line, end_line, **overrides):
    return {
        "message_index": 1,
        "start_line": start_line,
        "end_line": end_line,
        "selected_text": "some-text",
        "note": "some-annotation",
        **overrides,
    }


def test_message_annotation_stores_source_and_heading_context(tmp_path):
    with make_client(tmp_path, messages=[HEADED_MESSAGE]) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/annotations"

        prose = client.post(path, json=annotation_payload(3, 3)).json()
        assert prose["source_text"] == "some-text with **bold**"
        assert prose["source_context"] == "## Heading\n### Subheading"
        assert prose["source_fence"] is None

        equation = client.post(
            path, json=annotation_payload(5, 7, selected_text="x 1 2 garbled")
        ).json()
        assert equation["source_text"] == "$$\nx = \\frac{1}{2}\n$$"
        assert equation["source_context"] == "## Heading\n### Subheading"

        assert client.get(path).json()["items"] == [prose, equation]


def test_document_annotation_stores_source_and_heading_context(tmp_path):
    client = make_client(tmp_path)
    (tmp_path / "documents" / "notes.md").write_text("# Notes\n## Part\nA sentence.\n")

    with client:
        document = client.get("/api/documents").json()["items"][0]
        path = f"/api/documents/{document['id']}/annotations"
        created = client.post(
            path,
            json={
                "start_line": 3,
                "end_line": 3,
                "selected_text": "sentence",
                "note": "n",
            },
        ).json()

        assert created["source_text"] == "A sentence."
        assert created["source_context"] == "# Notes\n## Part"
        assert created["source_fence"] is None
        assert client.get(path).json()["items"] == [created]


def clear_source_snapshots(database_path):
    with sqlite3.connect(database_path) as connection:
        connection.execute("UPDATE annotations SET source_text = NULL, source_context = NULL, source_fence = NULL")


def test_legacy_message_annotations_are_filled_on_read_only_while_unchanged(tmp_path):
    with make_client(tmp_path, messages=[HEADED_MESSAGE]) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/annotations"
        created = client.post(path, json=annotation_payload(3, 3)).json()
        clear_source_snapshots(tmp_path / "viewer.sqlite3")

        listed = client.get(path).json()["items"][0]
        assert listed["source_text"] == created["source_text"]
        assert listed["source_context"] == created["source_context"]

        with sqlite3.connect(tmp_path / "viewer.sqlite3") as connection:
            stored = connection.execute(
                "SELECT source_text FROM annotations"
            ).fetchone()[0]
            assert stored is None
            connection.execute("UPDATE messages SET markdown = 'edited'")

        changed = client.get(path).json()["items"][0]
        assert changed["source_text"] is None
        assert changed["source_context"] is None


def test_legacy_document_annotations_are_filled_from_the_current_file(tmp_path):
    client = make_client(tmp_path)
    document_path = tmp_path / "documents" / "notes.md"
    document_path.write_text("# Notes\nA sentence.\n")

    with client:
        document = client.get("/api/documents").json()["items"][0]
        path = f"/api/documents/{document['id']}/annotations"
        client.post(
            path,
            json={"start_line": 2, "end_line": 2, "selected_text": "sentence", "note": "n"},
        )
        clear_source_snapshots(tmp_path / "viewer.sqlite3")

        filled = client.get(path).json()["items"][0]
        assert (filled["source_text"], filled["source_context"]) == (
            "A sentence.",
            "# Notes",
        )

        document_path.write_text("# Notes\nA different sentence.\n")
        changed = client.get(path).json()["items"][0]
        assert changed["source_text"] is None


def test_code_annotation_records_its_fence_language_and_legacy_rows_get_it_too(tmp_path):
    message = "## Run\n```sh\nls -la\npwd\n```\n"
    with make_client(tmp_path, messages=[message]) as client:
        path = f"/api/sessions/codex_2/{SESSION_ID}/annotations"
        inside = client.post(
            path, json=annotation_payload(3, 4, selected_text="ls -la\npwd")
        ).json()
        whole_block = client.post(
            path, json=annotation_payload(2, 5, selected_text="ls -la")
        ).json()

        assert inside["source_text"] == "ls -la\npwd"
        assert inside["source_fence"] == "sh"
        assert whole_block["source_text"].startswith("```sh")
        assert whole_block["source_fence"] is None

        clear_source_snapshots(tmp_path / "viewer.sqlite3")
        refilled = {item["id"]: item for item in client.get(path).json()["items"]}
        assert refilled[inside["id"]]["source_fence"] == "sh"
        assert refilled[whole_block["id"]]["source_fence"] is None


def test_foreign_host_is_refused_and_viewer_hosts_work(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/health", headers={"Host": "attacker.example"}).status_code == 400
    for host in ("127.0.0.1:41730", "localhost", "box.tail1234.ts.net"):
        assert client.get("/api/health", headers={"Host": host}).status_code == 200


def test_foreign_host_is_refused_even_with_write_header(tmp_path):
    client = make_client(tmp_path)
    response = client.post("/api/sessions/discover", headers={"Host": "attacker.example"})
    assert response.status_code == 400


def test_every_write_endpoint_needs_the_header(tmp_path):
    client = make_client(tmp_path)
    session = f"/api/sessions/codex_2/{SESSION_ID}"
    writes = [
        ("POST", "/api/sessions/discover"),
        ("POST", f"{session}/sync"),
        ("POST", f"{session}/archive"),
        ("PUT", f"{session}/title"),
        ("DELETE", f"{session}/title"),
        ("PUT", f"{session}/visibility"),
        ("POST", f"{session}/annotations"),
        ("POST", "/api/documents/x/annotations"),
        ("PATCH", "/api/annotations/1"),
        ("DELETE", "/api/annotations/1"),
        ("PUT", f"{session}/bookmarks"),
    ]
    for method, path in writes:
        refused = client.request(method, path, headers={"X-Viewer-Write": ""})
        assert refused.status_code == 403, (method, path)
        allowed = client.request(method, path)
        assert allowed.status_code != 403, (method, path)


def test_api_documentation_is_not_served(tmp_path):
    client = make_client(tmp_path)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def without_credentials(client):
    del client.headers["Authorization"]
    del client.headers["X-Viewer-Write"]
    return client


# Every kind of request, the F2093 probes (sessions, messages) and /api/health included.
GUARDED_REQUESTS = [
    ("GET", "/api/health"),
    ("GET", "/api/sessions?limit=1"),
    ("GET", f"/api/sessions/codex_2/{SESSION_ID}/messages"),
    ("GET", "/api/deck/now"),
    ("GET", "/api/no-such-route"),
    ("GET", "/docs"),
    ("HEAD", "/api/health"),
    ("OPTIONS", "/api/sessions"),
    ("POST", "/api/sessions/discover"),
    ("DELETE", "/api/annotations/1"),
]


@pytest.mark.parametrize(
    "credentials",
    [
        [],
        [(b"Authorization", b"Bearer wrong")],
        [(b"Authorization", f"Bearer {TOKEN}x".encode())],
        [(b"Authorization", f"Basic {TOKEN}".encode())],
        [(b"Authorization", b"Bearer")],
        [(b"Authorization", TOKEN.encode())],
        [(b"Cookie", b"__Host-viewer_token=wrong")],
        [(b"Cookie", f"other_token={TOKEN}".encode())],
        [(b"Cookie", b"__Host-viewer_token=\xc3\xa9")],
        # The old cookie name, which a browser also sent to every 127.0.0.1 port.
        [(b"Cookie", f"viewer_token={TOKEN}".encode())],
        [(b"Host", b"attacker.example")],
    ],
)
def test_every_request_without_the_token_gets_an_empty_401(tmp_path, credentials):
    client = without_credentials(make_client(tmp_path))
    for method, path in GUARDED_REQUESTS:
        response = client.request(method, path, headers=credentials)
        assert response.status_code == 401, (method, path)
        assert response.content == b"", (method, path)
        assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "credentials",
    [
        {"Authorization": f"Bearer {TOKEN}"},
        {"Authorization": f"bearer  {TOKEN}"},
        {"Cookie": f"__Host-viewer_token={TOKEN}"},
        {"Cookie": f"theme=dark; __Host-viewer_token={TOKEN}"},
    ],
)
def test_the_token_as_a_bearer_header_or_a_cookie_is_accepted(tmp_path, credentials):
    client = without_credentials(make_client(tmp_path))
    assert client.get("/api/health", headers=credentials).json() == {"status": "ok"}
    messages = client.get(
        f"/api/sessions/codex_2/{SESSION_ID}/messages", headers=credentials
    )
    assert messages.status_code == 200
    assert messages.json()["total"] == 4
    discover = client.post(
        "/api/sessions/discover", headers={**credentials, "X-Viewer-Write": "1"}
    )
    assert discover.status_code == 200


@pytest.mark.parametrize("token_file", [None, "", " \n"])
def test_a_missing_or_empty_token_file_refuses_everything(tmp_path, caplog, token_file):
    token_path = tmp_path / "token"
    if token_file is not None:
        token_path.write_text(token_file)
    settings = Settings(
        tmp_path / "viewer.sqlite3",
        tmp_path / "sources.toml",
        tmp_path / "session_metadata.json",
        token_path=token_path,
    )
    client = TestClient(create_app(settings), base_url="http://127.0.0.1")
    for authorization in ("Bearer ", "Bearer  ", "Bearer None"):
        response = client.get("/api/health", headers={"Authorization": authorization})
        assert response.status_code == 401
    assert str(token_path) in caplog.text
