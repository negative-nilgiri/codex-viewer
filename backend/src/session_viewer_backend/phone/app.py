"""The phone listener's answers (docs/phone-api.md): for each request frame the relay forwards, the
checks in the contract's order, the three routes, and the response frame, signed and sealed.

One dispatcher rather than framework routes, so that nothing answers before the signature check,
and no response leaves unsealed by accident.
"""

import asyncio
import hmac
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
# The relay's frame limit (conn.rs:25), and the envelope cap that keeps a response frame under it:
# 1,048,576 less the 137 bytes a response frame adds around its envelope (docs/phone-api.md, "Size").
MAX_FRAME = 1 << 20
MAX_ENVELOPE = 1_048_439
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
# Refusals the rate limits never count: anything on the relay's path can send them in bulk.
UNCOUNTED = {"signature_missing", "signature_invalid", "time_skew", "nonce_reused", "too_large"}

DETAILS = {
    "bad_request": "A value in the request is malformed.",
    "seal_invalid": "The request's sealed body could not be opened or read: check the app's sealing code.",
    "signature_missing": "The request lacks a well-formed time, nonce, signature or other field.",
    "signature_invalid": "The request's signature does not match: check the app key.",
    "time_skew": "The phone's clock is more than 60 seconds off the Mac's.",
    "nonce_reused": "This request was already received, or was signed before the listener started: a new request needs a new nonce and time.",
    "not_found": "There is no such path.",
    "unknown_project": "There is no such project.",
    "no_cos": "This project has no CoS to read the message.",
    "too_large": "The request body is over 32 KiB.",
    "text_invalid": "The text must be 1 to 4000 characters and at most 16 KiB once trimmed, with no other field.",
    "rate_limited": "Too many requests: wait before trying again.",
    "source_failed": "A source on the Mac failed or timed out: try again later.",
    "internal_error": "The listener failed on this request: its log on the Mac says why.",
}


class Refused(Exception):
    def __init__(self, status, code, **extra):
        self.status, self.code, self.extra = status, code, extra


def error(code, **extra):
    return {"error": code, "detail": DETAILS[code], **extra}


def rfc3339(seconds):
    return datetime.fromtimestamp(int(seconds), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class OncePerMinute:
    """Whether to log this kind of event now: at most once a minute per key."""

    def __init__(self, clock=time.monotonic):
        self.clock, self.last = clock, {}

    def __call__(self, key):
        now = self.clock()
        if now - self.last.get(key, -math.inf) < 60:
            return False
        self.last = {k: t for k, t in self.last.items() if now - t < 60}
        self.last[key] = now
        return True


def utf8(value):
    """The string's UTF-8 bytes, or None for a non-string or a lone surrogate (JSON's \\ud800
    escape), which no UTF-8 can carry."""
    try:
        return value.encode() if isinstance(value, str) else None
    except UnicodeEncodeError:
        return None


class PhoneApp:
    def __init__(self, keys, sources, start, clock=time.time):
        """start: the process's start in whole Unix seconds; earlier requests are refused."""
        self.keys = keys
        self.sources = sources
        self.start = start
        self.clock = clock
        self.nonces = {}
        self.requests = deque()
        self.sends = deque()
        self.log_dropped = OncePerMinute()
        self.overview_lock = asyncio.Lock()
        self.overview_cache = None

    async def answer(self, frame):
        """The response frame's UTF-8 bytes for a request frame (a dict), or None for a frame
        without a well-formed nonce: there is nothing to answer it with."""
        nonce = frame.get("nonce")
        if not isinstance(nonce, str) or len(nonce) != 22 or wire.unb64(nonce) is None:
            if self.log_dropped("nonce"):
                logger.warning(
                    "Dropped a request frame without a well-formed nonce (logged at most once a minute)"
                )
            return None
        started = time.monotonic()
        method, target = frame.get("method"), frame.get("target")
        try:
            status, payload = await self.checked(frame, nonce)
        except Refused as refusal:
            status, payload = refusal.status, error(refusal.code, **refusal.extra)
        except Exception:
            logger.exception("The listener failed on %.12r %.200r", method, target)
            status, payload = 500, error("internal_error")
        response = self.framed(status, payload, nonce)
        code = payload.get("error")
        # %r with a precision: the fields come unchecked from the relay, so each is quoted and cut.
        if code not in UNCOUNTED:
            logger.info(
                "%.12r %.200r %s %.0f ms",
                method,
                target,
                status,
                (time.monotonic() - started) * 1000,
            )
        elif self.log_dropped(code):
            logger.info(
                "%.12r %.200r %s %s (logged at most once a minute)", method, target, status, code
            )
        return response

    async def checked(self, frame, nonce):
        """Everything after a well-formed nonce: (status, plaintext); a Refused for an error."""
        fields = [utf8(frame.get(name)) for name in ("method", "target", "time", "body")]
        signature = wire.unb64(frame.get("signature"))
        stamp = frame.get("time")
        if (
            None in fields
            or not stamp.isascii()
            or not stamp.isdigit()
            or len(stamp) > 12
            or signature is None
            or len(signature) != 32
        ):
            raise Refused(401, "signature_missing")
        method, target, body = frame["method"], frame["target"], fields[3]
        now = self.clock()
        if abs(now - int(stamp)) > SKEW_SECONDS:
            raise Refused(401, "time_skew", server_time=rfc3339(now))
        if len(body) > MAX_BODY:
            raise Refused(413, "too_large")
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
        # The cache began empty at the start: another process may have taken anything older.
        if int(stamp) < self.start:
            raise Refused(401, "nonce_reused")
        route = (method, target) if (method, target) in ROUTES else None
        self.limit(now, route == ("POST", SEND))
        if route is None:
            raise Refused(404, "not_found")
        if method == "GET":
            return 200, await self.overview()
        opened = wire.open_envelope(
            self.keys, body, wire.request_aad(method, target, stamp, nonce)
        )
        try:
            plaintext = json.loads(opened) if opened is not None else None
        except ValueError, RecursionError:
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

    def framed(self, status, payload, nonce):
        """The response frame. An answer over the envelope cap, or a frame over the relay's
        limit, is replaced by a 502: the relay closes a Mac that sends a larger frame."""
        plaintext = wire.dumps(payload)
        if wire.envelope_size(len(plaintext)) > MAX_ENVELOPE:
            logger.error(
                "A %s answer of %s bytes is over the envelope cap", status, len(plaintext)
            )
            status, plaintext = 502, wire.dumps(error("source_failed"))
        frame = self.frame(status, plaintext, nonce)
        if len(frame) > MAX_FRAME:
            logger.error(
                "A %s response frame of %s bytes is over the relay's limit", status, len(frame)
            )
            frame = self.frame(502, wire.dumps(error("source_failed")), nonce)
        return frame

    def frame(self, status, plaintext, nonce):
        body = wire.seal(self.keys, plaintext, wire.response_aad(status, nonce))
        # Compact JSON in the framing table's order (docs/phone-api.md, "Framing").
        return wire.dumps(
            {
                "type": "response",
                "nonce": nonce,
                "status": status,
                "signature": wire.sign_response(self.keys, status, nonce, body),
                "body": body.decode(),
            }
        )


def fit_thread(project, messages, truncated, keep_newest):
    """The thread's plaintext, dropping messages from the far end until its envelope is within
    the cap: escaped control characters make a full thread larger than that (F2368)."""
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
