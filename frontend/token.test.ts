// The token gate of vite.config.ts (SHE-1100), run in a real `vite preview` on a spare port, with
// a fake backend on a Unix socket behind its /api proxy. Run with `npm test`.
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { createServer, request as httpRequest, type IncomingHttpHeaders } from 'node:http'
import type { AddressInfo } from 'node:net'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { after, before, test } from 'node:test'
import { createServer as createViteServer, loadConfigFromFile, preview, type PreviewServer, type ViteDevServer } from 'vite'

const token = 'frontend-test-token-0123456789'
const folder = mkdtempSync(join(tmpdir(), 'viewer-token-'))
const backendRequests: IncomingHttpHeaders[] = []
const backend = createServer((request, response) => {
  backendRequests.push(request.headers)
  response.writeHead(200, { 'Content-Type': 'application/json' })
  response.end('{"status":"ok"}')
})
const apiSocket = join(folder, 'api.sock')
// hive's sandbox refuses Unix sockets (F2072, EPERM): there the proxy test is skipped with this
// reason, and the manager runs it outside the sandbox. Any other error fails the run.
const socketRefused = await new Promise<string | false>((resolve, reject) => {
  backend.once('error', (error: NodeJS.ErrnoException) => {
    if (error.code === 'EPERM') resolve(`this environment refuses Unix sockets (${error.code})`)
    else reject(error)
  })
  backend.listen(apiSocket, () => resolve(false))
})
let server: PreviewServer
let origin: string

before(async () => {
  writeFileSync(join(folder, 'token'), `${token}\n`)
  mkdirSync(join(folder, 'dist', 'assets'), { recursive: true })
  writeFileSync(join(folder, 'dist', 'index.html'), '<!doctype html><title>app</title>')
  writeFileSync(join(folder, 'dist', 'assets', 'app.js'), 'console.log(1)')
  process.env.VIEWER_API_SOCKET = apiSocket
  process.env.VIEWER_TOKEN_FILE = join(folder, 'token')
  server = await preview({
    configFile: join(import.meta.dirname, 'vite.config.ts'),
    root: import.meta.dirname,
    logLevel: 'silent',
    build: { outDir: join(folder, 'dist') },
    preview: { host: '127.0.0.1', port: 0 },
  })
  origin = `http://127.0.0.1:${(server.httpServer.address() as AddressInfo).port}`
})

after(async () => {
  await server?.close()
  backend.close()
  rmSync(folder, { recursive: true, force: true })
})

function request(path: string, init: RequestInit = {}) {
  return fetch(origin + path, { redirect: 'manual', ...init })
}

// What tailscale serve sends for https://<name>.ts.net (a made-up name, F2367): the browser's Host
// and X-Forwarded-Proto. Through node:http, because fetch may not send a Host header as given.
const tailnet = { Host: 'viewer-test.example-tailnet.ts.net', 'X-Forwarded-Proto': 'https' }

function rawRequest(method: string, path: string, headers: Record<string, string>, body = '') {
  return new Promise<{ status: number, headers: IncomingHttpHeaders, body: string }>((resolve, reject) => {
    const req = httpRequest(origin + path, { method, headers })
    req.on('response', (response) => {
      let text = ''
      response.setEncoding('utf8')
      response.on('data', (chunk) => (text += chunk))
      response.on('end', () => resolve({ status: response.statusCode ?? 0, headers: response.headers, body: text }))
    })
    req.on('error', reject)
    req.end(body)
  })
}

function postToken(value: string, headers: Record<string, string> = tailnet) {
  return rawRequest('POST', '/token', { ...headers, 'Content-Type': 'application/x-www-form-urlencoded' },
    new URLSearchParams({ token: value }).toString())
}

// Pages, assets, unknown paths and the F2093 probes through the proxy, /api/health included.
const guardedPaths = [
  '/',
  '/index.html',
  '/assets/app.js',
  '/sessions/claude/abc',
  '/api/health',
  '/api/sessions?limit=1',
  '/api/sessions/claude/191f41e4-f93a-420e-84a2-f00493f07377/messages',
  '/token/',
]

const wrongCredentials: Record<string, string>[] = [
  {},
  { Authorization: 'Bearer wrong' },
  { Authorization: `Bearer ${token}x` },
  { Authorization: `Basic ${token}` },
  { Authorization: token },
  { Cookie: '__Host-viewer_token=wrong' },
  { Cookie: `other_token=${token}` },
  { Cookie: `x__Host-viewer_token=${token}` },
  // The old cookie name, which a browser also sent to every 127.0.0.1 port (F2105).
  { Cookie: `viewer_token=${token}` },
]

test('every request without the token gets an empty 401 and never reaches the backend', async () => {
  for (const headers of wrongCredentials) {
    for (const path of guardedPaths) {
      for (const method of ['GET', 'HEAD', 'POST', 'OPTIONS']) {
        const response = await request(path, { method, headers })
        assert.equal(response.status, 401, `${method} ${path} ${JSON.stringify(headers)}`)
        assert.equal(await response.text(), '')
        assert.equal(response.headers.get('www-authenticate'), 'Bearer')
      }
    }
  }
  assert.equal(backendRequests.length, 0)
})

for (const [name, headers] of [
  ['a Bearer header', { Authorization: `Bearer ${token}` }],
  ['a lowercase bearer header', { Authorization: `bearer ${token}` }],
  ['the cookie', { Cookie: `__Host-viewer_token=${token}` }],
  ['the cookie among others', { Cookie: `theme=dark; __Host-viewer_token=${token}` }],
] as const) {
  test(`the token as ${name} opens pages and assets`, async () => {
    const page = await request('/', { headers })
    assert.equal(page.status, 200)
    assert.match(await page.text(), /<title>app<\/title>/)
    // SHE-1097's headers still reach the app's pages.
    assert.match(page.headers.get('content-security-policy') ?? '', /form-action 'none'/)
    assert.equal(page.headers.get('referrer-policy'), 'no-referrer')
    assert.equal((await request('/assets/app.js', { headers })).status, 200)
    // An SPA route falls back to index.html.
    assert.equal((await request('/sessions/claude/abc', { headers })).status, 200)
  })
}

test('the /api proxy targets VIEWER_API_SOCKET, by default (unset or empty) ~/.hive/viewer/api.sock, and no TCP port', async () => {
  const apiProxy = { target: { socketPath: apiSocket, host: '127.0.0.1', port: 80 }, changeOrigin: false }
  assert.partialDeepStrictEqual(server.config.preview.proxy?.['/api'], apiProxy)
  try {
    // Unset or empty: an empty socketPath would make the proxy dial TCP 127.0.0.1:80.
    for (const value of [undefined, '']) {
      if (value === undefined) delete process.env.VIEWER_API_SOCKET
      else process.env.VIEWER_API_SOCKET = value
      const loaded = await loadConfigFromFile({ command: 'serve', mode: 'test' }, join(import.meta.dirname, 'vite.config.ts'))
      const socketPath = join(homedir(), '.hive', 'viewer', 'api.sock')
      assert.deepEqual(loaded?.config.server?.proxy?.['/api'], { ...apiProxy, target: { ...apiProxy.target, socketPath } }, JSON.stringify(value))
    }
  } finally {
    process.env.VIEWER_API_SOCKET = apiSocket
  }
})

test('the /api proxy reaches the backend on its Unix socket with the credential and the browser\'s Host', { skip: socketRefused }, async () => {
  const credentials: Record<string, string>[] = [
    { Authorization: `Bearer ${token}` },
    { Cookie: `__Host-viewer_token=${token}` },
    { ...tailnet, Cookie: `__Host-viewer_token=${token}` },
  ]
  for (const headers of credentials) {
    backendRequests.length = 0
    const health = await rawRequest('GET', '/api/health', headers)
    assert.equal(health.status, 200, JSON.stringify(headers))
    assert.deepEqual(JSON.parse(health.body), { status: 'ok' })
    assert.equal(backendRequests.length, 1)
    // The backend checks the credential again, and its TrustedHost the browser's own Host.
    const expected: Record<string, string> = { host: new URL(origin).host }
    for (const [name, value] of Object.entries(headers)) expected[name.toLowerCase()] = value
    for (const [name, value] of Object.entries(expected)) assert.equal(backendRequests[0][name], value, name)
  }
})

test('the token page is served without the token through tailscale serve and holds no secret', async () => {
  for (const path of ['/token', '/token?next=/']) {
    const response = await rawRequest('GET', path, tailnet)
    assert.equal(response.status, 200)
    const body = response.body
    assert.match(body, /<form method="post" action="\/token">/)
    // Not type="password": Chrome would offer to save it (see tokenPage in vite.config.ts).
    assert.match(body, /name="token" type="text" autocomplete="off"/)
    assert.doesNotMatch(body, /type="password"|rel="icon"/)
    assert.doesNotMatch(body, new RegExp(token))
    // Its own policy lets the form post to the viewer; the app's policy forbids every form.
    const policy = String(response.headers['content-security-policy'])
    assert.match(policy, /form-action 'self'/)
    assert.match(policy, /default-src 'none'/)
    assert.equal(response.headers['referrer-policy'], 'no-referrer')
    assert.equal(response.headers['set-cookie'], undefined)
  }
})

// Loopback names and the tailnet IP: a cookie set there would reach a worker's server on the same
// host (F2105, F2106). Plain HTTP or a non-ts.net name means the request did not come through serve
// over HTTPS. Without a Host header, node:http sends the real 127.0.0.1:<port>.
const refusedOrigins: Record<string, string>[] = [
  {},
  { 'X-Forwarded-Proto': 'https' },
  { Host: 'localhost', 'X-Forwarded-Proto': 'https' },
  { Host: 'localhost:41730' },
  { Host: '[::1]', 'X-Forwarded-Proto': 'https' },
  { Host: '100.64.0.1', 'X-Forwarded-Proto': 'https' },
  { Host: tailnet.Host },
  { Host: tailnet.Host, 'X-Forwarded-Proto': 'http' },
  { Host: tailnet.Host, 'X-Forwarded-Proto': 'https, http' },
  { Host: `${tailnet.Host}.localhost`, 'X-Forwarded-Proto': 'https' },
  { Host: 'ts.net', 'X-Forwarded-Proto': 'https' },
]

test('the token page refuses, without a form or a cookie, any request that did not come through serve over HTTPS', async () => {
  for (const headers of refusedOrigins) {
    for (const response of [
      await rawRequest('GET', '/token', headers),
      await rawRequest('HEAD', '/token', headers),
      await postToken(token, headers),
    ]) {
      const label = JSON.stringify(headers)
      assert.equal(response.status, 403, label)
      assert.equal(response.headers['set-cookie'], undefined, label)
      assert.doesNotMatch(response.body, /<form|<input/, label)
      assert.doesNotMatch(response.body, new RegExp(token), label)
      if (response.body) assert.match(response.body, /open https:\/\/&lt;this Mac’s name&gt;\.ts\.net\/token/, label)
    }
  }
})

test('the browser\'s automatic favicon request gets a 204 without the token', async () => {
  assert.equal((await request('/favicon.ico')).status, 204)
  assert.equal((await request('/favicon.ico', { method: 'POST' })).status, 204)
})

test('a wrong token posted to the token page sets no cookie', async () => {
  for (const value of ['', 'wrong', `${token}x`]) {
    const response = await postToken(value)
    assert.equal(response.status, 401)
    assert.equal(response.headers['set-cookie'], undefined)
    assert.match(response.body, /That token is not the viewer’s/)
  }
})

test('an oversized form gets a 413 and no cookie', async () => {
  const response = await postToken(`${token}${'x'.repeat(10_000)}`)
  assert.equal(response.status, 413)
  assert.equal(response.headers['set-cookie'], undefined)
})

test('the right token posted through serve over HTTPS sets a __Host- Secure cookie that opens the viewer', async () => {
  const response = await postToken(` ${token}\n`)
  assert.equal(response.status, 303)
  assert.equal(response.headers.location, '/')
  assert.equal(response.body, '')
  const [pair, ...attributes] = (response.headers['set-cookie'] ?? []).join().split('; ')
  assert.equal(pair, `__Host-viewer_token=${token}`)
  assert.deepEqual(attributes, ['Path=/', 'Max-Age=34560000', 'HttpOnly', 'SameSite=Strict', 'Secure'])
  // Vite's host check lets the ts.net name through to the app.
  const page = await rawRequest('GET', '/', { ...tailnet, Cookie: pair })
  assert.equal(page.status, 200)
  assert.match(page.body, /<title>app<\/title>/)
})

// `vite` (npm run dev) answers a websocket upgrade outside the connect middlewares.
function upgrade(port: number, headers: Record<string, string>) {
  return new Promise<number | 'upgraded'>((resolve, reject) => {
    const req = httpRequest({
      host: '127.0.0.1',
      port,
      path: '/',
      headers: {
        Connection: 'Upgrade',
        Upgrade: 'websocket',
        'Sec-WebSocket-Version': '13',
        'Sec-WebSocket-Key': 'dGhlIHNhbXBsZSBub25jZQ==',
        'Sec-WebSocket-Protocol': 'vite-hmr',
        ...headers,
      },
    })
    req.on('response', (response) => {
      response.resume()
      resolve(response.statusCode ?? 0)
    })
    req.on('upgrade', (_response, socket) => {
      socket.destroy()
      resolve('upgraded')
    })
    req.on('error', reject)
    req.end()
  })
}

test('the dev server refuses a websocket upgrade without the token and accepts it with the token', async () => {
  const dev: ViteDevServer = await createViteServer({
    configFile: join(import.meta.dirname, 'vite.config.ts'),
    root: import.meta.dirname,
    logLevel: 'silent',
    server: { host: '127.0.0.1', port: 0 },
  })
  try {
    await dev.listen()
    const port = (dev.httpServer?.address() as AddressInfo).port
    const refused: Record<string, string>[] = [
      {},
      { Authorization: 'Bearer wrong' },
      { Cookie: '__Host-viewer_token=wrong' },
      { Cookie: `viewer_token=${token}` },
    ]
    for (const headers of refused) {
      assert.equal(await upgrade(port, headers), 401, JSON.stringify(headers))
    }
    assert.equal(await upgrade(port, { Cookie: `__Host-viewer_token=${token}` }), 'upgraded')
    assert.equal(await upgrade(port, { Authorization: `Bearer ${token}` }), 'upgraded')
  } finally {
    await dev.close()
  }
})
