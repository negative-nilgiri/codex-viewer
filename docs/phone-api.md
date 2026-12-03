# The iPhone app's API on the work Mac (SHE-1137)

Version: **v0.7**: the app reaches the Mac through a public relay (SHE-1268; decisions SHE-1268 D1
and F2954)

## Changelog

- **v0.7** (2026-12-02): the app reaches the work Mac through a public WebSocket relay instead of
  the tailnet (AT D75; SHE-1268's design, decided by SHE-1268 D1 and F2954). **The signed and
  sealed message does not change:** the routes, the plaintexts, the request string, the
  associated data, the response string and both v0.5 vectors carry over as they are. What the app
  sees:
  - **Framing:** each request travels as one WebSocket text frame to the relay, and each response
    as one frame back, matched to its request by the nonce ([Framing](#framing)). The values of
    v0.6's three `X-Phone-*` headers become the frame's `time`, `nonce` and `signature` fields. A
    framing vector, built from v0.5's sealed-envelope vector, is added, and
    `backend/tests/test_phone_vector.py` checks it.
  - **Pairing:** one QR code holds the relay's URL and the app key, and nothing else. The relay
    session id and the phone token are derived from the app key with HKDF (O2 B), with vector
    rows ([Pairing](#pairing)).
  - **Size:** the response envelope cap drops from 6 MiB to 1,048,439 bytes, so that a response
    frame fits the relay's 1 MiB (O1 A). A thread pages through `truncated`; an overview over
    the cap is a 502.
  - **Removed error codes:** 403 `peer_refused`, 403 `origin_refused`, 415 `not_json` and 503
    `not_configured`. Nothing can produce them any more: every answer is signed and sealed.
  - **The relay's 401** means that the Mac is not on the relay: the app retries with
    `min(8, 2^n)`-second waits, in the foreground only. Only a 4000 close on the current socket
    means "paired elsewhere" ([What the app does with the link](#what-the-app-does-with-the-link)).
  - **A replay across a listener restart** is refused too: the listener refuses a request whose
    `time` is earlier than its own start, with `nonce_reused`
    ([Signed and sealed messages](#signed-and-sealed-messages)).
  - **After a send,** only a checked 201 is believed. Every other answer, checked or not, is an
    unknown outcome: the app reads the thread before it offers "send again" (F2954).
  - **The Mac side:** the listener listens on no port; it dials out to the relay (O7 A: the
    tailnet mode goes). The address pin, the binds, the `Origin` and `Content-Type` checks, the
    h11 subclass, the `lsof` checks, plain HTTP and the app's ATS exception for `ts.net` go with
    it.
  - The threat model is rewritten for the relay. New: an [open point for a later
    version](#open-points-for-a-later-version), binding the request's signature into the response
    string.
  - The thread example shows `answers` and `settles` on every row, with a settle row.
- **v0.6** (2026-11-27): what building the Mac side settled (SHE-1138). **No route or field
  changes. Two changes the app sees:** the new error code `internal_error`, and the settle rule
  for CoS tells. Nothing changes in what the app sends.
  - A listener bug answers a sealed and signed 500 `internal_error`, never an unsigned page.
  - A CoS tell stays on the owner's list until a later row of its thread settles it
    (`hive cop settle`, SHE-1142, F2342), no longer until the owner next writes. A settle row is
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
  holds CoS tells (`hive cop tell`), lcs items whose decider is the owner, and sessions waiting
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

**v0.7's relay transport** is built by SHE-1277 on the Mac, SHE-1275 for the relay, and SHE-1267
in the app (SHE-1268 is their parent). Until SHE-1277 lands, the listener in this repository still
serves v0.6 over the tailnet, and `README.md`, `AGENTS.md` and `docs/REPOSITORY_MAP.md` describe
that; SHE-1277 updates them with the code.

All examples are made up: project names, run numbers, ids, texts, times and the relay's host name
`relay.example.net`. No real address, key or path appears in this file, and none may be added.

**Words.**
- **Project:** a hive project, the name that `hive projects`, the owner rooms and
  `hive cop send <project>` use, for example `deck`.
- **The app listener:** the process on the work Mac that answers the app (see Access). Since
  v0.7 it listens on no port: it dials out to the relay.
- **The relay:** the public WebSocket server that carries frames between the app and the
  listener (AT D75). It is a copy of Marchu's relay, deployed from agent_orchestration's
  `phone-relay/` folder. It keeps everything in memory, holds no key, and reads no body.
- **The app key:** the app's credential (see The app key).
- **Session id, phone token:** derived from the app key ([Pairing](#pairing)). The session id
  names the pair on the relay; the phone token lets the app join it.
- **The Mac secret:** the credential the listener shows the relay to open a session. Only the
  listener and the relay use it; the app never sees it.
- **Item:** one entry in the owner's list.
- **CoS tell:** a message from a project's CoS to the owner that answers nothing, stored with
  `hive cop tell <project>` in the same phone conversation (SHE-1127 D2). It is how a CoS brings
  something to the owner.

**Depends on SHE-1127 D2.** `hive cop tell`, and the sender column it adds to the phone
conversation, are built by the daemon team and are not in hive yet. Until they are installed, the
owner's list has no `cos` items and the thread has no tells. Nothing else in this contract waits
for them.

## Contents

1. [Map: SHE-1137's coverage items to sections](#map-she-1137s-coverage-items-to-sections)
2. [Access](#access): the app listener, the relay, framing, the app key, pairing, signed and
   sealed messages, where replies are read, which process runs the listener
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
13. [Open points for a later version](#open-points-for-a-later-version)
14. [Notes for the Mac side (SHE-1138, SHE-1277)](#notes-for-the-mac-side-she-1138-she-1277)
15. [Notes for the app (SHE-1139, SHE-1267)](#notes-for-the-app-she-1139-she-1267)

## Map: SHE-1137's coverage items to sections

| SHE-1137 "What it covers" | Where |
|---|---|
| Overview: the projects, each with its manager's latest report line and what is running | [GET /phone/v1/overview](#get-phonev1overview), `projects[]`; [sources](#where-each-part-of-the-overview-comes-from) |
| Overview: what waits on the owner, listed first | `needs[]` in the same response |
| Overview: a project with nothing for the owner takes one line (AT D53) | `projects[].needs == 0`; [Notes for the app](#notes-for-the-app-she-1139-she-1267) |
| The owner's list: what needs the owner; news kept apart (SHE-1127 D1, as amended by D2) | `needs[]` and its `kind`; [Q1](#she-1137-q1-where-what-needs-the-owner-comes-from-answered-by-d1); [CoS tells](#cos-tells-on-the-owners-list); [open point 2](#sessions-waiting-on-a-permission-prompt-open-point-2-settled) |
| "Not now" only on the phone, 3 hours by default (AT D50, D52), no write endpoint | ["Not now"](#not-now-on-the-phone-only) |
| Conversation: send to a project's CoS with `hive cop send`, never typed into a pane (AT D36) | [POST /phone/v1/send](#post-phonev1send) |
| Conversation: read the thread as `hive cop thread` gives it (replies and CoS tells) | [POST /phone/v1/thread](#post-phonev1thread) |
| Conversation: which projects can be messaged | `projects[].messageable`; [sources](#where-each-part-of-the-overview-comes-from) |
| Access: the listener binds the tailnet address, and accepts only the app's IP, its credential and no `Origin` (AT D36, D39) | Replaced in v0.7 by the relay (AT D75): [The app listener](#the-app-listener); [The relay](#the-relay) |
| Access: how reads are reached (plain HTTP, ATS exception for `ts.net`, HTTPS left to the owner) | Replaced in v0.7 by the relay's `wss`: [Framing](#framing) |
| Access: the credential, one or two (AT D37 vs D39) | [The app key](#the-app-key); [Pairing](#pairing); [choice P1](#choices-decided-by-she-1137-d2-and-settled-here) |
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

- **Where it is (v0.7, AT D75):** on the work Mac, with no listening port. It dials out to the
  relay, opens the pair's session there, and answers the request frames the relay forwards
  ([The relay](#the-relay)). v0.6's tailnet bind, its address pin and its `Origin` check are gone
  (SHE-1268 D1, O7 A): there is no port for anyone to reach or take.
- **What it accepts:** a request frame is served only when it is signed with the app key
  ([Signed and sealed messages](#signed-and-sealed-messages)). Otherwise 401.
- **What it serves:** only the three routes below, under `/phone/v1/`. The viewer's routes
  (transcripts, documents, annotations, `/api/deck/*`) are not served there. Every other target
  answers 404 once the signature has passed, and 401 before that.

Why P1 rather than sends on the listener and reads on the viewer:

- The new reads gather every project's owner room, every lcs item for the owner, and the phone
  conversation. A worker today reads only its own project's owner room.
- On the viewer, any local process could read them: it has no credential (AT D61 shelved
  SHE-1100's token).
- On the listener, only a holder of the app key gets an answer it can open, for reads as well as
  sends, whatever becomes of the viewer.
- The app needs one way in and one credential.

What P1 does **not** change: phone text reaches the CoS's transcript through `hive cop inbox`,
and the viewer serves that transcript to any local process (F2093). AT D37 item 3 had SHE-1100
land before any phone text flowed; AT D61 lifted it and shelved SHE-1100, so this stays open, a
risk the owner accepts.

**The fallback, not taken (D2 accepted P1):** the same endpoints would have moved under the
viewer's `/api/phone/v1/`, reached through `tailscale serve`. The app would then have carried two
credentials: the viewer's token for reads (AT D37) and the app key for sends. **The cost:** these
routes gather every project's report line, every lcs item for the owner and every thread, and
behind the viewer their only guard would have been SHE-1100's token, which a worker could then
steal (SHE-1100's blocker B1). SHE-1100 is now shelved (AT D61), so the viewer has no guard at all.

### The relay

The app and the listener never connect to each other. Each opens a WebSocket to the relay, and
the relay forwards every text frame from one side to the other, unchanged. Line numbers below are
from Marchu's relay (`relay/src/` at cc1273c, as SHE-1268's design read it), which the deployed
copy keeps unchanged apart from its variables' names.

- **The relay URL:** `wss://` and a host name, with an optional `:port`, and nothing after it,
  e.g. `wss://relay.example.net`. It comes from the pairing QR code ([Pairing](#pairing)). The
  app accepts only `wss://`: the relay has a public name with a real certificate, so no ATS
  exception is needed.
- **The Mac** connects to `<relay URL>/v1/mac` with `Authorization: Bearer <the Mac secret>`. Its
  first frame is `{"type":"open","session":"<session id>","phone_token":"<phone token>"}`, and
  the relay answers `{"type":"opened","session":"<session id>"}` (`conn.rs:144-157`). A Mac that
  reopens a session the relay does not know creates it, with the token it presents
  (`sessions.rs:120-130`).
- **The app** connects to `<relay URL>/v1/phone?session=<session id>`, with `session` given once
  and nothing else in the query, and with `Authorization: Bearer <phone token>`
  (`conn.rs:69-104`).
  - The relay answers **HTTP 401** to the upgrade when no Mac holds that session, when the token
    does not match, or when the query or header is malformed. It gives the same 401 for each, on
    purpose (`conn.rs:76-96`).
  - The relay keeps sessions in memory only, and a session ends when its Mac leaves
    (`sessions.rs:193-208`). So while the Mac is away (asleep, its listener restarting, the
    relay restarted), the app gets 401. Once the Mac reopens the same session id with the same
    token, the app's next try gets in: nothing has to be scanned again (F2939).
  - The relay answers **HTTP 429** to a client address with 20 requests or WebSockets already
    open, or past a burst of 20 requests at 5 a second on `/v1/*` (`limits.rs:17-21`,
    `:73-95`, `:135-153`).
- **Relay notices,** sent by the relay itself: `{"type":"relay","mac":"connected"}` when both
  sides are there, and `{"type":"relay","mac":"closed"}` when the Mac leaves (`sessions.rs:138-154`,
  `:200-212`). They are hints, not answers from the Mac: anyone running the relay can fake them.
  Neither side ever sends a frame whose `type` is `relay`: the relay drops every JSON object
  that has one (`pump.rs:61`, `:117-135`).
- **Close codes the app can receive:**
  - 1000 `session ended`: the Mac left, or the session ended as the app joined
    (`sessions.rs:201`, `conn.rs:166`);
  - 4000 `replaced`: another phone joined this session, or the Mac reopened it with another
    token (`sessions.rs:131-135`, `:156`). The relay also sends 4000 to the app's own older
    socket when the app reconnects while it is still open (`sessions.rs:156`);
  - 4001 `too slow`: 64 frames waited for the app's socket (`sessions.rs:18`, `:168-180`).
- **Keep-alive:** the relay pings each side every 20 seconds and closes a side from which it
  read nothing, a pong included, for 30 seconds. It gives each frame 10 seconds to be written
  (`pump.rs:18-22`).
- **Frame size:** at most 1 MiB (1,048,576 bytes) per frame and per message, both ways. A side
  that sends a larger one is closed (`conn.rs:25`, `:133-135`). The response envelope cap keeps
  every response frame under it ([Common rules](#common-rules-for-every-endpoint), "Size").
- **What the relay sees:** the frames' fields outside the seal (method, target, time, nonce,
  status, signature), the sealed sizes, and the timing. Never a plaintext (SHE-1268 D1, O8 A).

#### What the app does with the link

- **Only in the foreground.** The app connects, and retries, only while it is in the
  foreground, never in the background. It connects again when it returns to the foreground.
- **A 401 to the upgrade** means "the Mac is not on the relay", never "pair again". The app
  retries with growing waits of `min(8, 2^n)` seconds, where n is the number of retries in a row
  before this one: 1, 2, 4, 8, 8, … seconds. n goes back to 0 once the relay accepts a
  connection.
  While it keeps getting 401, it shows: "The Mac is not reachable through the relay. If you
  paired again, scan the new code."
  - **An old phone after a re-pairing** never gets a 4000: the new key gives a new session id, so
    the old phone's session no longer exists, and it loops on 401 with this sentence (F2971). Its
    owner removes it. A phone holding a wrong key looks the same: 401 on every try.
- **A socket that ends** with 1000, with 4001, or without a close frame (the network, or the
  relay's 30-second read deadline), a 429 to the upgrade, and a connection that fails before the
  upgrade: the app reconnects with the same waits, without the sentence above. After a 1000 the
  next tries get 401 until the Mac is back.
- **A 4000 on the current socket** (the one the app opened last) means "paired elsewhere":
  another device holding the same key, or a holder of the phone token or the Mac secret, took
  the session. The app stops retrying and asks the owner to pair again: a new key on the Mac
  (`just phone-key`), then a scan of its code. Scanning the same code again changes nothing, since
  the token derives from the key: it only takes the session back until the other holder retakes
  it. **A 4000 on a socket the app has already left** comes from its own reconnect, and is
  ignored.
- **A checked 401 `nonce_reused` to an overview or thread read** means that the request's
  `time` is earlier than the listener's start: the listener has just restarted, and the phone's
  clock lags the Mac's ([Signed and sealed messages](#signed-and-sealed-messages)). The app
  retries the read as a new request (a new nonce and a new `time`), with the waits above, until
  one is answered or 60 seconds have passed since the first refusal: by then the phone's clock
  has passed the Mac's start, since a larger lag would have been `time_skew`. Meanwhile the owner
  sees the last data the app had, with "The Mac has just restarted: retrying." A read still
  refused after 60 seconds is shown as the error it is, and the next refresh or poll tries again.
  A `nonce_reused` to a send is not retried: see "After a send".
- **Requests in flight** count as unanswered when their socket closes, when the relay sends
  `{"type":"relay","mac":"closed"}`, or when the app's own timeout passes. That timeout is the
  app's choice. What follows for a send is in [POST /phone/v1/send](#post-phonev1send), "After a
  send".

### Framing

All frames are WebSocket text frames, each holding one JSON object in UTF-8.

| Direction | Frame |
|---|---|
| app → Mac | `{"type":"request","method":"GET"\|"POST","target":"/phone/v1/…","time":"<time>","nonce":"<nonce>","signature":"<signature>","body":"<the envelope, or \"\" for the GET>"}` |
| Mac → app | `{"type":"response","nonce":"<the request's nonce>","status":<integer>,"signature":"<signature>","body":"<the envelope>"}` |

- **The fields:**
  - `method`, `target`: the request's method and its target, e.g. `POST` and `/phone/v1/send`.
  - `time`, `nonce`, `signature`: strings, defined in
    [Signed and sealed messages](#signed-and-sealed-messages). They hold exactly what v0.6's
    headers `X-Phone-Time`, `X-Phone-Nonce` and `X-Phone-Signature` held.
  - `body`: the sealed envelope as a JSON string, or `""` for the GET.
  - `status`: the response's status, an integer, e.g. `201`.
- **The bytes that are hashed and signed** are the UTF-8 bytes of the decoded `body` string.
  - The envelope is ASCII. JSON escapes only its four `"`, and decoding gives the exact bytes
    back.
  - `time` is a string, so it is byte for byte the time line of the request string.
  - The frames' field order and spacing are not signed. Each side writes compact JSON in the
    order above, and parses what it receives as JSON.
- **Request ids:** the nonce is the request's id, and no other id is added.
  - The nonce is already unique per request, retries included.
  - It is already bound into the response's associated data and signature.
  - The app ignores a response whose nonce it has no request in flight for. It takes the first
    checked response for a nonce, and ignores every later one. An unchecked response counts as
    unchecked and does not close the nonce: a checked one may still follow, until the request
    counts as unanswered.
  - Responses may arrive in any order, so the overview and a thread poll can be in flight at once.
- **Unknown fields and types:** both sides ignore a field they do not know in a frame of a known
  type, and ignore a frame of a type they do not know, with a log line. Both sides ignore binary
  frames too: the relay forwards them (`pump.rs:62`), and the contract uses none. The app's known
  types are `response` and `relay`; the Mac's are `request`, `opened` and `relay`.
- **Frames the Mac cannot answer:** a frame that is not JSON, not a JSON object, or a request
  whose `nonce` is not well formed (22 characters, the base64url spelling of 16 bytes) is
  dropped, with a log line at most once a minute. There is no nonce to answer it
  with. Any other field missing or malformed gets the signed and sealed 401
  `signature_missing`.
- **No unsigned answer:** v0.6's unsigned 503 `not_configured` cannot happen. Without the app
  key, the listener cannot derive the session id and the phone token, so it does not dial the
  relay: its state file says `not serving` with why, and the app gets the relay's 401 ("the Mac
  is not on the relay"). A response frame whose `signature` is missing or not a string is an
  answer the app cannot check.
- **No answer:** see [What the app does with the link](#what-the-app-does-with-the-link).
- **The path stays `/phone/v1/`.** The signed and sealed message is unchanged; only its carrier
  changes ([Common rules](#common-rules-for-every-endpoint), "Versioning").

### The app key

- **One credential: the app key**, used for every endpoint (part of P1; it amends AT D37's "the
  native app will carry the same credential" as the viewer). The app never uses the viewer,
  which has no credential (AT D61).
- **What it is:** 32 random bytes, written as base64url without padding (43 characters). Example
  of the shape only, obviously fake: `EXAMPLE-KEY-NOT-REAL-xxxxxxxxxxxxxxxxxxxxx`.
- **Four values come from it**, derived on both sides with HKDF-SHA256 (RFC 5869), with the app
  key's 32 bytes as input and an empty salt:

  | Value | `info` | Output | Written as |
  |---|---|---|---|
  | **Signing key** | `phone-api v1 sign` | 32 bytes | (never sent) |
  | **Sealing key** | `phone-api v1 seal` | 32 bytes | (never sent) |
  | **Phone token** | `phone-api v1 relay token` | 32 bytes | base64url without padding: 43 characters |
  | **Session id** | `phone-api v1 relay session` | 16 bytes | Crockford base32: 26 characters (see [Pairing](#pairing)) |

  The app key itself is used for nothing else. On the Mac, HKDF comes from the `cryptography`
  package; on iOS, from CryptoKit's `HKDF<SHA256>`.
- **Created on the Mac** by `just phone-key`. The owner runs it **in a plain terminal, never
  through an agent**: not through Claude Code's `!`, and not in a pane an agent reads. A key
  printed into a transcript is readable by workers through the viewer (F2093, security review S5;
  AT D61 leaves the viewer open).
  - The command refuses to run when its output is not a terminal, or when it runs inside Claude
    Code (`CLAUDECODE` set) or inside a hive run (`HIVE_RUN_ID` set, the variable hive identifies
    a run by).
  - It shows the key once, as text and as the pairing QR code ([Pairing](#pairing)) in the
    terminal.
  - It stores the key in the owner's login keychain, as a generic password: service
    `sessions-viewer.phone-app`. The listener reads it from there when it starts.
  - It never writes the key to a file, a log, lcs or a room.
  - After the owner confirms they copied the key, it clears the screen and the terminal's
    scrollback. Inside tmux (`TMUX` set) it also runs `tmux clear-history` on its own pane. The key
    then stays out of anything that reads the pane later, such as the Signal relay's capture of
    the last lines of a Claude pane (security review N4).
  - The guards cover Claude Code and hive runs. Under another harness the owner uses (Codex, omp,
    agy), only the terminal check applies, and whether those give a command a pseudo-terminal is
    not checked. So the rule stays: a plain terminal, never through an agent.
- **Why the keychain and not a hash:** checking a signature and opening a seal need the key
  itself. SHE-1138 allows "a hash or the keychain", and this contract takes the keychain.
- **On the phone:** the owner scans the pairing QR code with the app's own scanner. The app keeps
  the key and the relay URL in the iOS keychain (`kSecAttrAccessibleWhenUnlockedThisDeviceOnly`),
  never in `UserDefaults`, a file, a log or a screenshot.
- **Rotating or revoking it:** run the command again. It replaces the keychain item, and the
  listener must be restarted to pick up the new key (that restart needs the owner's ask, AT D38).
  The new key gives a new session id and phone token, so the old key reaches nothing: a phone
  holding it gets the relay's 401 on every try. If the phone is lost, or someone else holds the
  phone token: make a new key. Scanning the same code again changes nothing, since the token
  derives from the key.

### Pairing

**Decided (SHE-1268 D1, O2 B; F2954, with the app team agreeing):** the session id and the phone
token are derived from the app key, so one secret on each side pairs the app with the Mac, and
the key and the token can never disagree. Nothing beyond the key and the relay URL is stored, and
a new key pairs again in one step.

- **The QR code** holds exactly two fields, the relay URL and the app key, as compact JSON:

  ```json
  {"relay":"wss://relay.example.net","key":"EXAMPLE-KEY-NOT-REAL-xxxxxxxxxxxxxxxxxxxxx"}
  ```

  - `just phone-key` draws it in a plain terminal, under every rule the key already has
    ([The app key](#the-app-key)). The relay URL is the listener's `VIEWER_PHONE_RELAY`.
  - The app accepts a code only when it is a JSON object with exactly these two string fields,
    `relay` a relay URL as defined in [The relay](#the-relay) and `key` 43 base64url characters
    that decode to 32 bytes. Otherwise it says that this is not a pairing code, and keeps what it
    had.
  - **No URL scheme:** the app reads the code with its own scanner. A link such as Marchu's
    `marchu://join` could be pushed by any web page, and point the app at another relay.
- **The phone token** is the HKDF output for `phone-api v1 relay token`, 32 bytes, written as
  base64url without padding: 43 characters, the shape the relay accepts (`conn.rs:198-204`).
- **The session id** is the HKDF output for `phone-api v1 relay session`, 16 bytes, written in
  Crockford's base32 as a canonical ULID, the shape the relay accepts (`conn.rs:190-196`):
  - read the 16 bytes as one unsigned 128-bit integer, big-endian;
  - write it in base 32 with exactly 26 digits, most significant first, left-padded with `0`;
  - the digits are `0123456789ABCDEFGHJKMNPQRSTVWXYZ`, upper case (no `I`, `L`, `O` or `U`).

  26 digits hold 130 bits, so the first digit holds only the top 3 bits and is always `0` to
  `7`. The test vector below has the values for its key.
  - **The relay does not check the packing:** it checks only the length and the alphabet
    (`conn.rs:190-196`). A session id packed another way is accepted, names a session no Mac
    holds, and leaves the app looping on 401 (F2970). The test vector's session id row is the
    app's only guard.
- **The session id is not a secret:** it travels in the app's URL query, and the relay logs it.
  The phone token is: it is sent only in the `Authorization` header, over TLS, and the relay
  keeps only its SHA-256 (`conn.rs:182-188`).

### Signed and sealed messages

**Decided (F2335, after security review B1): every request and response body is sealed with the
sealing key, and every request and response is signed with the signing key. The listener refuses
a replayed request.** The app key never crosses the network.

Why both:

- Everything the app and the Mac exchange passes through the relay, run on a server outside the
  owner's Macs, and through the proxy in front of it. Whoever runs either sees every frame.
- **Sealing** keeps what they see meaningless: no message text, no project name, no item. The
  project name is inside the sealed body, never in the target.
- **Signing** means a captured request holds no reusable secret. A replay is refused anyway: by
  the nonce cache and the time window.
- **Signed and sealed responses** stop the relay from showing the owner made-up items or a
  made-up CoS reply. A forged "approve this at the Mac" reply would otherwise be an easy trick.

**Request fields** (all required in every request frame):

| Field | Value |
|---|---|
| `time` | Unix time in whole seconds, from the phone's clock, as a string of decimal digits, e.g. `"1795713600"` |
| `nonce` | 16 random bytes, base64url without padding (22 characters), new for every request, retries included |
| `signature` | base64url without padding of HMAC-SHA256(signing key, request string) |

**The request string** is these five lines, joined by `\n` (no trailing newline):

```text
<method>
<target>
<time>
<nonce>
<lowercase hex SHA-256 of the body bytes as sent (the sealed envelope); of the empty string for the GET>
```

**The target** is the frame's `target` string, byte for byte: the app signs the string it sends,
and the Mac the string it receives. The three targets in this contract have no query and use
only ASCII letters and `/`.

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
  gets none. The sealed size then tells the relay only roughly how long a text is.
- **Associated data** ties each body to its own exchange, so a sealed body cannot be moved to
  another request or response. It is the exact string below, joined by `\n`:
  - for a request: `request`, then the method, the target, the time and the nonce, each on its
    own line;
  - for a response: `response`, then the status and the request's nonce, each on its own line.
- A request body whose seal does not open, or whose plaintext is not the endpoint's JSON, is 400
  `seal_invalid`. The signature has already passed by then, so this means a bug, not an attacker.

**The listener checks**, for each request frame with a well-formed nonce:

- that the other fields are there and well formed, else 401 `signature_missing`;
- that `time` is within 60 seconds of its own clock, else 401 `time_skew`. The body then
  carries `server_time` (RFC 3339 UTC, e.g. `2026-11-26T17:20:05Z`), so the app can say that the
  phone's clock is off;
- the signature, compared in constant time, else 401 `signature_invalid`;
- that the nonce has not been seen in the last 120 seconds, else 401 `nonce_reused`. A nonce is
  recorded only after its signature passed, so unauthenticated requests never fill the cache.
  Nonces are kept in memory for 120 seconds, the 120th included: a request stamped 60 seconds
  ahead then cannot be replayed at the window's other edge. The cache never grows past what that
  window holds;
- that `time` is not earlier than the listener's start, else 401 `nonce_reused`. The start is
  the Mac's Unix time when the process started, rounded up to the whole second, taken before it
  opens the link. The nonce cache begins empty at that start, so this refuses every request
  another process may have accepted: a replay across a restart is refused like any other
  (SHE-1277 builds it).
  - **Why `nonce_reused`:** its meaning, a request that may already have been received and needs
    a new nonce, is exactly what the listener cannot rule out for a request stamped before its
    start. `time_skew` would tell the owner that the phone's clock is off, and
    `signature_invalid` to check the app key, and neither is true. After a send, the app already
    treats a checked `nonce_reused` as an unknown outcome and reads the thread (F2954), so it
    needs no new behaviour.
  - **Its cost:** a genuine request is refused only when the phone's clock lags the Mac's by more
    than the time since the start, or when it comes within the start's first second (the
    rounding). The app's next request succeeds once its clock has passed the
    start, at most 60 seconds later, since a larger lag is `time_skew` anyway;
- for a POST, that its seal opens, else 400 `seal_invalid`.

**Which responses are signed and sealed:** every response, errors included
([Framing](#framing)). A request frame without a well-formed nonce gets no
response at all. The body is sealed as above, and `signature` is base64url without padding of
HMAC-SHA256(signing key, response string). The response string is:

```text
response
<the status, e.g. 200>
<the request's nonce>
<lowercase hex SHA-256 of the response body bytes as sent (the sealed envelope)>
```

**Test vector** (made-up key). It was first computed with Python's standard library, with its HKDF
code checked against RFC 5869's test case 3. `backend/tests/test_phone_vector.py` recomputes every
row of this table and of the sealed-envelope table below with `cryptography`, checks that
package's ChaCha20-Poly1305 against RFC 8439's AEAD test vector (section 2.8.2), and checks the
framing vector below against both.

The vectors were first written for v0.6's headers and carry over unchanged: the rows named
`X-Phone-Time`, `X-Phone-Nonce` and `X-Phone-Signature` are a frame's `time`, `nonce` and
`signature`. The request's method and target are the frame's `method` and `target`.

| Input or output | Value |
|---|---|
| App key (base64url) | `AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8` (the bytes 0 to 31) |
| Signing key (hex) | `5bd74fe236c5e37d1c08b7e0102484a5f2e89859455b2eb50202cf8c6c370a5d` |
| Sealing key (hex) | `35e4100b9b1284b46daf0eb1247dbda988e5aa72401be5e9fa58b9cab054f510` |
| Phone token (base64url) | `8eXqeedLW_0G5U5koV4-ZYdEtOw8KqIToPM533qTEeg` |
| Session id (hex, before base32) | `044fedb141bcf984f11044ae7479903c` |
| Session id (Crockford base32) | `049ZPV2GDWZ62F2424NST7K41W` |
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

**Framing vector:** the sealed-envelope vector above, as v0.7 frames ([Framing](#framing)): compact
JSON, in the field order of the framing table. Neither the order nor the spacing is signed; only
the decoded `body` is. Decoding the two `body` strings gives the bodies of the table above, byte
for byte (their SHA-256 is that table's `08fce8de…` and `b917757e…`), so its signatures check
unchanged.

The request frame:

```json
{"type":"request","method":"POST","target":"/phone/v1/send","time":"1795713660","nonce":"sLGys7S1tre4ubq7vL2-vw","signature":"FN7IBWB9Yrn7dzAtI-d7TxKyiSh0JjsVbZTIcqR4VTs","body":"{\"sealed\":\"wMHCw8TFxsfIycrL9_iCgMhLvjkR3bZarcShPEJNZNo5Z5VqmniLFRZ4a0ohIBdX4Yd_VMdQ_g7z33I_rbeO4su04xIUM7jB8ubfI1ceFMSoR9vTMcaE-rVsAtq4g-aXNob19tKYItgD3zavV5WQQ3kbi444wgf1Ldhub81InKnU5axPvIKLaAqgVoqGPU51m0kRQg01liJrpwAevAhfylnvAht_aRhuM7RxWU8-DbXJthVuxte-WouBemc8hn8H2sRtS9aLswgzGJ2c1jvQg0ObuD0zwIorVZo7M9Liqm7OgvtrJ0xox8pw3YDFEU7s_tPtIUb07PCMdcASYcreOIs4zEubaoRn_z611jt4ZkBSs19xkkfIdmj0KAI1eKT1jsBaq0sXYfVJvrrKOKWGneE4cFndbpRuctNMVcXFfXFJ31L4jeRG4q_kUsJ0EjzoEfWozRHB5qtO8oe4-PbsHEtQl6U0F47VHNp_CwfTHQpHaLwFEWRfOY5IsHLW1KiowxeqWT1Fn6czu4YLXKAN7DFIFH03IcQXEsaDSZHWJwoEajQ4x2hziEhTAHfZcQJ4QAgZwkmFBkkgz_B5nKVFR5bB8w9Z2tjttdaCECGiTIBFEE63vTt_9LL1Kx4KaLs7ZZcm4oX-tz4K7ygkyg9OGFEpejW2Qci0UAFLMZRnmnxcXAe5kjzsmcxLghq1vjKWzUqtD81ZiEbhp2ss\"}"}
```

The response frame:

```json
{"type":"response","nonce":"sLGys7S1tre4ubq7vL2-vw","status":201,"signature":"jQvo3QlajtlT2mNGy71PMNBWEntCc8hW1qgJY9TFwO0","body":"{\"sealed\":\"0NHS09TV1tfY2drbVUySvM6RwIc1T4Sd4jRrjxuAFjxxwcl2W1qPqAzStwEvgLRI27joVIR1La1ColTYIofVNHs9Vtiovj-RG-DGrhzprhi6JbKZKsY1CplK2MtFJfvKLBoRVrKrJABE-at1_k408zzdvk1kmxTRIhat5JiPdfK11D4AJ325UjzcPB8bUamQJn8VDzyD89g91WcTu4YFsynh0OG6r_01dmkooLJzRMrt88WfhO5KCB4LD6MPOAmZQP9hN7wPtgFPc_4Pn8-cC3pPyQtXZg_HpR_TcSTYkAOdwmJes6fxjsrZcuCm6Oe51V9Ir8YCabvlsmttfhZUrLX4fkuIJlZbZNtiWxDfBI6utlg7rNcJcYPV9v8\"}"}
```

| Input or output | Value |
|---|---|
| Request frame: bytes | `918` |
| Request frame: SHA-256 (hex) | `daa8e8a0badbd129fc14c3a014abe56d0dd23438e57ea0fc1cfc2fa5edef45d0` |
| Request frame: decoded `body` bytes | `733` |
| Response frame: bytes | `529` |
| Response frame: SHA-256 (hex) | `afe45433be0d77bbe5193c3b0d4d8dc8d66265e92212b1ad249af7acf28ef8ae` |
| Response frame: decoded `body` bytes | `392` |

**What the app does with an answer it cannot check** (no signature, a wrong signature, or a seal
that does not open):

- It never shows its content, and takes nothing from it: no status beyond "unchecked", and no
  field of the body.
- It shows: "The Mac's answer could not be checked. Something between the phone and the Mac may
  have changed it. Do not send again until the Mac is checked." The owner checks with
  `just health` on the Mac, which says whether the listener is serving.
- After any answer to a send other than a checked 201, it follows
  [After a send](#post-phonev1send): it reads the thread before it offers "send again", and it
  never resends by itself.
- It computes a retry delay only from a checked body (`retry_after` in a 429's sealed error).

**Known limits:**

- **What remains of a replay across a listener restart.** The nonce cache is lost when the
  process restarts, and the start-time check above refuses every request stamped before the new
  start. Two cases remain:
  - a request the phone stamped ahead of the Mac's clock, by more than the time between its
    capture and the restart: its `time` is after the start. The phone's lead is at most 60
    seconds, the window, and is zero when both clocks are set by the network;
  - a request accepted by an old listener after the new one started, if two run at once.
  The relay sees every frame, so in either case a replayed send stores the message a second
  time, and the owner sees it twice in the thread.
- **What the relay learns** (SHE-1268 D1, O8 A): when the app calls the Mac, which of the three
  targets, the status of each answer, the rough size of each body, and the session id. It can
  drop, delay or replay frames, and so deny service. It cannot read, forge, or get a replay
  accepted, apart from the two cases above. Sealing the frame's other fields too would change
  the signed bytes and both vectors, so it is not done (O8).
- **A signed answer does not prove which request it answers** beyond its nonce. The relay can
  send a request of its own under a real nonce, and the signed 401 the Mac answers to it is then
  a valid answer to that nonce ([Attacks and their outcome](#attacks-and-their-outcome)). This is
  why, after a send, only a checked 201 is believed. The fix is an
  [open point for a later version](#open-points-for-a-later-version).

### Where replies are read

**On the app listener** (`POST /phone/v1/thread`), as part of P1. The listener is no longer
send-only.

- The thread holds the owner's own texts as well as the CoS's replies and tells.
- On the viewer, any local process could read them: it has no credential (AT D61).
- On the listener, only a holder of the app key gets an answer it can open: the bodies are
  sealed, and the relay forwards them unread.

### Which process runs the listener

**Decided in this contract (as AT P13 proposed, which AT D36 and D39 took up):** a separate
process, from this repository's backend package. It is not the viewer's backend process. v0.7
replaces its tailnet sockets with a link to the relay (SHE-1268 D1, O7 A); SHE-1277 builds it.

- **The link:**
  - It connects to `VIEWER_PHONE_RELAY` + `/v1/mac` with `Authorization: Bearer <the Mac
    secret>`, sends the `open` frame with the session id and the phone token derived from the app
    key, and waits for `opened` ([The relay](#the-relay)).
  - `VIEWER_PHONE_RELAY` must be a `wss://` URL. `ws://127.0.0.1` is allowed only for tests
    against a local relay.
  - It handles each request frame as its own task, at most 16 at once. A frame past that is
    dropped and logged, so the app sees no answer. One writer sends the response frames.
  - After a drop, it reopens **the same session id with the same token**, with growing waits.
    The app needs no new scan (F2939).
  - It logs every 4000 on its current link: another Mac took the session
    ([Attacks and their outcome](#attacks-and-their-outcome)). Like the app, it ignores a 4000 on
    a socket it has already left, which comes from its own reconnect, so a quick reconnect is
    not reported as another Mac.
  - Before it sends a response frame, it checks the frame's length. A frame over 1 MiB is
    replaced by the 502 `source_failed` of an envelope over the cap, so a field added to the
    frame later cannot make the relay close the Mac.
- **The Mac secret** (decided by the owner, hive #9364, F2937): the listener reads it when it
  starts from `~/.config/phone-relay/mac-secret` (file mode 600, folder mode 700), trimming the
  final newline. `just phone-relay-secret` writes the file from a prompt with no echo, in a plain
  terminal only, with `just phone-key`'s refusal guards. Nothing ever prints it.
- **Its state is shown to the owner:**
  - It writes its state to `VIEWER_PHONE_STATE`, `phone.state` in the viewer's 0700 run folder
    (`VIEWER_RUN_DIR`, `~/.hive/viewer`): `serving` with its PID once `opened` arrives, and
    `not serving` with why while the link is down or never opened (for example: the relay is
    unreachable, it refused the secret, or the app key is missing from the keychain, which
    `just phone-key` fixes). Workers cannot write the PID it records there because hive's sandbox
    denies them writes under `~/.hive`; the mode keeps out other users only, since workers run as
    the owner (F2524). `scripts/run_phone.sh` writes `starting` before it starts the listener.
    **That file is a hint only** (security review N1): a listener killed without warning leaves
    it saying `serving`.
  - `just up` and `just health` pass only when all of these hold:
    - the state file's folder is the owner's, with mode 0700;
    - the PID recorded in the file is alive;
    - that PID is still the listener: its command, read with `ps`, runs
      `session_viewer_backend.phone` (a PID reused after a crash is not);
    - the state file says `serving`.

    Anything else is a failure: they print why and exit non-zero. The viewer itself keeps
    running (AT D38).
  - **Its exit never stops the viewer.** The listener is supervised apart from the front and the
    backend, so a listener that gives up (or crashes) leaves them running.
  - **Every exit that leaves the listener not serving** sends the owner a macOS notification:
    "The phone listener is not serving: run just health". That covers a later crash (security
    review N3) and the viewer's own exit, which stops the listener with it (F2522); a stop the
    owner asks for (`just down`) sends none. The link reconnects by itself, but nothing restarts
    the process on its own: `just health` fails until the owner restarts it.
  - Whether a notification from the background job that `just up` starts shows at all (for
    example when `just up` ran over SSH) is not checked. `just health` failing is the signal to
    rely on.
- **Who starts it:** `scripts/run_viewer.sh`, beside the front and the backend, so `just up`,
  `just down` and `just restart` start and stop it with the viewer.
- **Why a separate process:**
  - The viewer's app (its trusted-host check, its write header, its transcript routes) stays as
    it is.
  - Only the phone routes are reachable through the relay.
  - A fault in one does not take down the other.
- **It must run as the owner, outside any hive run:** `hive projects`, `hive room owner`,
  `hive cop send` and `hive cop thread` refuse every run (`owner_only`,
  `hive/src/application/cos_phone.rs`). The owner's `just up` meets this; a start from an agent's
  turn would not work.
- **It inherits the backend's habits:** subprocesses run with no shell and no stdin, and every
  request value is one argument element (`deck.py`). Each subprocess has a 10-second timeout, and
  its stderr goes to the log only. Subprocesses get an environment without any `LCS_*` variable
  ([lcs through its GraphQL API](#lcs-through-its-graphql-api)).

## Threat model

### Who can reach what

| What | Who can connect | What guards it |
|---|---|---|
| Viewer, Vite on loopback (`VIEWER_PORT`) and backend on loopback (`VIEWER_API_PORT`) | Every local process, sandboxed workers included (F2072, F2093) | Only the trusted-host check, which any local client passes: plain http, no token (AT D61, which shelved SHE-1100). **The app does not use these ports.** |
| Viewer through `tailscale serve --http=80` on the tailnet name | Every device on the owner's tailnet; local processes through loopback | The same as above |
| The relay's `/v1/phone` | Anyone on the internet | The phone token, then the app key's signature on every request; sealed bodies |
| The relay's `/v1/mac` | Anyone on the internet | The Mac secret |
| **App listener** | Nothing connects to it: it listens on no port, and dials out to the relay | What reaches it comes through the relay: see the two rows above |

### What each credential protects

| Credential | Where it lives | What it protects | Who else can read it |
|---|---|---|---|
| **The app key** (and the signing and sealing keys, the phone token and the session id derived from it) | The phone's keychain; the Mac's login keychain; the listener's memory | Every read and send, against anything that is not the app (the relay, whoever holds the phone token or the Mac secret). The confidentiality of every body. The app's trust in the Mac's answers. | Unsandboxed processes running as the owner on the Mac: managers and the CoS (AT P13's known limit). Claude workers are refused the keychain: shown by security review T10 (`security` finds no keychain, and cannot add an item); hive denies the keychain folder to Claude and Codex workers (`hive/src/domain/options.rs`). Codex workers were not tested. |
| **The phone token** (derived from the app key) | Derived on the phone and in the listener; the relay keeps only its SHA-256 | Joining the session as the phone. It gets no further than the signature. | The relay sees it in the `Authorization` header of each phone connection; that the proxy in front of the relay logs that header as `REDACTED` is a check of the first live test. Anyone who reads the app key can derive it. |
| **The Mac secret** | `~/.config/phone-relay/mac-secret` on the work Mac (file 600, folder 700); the listener's memory; the relay's settings | Opening a session as the Mac | Unsandboxed processes running as the owner on the Mac, as for the app key. hive denies workers reading `~/.config/phone-relay` (hive's main at 7565ea9, SHE-1272). |
| **The owner's lcs API key** | The lcs CLI's settings in the owner's config folder; the listener's memory | Full owner access to lcs. The listener uses it only to read lcs items. | Every worker already holds it (F1263; security review T11), so the listener adds no exposure to workers. The listener keeps it out of its subprocesses, its logs, its errors and the app ([lcs through its GraphQL API](#lcs-through-its-graphql-api)). |

### Attacks and their outcome

| Attacker | What it tries | Outcome |
|---|---|---|
| The relay, or anyone between the relay's proxy and the relay | Reads the frames | It sees the fields outside the seal (method, target, time, nonce, status, signature), the rough body sizes and the timing (O8 A). It reads no text, no project and no item: bodies are sealed. |
| The same | Drops, delays or replays frames | A replay is refused: `nonce_reused` (the nonce cache, or a `time` earlier than the listener's start), or `time_skew` past the 60-second window. Two narrow cases remain across a listener restart ([known limits](#signed-and-sealed-messages)). Dropping or delaying is a denial of service the app shows as no answer. **After a send,** it can deliver the signed `nonce_reused` of its replay and drop the real 201; the app treats every answer to a send other than a checked 201 as an unknown outcome and reads the thread first (F2954). |
| The same | Sends a request of its own under a real nonce, before or instead of the app's | The Mac answers it with a signed 401 (`signature_missing`, `time_skew` or `signature_invalid`, all checked before the signature passes). A checked 401 then proves only that the Mac answered that nonce, not that it saw the app's request. If it also forwards the real send, drops its 201 and delivers that 401, the message is stored though the app was told "refused": hence the rule after a send (F2954). It cannot forge an answer or read a body. |
| Whoever holds the phone token | Connects as the phone | It reaches the listener, but no further than the signature. It can replace the phone (the app gets 4000 and asks to pair again; only a new key evicts the holder, since a rescan of the same code gives the same token), and send frames that each cost the Mac one HMAC: the relay limits connections per address, not frames. |
| Whoever holds the Mac secret (the session id is not secret) | Connects as the Mac with the session id | It replaces the Mac (`sessions.rs:131`) and receives sealed requests, which it can neither read nor answer convincingly: its answers fail the app's check. With another token it closes the phone with 4000, and the app asks to pair again: a denial of service only. While the real Mac is also connected, each reconnect closes the other with 4000 in turn; the listener logs every 4000 on its current link. |
| A local worker | Reads `~/.config/phone-relay/mac-secret` | Denied: hive denies workers that folder (hive's main at 7565ea9, SHE-1272). Without that, it would hold the Mac secret (the row above). |
| A local worker | Takes the listener's place on the Mac | There is no port to take. Without the Mac secret, it cannot open the session on the relay. |
| A web page, in Safari on the phone or anywhere | Opens the relay's `/v1/phone` | 401: a browser cannot set `Authorization` on a WebSocket, and a page has no token. |
| Another app on the phone | Connects to the relay | 401: it has no app key, so no token (the iOS keychain is per app) |
| Anyone | Replays a captured request | Refused: `nonce_reused`, or `time_skew`; across a listener restart too, by the start-time check, except two narrow cases ([known limits](#signed-and-sealed-messages)) |
| A worker | Files an lcs proposal or question with the owner as decider | **Not stopped: a known limit.** It shows on the owner's list as an lcs item. See [lcs items are not authenticated](#lcs-items-are-not-authenticated) (security review S3). |
| The owner, by mistake | Runs `just phone-key` or `just phone-relay-secret` through an agent | Refused by the command (S5) |
| A misconfiguration | `VIEWER_PHONE_RELAY` is not `wss://` | The listener refuses to start (`ws://127.0.0.1` only, for tests) |
| The app itself, or a bug | Text over 4000 characters, a body over 32 KiB | 422 `text_invalid` / 413 `too_large`; nothing is stored |
| A manager or the CoS (unsandboxed, the owner's user) | Reads the keychain item or the Mac secret, or runs `hive cop send` itself | Not stopped: out of scope, as in AT P13 and AT D37 |
| A worker | Reads the phone conversation through the viewer (the CoS's transcript) | **Not stopped: a risk AT D61 accepts.** The viewer has no credential (F2093); SHE-1100, which would have closed it, is shelved (F2506) |

The security pass of SHE-1277 runs every row it can, plus the new read endpoints' reach: they
gather every project's owner room and lcs items, so their only door must be the listener.

## Common rules for every endpoint

- **The relay URL:** `wss://<the relay's host>`, from the pairing QR code, e.g.
  `wss://relay.example.net` ([The relay](#the-relay)).
- **Every request** is one request frame ([Framing](#framing)). A POST's `body` is the sealed
  envelope, and the GET's is `""`.
- **Every response** is one response frame, signed and sealed by the rule in
  [Signed and sealed messages](#signed-and-sealed-messages).
- **The JSON in each endpoint section is the plaintext** inside the seal, for requests and
  responses alike. In the frame, every body is `{"sealed":"…"}`.
- **JSON** is UTF-8. The listener serializes it with `ensure_ascii=False`, so a character outside
  ASCII is written as its UTF-8 bytes, not as a `\u` escape.
- **Size** (SHE-1268 D1, O1 A): no response envelope exceeds **1,048,439 bytes** as sent.
  - That is the relay's 1,048,576-byte frame limit minus the 137 bytes a response frame adds
    around its envelope: the fixed fields, the 22-character nonce, the 3-digit status, the
    43-character signature, and a backslash before each of the envelope's 4 quotes. The framing
    vector shows it: its 529-byte response frame holds a 392-byte envelope.
  - A thread over the cap loses messages from its far end (the oldest without `after`, the
    newest with it) and sets `truncated: true`. Computed worst cases for messages of 4000
    characters: 190 messages fit when the text is ASCII, 48 when every character takes 4 bytes,
    and 32 when every character is a control character (escaped to 6 bytes, F2368).
  - Any other answer over the cap is a 502 `source_failed`. The overview has no count cap on its
    items, so no bound on its size can be computed; over the cap it answers 502. Its live size is
    measured in the first live test (SHE-1268's design, section 5), and answers split over
    several frames come only if it does not fit (O1).
  - The app sets its WebSocket receive limit to admit a 1,048,576-byte frame. The relay lets no
    larger frame through.
- **Times** are RFC 3339 UTC to the second, with a `Z` suffix: `2026-11-26T17:20:05Z`. That holds
  for every time inside a body, `server_time` included. Only the frame's `time` is Unix seconds.
  Sources that give minutes (`hive room --json`, `deck list --json`) are normalized, with `:00`
  seconds.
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
| 404 | `not_found`, `unknown_project` | Any other target; a project `hive projects` does not list |
| 409 | `no_cos` | A send to a project with no recorded CoS |
| 413 | `too_large` | A request body (the envelope) over 32 KiB |
| 422 | `text_invalid` | Text blank after trimming, over 4000 characters or 16 KiB, not a string, or extra fields |
| 429 | `rate_limited` | Over a limit below; the sealed `retry_after` gives the seconds to wait |
| 502 | `source_failed` | `hive`, `deck`, `claude` or lcs failed, timed out (10 s), or answered an unexpected shape, for a part the endpoint cannot do without; or an answer over the size cap |
| 500 | `internal_error` | A bug in the listener; its log on the Mac says which (v0.6) |

v0.6's 403 `peer_refused`, 403 `origin_refused` and 415 `not_json` are gone in v0.7: there is no
peer address, no `Origin` header and no `Content-Type` in a frame. The seal check still refuses a
bad body. v0.6's 503 `not_configured` is gone too: a listener without the app key does not dial
the relay ([Framing](#framing)).

- **Rate limits** (per listener, since there is one client), counted only on requests that pass
  the signature check:
  - 60 requests a minute in all;
  - 10 sends a minute.

  Frames dropped before that check are logged at most once a minute. At most 16 requests are
  handled at once ([Which process runs the listener](#which-process-runs-the-listener)).
- **Logging:** the listener logs time, method, target, status and duration. It never logs a
  frame's body, plaintext, text, signature or token, nor the Mac secret.
- **Versioning:** the path carries the major version (`/phone/v1/`). New fields may appear in v1
  plaintexts, and the app ignores fields it does not know. A removed or changed field, or a change
  to the message format, means `/phone/v2/`. v0.7 changes the carrier only: the signed and sealed
  message is unchanged, so the path stays `/phone/v1/`, and both vectors still hold.

## GET /phone/v1/overview

One call fills both the overview and the owner's list, so one refresh costs one fan-out on the
Mac.

**Request:** no query, and an empty `body`.

```json
{"type":"request","method":"GET","target":"/phone/v1/overview","time":"1795713600","nonce":"3hT0yQe9W1aZk7LmNc2v_A","signature":"0b7cQ8m3...","body":""}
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

The project's phone conversation, as `hive cop thread <project> --json` gives it: the owner's
messages, the CoS's replies, and the CoS's tells (SHE-1127 D2). Reading it marks nothing read. The
CoS's own `hive cop inbox` is what marks. It is a POST so that the project's name travels sealed,
never in the path.

**Request:**

```json
{"type":"request","method":"POST","target":"/phone/v1/thread","time":"1795713630","nonce":"Vx8kQ2mN5bT0pL7cR3sA_w","signature":"Zr4Tq1...","body":"{\"sealed\":\"…\"}"}
```

The plaintext inside the seal:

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

- **`messages`:** oldest first, each exactly as `hive cop thread --json` prints it.
  - `id`: numbered across all projects, so ids within one thread have gaps.
  - `from`: `owner` or `cos`, from the sender column that SHE-1127 D2 adds.
  - `answers`: the owner's message id that a reply answers, else `null`. Always present.
  - `settles`: the id of the tell that a settle row settles (`hive cop settle`, SHE-1142), else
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
  - `truncated` is also `true` when messages were dropped to fit the size cap
    ([Common rules](#common-rules-for-every-endpoint), "Size"). Fewer than 200 messages then come
    back, and the app pages on the same way.
- An empty `messages` is a normal answer.

**Errors:** 400 `bad_request` (a bad `after` or an extra field), 400 `seal_invalid`, 404
`unknown_project`, 502 `source_failed`, plus the common ones. Asking for a project without a CoS
is allowed: its thread may hold older messages.

**Limits:** the common rate limits. The app polls an open conversation at most every 10 seconds,
with `after` set to the last id it has.

## POST /phone/v1/send

Stores the owner's message for the project's CoS with `hive cop send <project>`, the text on
stdin. The text is never typed into a pane (AT D36). The daemon then gives the CoS its usual
notice with no text in it.

**Request:**

```json
{"type":"request","method":"POST","target":"/phone/v1/send","time":"1795713660","nonce":"Rk2pW8xYc0Qm4Vb6Ns1t_g","signature":"Hq9Lr2...","body":"{\"sealed\":\"…\"}"}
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
- 409 `no_cos`: the project has no recorded CoS. `hive cop send` would store the message all the
  same, so the listener refuses before calling it.
- 413 `too_large`.
- 422 `text_invalid`: blank, over 4000 characters or 16 KiB, not a string, or other fields
  present.
- 429 `rate_limited`: over 10 sends a minute.
- 502 `source_failed`: `hive cop send` failed. Nothing was stored, or the listener cannot tell.

**After a send** (F2954, decided with the app team): only a checked 201 is believed.

- **Every other answer, checked or not, is an unknown outcome:** a checked 4xx or 5xx, a
  `nonce_reused`, an answer it cannot check, and no answer at all (the socket closed, the relay's
  `{"type":"relay","mac":"closed"}`, or the app's timeout).
  - Why: the relay can send a request of its own under the real nonce and get a signed 401 for
    it, then forward the real send, drop its 201 and deliver that 401. A checked refusal then does
    not prove that the message was not stored
    ([Attacks and their outcome](#attacks-and-their-outcome)).
- **After an unknown outcome,** the app reads the thread to find out:
  - **Where it reads from:** `after` set to the highest id it had in this thread before the send,
    or `after: null` when it had none. While an answer has `truncated: true`, it reads again with
    `after` set to that answer's last id, until `truncated` is `false`.
  - **What it looks for:** a message with `from: "owner"`, an id above that last id, and a `text`
    equal to the text it sent, trimmed as the listener trims it.
  - **Found:** the message was stored; the app shows it as received.
  - **Not found:** the app believes it absent only once its own clock has passed the send's
    `time` plus 60 seconds, the window after which the listener refuses that request as
    `time_skew`, so a delayed copy can no longer be stored. Before that, it waits until then and
    reads again.
  - **A thread read with no answer, or with an answer it cannot check:** the outcome stays
    unknown. The app offers no "send again", and reads again on the next refresh or poll.
  - A checked refusal (`text_invalid`, `no_cos`, `rate_limited`, …) still shows its reason once
    the thread has been read.
- It offers "send again" only when the text is believed absent, and never resends by itself. The
  listener does not deduplicate.
- A retry is a new request, with a new nonce and a new seal.

## Where each part of the overview comes from

All commands run as the owner (see [Which process runs the listener](#which-process-runs-the-listener)).

| Part | Source |
|---|---|
| The project list | `hive projects --json`: a list of objects in hive's order, each with a `project` key. A hive without `--json`, or another shape, is a source failure (502 `source_failed`), never a fallback to the text table. An entry whose name is not a plain name (1 to 64 characters of letters, digits, `.`, `_` and `-`, the first a letter or a digit: `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`) is left out, with one warning in the listener's log and the sentence `A project name hive listed is not a plain name: it is left out.` in the overview's `warnings[]`; the other projects still work. |
| `report` | `hive room owner --project <p> --peek --json` (moves no read mark, so the CoS's wake still fires). Take the newest message whose `from` is `run <n>` and whose text does not start with `hive: `. |
| `running[]` | `deck now --json`: the `mid_turn` entries whose `run.project` is the project. `mid_turn` has no issue: `issue` and `title` come from the `sessions[]` entry with the same `session_id`, `title` falling back to that issue, both `null` when there is none. |
| `messageable` | The list of projects with a recorded CoS (from `hive cop start`). **SHE-1138 adds it to hive**, with a JSON form, for example `hive cop list --json` → `[{"project": "deck"}]`. Session ids are not needed and not returned. |
| `needs[]`, kind `cos` | `hive cop thread <p> --json` for each project with a recorded CoS, read without marking (SHE-1127 D2); see [CoS tells](#cos-tells-on-the-owners-list). |
| `needs[]`, kind `decision` and `question` | lcs's GraphQL API, `designItems` with `filter: {deciderId: <the owner's user id>, status: open}`, every page ([lcs through its GraphQL API](#lcs-through-its-graphql-api)). Proposals become `decision` and questions `question`. |
| `needs[]`, kind `permission` | `claude agents --json`, joined with `deck now --minutes 1440 --json` and `deck list --json` ([open point 2](#sessions-waiting-on-a-permission-prompt-open-point-2-settled)). This `deck now` call is a second one: `running[]` keeps deck's default 15-minute window, because the window also sets `call_state`'s `no_result_since`. |

Owner rooms feed only `report`. They never feed `needs[]`.

### CoS tells on the owner's list

- **What counts:** a message in a project's thread with `from: "cos"`, `answers: null` and no
  `settles` value (a row of `hive cop settle`, SHE-1142, is not a tell).
  Replies (`answers` set) answer the owner, so they are not items. They show in the conversation.
- **How long it stays (v0.6):** a tell is an item until a later row of the same thread settles
  it: a row whose `settles` names the tell's id, written by the CoS with `hive cop settle`
  (SHE-1142). A message from the owner no longer closes a tell. "Not now" hides a tell for a
  while, as for any item.
- **Settle rows** (`from: "cos"`, `answers: null`, `settles` set) are never items. They show in
  the conversation.
- **Known limit:** a tell the CoS never settles stays on the list, whatever the owner wrote.
- **Cost:** one `hive cop thread` per project with a CoS, in parallel, within the 15-second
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
Signal relay sent the owner decisions that were already settled (SHE-1127 D2, "why").

### The answer (D1): structured sources only, owner rooms never on the list

SHE-1137 D1 answered Q1 with this option (decided by the CoS under AT D17 and AT D40, following
the owner's own finding on the relay). It follows the owner's direction of 2026-11-26 and SHE-1127
D2. The owner's list holds exactly three sources:

1. **CoS tells:** what a CoS brings to the owner with `hive cop tell <project>` (SHE-1127 D2), read
   from the phone conversation ([CoS tells](#cos-tells-on-the-owners-list)).
2. **lcs items whose decider is the owner:** open proposals and questions from lcs's GraphQL API
   ([lcs through its GraphQL API](#lcs-through-its-graphql-api)).
3. **Sessions waiting on a permission prompt:** `claude agents --json`
   ([open point 2](#sessions-waiting-on-a-permission-prompt-open-point-2-settled)).

Owner rooms are news only: each project's latest report line on the overview, never an item. A
manager's question in an owner room never reaches the list by itself. It reaches it only when the
CoS tells the owner.

- **What it needs built:** SHE-1127 D2's `hive cop tell` and its sender column (the daemon team,
  for the Signal relay too). On the Mac, SHE-1138 reads threads, lcs and `claude agents`. It needs no
  mark on `hive post` and no model.
- **Cost per refresh:** no model call and no money. A few subprocesses and calls in parallel (one
  `hive cop thread` per project with a CoS, lcs's GraphQL API, `claude agents`, `deck`), within the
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
- **B. A model classifies owner-room text** (as the Signal relay did). Rejected: this is exactly what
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
- **A listener that is not serving is shown to the owner** (F2335): v0.6's failed bind, and since
  v0.7 a link to the relay that is down.
- **The app key** is stored in the Mac's login keychain, not as a hash, because signatures need
  the key (within SHE-1138's "hash or keychain").
- **The listener's process:** a separate process from this repository, started by
  `run_viewer.sh` (AT P13's proposal, taken up by AT D36 and D39).
- **Plain HTTP over the tailnet**, with an ATS exception for `ts.net` only (AT D34): replaced in
  v0.7 by the relay, below.
- **Permission prompts** come from `claude agents --json` (open point 2).
- **lcs items are matched to projects** through hive runs' issues ([lcs items to projects](#lcs-items-to-hive-projects)).
- **"Not now"** is phone-only (the CoS's v1 choice under AT D17).

**SHE-1137 Q1, answered by D1:** the structured option. CoS tells (SHE-1127 D2), lcs items whose
decider is the owner, and sessions waiting on a prompt, with owner rooms as news only. It follows
the owner's direction of 2026-11-26.

**Settled in v0.7** (AT D75, the app reaching the Mac through a public relay; SHE-1268 D1 by the
CoS, and F2954 with the app team agreeing):

- **O1 A, the size cap:** the envelope cap is 1,048,439 bytes, and a thread pages through
  `truncated`. Answers split over several frames come only if the measured live overview does
  not fit.
- **O2 B, pairing:** the session id and the phone token are derived from the app key with HKDF;
  the QR code holds the relay URL and the app key ([Pairing](#pairing)).
- **O5, the relay's public name** is decided in SHE-1268 D1. It is not written here: no real
  address appears in this file.
- **O6 A:** the listener's WebSocket client is the `websockets` package, scanned with osv-scanner.
- **O7 A, the tailnet mode goes:** the listener only dials out to the relay.
- **O8 A, the frame's head stays readable by the relay:** sealing it too would change the signed
  bytes and both vectors.
- **A relay 401 means "the Mac is not on the relay":** retry with growing waits, in the foreground
  only. Only a 4000 on the current socket means "paired elsewhere"
  ([What the app does with the link](#what-the-app-does-with-the-link)).
- **After a send, only a checked 201 is believed** ([After a send](#post-phonev1send)).
- **hive denies workers reading `~/.config/phone-relay`**, where the Mac secret lives (hive's main
  at 7565ea9, SHE-1272).

## Open points for a later version

- **Bind the request's signature into the response string** (F2954, the app team's proposal). A
  signed answer now proves only that the Mac answered its nonce, so the relay can pass off the
  Mac's answer to a request of its own as the answer to the app's
  ([Attacks and their outcome](#attacks-and-their-outcome)). Adding the request's `signature` as
  a line of the response string would close that, and the app could believe a checked refusal
  after a send again. It changes the signed bytes and both vectors, so by the versioning rule it
  means `/phone/v2/`, and it is not in v0.7.

## Notes for the Mac side (SHE-1138, SHE-1277)

SHE-1138 built the v0.6 listener; SHE-1277 moves it to the relay for v0.7.

- **Hive changes:**
  - Required, built in SHE-1138: the list of projects with a recorded CoS, with JSON.
  - Required, built by the daemon team: SHE-1127 D2's `hive cop tell` and the sender column, which
    `hive cop thread --json`'s `from` reads. SHE-1138 does not build it, but its CoS-tell items
    wait for it.
  - None for permission prompts, and no mark on `hive post`.
- **`hive cop send` prints a line, not JSON:** `phone message #15 stored for deck's CoS`. The
  listener takes the id from it with an anchored pattern (`^phone message #([0-9]+) stored for `).
  A line that does not match is a 502. Adding `--json` to `hive cop send` is optional, and not
  needed by this contract.
- **lcs is read through its GraphQL API**, never by parsing the CLI's text, and no `--json` is
  asked of the CLI (LCS D25, F2131). See [lcs through its GraphQL API](#lcs-through-its-graphql-api).
- **`hive room --json`** gives `time` to the minute, in `YYYY-MM-DD HH:MM` (UTC). Normalize it to
  RFC 3339.
- **The build cache** (15 seconds), the nonce cache and the rate limits are in memory. A restart
  of the process clears them; a reconnect of the link does not. The start-time check covers the
  lost nonce cache ([Signed and sealed messages](#signed-and-sealed-messages)).
- **The trusted-host check:** the listener's own app does not use the viewer's trusted-host list.
  It has no port: only frames from the relay reach it.
- **Dependencies:** `cryptography` (HKDF and ChaCha20-Poly1305), and since v0.7 `websockets` for
  the link (SHE-1268 D1, O6 A), in the backend's manifest and lock file. Each is scanned
  (osv-scanner) like any new dependency (F2335).
- **Configuration:** `VIEWER_PHONE_RELAY` in `.env` (gitignored), with `.env.example` showing the
  name only, never a real address. v0.6's `VIEWER_PHONE_BIND`, `VIEWER_PHONE_BIND6`,
  `VIEWER_PHONE_PEER`, `VIEWER_PHONE_PEER6` and `VIEWER_PHONE_PORT` go. The Mac secret is in
  `~/.config/phone-relay/mac-secret`, never in `.env`.
- **Tests:**
  - frames the Mac cannot answer (not JSON, not a request, a malformed nonce) dropped without an
    answer; any other malformed field answered with the signed 401 `signature_missing`;
  - the signature checks in order; a stale time and a reused nonce; a `time` earlier than the
    listener's start refused with `nonce_reused`, and one at the start accepted;
  - response signatures, and that every response is signed and sealed; no app key in the
    keychain: no dial, and `not serving` with why in the state file;
  - seals: round trip; a body moved to another
    request (wrong associated data) is refused; padding to 256 bytes;
  - the size cap: an answer whose envelope is over 1,048,439 bytes is a 502, a thread is cut to
    fit with `truncated: true`, and a response frame over 1 MiB is never sent;
  - at most 16 requests in flight; responses matched by nonce, in any order;
  - the link: the session id and the phone token derived as in [Pairing](#pairing); after a
    drop, the same session id and token reopened; `not serving` in the state file while the link
    is down; every 4000 on the current link logged, one on a socket already left ignored;
  - `VIEWER_PHONE_RELAY` other than `wss://` (or `ws://127.0.0.1`) refused at start;
  - a stale state file: kill the listener with SIGKILL, then `just health` fails (N1);
  - `just phone-key` and `just phone-relay-secret` refuse without a terminal, and under
    `CLAUDECODE` or `HIVE_RUN_ID` (S5); the Mac secret never in a log;
  - the listener's signing and sealing code against the test vector, the sealed-envelope vector
    and the framing vector above (`backend/tests/test_phone_vector.py` already checks the vectors
    themselves);
  - the lcs key absent from subprocesses' environment; `warnings[]` and `detail` fixed sentences;
    no lcs call to a non-HTTPS address (S4);
  - 413 and 422 bodies;
  - each source failing alone (a warning, not a 502);
  - a tell on the list until a settle row names it, whatever the owner wrote; replies and settle
    rows never on the list; an owner-room post never on the list;
  - `unknown_project` reaching no command.
- **`README.md`'s "HTTP API"** lists the listener's three routes and its rules under "The iPhone
  app's listener", and links here for the contract.

## Notes for the app (SHE-1139, SHE-1267)

SHE-1139 built the app against v0.6; SHE-1267 moves it to the relay for v0.7.

- **Settings:** the relay URL and the app key, both from the one pairing QR code
  ([Pairing](#pairing)), both in the keychain. The session id and the phone token are derived
  from the key, never stored apart. The ATS exception for `ts.net` goes: `wss` to the relay's
  public name needs none.
- **Signing and sealing:** with CryptoKit:
  - `HKDF<SHA256>` derives the signing and sealing keys, the phone token and the session id from
    the app key;
  - `HMAC<SHA256>` and `SHA256` sign;
  - `ChaChaPoly` seals and opens (its `combined` form is the envelope's layout);
  - a Crockford base32 encoder writes the session id.

  The app checks every response's signature and opens its seal before it reads anything from it.
- **The WebSocket:** `<relay URL>/v1/phone?session=<session id>` with
  `Authorization: Bearer <phone token>`. The app sets the receive limit (`maximumMessageSize`)
  explicitly to admit a 1,048,576-byte frame, and follows
  [What the app does with the link](#what-the-app-does-with-the-link) for 401s, closes and
  retries.
- **An answer it cannot check:** follow [What the app does with an answer it cannot check](#signed-and-sealed-messages).
  Show the warning, take nothing from it, and never resend by itself.
- **After a send:** only a checked 201 is believed; for anything else, read the thread first,
  page to `truncated: false`, look for the trimmed text from the owner, and believe it absent only
  after the send's `time` plus 60 seconds ([After a send](#post-phonev1send)).
- **A checked `nonce_reused` to a read** right after the Mac's listener restarted: retry the read
  with a new request, with the link's waits, for up to 60 seconds, showing "The Mac has just
  restarted: retrying." ([What the app does with the link](#what-the-app-does-with-the-link)).
- **Fixtures:** until SHE-1277 is live, use this file's example plaintexts as fixtures. The
  signature code is tested against the [test vector](#signed-and-sealed-messages), the seal code
  against the sealed-envelope vector (seal the request plaintext to the exact body, and open the
  response body to its plaintext), the framing against the framing vector, and the derivation and
  base32 code against the phone token and session id rows.
- **AT D53:**
  - A project with `needs == 0` is one line, built on the phone from its fields. For example:
    `meadow: 2 runs working, nothing for you`, or `meadow: nothing running, nothing for you`.
  - A project with `needs > 0` gets a card, with its report line and its items.
- **Messaging:** the "write to the CoS" action appears only where `messageable` is true.
- **Errors** (from checked answers only):
  - `time_skew`: tell the owner the phone's clock is off.
  - `signature_invalid`: tell the owner to check the app key.
- **lcs items:** show `filed_by` as "filed by <name> (not checked)", mark the item as one any
  agent could file, and offer no action on it ([lcs items are not authenticated](#lcs-items-are-not-authenticated)).
- **Plain text everywhere:** no links, Markdown or HTML from any field.
