# Agent guide

Read [docs/REPOSITORY_MAP.md](docs/REPOSITORY_MAP.md) first. It maps every
module, route, table, and storage location, and has a "task → where to look"
table. Keep it updated when you change the structure.

## What this is

A local, single-user viewer for Codex and Claude Code JSONL session transcripts
and Markdown files. FastAPI + SQLite backend (`backend/`), React + Vite
frontend (`frontend/`), run natively with `just` (uvicorn plus `vite preview`).

## Rules that are easy to break

- Never write to transcript or Markdown source files. The app only reads them; they are the source of truth.
- Annotations in SQLite cannot be rebuilt from transcripts. Do not drop or recreate the `annotations` table, and do not delete `data/viewer.sqlite3` as a cleanup step.
- Only newline-terminated JSONL lines are processed. Keep sync offsets advancing only past complete lines.
- In the code, `profile` means source id. `message_index` is 1-based; Virtuoso indexes are 0-based.
- Changing an API response shape means updating `backend/src/session_viewer_backend/api.py`, `frontend/src/api.ts`, and the tests together.
- Schema changes need a `SCHEMA_VERSION` bump and a migration branch in `database.py`.
- Raw HTML in Markdown is sanitized (`rehype-sanitize` in `MarkdownRenderer.tsx`, Mermaid `securityLevel: 'strict'`), because transcripts are agent-written and run in the viewer's origin. Do not loosen it. Agent markup (SHE-886) is allowed element by element, never as raw HTML.
- Both servers refuse every request without the access token (`VIEWER_TOKEN_FILE`, default `~/.hive/viewer/token`). Keep the Vite plugin and the backend middleware checking it, and never put the token in a URL or a log line. Run the app on spare ports with a token file in your work folder.
- Recipes, scripts and Vite's `/api` proxy never send a credential to a TCP port: a worker can bind it while the viewer is down (F2382). The backend listens only on a Unix socket under `~/.hive`; `scripts/check_viewer.sh` (`just health`, `just up`, so `just tailscale-serve`) sends nothing to the port unless the viewer's own vite preview (PID in `vite.pid` next to the socket) is its only listener, treats Vite's 401 as up, and sends the token only over the socket. The browser's cookie still reaches Vite's TCP port through `tailscale serve`, so a worker holding the port during a restart could receive it: accepted for now (SHE-1100 D2), closed by SHE-1147. Clients of the TCP port use `127.0.0.1`, never `localhost` (a worker can bind `[::1]`).
- The token page sets its `__Host-viewer_token` cookie (Secure) only for a request `tailscale serve` proxied over HTTPS from a `*.ts.net` name, and refuses `127.0.0.1`, `localhost`, IPs and plain HTTP: a browser sends a cookie to every port of its host, so a worker's server there would receive it (SHE-1100 D1). Do not loosen it. Browsers use `https://<this Mac's name>.ts.net`; scripts send `Authorization: Bearer` over the backend's Unix socket. Never run `tailscale cert` or `tailscale serve --https` for the Mac's name, and never write that name in the repository: tests use a made-up `*.ts.net` Host.
- New Markdown element components in `MarkdownRenderer.tsx` must stamp `data-source-*-line` attributes (`sourcePosition(node)`), or annotations inside them lose line information.

## Commands

```bash
# Backend tests (Python 3.14, uv)
cd backend && uv run --group dev pytest

# Frontend checks
cd frontend && npm ci && npm run lint && npm run build && npm test

# Both
just test

# Run the app in the background: Vite on 127.0.0.1:$VIEWER_PORT, the backend on the Unix socket $VIEWER_API_SOCKET; browsers open it through just tailscale-serve
just setup && just up      # stop with just down; logs in data/viewer.log

# Or in this terminal until Ctrl-C
just serve
```

`vite.config.ts` proxies `/api` to the backend's Unix socket `$VIEWER_API_SOCKET` in both `vite` and `vite preview`; the justfile exports it. Hive's sandbox refuses Unix sockets, so a worker cannot run the app end to end: `npm test` skips its socket proxy test there (EPERM).
There are no frontend unit tests of the app, so lint, the build and `npm test` (the token gate in `vite.config.ts`) are the frontend check.
After changing frontend code, verify the UI in the running app, not only the build.

## Conventions

- Match the surrounding code. Backend: plain functions and dataclasses, standard-library `sqlite3`, no ORM. Frontend: TypeScript, single quotes, no semicolons, plain CSS in `App.css`.
- Add or update a backend test for backend behavior changes. Existing tests build tiny JSONL transcripts in `tmp_path`; copy that pattern.
- Update `README.md` when user-visible behavior, configuration, or the HTTP API list changes.
- Do not commit `.env`, `config/sources.toml`, or anything under `data/`, `metadata/`, `bookmarks/`, `archives/`, or `documents/` (they are gitignored runtime data).
- Naming still says "codex" in places (`localStorage` keys, page title). That is legacy, not a design. Do not rename `localStorage` keys casually: it would orphan users' saved bookmarks and fold state.
