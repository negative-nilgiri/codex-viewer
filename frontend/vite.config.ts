import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import { createHash, timingSafeEqual } from 'node:crypto'
import { readFileSync } from 'node:fs'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { defineConfig, type Connect, type Plugin } from 'vite'

// No remote loads: transcripts are agent-written, so a remote <img> would tell the sender when
// the owner opens it. 'unsafe-inline' styles are for KaTeX and Mermaid; data: fonts for KaTeX.
const referrerPolicy = { 'Referrer-Policy': 'no-referrer' }
const headers = {
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  ...referrerPolicy,
}

// The backend checks the same cookie and Bearer header (backend api.py, TOKEN_COOKIE).
const tokenCookie = 'viewer_token'
const tokenPath = '/token'
// Chrome caps a cookie's lifetime at 400 days.
const tokenCookieSeconds = 400 * 24 * 60 * 60

const tokenPageHeaders = {
  'Content-Security-Policy':
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
  'Referrer-Policy': 'no-referrer',
  'Cache-Control': 'no-store',
  'Content-Type': 'text/html; charset=utf-8',
}

function tokenPage(message: string) {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>Sessions viewer token</title>
<style>
body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #f8f7f4; color: #27272a; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
form { display: grid; gap: 0.75rem; width: min(24rem, calc(100vw - 2rem)); padding: 1.5rem; background: #fff; border: 1px solid #deddd8; border-radius: 0.5rem; }
h1 { margin: 0; font-size: 1.1rem; color: #111113; }
input, button { font: inherit; padding: 0.5rem 0.65rem; border-radius: 0.35rem; }
input { border: 1px solid #b8b7b1; }
button { border: 1px solid #6f4bd8; background: #6f4bd8; color: #fff; }
p { margin: 0; color: #9f1c1c; }
</style>
</head>
<body>
<form method="post" action="${tokenPath}">
<h1>Sessions viewer</h1>
<label for="token">Access token</label>
<input id="token" name="token" type="password" autocomplete="current-password" required autofocus>
${message ? `<p role="alert">${message}</p>` : ''}
<button type="submit">Open the viewer</button>
</form>
</body>
</html>
`
}

function sameToken(given: string, token: string) {
  // Digests have one length, so timingSafeEqual neither throws nor leaks the token's length.
  const digest = (value: string) => createHash('sha256').update(value).digest()
  return timingSafeEqual(digest(given), digest(token))
}

function hasToken(request: IncomingMessage, token: string) {
  const bearer = /^bearer\s+(.+)$/i.exec(request.headers.authorization ?? '')
  if (bearer && sameToken(bearer[1].trim(), token)) return true
  const cookie = (request.headers.cookie ?? '')
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${tokenCookie}=`))
  return cookie !== undefined && sameToken(cookie.slice(tokenCookie.length + 1), token)
}

function refuse(response: ServerResponse) {
  response.writeHead(401, { 'WWW-Authenticate': 'Bearer' })
  response.end()
}

async function readForm(request: IncomingMessage) {
  let body = ''
  for await (const chunk of request) {
    body += chunk
    if (body.length > 4096) return null
  }
  return new URLSearchParams(body)
}

// The only page served without the token. It never calls next(), so no other route is reachable
// through it. The token comes in a POST body, so no URL, history entry or log line holds it.
async function tokenEntry(request: IncomingMessage, response: ServerResponse, token: string) {
  if (request.method !== 'POST') {
    response.writeHead(200, tokenPageHeaders)
    response.end(request.method === 'HEAD' ? undefined : tokenPage(''))
    return
  }
  const form = await readForm(request)
  if (form === null) {
    response.writeHead(413, { Connection: 'close' })
    response.end()
    return
  }
  if (!sameToken(form.get('token')?.trim() ?? '', token)) {
    response.writeHead(401, tokenPageHeaders)
    response.end(tokenPage('That token is not the viewer’s.'))
    return
  }
  // Secure only over HTTPS: 127.0.0.1 and tailscale serve --http=80 are plain HTTP, where a
  // browser drops a Secure cookie.
  const https = 'encrypted' in request.socket || request.headers['x-forwarded-proto'] === 'https'
  response.writeHead(303, {
    Location: '/',
    'Set-Cookie': `${tokenCookie}=${token}; Path=/; Max-Age=${tokenCookieSeconds}; HttpOnly; SameSite=Strict${https ? '; Secure' : ''}`,
    'Cache-Control': 'no-store',
  })
  response.end()
}

// Every page, asset and /api request needs the token, as a cookie or a Bearer header (SHE-1100).
// Read on start, not at config load, so `vite build` needs no token.
function requireToken(): Plugin {
  const gate = (): Connect.NextHandleFunction => {
    const file = process.env.VIEWER_TOKEN_FILE ?? join(homedir(), '.hive', 'viewer', 'token')
    const token = readFileSync(file, 'utf8').trim()
    if (!token) throw new Error(`The viewer token file ${file} is empty. Run: just token`)
    return (request, response, next) => {
      const path = URL.parse(request.url ?? '/', 'http://viewer')?.pathname
      if (path === tokenPath) {
        tokenEntry(request, response, token).catch(next)
      } else if (hasToken(request, token)) {
        next()
      } else {
        refuse(response)
      }
    }
  }
  return {
    name: 'viewer-token',
    // Added here, not in a returned hook, so the gate runs before Vite's proxy and static files.
    configureServer(server) {
      server.middlewares.use(gate())
    },
    configurePreviewServer(server) {
      server.middlewares.use(gate())
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    requireToken(),
    react(),
    babel({ presets: [reactCompilerPreset()] })
  ],
  // `vite preview` (what just serve/up runs) gets the CSP too. The justfile exports VIEWER_API_PORT.
  preview: { headers },
  server: {
    // No CSP in dev: Vite's inline React-refresh preamble would be blocked and the page stays blank.
    headers: referrerPolicy,
    // tailscale serve forwards the phone's *.ts.net Host header, which Vite blocks by default.
    allowedHosts: ['.ts.net'],
    // The app is same-origin; Vite's default CORS answers any loopback origin's preflight.
    cors: false,
    // changeOrigin false forwards the browser's Host, so the backend checks it too.
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${process.env.VIEWER_API_PORT ?? 41731}`,
        changeOrigin: false,
      },
    },
  },
})
