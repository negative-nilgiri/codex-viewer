# Repository map

Start here. This file tells you where things live, how data moves, and which
files to touch for common tasks. It describes structure, not behavior in depth:
for setup and user-facing behavior read the root `README.md`.

If you change the structure (add, move, or delete a module, endpoint, table, or
storage location), update this file in the same change.

## What this project is

A local, single-user web app that reads Codex and Claude Code JSONL session
transcripts (and standalone Markdown files) and renders them as Markdown.

```text
transcripts (read-only JSONL) ──► FastAPI ──► SQLite index ──► React (virtualized)
                                     ▲                              │
Markdown documents (read-only) ──────┘              vite preview serves the build
                                                    and proxies /api/* to uvicorn
```

- Backend: Python 3.14, FastAPI, standard-library `sqlite3`, managed with `uv`.
- Frontend: React 19 + TypeScript + Vite (React Compiler enabled), `react-virtuoso`.
- Runtime: native processes, started by `scripts/run_viewer.sh` through `just up` (background) or `just serve` (foreground): uvicorn on the Unix socket `VIEWER_API_SOCKET` (default `~/.hive/viewer/api.sock`, folder mode 0700 and yours or it refuses to start, a stale socket file left by a crash removed at start, vite preview's PID in `vite.pid` beside it) and `vite preview` on `127.0.0.1:VIEWER_PORT` (41730), which proxies `/api` to the socket. Both refuse every request without the access token in `VIEWER_TOKEN_FILE` (default `~/.hive/viewer/token`, made by `just token`).

## Vocabulary (the code is inconsistent, so read this)

| Term | Meaning |
| --- | --- |
| **source** | One entry in `config/sources.toml`: `id`, `adapter`, host `path` (absolute, or relative to `config/`). |
| **profile** | The code's name for a source id. In the DB, API paths, and `api.ts`, `profile` == source id. |
| **session** | One conversation, identified by `(profile, session_id)`. Session IDs are lowercased UUIDs. |
| **adapter** | Parser for one JSONL format: `codex`, `claude`, or `archive`. |
| **discover** | Cheap catalog pass. Reads only a 256 KB prefix per file; imports no messages. |
| **sync / index** | Import visible messages into SQLite, incrementally by byte offset. |
| **archive** | Explicit export of indexed messages to a checksummed JSONL in `archives/`. |
| **document** | A `.md` file read straight from disk. Never stored in SQLite. |
| **annotation** | A note attached to a quoted passage of a message or document. Stored in SQLite. |
| **bookmark** | A starred message. Lives in browser `localStorage`; optional JSON backup on disk. |
| **"codex"** | Legacy project name. Still appears in `localStorage` keys (`codex-sessions-viewer:*`), the API title, and the page title. Not a feature flag. |

## Top-level layout

```text
.
├── README.md                 User docs: setup, sources, features, HTTP API list
├── justfile                  Commands, default ports and VIEWER_* paths (just setup / up / down / serve / test / ...)
├── .env.example              VIEWER_* host settings (copy to .env, gitignored)
├── data/                     viewer.sqlite3 and viewer.log (just up)             (gitignored)
├── config/
│   ├── sources.example.toml  Copy to config/sources.toml (gitignored)
│   └── session_metadata.example.json
├── backend/                  FastAPI app, CLI, tests   (see "Backend")
├── frontend/                 React SPA                 (see "Frontend")
├── scripts/                  run_viewer.sh (runs both servers), check_viewer.sh (just health), session_title.py, count_session_messages.py
├── docs/                     This map
├── metadata/                 Writable: session_metadata.json (titles, hidden)   (contents gitignored)
├── bookmarks/                Writable: bookmark backups                          (gitignored)
├── archives/                 Writable: archive JSONL exports                     (gitignored)
├── documents/                Read-only Markdown documents                        (contents gitignored)
└── lessons/                  Untracked generated lesson material; not part of the app
```

The justfile points the backend at the local runtime data directories (`data/`,
`metadata/`, `bookmarks/`, `archives/`, `documents/`) through `VIEWER_*` variables;
`.env` can move `metadata/`, `archives/`, and `documents/`.

## Backend

Package: `backend/src/session_viewer_backend/`. Entry points: `api.py` (`app`,
served by uvicorn) and `cli.py` (`viewer` command, also `python -m session_viewer_backend`).

| File | Responsibility |
| --- | --- |
| `api.py` | All HTTP routes and request models, built in `create_app(settings)`. Thin: validates input, calls the modules below, maps errors to `HTTPException`. |
| `config.py` | `Settings` dataclass loaded from `VIEWER_*` environment variables (`token_path` from `VIEWER_TOKEN_FILE`). |
| `sources.py` | Parses and validates `sources.toml` into `SourceDefinition`s. Defines the supported adapter names. |
| `discovery.py` | Scans a source tree, asks the adapter to inspect each file, upserts the `sessions` catalog. Handles missing files (`source_present`) and stale path repair. |
| `sync.py` | Incremental indexing of one session into `messages`. Detects truncation or replacement and rebuilds that session. |
| `rollout.py` | Low-level JSONL reader (`iter_complete_lines`, `read_prefix_events`). Skips a trailing partial line. |
| `adapters/` | Per-format parsing. `base.py` is the protocol; `codex.py`, `claude.py`, `archive.py` implement it; `__init__.py` is the registry. |
| `database.py` | SQLite schema (`SCHEMA`), `connect`, `initialize`, schema-version migration. |
| `repository.py` | Read queries for sessions, message pages, search; title override update. |
| `annotations.py` | Create, list, edit, delete annotations (message and document). |
| `markdown_source.py` | Pure helpers: line splitting that matches Markdown parsers, the heading chain and open code fence at a line (`scan_context`; ATX and setext headings), and `source_snapshot` (annotated source lines, headings, fence language). No database access. |
| `archive.py` | Export indexed messages to the archive JSONL format (header, messages, SHA-256 footer). |
| `bookmarks.py` | Read and write bookmark backup JSON files. |
| `documents.py` | Lists and loads Markdown documents; base64url document IDs; path-escape protection. |
| `session_metadata.py` | Atomic read/write of `session_metadata.json` (custom titles, hidden flag). |
| `deck.py` | `run_deck_json`: runs `deck <list\|now> … --json` (command from `VIEWER_DECK`) without a shell, with a timeout; any failure becomes `DeckError` (stderr only logged). |
| `formatting.py` | `normalized_title` (whitespace, `#` prefix, shortening). |

### Request flow for the core path

1. `POST /api/sessions/discover` → `discovery.discover_sessions` → `sessions` rows (no messages).
2. `POST /api/sessions/{profile}/{session_id}/sync` → `sync.sync_session` → `messages` rows.
3. `GET .../messages?start=&limit=` → `repository.get_messages` (`message_index > start`, so `start` is a count, not a zero-based offset).
4. `GET .../search?q=` → `repository.search_messages` (case-insensitive substring, returns message indexes).

### HTTP routes (all in `api.py`)

| Area | Routes |
| --- | --- |
| Access token | Every route, `/api/health` included: `require_token` middleware, 401 without `Authorization: Bearer` or the `__Host-viewer_token` cookie |
| Health | `GET /api/health` |
| Sessions | `GET /api/sessions`, `POST /api/sessions/discover`, `GET /api/sessions/{profile}/{id}` |
| Messages | `GET .../messages`, `GET .../search` |
| Sync / archive | `POST .../sync`, `POST .../archive` |
| Title / visibility | `PUT`/`DELETE .../title`, `PUT .../visibility` |
| Bookmark backup | `PUT`/`GET .../bookmarks` |
| Annotations | `GET`/`POST .../annotations` (sessions and documents), `PATCH`/`DELETE /api/annotations/{id}` |
| Deck | `GET /api/deck/sessions`, `GET /api/deck/now` (read-only, over `deck --json`) |
| Documents | `GET /api/documents`, `GET /api/documents/{document_id}` (ETag, `text/markdown`) |

The frontend's matching client functions are all in `frontend/src/api.ts`.

### SQLite schema (`database.py`, `SCHEMA_VERSION = 6`)

- `sessions` — PK `(profile, session_id)`; offsets and file identity for incremental sync; `title`, `title_override`, `source_present`.
- `messages` — PK `(profile, session_id, message_index)`; `message_index` is 1-based; FK to `sessions` with cascade delete.
- `annotations` — `target_type` is `'message'` or `'document'` (a CHECK enforces which columns are set). **No foreign key to `messages`**, so annotations survive resyncs and rebuilds.
  - `source_text` / `source_context` / `source_fence` snapshot the annotated Markdown lines, the heading lines above them, and the fenced-code language when the passage starts inside a fence, all taken when the annotation is created (NULL = saved before that column existed). The list endpoints fill legacy rows in memory, without storing, only while `content_hash` still matches the current Markdown.
- Migrations live inline in `database.initialize`. Adding a column means updating `SCHEMA`, bumping `SCHEMA_VERSION`, and adding an upgrade branch there.

### Adapters

An adapter implements `accepts_path`, `inspect`, `event_metadata`,
`event_timestamp`, and `visible_message` (see `adapters/base.py`). `visible_message`
is where "what counts as a message" is decided. `archive` additionally has
`validate`, which `sync.py` calls before importing.

To add a new transcript format:
1. Add `adapters/<name>.py` implementing the protocol.
2. Register it in `adapters/__init__.py`.
3. Add the name to `SUPPORTED_ADAPTERS` in `sources.py`.
4. Add it to `detect_adapter` in `scripts/count_session_messages.py`.
5. Add a test modeled on `tests/test_claude.py`.

## Frontend

All source is in `frontend/src/`. There is no router and no state library;
state is React `useState` plus `localStorage`.

| File | Responsibility |
| --- | --- |
| `main.tsx` | Mounts `<App />`. |
| `App.tsx` | Largest file. Contains `Transcript` (header controls, virtualized message list, block loading and cache, search, bookmarks, folding, Watch polling, title editing) and `App` (sidebar, Sessions/Documents mode, hidden-sessions dialog). |
| `MessageCard.tsx` | One message: header actions, outline, fold, back-to-top. |
| `DocumentViewer.tsx` | A whole Markdown document as one page, with outline, annotations, reload. |
| `api.ts` | Types for every API payload plus `fetch` wrappers. Keep in sync with `api.py` response shapes. |
| `markdown.ts` | Heading extraction, slugs, scoped heading IDs, scroll helpers. |
| `rehypeDisplayMathPosition.ts` | Rehype plugin (after `rehype-sanitize`, before `rehype-katex`) that wraps display math in a `data-source-*-line` element, because rehype-katex drops the source position and the equation could not be annotated. |
| `components/MarkdownRenderer.tsx` | The shared Markdown pipeline (remark-gfm, remark-math, rehype-raw, rehype-sanitize, rehype-katex, rehype-highlight), custom element components that stamp `data-source-start-line` / `data-source-end-line`, and `MarkdownOutline`. |
| `components/AnnotationSurface.tsx` | Text selection capture, line refinement, annotation anchoring and highlighting (CSS Custom Highlight API), floating Annotate button and editor. |
| `components/AnnotationsPanel.tsx` | The Annotations toggle button and side panel: grouped list, selection (per item, per message group, or all), jump, edit, delete (single, or Delete selected with one confirmation), and the copy buttons. |
| `annotationCopy.ts` | Pure functions that turn an annotation into the Markdown that is copied (label, headings, quote, note). The panel renders the same parts, so what you see is what is copied. |
| `components/MermaidDiagram.tsx` | Lazy-loaded Mermaid rendering (`securityLevel: 'strict'`), Raw toggle, legend built from `classDef`. |
| `components/CopyButton.tsx` | Clipboard copy with fallback. |
| `App.css`, `index.css` | All styling (plain CSS, no framework). |

Notes that matter when editing:
- Virtuoso indexes are 0-based; `message_index` from the API is 1-based. Conversions happen throughout `Transcript` (`index + 1`, `messageIndex - 1`).
- Messages are fetched in blocks of 30 (`BLOCK_SIZE`); at most 7 blocks stay cached (`MAX_CACHED_BLOCKS`).
- Annotation anchoring depends on the `data-source-*-line` attributes added in `MarkdownRenderer.tsx`. A new Markdown element component should call `sourcePosition(node)` or annotations inside it will lose line information.
- `vite.config.ts` proxies `/api` to the Unix socket `$VIEWER_API_SOCKET` (default `~/.hive/viewer/api.sock`) in `vite` and `vite preview`, and allows `*.ts.net` hosts for `tailscale serve`. Its `requireToken` plugin answers 401 to every request without the access token, before the proxy and static files, and serves the token page (`GET`/`POST /token`) that sets the `__Host-viewer_token` cookie, only through `tailscale serve` over HTTPS on a `*.ts.net` name (403 and no cookie anywhere else). `token.test.ts` tests it in a real `vite preview`.

## Where state lives

| State | Location | Rebuildable from transcripts? |
| --- | --- | --- |
| Catalog and messages | SQLite: `data/viewer.sqlite3` | Yes |
| **Annotations** | SQLite, same file | **No. Back up before deleting the file.** |
| Custom titles, hidden flag | `metadata/session_metadata.json`, keyed by session UUID | n/a |
| Bookmarks, folds, watch, sidebar, view mode | Browser `localStorage` | n/a |
| Bookmark backups | `bookmarks/<session-id>.json` | n/a |
| Archives | `archives/<session-id>.jsonl` | n/a |
| Transcripts, Markdown documents | Host directories, only read | Source of truth; never written |

Titles and the hidden flag are scoped by session UUID, not by source, so every
source copy of a session (original and archive) shares them.

## Invariants to preserve

- The app never writes to transcript or Markdown source files.
- Only complete (newline-terminated) JSONL lines are processed; the sync offset only advances past complete lines.
- Only user and assistant text is indexed. Tool calls, tool results, reasoning, and injected context are excluded by adapters.
- File writes for metadata, bookmarks, and archives are atomic (temp file + `os.replace`).
- Document IDs are validated and resolved under the configured root; escaping it must keep failing.
- Raw HTML in Markdown is sanitized (`rehype-sanitize`, Mermaid `strict`), and `vite.config.ts` sends a Content-Security-Policy that blocks remote images. Do not loosen either.
- Every request to Vite's port or the backend's socket needs the access token (SHE-1100); the token page is the only exception, and it never passes a request on. The token never goes in a URL or a log line. The cookie is set only at `https://*.ts.net` (SHE-1100 D1): at `127.0.0.1` it would reach any server a worker binds there. No credential goes to a TCP port a worker could bind while the viewer is down (F2382): the backend is on a Unix socket under `~/.hive`, and `scripts/check_viewer.sh` (`just health`, `just up`) contacts the port only if the PID in `vite.pid` (written by `run_viewer.sh` next to the socket) is its only listener, counts Vite's 401 as up, and sends the token only over the socket. Through `tailscale serve` the browser's cookie still reaches the TCP port, so a worker holding it during a restart could receive it (SHE-1100 D2; SHE-1147 closes it).

## Task → where to look

| I want to... | Start in |
| --- | --- |
| Change which records become messages | `backend/src/session_viewer_backend/adapters/<format>.py` → `visible_message` |
| Change how sessions are found or titled | `discovery.py`, adapter `inspect`, `formatting.py` |
| Change incremental sync or rebuild behavior | `sync.py`, `rollout.py` |
| Add or change an API endpoint | `api.py`, then `frontend/src/api.ts`, then a test in `backend/tests/test_api.py` |
| Change the database schema | `database.py` (schema, version, migration) |
| Change annotation storage or validation | `annotations.py`, `api.py` models, `database.py` |
| Change what an annotation copies as | `annotationCopy.ts` (and the snapshot columns in `markdown_source.py`) |
| Change annotation anchoring or UI | `components/AnnotationSurface.tsx`, `components/AnnotationsPanel.tsx` |
| Change Markdown rendering (math, code, tables, links) | `components/MarkdownRenderer.tsx`, `markdown.ts` |
| Change Mermaid behavior | `components/MermaidDiagram.tsx` |
| Change the transcript view, search, bookmarks, Watch | `Transcript` in `App.tsx` |
| Change the sidebar, session grouping, hidden sessions | `App` in `App.tsx` |
| Change document listing or loading | `documents.py`, `DocumentViewer.tsx` |
| Change archive format | `archive.py` and `adapters/archive.py` together (header, footer, checksum must agree) |
| Change ports, paths, or environment (incl. `VIEWER_DECK`, `VIEWER_TOKEN_FILE`) | `justfile` (ports, `VIEWER_*` paths), `.env.example`, `config.py` |
| Change how the app is started or stopped | `scripts/run_viewer.sh`, `scripts/check_viewer.sh`, `justfile` (`up`, `down`, `serve`, `health`) |
| Change reverse proxy or static serving | `frontend/vite.config.ts` |
| Change the access token check or the token page | `requireToken` in `frontend/vite.config.ts` and `require_token` in `api.py` together, `justfile` (`token`, `token_header`) |
| Add a CLI command | `cli.py` (and a `justfile` recipe) |
| Style something | `frontend/src/App.css` |

## Tests and commands

Backend tests are in `backend/tests/` (pytest, `httpx` test client, temp-dir
fixtures that build tiny JSONL transcripts):

| File | Covers |
| --- | --- |
| `test_api.py` | Routes: pagination, search, titles, hide/restore, bookmark backup, archive, documents, annotations, the access token |
| `test_sync.py` | Incremental sync, partial lines, truncation rebuild, same UUID in two sources, ambiguous prefix |
| `test_discovery.py` | Shallow idempotent discovery, stale path repair, metadata parsing, schema migration |
| `test_claude.py` | Claude adapter filtering and incremental sync |
| `test_deck.py` | Deck endpoints with a fake deck script: filters, validation, 502 cases |
| `test_archive.py` | Archive round trip and tamper detection |
| `test_justfile.py` | `just health` sends no credential to the TCP port and checks the PID that holds it; `just up` distrusts a decoy; `run_viewer.sh` refuses a non-private socket folder |

The frontend has no unit tests of the app. Its check is lint, the TypeScript/Vite build, and `npm test` (`token.test.ts`, the token gate in `vite.config.ts`).

```bash
# Backend (needs Python 3.14 and uv)
cd backend && uv run --group dev pytest

# Frontend
cd frontend && npm ci && npm run lint && npm run build && npm test

# Both
just test

# Run the app
just setup && just up      # background; then: just tailscale-serve and just open (https://<this Mac's name>.ts.net)
just down                  # stop it; just logs follows data/viewer.log
just serve                 # or run it in this terminal until Ctrl-C
```

Useful diagnostics: `just count /path/to/session.jsonl` prints the message
count the adapter would produce, to compare against SQLite after a sync.
