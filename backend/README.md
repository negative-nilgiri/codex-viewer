# Viewer backend

FastAPI and standard-library SQLite backend for the agent Sessions Viewer.

```bash
uv sync
uv run pytest
uv run viewer --help
uv run uvicorn session_viewer_backend.api:app --reload --uds ~/.hive/viewer/api.sock  # a Unix socket, never TCP
```

Configuration (the repository's `justfile` sets all of these to folders in the
repository; set them yourself when running the commands above by hand):

- `VIEWER_DATABASE`, default `/data/viewer.sqlite3`
- `VIEWER_SOURCES_FILE`, default `/config/sources.toml`
- `VIEWER_SESSION_METADATA_FILE`, default `/metadata/session_metadata.json`
- `VIEWER_BOOKMARKS_DIRECTORY`, default `/data/bookmarks`
- `VIEWER_ARCHIVES_DIRECTORY`, default `/data/archives`
- `VIEWER_DOCUMENTS_DIRECTORY`, default `/documents` (read directly; not indexed)
- `VIEWER_TOKEN_FILE`, default `~/.hive/viewer/token`: the access token every
  request must carry (`Authorization: Bearer` or the `__Host-viewer_token` cookie).
  If the file is missing or empty, every request gets 401.

Export the currently indexed user/assistant conversation without synchronizing
the source first:

```bash
uv run viewer archive SOURCE FULL_SESSION_ID
```
