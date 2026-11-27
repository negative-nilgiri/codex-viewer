"""The phone listener's ASGI app (docs/phone-api.md): the checks in the contract's order, the three
routes, and every response signed and sealed when the contract says so.

One dispatcher rather than framework routes, so that nothing answers before the peer, Origin and
signature checks, and no response leaves unsealed by accident.
"""

import asyncio
import hmac
import ipaddress
import json
import logging
import math
import time
from collections import deque
from datetime import UTC, datetime

from . import wire
from .sources import SourceError

logger = logging.getLogger(__name__)

MAX_BODY = 32 * 1024
MAX_ENVELOPE = 6 * 1024 * 1024
MAX_TEXT_BYTES = 16 * 1024
SKEW_SECONDS = 60
NONCE_SECONDS = 120
REQUESTS_A_MINUTE = 60
SENDS_A_MINUTE = 10
OVERVIEW_SECONDS = 15
THREAD_LIMIT = 200
MAX_AFTER = 999_999_999_999_999_999
OVERVIEW, THREAD, SEND = "/phone/v1/overview", "/phone/v1/thread", "/phone/v1/send"
ROUTES = {("GET", OVERVIEW), ("POST", THREAD), ("POST", SEND)}

DETAILS = {
    "bad_request": "A value in the request is malformed.",
    "seal_invalid": "The request's sealed body could not be opened or read: check the app's sealing code.",
    "signature_missing": "The request lacks a well-formed X-Phone-Time, X-Phone-Nonce or X-Phone-Signature header.",
    "signature_invalid": "The request's signature does not match: check the app key.",
    "time_skew": "The phone's clock is more than 60 seconds off the Mac's.",
    "nonce_reused": "This request was already received: a new request needs a new nonce.",
    "peer_refused": "This device may not use the listener.",
    "origin_refused": "Requests from a web page are refused.",
    "not_found": "There is no such path.",
    "unknown_project": "There is no such project.",
    "no_cos": "This project has no CoS to read the message.",
    "too_large": "The request body is over 32 KiB.",
    "not_json": "The request needs Content-Type: application/json.",
    "text_invalid": "The text must be 1 to 4000 characters and at most 16 KiB once trimmed, with no other field.",
    "rate_limited": "Too many requests: wait before trying again.",
    "source_failed": "A source on the Mac failed or timed out: try again later.",
    "not_configured": "The app key is missing from the Mac's keychain: run just phone-key on the Mac.",
    "internal_error": "The listener failed on this request: its log on the Mac says why.",
}


class ClientLeft(Exception):
    """The client closed its connection before its request had arrived: not a listener failure."""


class Refused(Exception):
    def __init__(self, status, code, **extra):
        self.status, self.code, self.extra = status, code, extra


def error(code, **extra):
    return {"error": code, "detail": DETAILS[code], **extra}


def rfc3339(seconds):
    return datetime.fromtimestamp(int(seconds), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class OncePerMinute:
    """Whether to log a refusal of this peer now: at most once a minute per address."""

    def __init__(self, clock=time.monotonic):
        self.clock, self.last = clock, {}

    def __call__(self, peer):
        now = self.clock()
        if now - self.last.get(peer, -math.inf) < 60:
            return False
        self.last = {p: t for p, t in self.last.items() if now - t < 60}
        self.last[peer] = now
        return True


def pinned(address, peers):
    try:
        return ipaddress.ip_address(address) in peers
    except TypeError, ValueError:
        return False


class PhoneApp:
    def __init__(self, keys, peers, sources, clock=time.time):
        """keys is None when the app key is missing from the keychain: every request gets 503."""
        self.keys = keys
        self.peers = frozenset(ipaddress.ip_address(peer) for peer in peers)
        self.sources = sources
        self.clock = clock
        self.nonces = {}
        self.requests = deque()
        self.sends = deque()
        self.log_refusal = OncePerMinute()
        self.log_departure = OncePerMinute()
        self.overview_lock = asyncio.Lock()
        self.overview_cache = None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        started = time.monotonic()
        status = await self.respond(scope, receive, send)
        if status not in (403, None):
            logger.info(
                "%s %r %s %.0f ms",
                scope["method"],
                scope["path"][:200],
                status,
                (time.monotonic() - started) * 1000,
            )

    async def respond(self, scope, receive, send):
        peer = (scope.get("client") or ("", 0))[0]
        headers = {}
        for name, value in scope["headers"]:
            headers.setdefault(name.decode("latin-1"), []).append(
                value.decode("latin-1")
            )
        if not pinned(peer, self.peers):
            if self.log_refusal(peer):
                logger.warning(
                    "403 peer_refused for %s (logged at most once a minute)", peer
                )
            return await plain(send, 403, error("peer_refused"))
        if "origin" in headers:
            return await plain(send, 403, error("origin_refused"))
        if self.keys is None:
            return await plain(send, 503, error("not_configured"))
        nonce = one(headers, "x-phone-nonce")
        if nonce is None or len(nonce) != 22 or wire.unb64(nonce) is None:
            return await plain(send, 401, error("signature_missing"))
        try:
            status, payload = await self.checked(scope, receive, headers, nonce)
        except Refused as refusal:
            status, payload = refusal.status, error(refusal.code, **refusal.extra)
        except ClientLeft:
            # Nothing to answer. Repeated, it is one line a minute, not one traceback each.
            if self.log_departure(peer):
                logger.info(
                    "A client left before its request had arrived (logged at most once a minute)"
                )
            return None
        except Exception:
            logger.exception(
                "The listener failed on %s %r", scope["method"], scope["path"][:200]
            )
            status, payload = 500, error("internal_error")
        return await self.sealed(send, status, payload, nonce)

    async def checked(self, scope, receive, headers, nonce):
        """Everything after a well-formed nonce: (status, plaintext); a Refused for an error."""
        method = scope["method"]
        stamp = one(headers, "x-phone-time")
        signature = wire.unb64(one(headers, "x-phone-signature"))
        if (
            stamp is None
            or not stamp.isascii()
            or not stamp.isdigit()
            or len(stamp) > 12
            or signature is None
            or len(signature) != 32
        ):
            raise Refused(401, "signature_missing")
        now = self.clock()
        if abs(now - int(stamp)) > SKEW_SECONDS:
            raise Refused(401, "time_skew", server_time=rfc3339(now))
        body = await read_body(receive)
        target = scope["raw_path"] + (
            b"?" + scope["query_string"] if scope["query_string"] else b""
        )
        target = target.decode("latin-1")
        expected = wire.sign(
            self.keys, wire.request_string(method, target, stamp, nonce, body)
        )
        if not hmac.compare_digest(expected, signature):
            raise Refused(401, "signature_invalid")
        # Recorded only once the signature passed, so unsigned requests never fill the cache.
        # Kept through NONCE_SECONDS inclusive: a request stamped +60 is valid until +120.
        self.nonces = {n: t for n, t in self.nonces.items() if now - t <= NONCE_SECONDS}
        if nonce in self.nonces:
            raise Refused(401, "nonce_reused")
        self.nonces[nonce] = now
        route = (method, target) if (method, target) in ROUTES else None
        self.limit(now, route == ("POST", SEND))
        if route is None:
            raise Refused(404, "not_found")
        if method == "GET":
            return 200, await self.overview()
        content_type = one(headers, "content-type") or ""
        if content_type.split(";")[0].strip().lower() != "application/json":
            raise Refused(415, "not_json")
        opened = wire.open_envelope(
            self.keys, body, wire.request_aad(method, target, stamp, nonce)
        )
        try:
            plaintext = json.loads(opened) if opened is not None else None
        except ValueError:
            plaintext = None
        if not isinstance(plaintext, dict):
            raise Refused(400, "seal_invalid")
        if target == THREAD:
            return 200, await self.thread(plaintext)
        return 201, await self.send(plaintext)

    def limit(self, now, is_send):
        """60 requests a minute in all and 10 sends, counting only requests let through."""
        for window in (self.requests, self.sends):
            while window and now - window[0] >= 60:
                window.popleft()
        for window, most in (
            (self.requests, REQUESTS_A_MINUTE),
            (self.sends, SENDS_A_MINUTE),
        ):
            if (window is self.requests or is_send) and len(window) >= most:
                raise Refused(
                    429,
                    "rate_limited",
                    retry_after=max(1, math.ceil(window[0] + 60 - now)),
                )
        self.requests.append(now)
        if is_send:
            self.sends.append(now)

    async def overview(self):
        """The same answer, same `at`, for 15 seconds; concurrent calls share one build."""
        async with self.overview_lock:
            if (
                self.overview_cache
                and time.monotonic() - self.overview_cache[0] < OVERVIEW_SECONDS
            ):
                return self.overview_cache[1]
            payload = await source(self.sources.overview)
            self.overview_cache = (time.monotonic(), payload)
            return payload

    async def known_project(self, plaintext):
        project = plaintext.get("project")
        if not isinstance(project, str):
            raise Refused(400, "bad_request")
        # Checked against hive's list before the name reaches any command.
        if project not in await source(self.sources.projects):
            raise Refused(404, "unknown_project")
        return project

    async def thread(self, plaintext):
        after = plaintext.get("after")
        if set(plaintext) - {"project", "after"} or not (
            after is None or (type(after) is int and 1 <= after <= MAX_AFTER)
        ):
            raise Refused(400, "bad_request")
        project = await self.known_project(plaintext)
        messages = await source(self.sources.thread, project, after)
        truncated = len(messages) > THREAD_LIMIT
        # Without after, the newest 200; with it, the first 200 above it, so the app reads on.
        messages = (
            messages[-THREAD_LIMIT:] if after is None else messages[:THREAD_LIMIT]
        )
        return fit_thread(project, messages, truncated, keep_newest=after is None)

    async def send(self, plaintext):
        text = plaintext.get("text")
        if set(plaintext) - {"project", "text"} or not isinstance(text, str):
            raise Refused(422, "text_invalid")
        text = text.strip()
        try:
            size = len(text.encode())
        except UnicodeEncodeError:
            # JSON's \ud800 escape gives a lone surrogate, which no UTF-8 can carry.
            raise Refused(422, "text_invalid") from None
        if not 1 <= len(text) <= 4000 or size > MAX_TEXT_BYTES:
            raise Refused(422, "text_invalid")
        project = await self.known_project(plaintext)
        if project not in await source(self.sources.messageable):
            raise Refused(409, "no_cos")
        return {
            "id": await source(self.sources.send, project, text),
            "project": project,
        }

    async def sealed(self, send, status, payload, nonce):
        plaintext = wire.dumps(payload)
        if wire.envelope_size(len(plaintext)) > MAX_ENVELOPE:
            logger.error(
                "A %s answer of %s bytes is over the envelope cap",
                status,
                len(plaintext),
            )
            status, plaintext = 502, wire.dumps(error("source_failed"))
        body = wire.seal(self.keys, plaintext, wire.response_aad(status, nonce))
        signature = wire.sign_response(self.keys, status, nonce, body)
        return await answer(
            send, status, body, [(b"x-phone-signature", signature.encode())]
        )


def fit_thread(project, messages, truncated, keep_newest):
    """The thread's plaintext, dropping messages from the far end until its envelope is at most
    6 MiB: escaped control characters make a full thread larger than that (F2368)."""
    sizes = [len(wire.dumps(message)) + 1 for message in messages]
    room = len(wire.dumps({"project": project, "messages": [], "truncated": False}))
    total = room + sum(sizes)
    while messages and wire.envelope_size(total) > MAX_ENVELOPE:
        total -= sizes.pop(0 if keep_newest else -1)
        messages = messages[1:] if keep_newest else messages[:-1]
        truncated = True
    return {"project": project, "messages": messages, "truncated": truncated}


async def source(function, *arguments):
    try:
        return await asyncio.to_thread(function, *arguments)
    except SourceError as failure:
        logger.error("A source failed: %s", failure)
        raise Refused(502, "source_failed") from None


def one(headers, name):
    """The header's only value; None when it is missing or repeated."""
    values = headers.get(name, [])
    return values[0] if len(values) == 1 else None


async def read_body(receive):
    body = b""
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise ClientLeft()
        body += message.get("body", b"")
        if len(body) > MAX_BODY:
            raise Refused(413, "too_large")
        if not message.get("more_body"):
            return body


async def plain(send, status, payload):
    """An unsigned, unsealed answer: its body is a fixed error with no content (M2)."""
    return await answer(send, status, wire.dumps(payload), [])


async def answer(send, status, body, extra):
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"cache-control", b"no-store"),
        (b"content-length", str(len(body)).encode()),
        *extra,
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
    return status
