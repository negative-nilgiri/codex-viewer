import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import { createHash, timingSafeEqual } from 'node:crypto'
import type { EventEmitter } from 'node:events'
import { readFileSync } from 'node:fs'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { homedir } from 'node:os'
import { join } from 'node:path'
import type { Duplex } from 'node:stream'
import { defineConfig, type Connect, type Plugin } from 'vite'

// No remote loads: transcripts are agent-written, so a remote <img> would tell the sender when
// the owner opens it. 'unsafe-inline' styles are for KaTeX and Mermaid; data: fonts for KaTeX.
const referrerPolicy = { 'Referrer-Policy': 'no-referrer' }
const headers = {
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  ...referrerPolicy,
}

// The backend checks the same cookie and Bearer header (backend api.py, TOKEN_COOKIE). __Host- makes
// the browser keep it only if it is Secure, has Path=/ and no Domain (SHE-1100 D1).
const tokenCookie = '__Host-viewer_token'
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

function tokenPage(content: string) {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sessions viewer token</title>
<style>
body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #f8f7f4; color: #27272a; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
form, main { display: grid; gap: 0.75rem; width: min(24rem, calc(100vw - 2rem)); padding: 1.5rem; background: #fff; border: 1px solid #deddd8; border-radius: 0.5rem; }
h1 { margin: 0; font-size: 1.1rem; color: #111113; }
input, button { font: inherit; padding: 0.5rem 0.65rem; border-radius: 0.35rem; }
input { border: 1px solid #b8b7b1; -webkit-text-security: disc; }
button { border: 1px solid #6f4bd8; background: #6f4bd8; color: #fff; }
p { margin: 0; }
[role="alert"] { color: #9f1c1c; }
</style>
</head>
<body>
${content}
</body>
</html>
`
}

// The field is type="text" masked by CSS (-webkit-text-security), not type="password": Chrome offers
// to save a password field in its password manager, which may sync the token to a Google account.
// autocomplete="off" and the data-* attributes (1Password, LastPass) are hints a browser or an
// extension may still ignore, so a browser may still offer to remember the value.
function tokenForm(message: string) {
  return tokenPage(`<form method="post" action="${tokenPath}">
<h1>Sessions viewer</h1>
<label for="token">Access token</label>
<input id="token" name="token" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" data-1p-ignore data-lpignore="true" required autofocus>
${message ? `<p role="alert">${message}</p>` : ''}
<button type="submit">Open the viewer</button>
</form>`)
}

// No form, so the token is never typed into a page that cannot keep it safe.
const refusalPage = tokenPage(`<main>
<h1>Sessions viewer</h1>
<p role="alert">The token is only taken at the viewer’s HTTPS address: open https://&lt;this Mac’s name&gt;.ts.net/token.</p>
<p>A cookie set at this address would also be sent to any other server on this host.</p>
</main>`)

// The cookie is set only for a request tailscale serve proxied from https://<name>.ts.net: serve
// passes the browser's Host and adds X-Forwarded-Proto: https. A browser cannot set either on a
// navigation or a form post, and a client that forges them must already hold the token. Browsers
// keep a Secure cookie from http://127.0.0.1 or localhost (secure contexts) and send a cookie to
// every port of its host, so at those addresses, or at the tailnet IP, a server a worker binds
// there would receive it (F2105, F2106).
function viaTailnetHttps(request: IncomingMessage) {
  const host = URL.parse(`http://${request.headers.host ?? ''}`)?.hostname ?? ''
  return /^([a-z0-9-]+\.)+ts\.net$/.test(host) && request.headers['x-forwarded-proto'] === 'https'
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
  if (!viaTailnetHttps(request)) {
    response.writeHead(403, tokenPageHeaders)
    response.end(request.method === 'HEAD' ? undefined : refusalPage)
    return
  }
  if (request.method !== 'POST') {
    response.writeHead(200, tokenPageHeaders)
    response.end(request.method === 'HEAD' ? undefined : tokenForm(''))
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
    response.end(tokenForm('That token is not the viewer’s.'))
    return
  }
  response.writeHead(303, {
    Location: '/',
    'Set-Cookie': `${tokenCookie}=${token}; Path=/; Max-Age=${tokenCookieSeconds}; HttpOnly; SameSite=Strict; Secure`,
    'Cache-Control': 'no-store',
  })
  response.end()
}

// A websocket upgrade never passes through the connect middlewares, and Vite checks its own ws
// token only when the client sends an Origin header. So a local process without the token could
// open the HMR socket. Emitting 'upgrade' only for clients with the token covers every listener,
// Vite's included, whenever they were added.
function gateUpgrades(httpServer: EventEmitter | null, token: string) {
  if (!httpServer) return
  const emit = httpServer.emit
  httpServer.emit = function (event, ...args) {
    if (event === 'upgrade') {
      const [request, socket] = args as [IncomingMessage, Duplex]
      if (!hasToken(request, token)) {
        socket.end('HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
        return true
      }
    }
    return emit.call(this, event, ...args)
  }
}

// Every page, asset and /api request needs the token, as a cookie or a Bearer header (SHE-1100).
// Read on start, not at config load, so `vite build` needs no token.
function requireToken(): Plugin {
  const readToken = () => {
    const file = process.env.VIEWER_TOKEN_FILE ?? join(homedir(), '.hive', 'viewer', 'token')
    const token = readFileSync(file, 'utf8').trim()
    if (!token) throw new Error(`The viewer token file ${file} is empty. Run: just token`)
    return token
  }
  const gate = (token: string): Connect.NextHandleFunction => {
    return (request, response, next) => {
      const path = URL.parse(request.url ?? '/', 'http://viewer')?.pathname
      if (path === tokenPath) {
        tokenEntry(request, response, token).catch(next)
      } else if (hasToken(request, token)) {
        next()
      } else if (path === '/favicon.ico') {
        // The token page has no icon; this keeps the browser's automatic request from logging a 401.
        response.writeHead(204).end()
      } else {
        refuse(response)
      }
    }
  }
  return {
    name: 'viewer-token',
    // Added here, not in a returned hook, so the gate runs before Vite's proxy and static files.
    configureServer(server) {
      const token = readToken()
      server.middlewares.use(gate(token))
      gateUpgrades(server.httpServer, token)
    },
    configurePreviewServer(server) {
      const token = readToken()
      server.middlewares.use(gate(token))
      gateUpgrades(server.httpServer, token)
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
  // `vite preview` (what just serve/up runs) gets the CSP too. The justfile exports VIEWER_API_SOCKET.
  preview: { headers },
  server: {
    // No CSP in dev: Vite's inline React-refresh preamble would be blocked and the page stays blank.
    headers: referrerPolicy,
    // tailscale serve forwards the phone's *.ts.net Host header, which Vite blocks by default.
    allowedHosts: ['.ts.net'],
    // The app is same-origin; Vite's default CORS answers any loopback origin's preflight.
    cors: false,
    // changeOrigin false forwards the browser's Host, so the backend checks it too. The backend
    // listens on a Unix socket under ~/.hive, which no worker can reach or replace: a TCP port a
    // worker binds while the backend is down would receive the forwarded cookie (F2382).
    proxy: {
      '/api': {
        // host and port only satisfy the type: with socketPath, Node connects to the socket.
        target: {
          // || not ??: an empty value would leave no socketPath, and the proxy would dial 127.0.0.1:80.
          socketPath: process.env.VIEWER_API_SOCKET || join(homedir(), '.hive', 'viewer', 'api.sock'),
          host: '127.0.0.1',
          port: 80,
        },
        changeOrigin: false,
      },
    },
  },
})
