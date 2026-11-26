# Viewer frontend

Minimal React and TypeScript client for the Codex Sessions Viewer API.

```bash
npm ci
npm run dev
npm run lint
npm run build
npm test   # the access token gate in vite.config.ts
```

`just up` and `just serve` build it and serve `dist/` with `vite preview`, which
forwards `/api` to the backend on `VIEWER_API_PORT` (see `vite.config.ts`).
Both `vite` and `vite preview` read the access token from `VIEWER_TOKEN_FILE`
(default `~/.hive/viewer/token`) on start and answer 401 to every request
without it. A browser gets it once at `https://<this Mac's name>.ts.net/token`,
through `tailscale serve`; the token page refuses `127.0.0.1` and `localhost`, so
locally use `Authorization: Bearer`.
