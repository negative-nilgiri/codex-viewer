// The token gate of vite.config.ts (SHE-1100), run in a real `vite preview` on a spare port, with
// a fake backend behind its /api proxy. Run with `npm test`.
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { createServer, request as httpRequest, type IncomingHttpHeaders } from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { after, before, test } from 'node:test'
import { createServer as createViteServer, preview, type PreviewServer, type ViteDevServer } from 'vite'

const token = 'frontend-test-token-0123456789'
const folder = mkdtempSync(join(tmpdir(), 'viewer-token-'))
const backendRequests: IncomingHttpHeaders[] = []
const backend = createServer((request, response) => {
  backendRequests.push(request.headers)
  response.writeHead(200, { 'Content-Type': 'application/json' })
  response.end('{"status":"ok"}')
})
let server: PreviewServer
let origin: string

before(async () => {
  writeFileSync(join(folder, 'token'), `${token}\n`)
  mkdirSync(join(folder, 'dist', 'assets'), { recursive: true })
  writeFileSync(join(folder, 'dist', 'index.html'), '<!doctype html><title>app</title>')
  writeFileSync(join(folder, 'dist', 'assets', 'app.js'), 'console.log(1)')
  await new Promise<void>((resolve) => backend.listen(0, '127.0.0.1', resolve))
  process.env.VIEWER_API_PORT = String((backend.address() as AddressInfo).port)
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

function postToken(value: string) {
  return request('/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ token: value }).toString(),
  })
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
  { Cookie: 'viewer_token=wrong' },
  { Cookie: `other_token=${token}` },
  { Cookie: `xviewer_token=${token}` },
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
  ['the cookie', { Cookie: `viewer_token=${token}` }],
  ['the cookie among others', { Cookie: `theme=dark; viewer_token=${token}` }],
] as const) {
  test(`the token as ${name} opens pages, assets and the /api proxy`, async () => {
    const page = await request('/', { headers })
    assert.equal(page.status, 200)
    assert.match(await page.text(), /<title>app<\/title>/)
    // SHE-1097's headers still reach the app's pages.
    assert.match(page.headers.get('content-security-policy') ?? '', /form-action 'none'/)
    assert.equal(page.headers.get('referrer-policy'), 'no-referrer')
    assert.equal((await request('/assets/app.js', { headers })).status, 200)
    // An SPA route falls back to index.html.
    assert.equal((await request('/sessions/claude/abc', { headers })).status, 200)

    backendRequests.length = 0
    const health = await request('/api/health', { headers })
    assert.equal(health.status, 200)
    assert.deepEqual(await health.json(), { status: 'ok' })
    // The proxy forwards the credential, so the backend can check it too.
    for (const [name, value] of Object.entries(headers)) {
      assert.equal(backendRequests[0][name.toLowerCase()], value)
    }
  })
}

test('the token page is served without the token and holds no secret', async () => {
  for (const path of ['/token', '/token?next=/']) {
    const response = await request(path)
    assert.equal(response.status, 200)
    const body = await response.text()
    assert.match(body, /<form method="post" action="\/token">/)
    // Not type="password": Chrome would offer to save it (see tokenPage in vite.config.ts).
    assert.match(body, /name="token" type="text" autocomplete="off"/)
    assert.doesNotMatch(body, /type="password"|rel="icon"/)
    assert.doesNotMatch(body, new RegExp(token))
    // Its own policy lets the form post to the viewer; the app's policy forbids every form.
    const policy = response.headers.get('content-security-policy') ?? ''
    assert.match(policy, /form-action 'self'/)
    assert.match(policy, /default-src 'none'/)
    assert.equal(response.headers.get('referrer-policy'), 'no-referrer')
    assert.equal(response.headers.get('set-cookie'), null)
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
    assert.equal(response.headers.get('set-cookie'), null)
    const body = await response.text()
    assert.match(body, /That token is not the viewer’s/)
  }
})

test('an oversized form gets a 413 and no cookie', async () => {
  const response = await postToken(`${token}${'x'.repeat(10_000)}`)
  assert.equal(response.status, 413)
  assert.equal(response.headers.get('set-cookie'), null)
})

test('the right token posted to the token page sets an HttpOnly, SameSite=Strict cookie that opens the viewer', async () => {
  const response = await postToken(` ${token}\n`)
  assert.equal(response.status, 303)
  assert.equal(response.headers.get('location'), '/')
  assert.equal(await response.text(), '')
  const cookie = response.headers.get('set-cookie') ?? ''
  const [pair, ...attributes] = cookie.split('; ')
  assert.equal(pair, `viewer_token=${token}`)
  assert.deepEqual(attributes, ['Path=/', 'Max-Age=34560000', 'HttpOnly', 'SameSite=Strict'])
  const page = await request('/', { headers: { Cookie: pair } })
  assert.equal(page.status, 200)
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
    const refused: Record<string, string>[] = [{}, { Authorization: 'Bearer wrong' }, { Cookie: 'viewer_token=wrong' }]
    for (const headers of refused) {
      assert.equal(await upgrade(port, headers), 401, JSON.stringify(headers))
    }
    assert.equal(await upgrade(port, { Cookie: `viewer_token=${token}` }), 'upgraded')
    assert.equal(await upgrade(port, { Authorization: `Bearer ${token}` }), 'upgraded')
  } finally {
    await dev.close()
  }
})
