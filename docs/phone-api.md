# The iPhone app's API on the work Mac (SHE-1137)

Version: **v0.6**: what SHE-1138 settled while building the Mac side (decisions in F2422)

## Changelog

- **v0.6** (2026-11-27): what building the Mac side settled (SHE-1138). **No route or field
  changes. Two changes the app sees:** the new error code `internal_error`, and the settle rule
  for CoS tells. Nothing changes in what the app sends.
  - A listener bug answers a sealed and signed 500 `internal_error`, never an unsigned page.
  - A CoS tell stays on the owner's list until a later row of its thread settles it
    (`hive cos settle`, SHE-1142, F2342), no longer until the owner next writes. A settle row is
    never an item itself.
  - A known limit, stated: anything at the phone's address, without the app key, can deny the
    app service by holding or reopening stalled requests (F2457). It reads and sends nothing.
    Closing it would need a separately signed request head, a wire-format change left to the
    owner. A connection whose writes stay paused for 5 seconds is dropped (F2455).
  - N2 is built and tested: uvicorn's h11 protocol, subclassed, closes an unpinned peer's
    connection at accept, and a connection whose request, head and body, is not whole within
    5 seconds.
  - The listener's state file is in the viewer's run folder, `~/.hive/viewer` by default, not in
    `data/`. hive's sandbox denies workers writes under `~/.hive`, so they cannot write the PID
    `just health` trusts; the folder's mode 0700 keeps out other users only, since workers run as
    the owner (F2524). It can also say `starting`.
  - A thread over the 6 MiB envelope cap loses messages from its far end, with `truncated: true`.
    Any other answer over the cap is a 502.
  - `running[]`'s `issue` and `title` come from deck's matching session: `mid_turn` has no issue.
  - The lcs query also asks each item's `issue { id identifier }`, which project matching needs.
    The address is `LCS_URL` with `/graphql` added, and sub-issues are read by the parent's id.
  - The listener reads `hive projects --json` (a list of objects in hive's order, each with a
    `project` key). A hive without it is a source failure, never a fallback to its table.
  - The four addresses in `.env` must be written in their canonical form.
  - The 16 KiB text limit cannot be reached within 4000 characters (at most 16,000 bytes); the
    listener checks it all the same.
  - An overview build can take up to about 25 seconds, not 12: the owner rooms and threads are
    read once `hive projects` has answered. lcs, read meanwhile, has 20 seconds in all.
  - No sandbox can keep a worker off the phone listener's port (SHE-1145 D1): `allowLocalBinding`
    and macOS Seatbelt cannot express "loopback only". The defence is the app refusing every
    response not sealed and signed with its key; a squatter can deny service, not deceive. The
    earlier "fixed at the source" follow-up for the daemon team is withdrawn.
  - The viewer stays as it is, plain http with no token: AT D61 shelved SHE-1100, which would have
    closed it to workers, and lifted AT D37 item 3. So a worker can read the phone conversation
    through the viewer, a risk AT D61 accepts; the threat model says so. The listener's own rules
    do not change.
- **v0.5** (2026-11-26): the sealed-envelope test vector, and six clarifications settled with the
  laptop side (SHE-1138). **No route, field or error code changes.** The clarifications pin down
  behaviour v0.4 left open, so an app built strictly from v0.4 may need to adjust to them.
  - The [test vector](#signed-and-sealed-messages) gains a sealed `POST /phone/v1/send` and its
    201 response, with exact envelope bytes and a multi-byte UTF-8 plaintext.
    `backend/tests/test_phone_vector.py` recomputes every row of both tables from their inputs.
  - Padding rounds up: `(-len) % 256` spaces, so a plaintext of exactly 256 bytes gets none.
  - Each side hashes the body bytes as received and parses the envelope as JSON, never comparing
    it to a canonical form. The app writes `{"sealed":"…"}` with no space, and so does the
    listener.
  - A response envelope has `sealed` as its only key. The app refuses any other key.
  - `time_skew`'s `server_time` is RFC 3339 UTC to the second, with a `Z` suffix. Only the
    `X-Phone-Time` header is Unix seconds.
  - `rate_limited`'s `retry_after` is an integer number of seconds, at least 1.
  - JSON is UTF-8, serialized with `ensure_ascii=False`. No response envelope exceeds 6 MiB, and
    the app refuses a decoded response over 8 MiB.

- **v0.4** (2026-11-26): applies the security re-check of v0.3 (security run 1289): 2 should-fix
  (N1, N2) and 3 minor findings (N3 to N5). **Nothing changes on the app side:** the routes, the
  message format, the plaintexts, the error codes and the app's behaviour are as in v0.3.
  - Connections from peers that are not pinned are closed as soon as they are accepted, before
    uvicorn counts them, with a deadline for the request head (N2). Built and tested in v0.6.
  - `just health` checks the listener's PID and what `lsof` shows on both addresses, not the
    state file alone (N1).
  - A notification on every exit that leaves the listener not serving (N3).
  - `phone-key` clears the screen and the scrollback after the key is copied (N4).
  - Two threat-model rows are updated (N5). `botActor { name }` is confirmed in the schema.
- **v0.3** (2026-11-26): applies the security review of v0.2 (security run 1289): 1 blocker,
  6 should-fix and 5 minor findings.
  - Every request and response body is sealed with ChaCha20-Poly1305, under a key derived from
    the app key with HKDF. Signing uses a second derived key. The thread and send routes become
    `POST /phone/v1/thread` and `POST /phone/v1/send`, with the project inside the seal (F2335,
    B1).
  - A failed bind fails closed and is shown to the owner. The app never resends after an
    unchecked answer (B1).
  - The listener binds and pins both tailnet families, IPv4 and IPv6 (S1). It never sets
    `SO_REUSEPORT` (S2).
  - Items gain `filed_by`, and lcs items are a stated known limit (S3). Rules for holding the lcs
    key (S4). `just phone-key` refuses to run through an agent (S5). The P1 fallback waits for
    SHE-1100's B1 (S6).
  - The pin is checked (M1). One rule says which responses are signed (M2). No header is taken
    from an unchecked answer (M3). Connections before authentication are bounded (M5).
  - The threat model's squatter row is corrected.
  - A test vector for key derivation and request signing; the sealed-envelope vector is left to
    SHE-1138. The listener is supervised apart from the viewer, so its exit never stops the viewer.
  - The lcs GraphQL call is pinned down: the endpoint and auth, paging, `identifier`, and
    sub-issues through `issues(filter: {parent: …})`.
- **v0.2** (2026-11-26): the owner's list follows the owner's direction and SHE-1127 D2. It
  holds CoS tells (`hive cos tell`), lcs items whose decider is the owner, and sessions waiting
  on a permission prompt. Owner-room posts are never items; they are news (the report line).
  In `needs[]`, `kind` is now `cos`, `decision`, `question` or `permission`; `blocker` and the
  `basis` field are gone, and so are the `room:` ids. The thread section names CoS tells. Q1's
  recommendation is this structured option; options A to C stay only as rejected alternatives.
  The contract now depends on SHE-1127 D2 being built. lcs items are read through lcs's GraphQL
  API (`designItems`), not by parsing the CLI's text (F2131, LCS D25), so their `since` is now
  the item's `createdAt` instead of `null`.
- **v0.1** (2026-11-26): the first draft. It has three endpoints, the app listener and its
  signed requests. It settles open point 2 (sessions waiting on a permission prompt) and details
  the options for SHE-1137 Q1. Two choices are marked "proposed, for the owner".

## What this is

This is the contract between the native iPhone app (SHE-1139, built on the owner's laptop) and
the work Mac (SHE-1138, built in this repository and in hive). Both sides build against it. Parent
issue: SHE-1135. The app's first version does the Signal relay's job (AT D57). It has three
screens:

- **Overview:** where each hive project stands, with what waits on the owner first.
- **The owner's list:** what needs the owner.
- **Conversation:** send a message to a project's CoS, and read the replies and what the CoS
  tells the owner.

SHE-1138 builds the Mac side (`session_viewer_backend.phone`); the README's "HTTP API" lists its routes.

All examples are made up: project names, run numbers, ids, texts, times and the host name
`example-mac.tailnet.ts.net`. No real address, key or path appears in this file, and none may be
added.

**Words.**
- **Project:** a hive project, the name that `hive projects`, the owner rooms and
  `hive cos send <project>` use, for example `deck`.
- **The app listener:** the HTTP process that this contract adds on the work Mac (see Access).
- **The app key:** the app's credential (see The app key).
- **Item:** one entry in the owner's list.
- **CoS tell:** a message from a project's CoS to the owner that answers nothing, stored with
  `hive cos tell <project>` in the same phone conversation (SHE-1127 D2). It is how a CoS brings
  something to the owner.

**Depends on SHE-1127 D2.** `hive cos tell`, and the sender column it adds to the phone
conversation, are built by the daemon team and are not in hive yet. Until they are installed, the
owner's list has no `cos` items and the thread has no tells. Nothing else in this contract waits
for them.

## Contents

1. [Map: SHE-1137's coverage items to sections](#map-she-1137s-coverage-items-to-sections)
2. [Access](#access): the app listener, transport, the app key, signed and sealed messages,
   where replies are read, which process runs the listener
3. [Threat model](#threat-model)
4. [Common rules for every endpoint](#common-rules-for-every-endpoint)
5. [GET /phone/v1/overview](#get-phonev1overview): the overview and the owner's list
6. [POST /phone/v1/thread](#post-phonev1thread)
7. [POST /phone/v1/send](#post-phonev1send)
8. [Where each part of the overview comes from](#where-each-part-of-the-overview-comes-from)
9. [Sessions waiting on a permission prompt (open point 2, settled)](#sessions-waiting-on-a-permission-prompt-open-point-2-settled)
10. [SHE-1137 Q1: where "what needs the owner" comes from (answered by D1)](#she-1137-q1-where-what-needs-the-owner-comes-from-answered-by-d1)
11. ["Not now" (on the phone only)](#not-now-on-the-phone-only)
12. [Choices: decided by SHE-1137 D2, and settled here](#choices-decided-by-she-1137-d2-and-settled-here)
13. [Notes for SHE-1138 (Mac side)](#notes-for-she-1138-mac-side)
14. [Notes for SHE-1139 (the app)](#notes-for-she-1139-the-app)

## Map: SHE-1137's coverage items to sections

| SHE-1137 "What it covers" | Where |
|---|---|
| Overview: the projects, each with its manager's latest report line and what is running | [GET /phone/v1/overview](#get-phonev1overview), `projects[]`; [sources](#where-each-part-of-the-overview-comes-from) |
| Overview: what waits on the owner, listed first | `needs[]` in the same response |
| Overview: a project with nothing for the owner takes one line (AT D53) | `projects[].needs == 0`; [Notes for SHE-1139](#notes-for-she-1139-the-app) |
| The owner's list: what needs the owner; news kept apart (SHE-1127 D1, as amended by D2) | `needs[]` and its `kind`; [Q1](#she-1137-q1-where-what-needs-the-owner-comes-from-answered-by-d1); [CoS tells](#cos-tells-on-the-owners-list); [open point 2](#sessions-waiting-on-a-permission-prompt-open-point-2-settled) |
| "Not now" only on the phone, 3 hours by default (AT D50, D52), no write endpoint | ["Not now"](#not-now-on-the-phone-only) |
| Conversation: send to a project's CoS with `hive cos send`, never typed into a pane (AT D36) | [POST /phone/v1/send](#post-phonev1send) |
| Conversation: read the thread as `hive cos thread` gives it (replies and CoS tells) | [POST /phone/v1/thread](#post-phonev1thread) |
| Conversation: which projects can be messaged | `projects[].messageable`; [sources](#where-each-part-of-the-overview-comes-from) |
| Access: the listener binds the tailnet address, and accepts only the app's IP, its credential and no `Origin` (AT D36, D39) | [The app listener](#the-app-listener) |
| Access: how reads are reached (plain HTTP, ATS exception for `ts.net`, HTTPS left to the owner) | [Transport](#transport) |
| Access: the credential, one or two (AT D37 vs D39) | [The app key](#the-app-key); [choice P1](#choices-decided-by-she-1137-d2-and-settled-here) |
| Access: where replies are read | [Where replies are read](#where-replies-are-read) |
| Access: replay | [Signed and sealed messages](#signed-and-sealed-messages) |
| Every endpoint: method, path, request and response JSON, errors, limits | [Common rules](#common-rules-for-every-endpoint), then one section per endpoint |
| Open point 1 (Q1) | [Q1](#she-1137-q1-where-what-needs-the-owner-comes-from-answered-by-d1) |
| Open point 2 (permission prompts) | [Sessions waiting on a permission prompt](#sessions-waiting-on-a-permission-prompt-open-point-2-settled) |
| SHE-1135: how an lcs item is matched to a hive project | [lcs items to projects](#lcs-items-to-hive-projects) |
| Security review of v0.2: sealed bodies, fail-closed bind, both families, lcs limit | [Signed and sealed messages](#signed-and-sealed-messages); [Which process runs the listener](#which-process-runs-the-listener); [Threat model](#threat-model); [lcs items are not authenticated](#lcs-items-are-not-authenticated) |

## Access

### The app listener

**Decided (P1, accepted by the owner as SHE-1137 D2):** one process serves **every** endpoint of this contract. It
handles reads as well as sends. AT D36 and D39 call it the "send-only listener". Here it becomes
the **app listener**: it serves only the app, and it is still the only way to send.

- **Where it listens:** on the work Mac's own two tailnet addresses, IPv4 and IPv6, on one port
  (default 41732, `VIEWER_PHONE_PORT`).
  - It binds both, because MagicDNS gives the Mac's name both an IPv4 and an IPv6 address, and
    iOS may try IPv6 first. A family left unbound could be bound by a worker, which would then
    receive the phone's requests while the listener runs (security review S1).
  - It never binds loopback or the wildcard address. It is never reached through
    `tailscale serve`, which arrives from the Mac itself, where every local process is too (F2072).
  - With a direct bind, the kernel's TCP peer address is the client's real tailnet address.
- **What it accepts:** a request is served only when all of these hold, checked in this order:
  1. The TCP peer address is one of the phone's two tailnet addresses. They are pinned in the
     Mac's configuration (`VIEWER_PHONE_PEER` and `VIEWER_PHONE_PEER6` in the viewer's gitignored
     `.env`). Otherwise the connection is closed as soon as it is accepted, before any byte is
     read ([Which process runs the listener](#which-process-runs-the-listener), security review
     N2). The app layer still answers 403 `peer_refused` to an unpinned peer, as a second check
     should one ever reach it.
     - WireGuard drops packets whose source does not match the sending device's key. So no
       process on the Mac, and no other tailnet device, can send from the phone's address.
  2. The request has no `Origin` header. Otherwise 403 `origin_refused`.
     - Browsers add `Origin` to every request that is not GET or HEAD, and to every
       cross-origin fetch. This shuts out any web page, including Safari on the phone itself,
       which shares the phone's tailnet address.
  3. The request is signed with the app key ([Signed and sealed messages](#signed-and-sealed-messages)).
     Otherwise 401.
- **What it serves:** only the three routes below, under `/phone/v1/`. The viewer's routes
  (transcripts, documents, annotations, `/api/deck/*`) are not served there. Every other path
  answers 404 once checks 1 to 3 have passed, and 403 or 401 before that.
- **Proxy headers:** it takes no proxy header (uvicorn's `proxy_headers` off), so
  `X-Forwarded-For` and similar headers are never taken as the peer address.
- **A Tailscale ACL** that lets only the phone reach this port would add a second wall. It is the
  owner's choice, made in the tailnet's admin settings, and the contract does not need it.

Why P1 rather than sends on the listener and reads on the viewer:

- The new reads gather every project's owner room, every lcs item for the owner, and the phone
  conversation. A worker today reads only its own project's owner room.
- On the viewer, these reads would sit behind `tailscale serve`, so they would arrive from the
  Mac itself, with no address to pin. The viewer has no credential (AT D61 shelved SHE-1100's
  token), so any local process could read them.
- On the listener, the phone's address pin holds for reads as well as sends, whatever becomes of
  the viewer.
- The app needs one host, one port and one credential.

What P1 does **not** change: phone text reaches the CoS's transcript through `hive cos inbox`,
and the viewer serves that transcript to any local process (F2093). AT D37 item 3 had SHE-1100
land before any phone text flowed; AT D61 lifted it and shelved SHE-1100, so this stays open, a
risk the owner accepts.

**The fallback, not taken (D2 accepted P1):** the same endpoints would have moved under the
viewer's `/api/phone/v1/`, reached through `tailscale serve`. The app would then have carried two
credentials: the viewer's token for reads
(AT D37) and the app key for sends. The message format does not change. **The cost:** these routes
gather every project's report line, every lcs item for the owner and every thread, and behind
the viewer their only guard would have been SHE-1100's token, which a worker could then steal
(SHE-1100's blocker B1). So under the fallback they would have shipped only once B1 was closed
(security review S6). SHE-1100 is now shelved (AT D61), so the viewer has no guard at all.

### Transport

- **Plain HTTP over the tailnet.** The app calls `http://example-mac.tailnet.ts.net:41732/phone/v1/…`.
  - Tailscale's WireGuard tunnel encrypts and authenticates the traffic between the two devices.
  - There is no certificate, so the Mac's name is never published in certificate logs (AT D34).
- **iOS App Transport Security** refuses plain HTTP by default. The app's `Info.plist` allows
  insecure loads for `ts.net` and its subdomains only (`NSExceptionDomains` → `ts.net` with
  `NSIncludesSubdomains` and `NSExceptionAllowsInsecureHTTPLoads`), and nothing else. SHE-1139
  adds it.
- **On the Mac itself, WireGuard does not help:** a worker that holds the listener's port receives
  the plain HTTP the tunnel delivers. So the contract gives messages their own protection, against
  that worker ([Signed and sealed messages](#signed-and-sealed-messages)):
  - every body is sealed, which keeps it confidential;
  - every request and response is signed, which proves where it comes from.
- **HTTPS** on the Mac's tailnet name would publish that name in certificate logs, which reverses
  AT D34's premise. Only the owner can choose that. This contract does not need it: sealing and
  signing give what HTTPS would add against a process on the Mac that holds the port.

### The app key

- **One credential: the app key**, used for every endpoint (part of P1; it amends AT D37's "the
  native app will carry the same credential" as the viewer). The app never uses the viewer,
  which has no credential (AT D61).
- **What it is:** 32 random bytes, written as base64url without padding (43 characters). Example
  of the shape only, obviously fake: `EXAMPLE-KEY-NOT-REAL-xxxxxxxxxxxxxxxxxxxxx`.
- **Two working keys come from it**, derived on both sides with HKDF-SHA256 (RFC 5869):
  - the input is the app key's 32 bytes, with an empty salt, and the output is 32 bytes;
  - the **signing key** has `info` = `phone-api v1 sign`;
  - the **sealing key** has `info` = `phone-api v1 seal`.

  The app key itself is used for nothing else. On the Mac, HKDF comes from the `cryptography`
  package; on iOS, from CryptoKit's `HKDF<SHA256>`.
- **Created on the Mac** by a command that SHE-1138 adds (for example `just phone-key`). The owner
  runs it **in a plain terminal, never through an agent**: not through Claude Code's `!`, and not
  in a pane an agent reads. A key printed into a transcript is readable by workers through the
  viewer (F2093, security review S5; AT D61 leaves the viewer open).
  - The command refuses to run when its output is not a terminal, or when it runs inside Claude
    Code (`CLAUDECODE` set) or inside a hive run (`HIVE_RUN_ID` set, the variable hive identifies
    a run by).
  - It shows the key once, as text and, where the Mac can draw one, as a QR code in the terminal.
  - It stores the key in the owner's login keychain, as a generic password: service
    `sessions-viewer.phone-app`. The listener reads it from there when it starts.
  - It never writes the key to a file, a log, lcs or a room.
  - After the owner confirms they copied the key, it clears the screen and the terminal's
    scrollback. Inside tmux (`TMUX` set) it also runs `tmux clear-history` on its own pane. The key
    then stays out of anything that reads the pane later, such as the relay's capture of the last
    lines of a Claude pane (security review N4).
  - The guards cover Claude Code and hive runs. Under another harness the owner uses (Codex, omp,
    agy), only the terminal check applies, and whether those give a command a pseudo-terminal is
    not checked. So the rule stays: a plain terminal, never through an agent.
- **Why the keychain and not a hash:** checking a signature and opening a seal need the key
  itself. SHE-1138 allows "a hash or the keychain", and this contract takes the keychain.
- **On the phone:** the owner enters the key in the app's settings, by pasting it or scanning the
  QR code. The app keeps it in the iOS keychain (`kSecAttrAccessibleWhenUnlockedThisDeviceOnly`),
  never in `UserDefaults`, a file, a log or a screenshot.
- **Rotating or revoking it:** run the command again. It replaces the keychain item, and the
  listener must be restarted to pick up the new key (that restart needs the owner's ask, AT D38).
  The old key fails at once with 401 `signature_invalid`. If the phone is lost: make a new key,
  and remove the phone from the tailnet.

### Signed and sealed messages

**Decided (F2335, after security review B1): every request and response body is sealed with the
sealing key, and every request and response is signed with the signing key. The listener refuses
a replayed request.** The app key never crosses the network.

Why both:

- Workers can bind any address and port, and their servers are reachable at the Mac's tailnet
  address (F2106). A worker that holds the listener's port receives the phone's requests. It can
  take that port when the listener is down: at a restart, the worker binds in a loop and wins the
  race (security review T4, shown from the worker sandbox).
- **Sealing** keeps what it receives meaningless: no message text, no project name, no item. The
  project name is inside the sealed body, never in the path.
- **Signing** means a captured request holds no reusable secret. A replay is refused anyway: by
  the address pin, the nonce cache and the time window.
- **Signed and sealed responses** stop the squatter from showing the owner made-up items or a
  made-up CoS reply. A forged "approve this at the Mac" reply would otherwise be an easy trick.

**Request headers** (all required on every request):

| Header | Value |
|---|---|
| `X-Phone-Time` | Unix time in whole seconds, from the phone's clock, e.g. `1795713600` |
| `X-Phone-Nonce` | 16 random bytes, base64url without padding (22 characters), new for every request, retries included |
| `X-Phone-Signature` | base64url without padding of HMAC-SHA256(signing key, request string) |

**The request string** is these five lines, joined by `\n` (no trailing newline):

```text
<METHOD>
<the request target: the path and, when there is one, ? and the query, byte for byte as on the request line, e.g. /phone/v1/thread>
<X-Phone-Time>
<X-Phone-Nonce>
<lowercase hex SHA-256 of the body bytes as sent (the sealed envelope); of the empty string for a GET>
```

**The request target** is the exact percent-encoded string on the HTTP request line. The app signs
the string it sends (with URLSession: build the URL from that string, and do not let it re-encode
it). The Mac signs the raw ASGI `raw_path`, plus `?` and `query_string` when the query is not
empty, never Starlette's decoded `request.url.path`. The three paths in this contract have no
query and use only ASCII letters and `/`.

**The sealed envelope.** Every request body (the two POSTs) and every sealed response body is this
JSON object, and nothing else:

```json
{"sealed":"<base64url without padding of: 12-byte nonce, then ciphertext, then 16-byte tag>"}
```

- **Writing and reading it:**
  - The app writes the envelope as above, with no space, and so does the listener.
  - Each side hashes the body bytes **as received** for the signature, then parses them as JSON.
    Neither side compares them to a canonical form, so other whitespace is still accepted.
  - A response envelope has `sealed` as its only key, and the app refuses any other key.

- The cipher is ChaCha20-Poly1305 (RFC 8439), keyed with the sealing key, with a fresh random
  12-byte nonce for every body. CryptoKit's `ChaChaPoly.SealedBox.combined` has exactly this
  layout. On the Mac, `cryptography`'s `ChaCha20Poly1305` makes it.
- The plaintext is the UTF-8 JSON that each endpoint section shows. Before sealing, it is padded
  with trailing spaces (still valid JSON), rounding up to a multiple of 256 **bytes**: it gets
  `(-len) % 256` spaces, where `len` is its length in UTF-8 bytes. A plaintext of exactly 256 bytes
  gets none. The sealed size then tells a squatter only roughly how long a text is.
- **Associated data** ties each body to its own exchange, so a sealed body cannot be moved to
  another request or response. It is the exact string below, joined by `\n`:
  - for a request: `request`, then the method, the request target, `X-Phone-Time` and
    `X-Phone-Nonce`, each on its own line;
  - for a response: `response`, then the HTTP status code and the request's `X-Phone-Nonce`,
    each on its own line.
- A request body whose seal does not open, or whose plaintext is not the endpoint's JSON, is 400
  `seal_invalid`. The signature has already passed by then, so this means a bug, not an attacker.

**The listener checks**, after the peer address and `Origin`:

- that all three headers are there and well formed, else 401 `signature_missing`;
- that `X-Phone-Time` is within 60 seconds of its own clock, else 401 `time_skew`. The body then
  carries `server_time` (RFC 3339 UTC, e.g. `2026-11-26T17:20:05Z`), so the app can say that the
  phone's clock is off;
- the signature, compared in constant time, else 401 `signature_invalid`;
- that the nonce has not been seen in the last 120 seconds, else 401 `nonce_reused`. A nonce is
  recorded only after its signature passed, so unauthenticated requests never fill the cache.
  Nonces are kept in memory for 120 seconds, the 120th included: a request stamped 60 seconds
  ahead then cannot be replayed at the window's other edge. The cache never grows past what that
  window holds;
- for a POST, that its seal opens, else 400 `seal_invalid`.

**Which responses are signed and sealed:** every response to a request that came from one of the
phone's pinned addresses **and** carried a well-formed `X-Phone-Nonce`, errors included. The body
is sealed as above, and `X-Phone-Signature` is base64url without padding of HMAC-SHA256(signing
key, response string). The response string is:

```text
response
<HTTP status code, e.g. 200>
<the request's X-Phone-Nonce>
<lowercase hex SHA-256 of the response body bytes as sent (the sealed envelope)>
```

All other responses are neither signed nor sealed, and their body is a fixed error with no
content. These are a 403 (a wrong peer, or `Origin`) and a 401 `signature_missing` whose nonce is
missing or malformed. A 403 is never signed: otherwise any tailnet device or local worker could
collect valid signatures over nonces it chose.

**Test vector** (made-up key). It was first computed with Python's standard library, with its HKDF
code checked against RFC 5869's test case 3. `backend/tests/test_phone_vector.py` recomputes every
row of this table and of the sealed-envelope table below with `cryptography`, and checks that
package's ChaCha20-Poly1305 against RFC 8439's AEAD test vector (section 2.8.2).

| Input or output | Value |
|---|---|
| App key (base64url) | `AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8` (the bytes 0 to 31) |
| Signing key (hex) | `5bd74fe236c5e37d1c08b7e0102484a5f2e89859455b2eb50202cf8c6c370a5d` |
| Sealing key (hex) | `35e4100b9b1284b46daf0eb1247dbda988e5aa72401be5e9fa58b9cab054f510` |
| Request | `GET /phone/v1/overview`, `X-Phone-Time: 1795713600`, `X-Phone-Nonce: oKGio6SlpqeoqaqrrK2urw` (the bytes 0xa0 to 0xaf), no body |
| `X-Phone-Signature` | `VvoAq8gEgJxmLVd7cBEQrSpIaurHjXtisaLB6Dy0teo` |

**Sealed-envelope vector:** a `POST /phone/v1/send` and its 201 response, with the same app key
and so the same signing and sealing keys.

- `\n` below stands for one line feed byte (0x0a).
- The two AEAD nonces are fixed here only so the vector can be reproduced. A real body gets a
  fresh random nonce.
- Both plaintexts are compact JSON (`ensure_ascii=False`, no space after `:` or `,`).
- The request plaintext is 208 characters (209 UTF-16 code units) but 268 UTF-8 bytes. Padding by
  a character count instead of a byte count gives a different envelope.
- Seal the plaintext bytes exactly as given here, and check them against their SHA-256 first.
  Re-encoding them (for example with Swift's `JSONEncoder`, which may reorder keys and escape
  `/`), or an editor's Unicode normalization when copying, changes them.

| Input or output | Value |
|---|---|
| Request: method and target | `POST /phone/v1/send` |
| Request: `X-Phone-Time` | `1795713660` |
| Request: `X-Phone-Nonce` | `sLGys7S1tre4ubq7vL2-vw` (the bytes 0xb0 to 0xbf) |
| Request: plaintext | `{"project":"deck","text":"Pause the contract until I answer Q1. Café first, then the résumé of the review — padding counts bytes, never characters ✓ 🚀 «déjà vu», naïve façade, 日本語のテスト, Ελληνικά, ありがとうございます。"}` |
| Request: plaintext SHA-256 (hex) | `e8a70e573722fed932790353b5d7476bd0ac8d7e9b5936563046404b841c34a3` |
| Request: plaintext bytes, unpadded | `268` |
| Request: plaintext bytes, padded | `512` (244 trailing spaces) |
| Request: associated data | `request\nPOST\n/phone/v1/send\n1795713660\nsLGys7S1tre4ubq7vL2-vw` |
| Request: AEAD nonce (hex) | `c0c1c2c3c4c5c6c7c8c9cacb` |
| Request: body as sent | `{"sealed":"wMHCw8TFxsfIycrL9_iCgMhLvjkR3bZarcShPEJNZNo5Z5VqmniLFRZ4a0ohIBdX4Yd_VMdQ_g7z33I_rbeO4su04xIUM7jB8ubfI1ceFMSoR9vTMcaE-rVsAtq4g-aXNob19tKYItgD3zavV5WQQ3kbi444wgf1Ldhub81InKnU5axPvIKLaAqgVoqGPU51m0kRQg01liJrpwAevAhfylnvAht_aRhuM7RxWU8-DbXJthVuxte-WouBemc8hn8H2sRtS9aLswgzGJ2c1jvQg0ObuD0zwIorVZo7M9Liqm7OgvtrJ0xox8pw3YDFEU7s_tPtIUb07PCMdcASYcreOIs4zEubaoRn_z611jt4ZkBSs19xkkfIdmj0KAI1eKT1jsBaq0sXYfVJvrrKOKWGneE4cFndbpRuctNMVcXFfXFJ31L4jeRG4q_kUsJ0EjzoEfWozRHB5qtO8oe4-PbsHEtQl6U0F47VHNp_CwfTHQpHaLwFEWRfOY5IsHLW1KiowxeqWT1Fn6czu4YLXKAN7DFIFH03IcQXEsaDSZHWJwoEajQ4x2hziEhTAHfZcQJ4QAgZwkmFBkkgz_B5nKVFR5bB8w9Z2tjttdaCECGiTIBFEE63vTt_9LL1Kx4KaLs7ZZcm4oX-tz4K7ygkyg9OGFEpejW2Qci0UAFLMZRnmnxcXAe5kjzsmcxLghq1vjKWzUqtD81ZiEbhp2ss"}` |
| Request: body SHA-256 (hex) | `08fce8de32c98a308c5d9be219410b038544b6c4d516af2e2e4950aaacd117a4` |
| Request: `X-Phone-Signature` | `FN7IBWB9Yrn7dzAtI-d7TxKyiSh0JjsVbZTIcqR4VTs` |
| Response: status | `201` |
| Response: plaintext | `{"id":15,"project":"deck"}` |
| Response: plaintext bytes, unpadded | `26` |
| Response: plaintext bytes, padded | `256` (230 trailing spaces) |
| Response: associated data | `response\n201\nsLGys7S1tre4ubq7vL2-vw` |
| Response: AEAD nonce (hex) | `d0d1d2d3d4d5d6d7d8d9dadb` |
| Response: body as sent | `{"sealed":"0NHS09TV1tfY2drbVUySvM6RwIc1T4Sd4jRrjxuAFjxxwcl2W1qPqAzStwEvgLRI27joVIR1La1ColTYIofVNHs9Vtiovj-RG-DGrhzprhi6JbKZKsY1CplK2MtFJfvKLBoRVrKrJABE-at1_k408zzdvk1kmxTRIhat5JiPdfK11D4AJ325UjzcPB8bUamQJn8VDzyD89g91WcTu4YFsynh0OG6r_01dmkooLJzRMrt88WfhO5KCB4LD6MPOAmZQP9hN7wPtgFPc_4Pn8-cC3pPyQtXZg_HpR_TcSTYkAOdwmJes6fxjsrZcuCm6Oe51V9Ir8YCabvlsmttfhZUrLX4fkuIJlZbZNtiWxDfBI6utlg7rNcJcYPV9v8"}` |
| Response: body SHA-256 (hex) | `b917757e4205ba08bd9a616b6d6dad52391e19d0b6f8aaad411eed02d5c00dae` |
| Response: `X-Phone-Signature` | `jQvo3QlajtlT2mNGy71PMNBWEntCc8hW1qgJY9TFwO0` |

**What the app does with an answer it cannot check** (no signature, a wrong signature, or a seal
that does not open):

- It never shows its content, and takes nothing from it: no header (no `Retry-After`, no
  `Content-Type`), and no status beyond "unchecked".
- It shows: "The Mac's answer could not be checked. Another program may hold the Mac's port. Do
  not send again until the Mac is checked." The owner checks with `just health` on the Mac.
  When `just health` passes, no other program holds the port: answers that cannot be checked
  (an unsigned 503, or none) then mean that something at the phone's own address is holding the
  listener's connections, the [known limit](#signed-and-sealed-messages) on denial of service
  (F2457).
- After an unchecked answer to a send, it acts as after a timeout. It reads the thread before it
  offers "send again", and it never resends by itself.
- It computes a retry delay only from a checked body (`retry_after` in a 429's sealed error),
  never from a header.

**Known limits:**

- The nonce cache is lost when the listener restarts. A request captured just before a restart
  could pass the nonce check for 60 seconds after it. It would still have to come from the phone's
  address, so this is accepted.
- A squatter on the port still learns that the app called the Mac: when, which of the three paths,
  and the rough size of each body. It can refuse service. It cannot read, forge or replay. A
  failed bind is shown to the owner ([Which process runs the listener](#which-process-runs-the-listener)),
  so the squatter does not keep the port unnoticed.
- **Denial of service from the phone's address (F2457).** Anything that sends from the phone's
  pinned address, without the app key, can keep the app from being served. It opens up to 15
  requests and stalls them, reopening each one the listener closes. The listener reads the
  signature only once a request has fully arrived, and each request holds one of the 16 slots
  until then.
  - Nothing is read, forged or sent: the attacker never gets past the signature, and the app sees
    an unsigned 503 or a timeout, an unchecked answer.
  - On the owner's phone, it takes a malicious app. On the Mac, it takes the phone's address,
    which WireGuard gives only to the phone.
  - The fix that would close it is a request head signed apart from the body, checked before a
    request takes a slot. It changes the v0.6 wire format for both sides, so it is the owner's
    call and not taken in v0.6.

### Where replies are read

**On the app listener** (`POST /phone/v1/thread`), as part of P1. The listener is no longer
send-only.

- The thread holds the owner's own texts as well as the CoS's replies and tells.
- On the viewer, any local process could read them: it has no credential (AT D61).
- On the listener, only the phone's address with the app key reads them, and the bodies are
  sealed.

### Which process runs the listener

**Decided in this contract (as AT P13 proposed, which AT D36 and D39 took up):** a separate
process, from this repository's backend package. It is not the viewer's backend process.

- **App and sockets:** its own ASGI app, `session_viewer_backend.phone`: one dispatcher, so nothing
  answers before the peer, `Origin` and signature checks, and no answer leaves unsealed by mistake.
  - It makes its two listening sockets itself: IPv4 on `VIEWER_PHONE_BIND`, and IPv6 on
    `VIEWER_PHONE_BIND6` with `IPV6_V6ONLY` set.
  - It serves them with `uvicorn.Server(config).serve(sockets=[…])`.
  - The config turns off proxy headers and the server header, and bounds connections before
    authentication (security review M5): at most 16 at once (`limit_concurrency`), 5 seconds
    idle keep-alive (`timeout_keep_alive`), and `h11_max_incomplete_event_size` of 16 KiB.
    That last one caps only a head still incomplete: past 16 KiB without its end, h11 refuses
    it (an unsigned 400). A larger head that arrives whole in one read, up to the 256 KiB asyncio
    reads at a time, is parsed. What bounds a slow request is the 5-second deadline below, not a
    size. uvicorn 0.52.4, the version `backend/uv.lock` locks, accepts these names (security
    re-check).
  - **Unpinned peers are dropped at accept** (security review N2). uvicorn counts a connection
    toward `limit_concurrency` as soon as it is accepted, and a connection that never sends a byte
    is never timed out. So without this, 16 silent connections from any local worker lock the phone
    out, with an unsigned 503 (shown by the re-check).
    - The listener passes `uvicorn.Config(http=…)` a subclass of uvicorn's h11 protocol. Its
      `connection_made` reads the transport's peer address and closes the transport at once
      unless it is one of the phone's two pinned addresses. Unpinned peers are then never counted
      or parsed.
    - The same subclass starts a deadline when the connection is made, and again after each
      response: if the whole request, head and body, has not arrived within 5 seconds, the
      connection is closed. A request that has fully arrived is left alone while the listener
      answers it. A connection whose writes stay paused for 5 seconds (flow control: the client
      is not reading its answers) is dropped too; a client that keeps reading is kept (F2455).
    - These deadlines bound each connection, not the number of them. Anything at the phone's
      address can still deny the app service by holding or reopening stalled requests: see the
      [known limit](#signed-and-sealed-messages) on denial of service (F2457).
    - **Built and tested (v0.6):** 16 silent connections from a local process leave the phone's
      request answered, and the same test against uvicorn's own h11 protocol gets 503. A silent
      connection, a half-sent head, a half-sent second head on a kept-alive connection, and 15
      half-sent bodies from the pinned address are all closed after 5 seconds, and the phone's
      request is then answered. So are 15 connections that pipeline requests and never read the
      answers, within 8 seconds.
- **Never `SO_REUSEPORT`** (security review S2). With it, a worker can bind the same address and
  port while the listener runs, and take every connection (shown, T3). The sockets may set
  `SO_REUSEADDR`, as uvicorn does; that lets no one bind the same address (shown, T2). No uvicorn
  `reuse_port` option, no socket passed in from outside.
- **Who starts it:** `scripts/run_viewer.sh`, beside the front and the backend, so `just up`, `just down`
  and `just restart` start and stop it with the viewer.
  - It starts only when `VIEWER_PHONE_BIND`, `VIEWER_PHONE_BIND6`, `VIEWER_PHONE_PEER` and
    `VIEWER_PHONE_PEER6` are all set in `.env`.
  - It refuses to start when a bind address is loopback or the wildcard address, or is outside
    Tailscale's address ranges (its IPv4 shared-address block and its IPv6 prefix).
  - It also refuses to start when a pinned phone address is outside those ranges, or equals one of
    the Mac's own bind addresses (security review M1). A local process connects with the Mac's
    own tailnet address, so pinning it would let every local worker through the pin.
- **A failed bind fails closed and is shown to the owner** (F2335):
  - At start, the listener tries to bind both addresses for up to 30 seconds, once a second.
    Then it exits with an error. It never serves one family without the other.
  - It writes its state (`serving` with its PID, or `not serving` with why: the port is held, the
    address is missing) to `VIEWER_PHONE_STATE`, `phone.state` in the viewer's 0700 run folder
    (`VIEWER_RUN_DIR`, `~/.hive/viewer`). Workers cannot write the PID it records there because
    hive's sandbox denies them writes under `~/.hive`; the mode keeps out other users only, since
    workers run as the owner (F2524).
    `scripts/run_phone.sh` writes `starting` before it starts the listener. **That file is a hint only**
    (security review N1): a listener killed without warning leaves it saying `serving`.
  - `just up` and `just health` pass only when all of these hold:
    - the state file's folder is the owner's, with mode 0700;
    - the PID recorded in the file is alive;
    - `lsof -nP -iTCP:<port> -sTCP:LISTEN` shows that same PID listening on both of the Mac's
      tailnet addresses at that port;
    - nothing else listens on the port;
    - that PID is still the listener: its command, read with `ps`, runs
      `session_viewer_backend.phone` (a PID reused after a crash is not).

    Anything else is a failure. They print a line saying another program may hold the port, list
    what `lsof` shows on that port (as the justfile already does for the viewer's ports, so the
    owner knows what to stop), and exit non-zero. The viewer itself keeps running (AT D38).
  - **Its exit never stops the viewer.** Today `run_viewer.sh` stops both servers as soon as either
    one exits. SHE-1138 supervises the listener apart from that loop, so a listener that gives up
    (or crashes) leaves the front and the backend running.
  - **Every exit that leaves the listener not serving** sends the owner a macOS notification:
    "The phone listener is not serving: run just health". That covers a bind that gave up at
    start, a later crash (security review N3), and the viewer's own exit, which stops the listener
    with it (F2522); a stop the owner asks for (`just down`) sends none. Nothing restarts it on its own, since each
    restart is a window for a squatter. `just health` fails until the owner restarts it.
  - Whether a notification from the background job that `just up` starts shows at all (for
    example when `just up` ran over SSH) is not checked. `just health` failing is the signal to
    rely on.
- **Why a separate process:**
  - The viewer's app (its trusted-host check, its write header, its transcript routes) stays as
    it is.
  - Only the phone routes exist on the tailnet port.
  - A fault in one does not take down the other.
- **It must run as the owner, outside any hive run:** `hive projects`, `hive room owner`,
  `hive cos send` and `hive cos thread` refuse every run (`owner_only`,
  `hive/src/application/cos_phone.rs`). The owner's `just up` meets this; a start from an agent's
  turn would not work.
- **It inherits the backend's habits:** subprocesses run with no shell and no stdin, and every
  request value is one argument element (`deck.py`). Each subprocess has a 10-second timeout, and
  its stderr goes to the log only. Subprocesses get an environment without any `LCS_*` variable
  ([lcs through its GraphQL API](#lcs-through-its-graphql-api)).

## Threat model

### Who can reach which port

| Port (on the work Mac) | Who can connect | What guards it |
|---|---|---|
| Viewer, Vite on loopback (`VIEWER_PORT`) and backend on loopback (`VIEWER_API_PORT`) | Every local process, sandboxed workers included (F2072, F2093) | Only the trusted-host check, which any local client passes: plain http, no token (AT D61, which shelved SHE-1100). **The app does not use these ports.** |
| Viewer through `tailscale serve --http=80` on the tailnet name | Every device on the owner's tailnet; local processes through loopback | The same as above |
| **App listener**, the Mac's two tailnet addresses, port 41732 | Every device on the owner's tailnet (unless the owner adds a Tailscale ACL); every local process through the Mac's own tailnet addresses (F2106); every app and web page on the phone | The phone's address pin, no `Origin`, the request signature; sealed bodies; bounded connections before authentication |

### What each credential protects

| Credential | Where it lives | What it protects | Who else can read it |
|---|---|---|---|
| **The app key** (and the signing and sealing keys derived from it) | The phone's keychain; the Mac's login keychain; the listener's memory | Every read and send on the app listener, against anything that can send from the phone's address other than the app (other apps on the phone, web pages there). The confidentiality of every body. The app's trust in the Mac's answers. | Unsandboxed processes running as the owner on the Mac: managers and the CoS (AT P13's known limit). Claude workers are refused the keychain: shown by security review T10 (`security` finds no keychain, and cannot add an item); hive denies the keychain folder to Claude and Codex workers (`hive/src/domain/options.rs`). Codex workers were not tested. |
| **The owner's lcs API key** | The lcs CLI's settings in the owner's config folder; the listener's memory | Full owner access to lcs. The listener uses it only to read lcs items. | Every worker already holds it (F1263; security review T11), so the listener adds no exposure to workers. The listener keeps it out of its subprocesses, its logs, its errors and the app ([lcs through its GraphQL API](#lcs-through-its-graphql-api)). |

### Attacks and their outcome

| Attacker | What it tries | Outcome |
|---|---|---|
| A local worker | Connects to the listener on loopback | Connection refused: nothing listens there |
| A local worker | Connects to the Mac's own tailnet address and port 41732 | Closed at accept: its peer address is the Mac's, not the phone's (shown, T7; the close at accept is N2's fix, tested in SHE-1138) |
| A local worker | Binds the wildcard address on port 41732 while the listener runs | It gets only loopback traffic, which the listener never uses (shown, T1) |
| A local worker | Binds the listener's exact address while it runs | "Address already in use", as long as the listener never sets `SO_REUSEPORT`, which the contract forbids (shown, T2 and T3) |
| A local worker | Binds the IPv6 side of the port while the listener runs | The listener holds the Mac's IPv6 tailnet address too. A bind on that exact address fails with every socket option, as for IPv4 (shown by the re-check). A wildcard `[::]` bind with reuse options gets no tailnet traffic, as T1 showed for IPv4. This closes T6 and M4. |
| A worker that took port 41732 while the listener was down (a restart race, shown, T4) | Reads the app's requests; answers with made-up data | It sees when the app calls, which of the three paths, and the rough body sizes. It reads no text, no project and no item: bodies are sealed. It cannot replay (address pin, nonce, 60-second window), and its answers fail the app's check, which tells the owner not to resend. No sandbox keeps a worker off the port (SHE-1145 D1), so the defence is the app refusing every response not sealed and signed with its key: the squatter can deny service but not deceive. The listener's failed bind is shown to the owner (`just up` and `just health` fail), so the squatter does not keep the port unnoticed. |
| Another tailnet device | Calls any endpoint | Closed at accept. WireGuard stops it from spoofing the phone's address (by design, not tested: T8). |
| A web page in Safari on the phone (same address) | POST, or a cross-origin fetch | 403 `origin_refused` |
| The same page | A plain navigation or `<img>` GET (no `Origin`) | 401 `signature_missing`, unsigned. It also cannot read a cross-origin response: the listener sends no CORS headers. |
| Another app on the phone | Calls any endpoint | 401: it has no app key (the iOS keychain is per app). **Not stopped:** by holding or reopening stalled requests it can deny the app service; it reads and sends nothing ([known limit](#signed-and-sealed-messages), F2457) |
| Anyone | Replays a captured request | Refused: wrong address, or `nonce_reused`, or `time_skew` |
| A local worker | Opens many connections before authentication | Each is closed at accept, before it counts toward the 16-connection limit, so a local worker cannot lock the phone out (N2's fix, tested in SHE-1138). Something at the phone's own address still can: the [known limit](#signed-and-sealed-messages) (F2457). Without that fix, 16 silent connections lock the phone out with an unsigned 503, while `just health` passes (shown by the re-check). |
| A worker | Files an lcs proposal or question with the owner as decider | **Not stopped: a known limit.** It shows on the owner's list as an lcs item. See [lcs items are not authenticated](#lcs-items-are-not-authenticated) (security review S3). |
| The owner, by mistake | Runs `just phone-key` through an agent | Refused by the command (S5) |
| A misconfiguration | The phone's pin set to the Mac's own address | The listener refuses to start (M1) |
| The app itself, or a bug | Text over 4000 characters, a body over 32 KiB | 422 `text_invalid` / 413 `too_large`; nothing is stored |
| A manager or the CoS (unsandboxed, the owner's user) | Reads the keychain item, or runs `hive cos send` itself | Not stopped: out of scope, as in AT P13 and AT D37 |
| A worker | Reads the phone conversation through the viewer (the CoS's transcript) | **Not stopped: a risk AT D61 accepts.** The viewer has no credential (F2093); SHE-1100, which would have closed it, is shelved (F2506) |

**No sandbox keeps a worker off the port (SHE-1145 D1):** neither Claude Code's
`allowLocalBinding` nor macOS Seatbelt can express "loopback only", so a worker's sandbox cannot be
made to refuse every bind except loopback. The threat of a program holding the port (T4, T6) is met
on the app's side: the app refuses every response that is not sealed and signed with its own key.
A squatter can still hold the port. That is a denial of service the app shows, not prevents.

The security pass of SHE-1138 runs every row it can, plus the new read endpoints' reach: they
gather every project's owner room and lcs items, so their only door must be the listener.

## Common rules for every endpoint

- **Base URL:** `http://<the Mac's tailnet name>:<port>`, entered by the owner in the app's
  settings, e.g. `http://example-mac.tailnet.ts.net:41732`.
- **Every request** carries the three `X-Phone-*` headers. A POST also carries
  `Content-Type: application/json` (else 415 `not_json`), and its body is the sealed envelope.
- **Every response** is `application/json; charset=utf-8`, with `Cache-Control: no-store`. It is
  signed and sealed by the rule in [Signed and sealed messages](#signed-and-sealed-messages): every
  response to a request from the phone's addresses with a well-formed nonce.
- **The JSON in each endpoint section is the plaintext** inside the seal, for requests and
  responses alike. On the wire, every body is `{"sealed":"…"}`.
- **JSON** is UTF-8. The listener serializes it with `ensure_ascii=False`, so a character outside
  ASCII is written as its UTF-8 bytes, not as a `\u` escape.
- **Size:** no response envelope exceeds 6 MiB as sent. For example, a 200-message thread of 4000
  four-byte characters each is about 3.2 MB of plaintext and about 4.3 MB sealed. The app refuses a
  decoded response over 8 MiB.
  - Control characters escape to 6 bytes each in JSON, so a full thread of them would exceed the
    cap (F2368). The listener then drops messages from the far end (the oldest without `after`,
    the newest with it) and sets `truncated: true`. Any other answer over the cap is a 502.
- **Times** are RFC 3339 UTC to the second, with a `Z` suffix: `2026-11-26T17:20:05Z`. That holds
  for every time inside a body, `server_time` included. Only the `X-Phone-Time` header is Unix
  seconds. Sources that give minutes (`hive room --json`, `deck list --json`) are normalized, with
  `:00` seconds.
- **Text:** every string is plain text written by agents or by the owner. The app shows it as
  plain text: no Markdown, HTML or link detection, and no tappable URLs in v1.
- **Errors** have one plaintext shape: `{"error": "<code>", "detail": "<one sentence a person can act on>"}`.
  - `detail` is a fixed sentence chosen by the listener, never an exception's text. It never
    holds a key, an address, a path, a server name or message text.
  - For `time_skew`, the plaintext also has `"server_time"`: the Mac's time, as an RFC 3339 UTC
    string like every time in a body, e.g. `"2026-11-26T17:20:05Z"`.
  - For `rate_limited`, it also has `"retry_after"`: an integer number of seconds to wait, at
    least 1, e.g. `"retry_after": 12`.

| Status | `error` | When |
|---|---|---|
| 400 | `bad_request` | A value is malformed (e.g. `"after": "abc"`) |
| 400 | `seal_invalid` | A POST's seal does not open, or its plaintext is not the endpoint's JSON |
| 401 | `signature_missing`, `signature_invalid`, `time_skew`, `nonce_reused` | See [Signed and sealed messages](#signed-and-sealed-messages) |
| 403 | `peer_refused`, `origin_refused` | See [The app listener](#the-app-listener) |
| 404 | `not_found`, `unknown_project` | Any other path; a project `hive projects` does not list |
| 409 | `no_cos` | A send to a project with no recorded CoS |
| 413 | `too_large` | A body over 32 KiB as sent |
| 415 | `not_json` | A POST without `Content-Type: application/json` |
| 422 | `text_invalid` | Text blank after trimming, over 4000 characters or 16 KiB, not a string, or extra fields |
| 429 | `rate_limited` | Over a limit below; the sealed `retry_after` gives the seconds to wait |
| 502 | `source_failed` | `hive`, `deck`, `claude` or lcs failed, timed out (10 s), or answered an unexpected shape, for a part the endpoint cannot do without |
| 500 | `internal_error` | A bug in the listener; its log on the Mac says which (v0.6) |
| 503 | `not_configured` | The app key is missing from the Mac's keychain |

- **Rate limits** (per listener, since there is one client), counted only on requests that pass
  the address and signature checks:
  - 60 requests a minute in all;
  - 10 sends a minute.

  Before those checks, refusals cost nothing to compute, and they are logged at most once a
  minute per peer address. Connections before authentication are bounded (see
  [Which process runs the listener](#which-process-runs-the-listener)).
- **Logging:** the listener logs time, method, path, status and duration. It logs the peer address
  only for 403. It never logs headers, bodies, plaintext or text.
- **Versioning:** the path carries the major version (`/phone/v1/`). New fields may appear in v1
  plaintexts, and the app ignores fields it does not know. A removed or changed field, or a change
  to the message format, means `/phone/v2/`.

## GET /phone/v1/overview

One call fills both the overview and the owner's list, so one refresh costs one fan-out on the
Mac.

**Request:** no query, no body.

```http
GET /phone/v1/overview HTTP/1.1
Host: example-mac.tailnet.ts.net:41732
X-Phone-Time: 1795713600
X-Phone-Nonce: 3hT0yQe9W1aZk7LmNc2v_A
X-Phone-Signature: 0b7cQ8m3...
```

**Response 200** (the plaintext inside the seal):

```json
{
  "at": "2026-11-26T17:20:05Z",
  "needs": [
    {
      "id": "session:5f0c2a9e-1d3b-4c7a-9e21-6b8f00c4d2aa:2026-11-26T17:12:00Z",
      "kind": "permission",
      "project": null,
      "title": "Billing cleanup waits on a permission prompt",
      "detail": "Answer it at the Mac.",
      "since": "2026-11-26T17:12:00Z",
      "ref": "session 5f0c2a9e",
      "filed_by": null
    },
    {
      "id": "cos:lantern:6911",
      "kind": "cos",
      "project": "lantern",
      "title": "Release 2.4 is ready. Only you can push it to the public repository.",
      "detail": "Release 2.4 is ready. Only you can push it to the public repository. Tests are green and the changelog is drafted. Answer here with go, or wait.",
      "since": "2026-11-26T12:05:00Z",
      "ref": "lantern CoS #6911",
      "filed_by": null
    },
    {
      "id": "lcs:SHE-2041:Q2",
      "kind": "question",
      "project": "harbor",
      "title": "Keep the old PDF library, or switch?",
      "detail": "Needed by SHE-2044.",
      "since": "2026-11-26T09:41:12Z",
      "ref": "SHE-2041 Q2",
      "filed_by": "Claude"
    },
    {
      "id": "lcs:ZZ:P7",
      "kind": "decision",
      "project": null,
      "title": "One retry policy for every exporter",
      "detail": "",
      "since": "2026-11-25T16:02:47Z",
      "ref": "ZZ P7",
      "filed_by": null
    }
  ],
  "projects": [
    {
      "project": "lantern",
      "messageable": true,
      "needs": 1,
      "report": {
        "id": 6904,
        "run": 1261,
        "at": "2026-11-26T11:58:00Z",
        "line": "Release 2.4 is ready: 6 commits, tests green, changelog drafted."
      },
      "running": [
        {
          "run": 1263,
          "role": "tester",
          "issue": "SHE-2050",
          "title": "Release 2.4 smoke tests",
          "since": "2026-11-26T17:02:41Z",
          "state": "in_flight"
        }
      ]
    },
    {
      "project": "meadow",
      "messageable": false,
      "needs": 0,
      "report": null,
      "running": []
    }
  ],
  "warnings": []
}
```

**Fields.**

- **`at`:** when the Mac built this answer.
- **`needs[]`:** everything waiting on the owner, ordered by kind (`permission`, `cos`,
  `question`, `decision`), then oldest `since` first (`null` last).
  - **`id`:** stable across refreshes for as long as the item is the same one. "Not now" keys on
    it. It is at most 200 characters, and its shape is one of:
    - `cos:<project>:<message id>`;
    - `lcs:<owner>:<item>`;
    - `session:<session id>:<the transcript's last write>`. A new prompt in the same session gets a
      new id.
  - **`kind`:** one of the three sources, and nothing else:
    - `cos`: a CoS tell not yet answered ([CoS tells](#cos-tells-on-the-owners-list));
    - `decision` or `question`: an open lcs proposal or question whose decider is the owner;
    - `permission`: a Claude Code session waiting on a permission prompt.

    An owner-room post is never an item, whatever it says: an owner room is the managers'
    channel to their CoS (SHE-1127 D2). News is never an item. The app shows an unknown `kind` as
    a plain item, so a later source can be added in v1.
  - **`project`:** a project name, or `null` when the item matches no project
    ([lcs items to projects](#lcs-items-to-hive-projects)). The app groups the null ones under
    "Other".
  - **`title`:** at most 300 characters, one line. For a tell, its first non-empty line.
  - **`detail`:** at most 1000 characters, possibly empty, possibly with line breaks. A tell's
    whole text (up to 4000 characters) is in the thread; the app opens the conversation for it.
  - **`since`:** when it started waiting: a tell's time, an lcs item's `createdAt`, a session's
    last write. It is `null` only when no source gives a time (a rare session case, below).
    Items with `null` come after the timed ones of their kind.
  - **`ref`:** a short handle the owner can quote to the CoS ("about SHE-2041 Q2"). The app shows
    it as text.
  - **`filed_by`:** for an lcs item, the agent name lcs recorded with it (its `botActor`), or
    `null` when none was given; `null` for the other kinds. It is self-declared and not
    authenticated: the app shows it as "filed by <name> (not checked)", and labels every lcs item
    as one any agent could have filed ([lcs items are not authenticated](#lcs-items-are-not-authenticated)).
- **`projects[]`:** every project `hive projects` lists. Projects with `needs > 0` come first,
  then by the newest of `report.at` and `running[].since`, latest first.
  - **`messageable`:** the project has a recorded CoS ([sources](#where-each-part-of-the-overview-comes-from)).
    Only these get a "write to the CoS" action. A send to the others is refused with 409.
  - **`needs`:** how many of `needs[]` have this project.
  - **`report`:** news, never an item: the newest owner-room message from a run, not counting
    hive's own lines (text starting `hive: `), or `null`. Since migration 0026 (F2092's fix, SHE-1101), the database
    refuses a worker's post to an owner room, so such a message is a manager's once 0026 is
    installed.
    `line` is the first non-empty line of that message, cut to 300 characters.
  - **`running[]`:** the project's hive runs whose turn is running now. At most 20; the rest are
    left out (rare).
    - `role`: the run's role (`manager`, `developer`, …).
    - `issue`, `title`: may be `null` or empty.
    - `since`: when the turn started.
    - `state`: deck's `call_state` (`in_flight`, `no_result_since`, `between_calls`,
      `no_call_read`, `not_read`), or `null` when its transcript is not found yet.
- **`warnings[]`:** one sentence per source that failed while the rest still answered, e.g.
  `"lcs did not answer in 10 s: lcs items are missing from this list."`. The app shows it above the
  list. A missing source never removes the project list. Only a failing `hive projects` is a 502.

**Limits:**

- The Mac builds the answer at most once every 15 seconds. A call within 15 seconds of the last
  build gets the same JSON again, with the same `at`.
- The build runs its sources in parallel, each with a 10-second timeout, so a call answers within
  about 25 seconds at worst: the owner rooms and threads wait for `hive projects` (10 + 10 s), and
  the lcs part, run meanwhile, has 20 seconds in all
  ([lcs through its GraphQL API](#lcs-through-its-graphql-api), "Failure").
  - That bound assumes the reads find a free worker. The build runs every read in one pool of 16
    workers, shared with the sources still running. When `hive projects` answers, only about 9
    owner-room and thread reads may start at once. With more projects than that and a `hive` that
    hangs, the rest wait for the first ones to time out: about 10 seconds more for each further
    round of 9 or so.
  - lcs calls can also run late: their timeout applies to each socket operation, not the whole
    call. A server that answers slowly, a little at a time, can stretch one call past the time
    left.
- The app refreshes when a screen opens and on pull-to-refresh. It polls no more than once every
  60 seconds while in the foreground, and never in the background (push is SHE-1141).

## POST /phone/v1/thread

The project's phone conversation, as `hive cos thread <project> --json` gives it: the owner's
messages, the CoS's replies, and the CoS's tells (SHE-1127 D2). Reading it marks nothing read. The
CoS's own `hive cos inbox` is what marks. It is a POST so that the project's name travels sealed,
never in the path.

**Request** (the plaintext inside the seal):

```http
POST /phone/v1/thread HTTP/1.1
Content-Type: application/json
X-Phone-Time: 1795713630
X-Phone-Nonce: Vx8kQ2mN5bT0pL7cR3sA_w
X-Phone-Signature: Zr4Tq1...

{"sealed":"…"}
```

```json
{"project": "deck", "after": 12}
```

- **`project`:** a name `hive projects` lists, else 404 `unknown_project`. It is checked against
  that list before it reaches any command.
- **`after`:** a message id (an integer from 1 to 999999999999999999), or `null`. Only messages
  numbered above it are returned. Other fields are 400 `bad_request`.

**Response 200** (the plaintext inside the seal):

```json
{
  "project": "deck",
  "messages": [
    {"id": 13, "at": "2026-11-26T15:31:07Z", "from": "owner", "answers": null, "settles": null, "text": "Where is the contract at?"},
    {"id": 14, "at": "2026-11-26T15:33:40Z", "from": "cos", "answers": 13, "settles": null, "text": "The draft is written. The security review starts next."},
    {"id": 17, "at": "2026-11-26T16:02:12Z", "from": "cos", "answers": null, "settles": null, "text": "The contract asks you one question, Q1. Answer here when you can."},
    {"id": 18, "at": "2026-11-26T16:40:55Z", "from": "owner", "answers": null, "settles": null, "text": "Q1: take the structured option."},
    {"id": 19, "at": "2026-11-26T16:42:30Z", "from": "cos", "answers": null, "settles": 17, "text": "Q1 is answered and recorded. Nothing more is needed from you on it."}
  ],
  "truncated": false
}
```

- **`messages`:** oldest first, each exactly as `hive cos thread --json` prints it.
  - `id`: numbered across all projects, so ids within one thread have gaps.
  - `from`: `owner` or `cos`, from the sender column that SHE-1127 D2 adds.
  - `answers`: the owner's message id that a reply answers, else `null`. Always present.
  - `settles`: the id of the tell that a settle row settles (`hive cos settle`, SHE-1142), else
    `null`. Always present.
  - A `cos` message with `answers: null` and `settles: null` is a tell. One with `settles` set is
    a settle row: it shows in the conversation and is never an item
    ([CoS tells](#cos-tells-on-the-owners-list)). The app shows tells, replies and settle rows in
    the same thread; it may mark a tell as "from the CoS, for you". In the example, 17 is a tell,
    18 is the owner's message (it settles nothing by itself), and 19 settles 17.
  - `text`: 1 to 4000 characters.
- **`truncated`:** with `after` null, at most the newest 200 messages are returned, and
  `truncated` says whether older ones exist. With `after`, at most 200 messages above it are
  returned, and `truncated: true` means: call again with the last id. Older history beyond 200 is
  not reachable in v1.
- An empty `messages` is a normal answer.

**Errors:** 400 `bad_request` (a bad `after` or an extra field), 400 `seal_invalid`, 404
`unknown_project`, 502 `source_failed`, plus the common ones. Asking for a project without a CoS
is allowed: its thread may hold older messages.

**Limits:** the common rate limits. The app polls an open conversation at most every 10 seconds,
with `after` set to the last id it has.

## POST /phone/v1/send

Stores the owner's message for the project's CoS with `hive cos send <project>`, the text on
stdin. The text is never typed into a pane (AT D36). The daemon then gives the CoS its usual
notice with no text in it.

**Request:**

```http
POST /phone/v1/send HTTP/1.1
Content-Type: application/json
X-Phone-Time: 1795713660
X-Phone-Nonce: Rk2pW8xYc0Qm4Vb6Ns1t_g
X-Phone-Signature: Hq9Lr2...

{"sealed":"…"}
```

The plaintext inside the seal:

```json
{"project": "deck", "text": "Pause the contract until I answer Q1."}
```

- **The body as sent** (the envelope) is at most 32 KiB.
- **The plaintext** is a JSON object with exactly two fields, `project` and `text`.
- **`project`:** as for the thread.
- **`text`** is a string, 1 to 4000 characters once trimmed (hive's `PhoneText`), and at most
  16 KiB in UTF-8 once trimmed (hive's stdin cap). The listener checks both before calling hive,
  so a text over 16 KiB would be 422 `text_invalid`. Within 4000 characters it cannot happen (at most
  16,000 bytes), so this check only guards against a change to the other limit,
  not a 502. It passes the trimmed text on stdin.

**Response 201** (the plaintext inside the seal):

```json
{"id": 15, "project": "deck"}
```

- `id` is the stored message's id, as it appears in the thread. The app then reads the thread
  with `after` set to the last id it had, to show the stored message with its time.
- The 201 is the acknowledgement that the Mac stored the message (SHE-1127 D1 item 6). The app
  shows "received" on it only once the answer is checked. Whether the CoS has read it yet is not
  exposed in v1.

**Errors:**

- 400 `seal_invalid`; 404 `unknown_project`.
- 409 `no_cos`: the project has no recorded CoS. `hive cos send` would store the message all the
  same, so the listener refuses before calling it.
- 413 `too_large`; 415 `not_json`.
- 422 `text_invalid`: blank, over 4000 characters or 16 KiB, not a string, or other fields
  present.
- 429 `rate_limited`: over 10 sends a minute.
- 502 `source_failed`: `hive cos send` failed. Nothing was stored, or the listener cannot tell.

**Retries:** the listener does not deduplicate.

- On a timeout, a 502 or an answer it cannot check, the app first reads the thread (`after` set to
  its last id) and looks for its text from the owner.
- It offers "send again" only when the text is not there, and never resends by itself.
- A retry is a new request, with a new nonce and a new seal.

## Where each part of the overview comes from

All commands run as the owner (see [Which process runs the listener](#which-process-runs-the-listener)).

| Part | Source |
|---|---|
| The project list | `hive projects --json`: a list of objects in hive's order, each with a `project` key. A hive without `--json`, or another shape, is a source failure (502 `source_failed`), never a fallback to the text table. An entry whose name is not a plain name (1 to 64 characters of letters, digits, `.`, `_` and `-`, the first a letter or a digit: `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`) is left out, with one warning in the listener's log and the sentence `A project name hive listed is not a plain name: it is left out.` in the overview's `warnings[]`; the other projects still work. |
| `report` | `hive room owner --project <p> --peek --json` (moves no read mark, so the CoS's wake still fires). Take the newest message whose `from` is `run <n>` and whose text does not start with `hive: `. |
| `running[]` | `deck now --json`: the `mid_turn` entries whose `run.project` is the project. `mid_turn` has no issue: `issue` and `title` come from the `sessions[]` entry with the same `session_id`, `title` falling back to that issue, both `null` when there is none. |
| `messageable` | The list of projects with a recorded CoS (from `hive cos start`). **SHE-1138 adds it to hive**, with a JSON form, for example `hive cos list --json` → `[{"project": "deck"}]`. Session ids are not needed and not returned. |
| `needs[]`, kind `cos` | `hive cos thread <p> --json` for each project with a recorded CoS, read without marking (SHE-1127 D2); see [CoS tells](#cos-tells-on-the-owners-list). |
| `needs[]`, kind `decision` and `question` | lcs's GraphQL API, `designItems` with `filter: {deciderId: <the owner's user id>, status: open}`, every page ([lcs through its GraphQL API](#lcs-through-its-graphql-api)). Proposals become `decision` and questions `question`. |
| `needs[]`, kind `permission` | `claude agents --json`, joined with `deck now --minutes 1440 --json` and `deck list --json` ([open point 2](#sessions-waiting-on-a-permission-prompt-open-point-2-settled)). This `deck now` call is a second one: `running[]` keeps deck's default 15-minute window, because the window also sets `call_state`'s `no_result_since`. |

Owner rooms feed only `report`. They never feed `needs[]`.

### CoS tells on the owner's list

- **What counts:** a message in a project's thread with `from: "cos"`, `answers: null` and no
  `settles` value (a row of `hive cos settle`, SHE-1142, is not a tell).
  Replies (`answers` set) answer the owner, so they are not items. They show in the conversation.
- **How long it stays (v0.6):** a tell is an item until a later row of the same thread settles
  it: a row whose `settles` names the tell's id, written by the CoS with `hive cos settle`
  (SHE-1142). A message from the owner no longer closes a tell. "Not now" hides a tell for a
  while, as for any item.
- **Settle rows** (`from: "cos"`, `answers: null`, `settles` set) are never items. They show in
  the conversation.
- **Known limit:** a tell the CoS never settles stays on the list, whatever the owner wrote.
- **Cost:** one `hive cos thread` per project with a CoS, in parallel, within the 15-second
  build cache. SHE-1138 may keep each thread in memory and read only `--after` the last id.

### lcs items to hive projects

lcs items belong to an issue (`SHE-1137 Q1`) or to a project key (`AT D57`). Hive projects are
names (`deck`). The Mac matches them this way:

1. **An item on an issue:** take the newest session in `deck list --since 30d --json` whose `issue`
   is that issue and that has a `run.project`. That project is the item's.
2. **Otherwise,** the same lookup for the issue's direct sub-issues, read from the same GraphQL
   API. A question on a parent issue then goes to the project working on its sub-issues.
3. **Otherwise** (no hive run ever worked on it, or a project-level item such as `AT P6`),
   `project` is `null` and the app shows it under "Other".

This uses only data that exists today. It is correct whenever a hive team worked on the issue,
which is how the CoS files work for teams. It can be wrong when two projects worked on the same
issue: the newest run wins.

### lcs through its GraphQL API

Programs read lcs through the server's GraphQL API, which answers JSON. The CLI prints text only,
and LCS D25 keeps it that way: no `--json` is asked for, and the CLI's text is not parsed (F2131).
The names below are from `schema/lcs.graphql` in the lcs repository (F2134, and the deck
manager's check of 2026-11-26).

- **The call:** `POST` to `LCS_URL` with `/graphql` added (`LCS_URL` ends in `/api`, which lcs's proxy strips), with a JSON body `{"query": …, "variables": …}`
  and the raw API key as the whole `Authorization` header (no `Bearer`).
- **`viewer { id }`:** the owner's user id, asked once when the listener starts. It is the user of
  the key the listener uses.
- **`designItems(filter: DesignItemFilter, first: Int, after: String): DesignItemConnection!`**,
  with `DesignItemFilter { deciderId, status, kind, owner, due }`. The listener sets `deciderId`
  to the owner's id and `status: open`. Only proposals and questions can be open.
- Every item (the `DesignItem` interface) has `kind`, `reference` (`SHE-2041 Q2`), `title`,
  `createdAt`, `updatedAt`, `issue`, `project`, `url` and `botActor` (the agent that recorded it,
  when one declared itself). `Proposal` and `Question` also have `decider`, `neededBy` (an
  issue) and `decideBy` (a date). An `Issue` has `identifier` (`SHE-2044`).
- **The mapping:**
  - `id` is `lcs:<owner>:<kind letter><number>`, from `reference`;
  - `ref` is `reference`;
  - `title` is `title`;
  - `since` is `createdAt`, to the second;
  - `detail` is `Needed by <neededBy.identifier>` and/or `Decide by <decideBy>`, else empty;
  - `filed_by` is `botActor`'s name, or `null`.

  `url` is never sent to the app: it names the lcs server.
- **Paging:** `first: 50`, then `after` the connection's `pageInfo.endCursor` while
  `pageInfo.hasNextPage` is true. The listener stops at 250 items and adds a warning.
- **Sub-issues** (for [lcs items to projects](#lcs-items-to-hive-projects)): `Issue` has no
  children field. The listener reads them with `issues(filter: {parent: {id: {eq: <id>}}})`, the
  parent's id coming from the item's `issue { id }`, paged like the items (`first: 50`, then
  `after`). Each issue's sub-issues are read once per build, however many items it has.

The query:

```graphql
query OwnerItems($decider: String!, $after: String) {
  designItems(first: 50, after: $after, filter: {deciderId: $decider, status: open}) {
    nodes {
      kind
      reference
      title
      createdAt
      issue { id identifier }
      botActor { name }
      ... on Proposal { decideBy neededBy { identifier } }
      ... on Question { decideBy neededBy { identifier } }
    }
    pageInfo { hasNextPage endCursor }
  }
}
```

`ActorBot` has `id`, `name` and `type` (the deck manager's check of the schema).

**How the listener holds the lcs key** (security review S4):

- **Where it comes from:** the same settings as the `lcs` CLI, read once at start. An `LCS_*`
  variable in the listener's environment wins over the settings file, as it does for the CLI.
- **Only over HTTPS:** the key goes only to an `https://` server address. With any other address,
  the listener sends nothing to lcs, leaves lcs items out, and adds a warning.
- **Never anywhere else:** it is kept in memory only. It is never logged, sent to the app, put in
  an error, or passed on. Subprocesses (`hive`, `deck`, `claude agents`) get an environment
  without any `LCS_*` variable, and the key never appears in any argument.
- **Fixed sentences only:** `warnings[]` and every error's `detail` are fixed sentences chosen by
  the listener, never an exception's text. An HTTP client's exception names the URL, and so the
  lcs server.
- **A read-only key:** SHE-1138 asks for a read-only lcs key, if lcs can issue one (not checked).
- **Failure:** a timeout (10 s), an HTTP error or a GraphQL `errors` array leaves the lcs items out
  and adds a warning. The rest of the overview still answers.
- **Time:** the lcs part has 20 seconds in all per build, and each call gets only the time left.
  That time is a timeout on each socket operation (connect, each read), not on the whole call: an
  lcs that answers slowly, a little at a time, can stretch one call past it.
  - Reading the items past it is a failure as above: no lcs item, the warning
    `lcs did not answer: lcs items are missing from this list.`
  - Matching them to projects past it (or a sub-issue call that fails) leaves the remaining
    items with `project: null`, which the app shows under "Other", and adds the warning
    `lcs did not answer in time for every item: some lcs items show under no project.`

### lcs items are not authenticated

**Known limit** (security review S3, T12).

- Every hive worker holds the owner's lcs key (F1263). So any worker can file a proposal or
  question with the owner as decider, and choose its title. That item shows on the owner's list
  as a `decision` or `question`.
- This reopens, for lcs, the path that SHE-1127 D2 closed for owner rooms: an agent's question
  reaching the owner without its CoS. It also gives a worker a trusted-looking place for a
  misleading text, such as "answer go to lantern's CoS".
- lcs cannot tell a worker from the CoS: every agent uses the owner's account, and the agent name
  (`botActor`) is whatever the caller declares.

**What the contract does about it:**

- Each lcs item carries `filed_by`, the declared agent name. The app shows it as "filed by
  <name> (not checked)".
- The app labels lcs items as items any agent could have filed, apart from CoS tells and
  prompts.
- The app offers no action on an lcs item. There are no approve or answer buttons, no links, and
  nothing is sent on a tap. The owner decides in lcs or with their CoS.
- Q1 was answered, by D1, with this limit stated ([Q1](#she-1137-q1-where-what-needs-the-owner-comes-from-answered-by-d1)).

**The real fix** is outside this contract: agent-scoped lcs keys, so that a worker's key cannot
file items as the owner's agent or with the owner as decider (SHE-1105 P4).

## Sessions waiting on a permission prompt (open point 2, settled)

**The problem:** `deck now` lists only sessions whose transcript changed within `--minutes`, at
most 1440. A session waiting on a permission prompt writes nothing, so it drops out of that list.

**The answer:** the listener does not take these sessions from `deck now`'s window at all. It
takes them from Claude Code's own live check.

- `claude agents --json` lists every running Claude Code session with a `status`: `busy`,
  `shell`, `idle` or `waiting`. `waiting` means waiting on an action such as a permission prompt
  (F2056).
  - It lists a session for as long as its process runs, whatever its transcript's age.
  - It is the same signal the Signal relay uses (`scripts/relay.py`, its `Notices.sessions`) and
    the daemon's CoS wake uses (`session_state` in `hive/src/application/cos_wake.rs`).
- At each overview build, the listener runs `claude agents --json`, without `CLAUDE_CONFIG_DIR`
  in its environment, as the relay and the daemon do. Each session listed `waiting` becomes one
  item:
  - `kind: "permission"`;
  - `since`: the transcript's last write before the session went quiet, to the minute (seconds
    set to `:00`). It comes from `sessions[].last_change` of `deck now --minutes 1440 --json`,
    which reads the files' own times, so a session started minutes ago is there too. When the
    session is not in it (quiet for more than 24 hours), `since` is its `last_activity` in
    `deck list --json`. Both are cut to the minute, so the id stays the same when the source
    changes;
  - `id`: `session:<session id>:<since>`;
  - `title`: `<title> waits on a permission prompt`, with the title from the same source, else the
    session's first 8 characters;
  - `project`: the `run.project` from the same source, if it is a hive run, else `null`.
  - **When neither source has the session**, `since` is `null` and the id is
    `session:<session id>:unknown`. Once a source has it, the id changes one time, so a "Not now"
    on it is lost then.
- **The item leaves the list** as soon as the session is no longer listed `waiting` (answered,
  stopped, or the process ended).
- **The command:** `VIEWER_CLAUDE` names it. The justfile's default is the owner's usual Claude
  CLI, as `VIEWER_DECK` does for deck. It runs with the usual 10-second timeout. When the check
  fails, `warnings[]` says that waiting sessions may be missing.

This needs no hive change. A `deck now` change (listing `waiting` sessions outside its window) was
the alternative. It would do the same with more code, in Rust, and widen SHE-1138's hive work.

**What is not covered in v1:**

- Codex, omp and agy sessions. Their harnesses give no "waiting on a prompt" state: Codex has no
  live check, and agy's index states have no prompt state.
- Hive runs never wait on a prompt. Workers run headless with `--permission-mode dontAsk
  --permission-prompts none`, and background managers with `bypassPermissions`
  (`hive/src/domain/options.rs`). So deck's `no_result_since` for a run means a slow or killed
  call, not a prompt, and it is never shown as an item.
- A manager or CoS in the owner's terminal is a Claude Code session like any other, so it is
  covered.

## SHE-1137 Q1: where "what needs the owner" comes from (answered by D1)

**The question:** what puts something on the owner's list? Today the Signal relay's model decides,
reading owner-room text. On 2026-11-26 the owner found that this was wrong. An owner room is the
managers' channel to their CoS, and the CoS settles most questions itself (AT D17, D40). So the
relay sent the owner decisions that were already settled (SHE-1127 D2, "why").

### The answer (D1): structured sources only, owner rooms never on the list

SHE-1137 D1 answered Q1 with this option (decided by the CoS under AT D17 and AT D40, following
the owner's own finding on the relay). It follows the owner's direction of 2026-11-26 and SHE-1127
D2. The owner's list holds exactly three sources:

1. **CoS tells:** what a CoS brings to the owner with `hive cos tell <project>` (SHE-1127 D2), read
   from the phone conversation ([CoS tells](#cos-tells-on-the-owners-list)).
2. **lcs items whose decider is the owner:** open proposals and questions from lcs's GraphQL API
   ([lcs through its GraphQL API](#lcs-through-its-graphql-api)).
3. **Sessions waiting on a permission prompt:** `claude agents --json`
   ([open point 2](#sessions-waiting-on-a-permission-prompt-open-point-2-settled)).

Owner rooms are news only: each project's latest report line on the overview, never an item. A
manager's question in an owner room never reaches the list by itself. It reaches it only when the
CoS tells the owner.

- **What it needs built:** SHE-1127 D2's `hive cos tell` and its sender column (the daemon team,
  for the relay too). On the Mac, SHE-1138 reads threads, lcs and `claude agents`. It needs no
  mark on `hive post` and no model.
- **Cost per refresh:** no model call and no money. A few subprocesses and calls in parallel (one
  `hive cos thread` per project with a CoS, lcs's GraphQL API, `claude agents`, `deck`), within the
  15-second build cache.
- **Failure mode:** something reaches the owner only if a CoS tells them, or it is an lcs item or
  a prompt. A CoS that forgets to tell leaves it off the list. That is the CoS's job under AT D17,
  and `roles/cos.md` gains the rule (SHE-1127 D2 item 5). A tell stays on the list until its CoS
  settles it ([CoS tells](#cos-tells-on-the-owners-list)).
  If D2 is not installed yet, the list has only lcs items and prompts.
- **lcs items are not authenticated:** any worker holds the owner's lcs key and can file an item
  with the owner as decider. The app shows who it was filed by (self-declared) and offers no
  action on it. The real fix is agent-scoped lcs keys (SHE-1105 P4); see
  [lcs items are not authenticated](#lcs-items-are-not-authenticated).

### Rejected alternatives

- **A. Managers mark owner-room posts** (a kind on `hive post owner`). Rejected: the post goes to
  the CoS, which settles most such questions itself (AT D17, D40), so a mark would still send settled questions
  to the owner. It would also be a second mark beside D2's tell.
- **B. A model classifies owner-room text** (as the relay did). Rejected: this is exactly what
  sent the owner settled decisions. It also costs a model call for each new post, it can misjudge,
  and agent-written text can steer it.
- **C. Both A and B.** Rejected for both reasons, and it has the most code.

## "Not now" (on the phone only)

This is the CoS's choice for v1, made under AT D17 (`ownerless`). There is no write endpoint.

- "Not now" on an item stores its `id` on the phone with a time to come back. The default is 3
  hours from now (AT D52). The length is a setting in the app (AT D50).
- While hidden, the item is left out of the list and out of the project's count shown to the
  owner.
- When the time passes, it shows again, if it is still in `needs[]`.
- An id no longer in `needs[]` is dropped from the phone's store at the next refresh.
- A waiting session's next prompt has a new id, so "Not now" on one prompt never hides the next.
- Nothing about "Not now" reaches the Mac. The CoS does not know an item was put off.

## Choices: decided by SHE-1137 D2, and settled here

**Decided by the owner as SHE-1137 D2** (proposed here as P1 and P2: architectural, and departing
from AT decisions under AT D40). D2 amends AT D36, AT D37 item 2 and AT D39.

- **P1. One app listener serves every app endpoint (reads, the thread, sends), with the app key
  as the app's only credential.** It amends AT D37 item 2 ("the native app will carry the same
  credential" as the viewer), and the "send-only" wording of AT D36 item 1 and AT D39. The
  listener stays the only sender, accepts only the app, and keeps every D36 and D39 check. It did
  not lift AT D37 item 3; AT D61 later did. The fallback it replaced is under
  [The app listener](#the-app-listener).
- **P2. Replies are read on the app listener, not on the viewer.** This is a consequence of P1,
  listed apart because SHE-1137 asks for it apart. It amends the same decisions as P1.

**Settled here** (within the decisions already made, and reviewed by security run 1289):

- **Replay:** signed requests (HMAC-SHA256, a 60-second window, a 120-second nonce cache), and
  signed responses. This is within AT D39's "its own credential".
- **Sealed bodies:** ChaCha20-Poly1305 under a key derived from the app key with HKDF, with the
  `cryptography` package as a new dependency on the Mac (F2335, the deck manager's decision on the
  security review).
- **A failed bind fails closed** and is shown to the owner (F2335).
- **The app key** is stored in the Mac's login keychain, not as a hash, because signatures need
  the key (within SHE-1138's "hash or keychain").
- **The listener's process:** a separate uvicorn process from this repository, started by
  `run_viewer.sh` (AT P13's proposal, taken up by AT D36 and D39).
- **Plain HTTP over the tailnet**, with an ATS exception for `ts.net` only (AT D34). HTTPS stays
  the owner's choice and is not needed here.
- **Permission prompts** come from `claude agents --json` (open point 2).
- **lcs items are matched to projects** through hive runs' issues ([lcs items to projects](#lcs-items-to-hive-projects)).
- **"Not now"** is phone-only (the CoS's v1 choice under AT D17).

**SHE-1137 Q1, answered by D1:** the structured option. CoS tells (SHE-1127 D2), lcs items whose
decider is the owner, and sessions waiting on a prompt, with owner rooms as news only. It follows
the owner's direction of 2026-11-26.

## Notes for SHE-1138 (Mac side)

- **Hive changes:**
  - Required, built in SHE-1138: the list of projects with a recorded CoS, with JSON.
  - Required, built by the daemon team: SHE-1127 D2's `hive cos tell` and the sender column, which
    `hive cos thread --json`'s `from` reads. SHE-1138 does not build it, but its CoS-tell items
    wait for it.
  - None for permission prompts, and no mark on `hive post`.
- **`hive cos send` prints a line, not JSON:** `phone message #15 stored for deck's CoS`. The
  listener takes the id from it with an anchored pattern (`^phone message #([0-9]+) stored for `).
  A line that does not match is a 502. Adding `--json` to `hive cos send` is optional, and not
  needed by this contract.
- **lcs is read through its GraphQL API**, never by parsing the CLI's text, and no `--json` is
  asked of the CLI (LCS D25, F2131). See [lcs through its GraphQL API](#lcs-through-its-graphql-api).
- **`hive room --json`** gives `time` to the minute, in `YYYY-MM-DD HH:MM` (UTC). Normalize it to
  RFC 3339.
- **The build cache** (15 seconds) and the rate limits are in memory. A restart clears them.
- **The trusted-host check:** the listener's own app does not use the viewer's trusted-host list.
  The address pin replaces it.
- **A new dependency:** `cryptography` (HKDF and ChaCha20-Poly1305), in the backend's manifest and
  lock file. It is scanned (osv-scanner) like any new dependency (F2335).
- **Configuration:** `VIEWER_PHONE_BIND`, `VIEWER_PHONE_BIND6`, `VIEWER_PHONE_PEER`,
  `VIEWER_PHONE_PEER6` and `VIEWER_PHONE_PORT` in `.env` (gitignored), with `.env.example`
  showing the names only, never real addresses.
- **No sandbox rule keeps workers off the port (SHE-1145 D1):** neither Claude Code's
  `allowLocalBinding` nor macOS Seatbelt can express "loopback only", so there is no follow-up for
  the daemon team. A program holding the port is met on the app's side: the app refuses every
  response not sealed and signed with its own key. A squatter can still hold the port, which is a
  denial of service the app shows, not prevents.
- **Tests:**
  - the peer, `Origin` and signature checks in that order;
  - a stale time and a reused nonce;
  - response signatures, and which responses are signed and sealed (M2);
  - seals: round trip; a body moved to another
    request (wrong associated data) is refused; padding to 256 bytes;
  - after the listener starts, a second bind on each of its two addresses, with and without
    `SO_REUSEADDR` and `SO_REUSEPORT`, fails (S2);
  - a held port: the listener exits after its retries, `just health` fails and names what holds
    the port, a notification is sent, and the front and the backend keep running (fail closed, AT D38);
  - a stale state file: kill the listener with SIGKILL, then `just health` fails, even with
    another process listening on the port (N1);
  - unpinned peers closed at accept: 16 silent local connections leave the phone's request
    answered, and a silent connection is closed after 5 seconds (N2);
  - the configuration checks: a pin equal to a bind address, or outside Tailscale's ranges, is
    refused (M1);
  - `just phone-key` refuses without a terminal, and under `CLAUDECODE` or `HIVE_RUN_ID` (S5);
  - the listener's signing and sealing code against the test vector and the sealed-envelope
    vector above (`backend/tests/test_phone_vector.py` already checks the vectors themselves);
  - the lcs key absent from subprocesses' environment; `warnings[]` and `detail` fixed sentences;
    no lcs call to a non-HTTPS address (S4);
  - 413, 415 and 422 bodies;
  - each source failing alone (a warning, not a 502);
  - a tell on the list until a settle row names it, whatever the owner wrote; replies and settle
    rows never on the list; an owner-room post never on the list;
  - `unknown_project` reaching no command.
- **`README.md`'s "HTTP API"** lists the listener's three routes and its rules under "The iPhone
  app's listener", and links here for the contract.

## Notes for SHE-1139 (the app)

- **Settings:** the host (e.g. `example-mac.tailnet.ts.net`), the port (default 41732) and the
  app key. Only the key is secret, and it lives in the keychain.
- **Both address families:** the listener serves the Mac's IPv4 and IPv6 tailnet addresses, so
  URLSession may use either.
- **Signing and sealing:** with CryptoKit:
  - `HKDF<SHA256>` derives the signing and sealing keys from the app key;
  - `HMAC<SHA256>` and `SHA256` sign;
  - `ChaChaPoly` seals and opens (its `combined` form is the envelope's layout).

  The app checks every response's signature and opens its seal before it reads anything from it.
- **An answer it cannot check:** follow [What the app does with an answer it cannot check](#signed-and-sealed-messages).
  Show the warning, take no header, never resend by itself, and read the thread first after a
  send.
- **Fixtures:** until SHE-1138 is live, use this file's example plaintexts as fixtures. The
  signature code is tested against the [test vector](#signed-and-sealed-messages), and the seal
  code against the sealed-envelope vector: seal the request plaintext to the exact body, and open
  the response body to its plaintext.
- **AT D53:**
  - A project with `needs == 0` is one line, built on the phone from its fields. For example:
    `meadow: 2 runs working, nothing for you`, or `meadow: nothing running, nothing for you`.
  - A project with `needs > 0` gets a card, with its report line and its items.
- **Messaging:** the "write to the CoS" action appears only where `messageable` is true.
- **Errors** (from checked answers only):
  - `time_skew`: tell the owner the phone's clock is off.
  - `signature_invalid`: tell the owner to check the app key.
  - A 403 (`peer_refused`, `origin_refused`) is never signed, so it is an unchecked answer: tell
    the owner that the Mac refused this device, or that another program may hold the port.
- **lcs items:** show `filed_by` as "filed by <name> (not checked)", mark the item as one any
  agent could file, and offer no action on it ([lcs items are not authenticated](#lcs-items-are-not-authenticated)).
- **Plain text everywhere:** no links, Markdown or HTML from any field.
