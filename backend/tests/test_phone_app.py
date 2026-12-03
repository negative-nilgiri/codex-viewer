"""The phone listener's answers: the checks in the contract's order, signing and sealing, the
routes, and the response frame.

Request frames are built and response frames checked with this file's own HMAC and the vector
test's HKDF, not with the listener's code, so a shared bug cannot hide (docs/phone-api.md)."""

import asyncio
import hashlib
import hmac
import json
import os
import types

import pytest
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from test_phone_vector import b64, derive, doc_frames, doc_rows, lines, unb64

from session_viewer_backend.phone import app as phone_app
from session_viewer_backend.phone import relay, wire
from session_viewer_backend.phone.app import PhoneApp, fit_thread
from session_viewer_backend.phone.sources import SourceError

APP_KEY = bytes(range(32))
SIGN = derive(APP_KEY, "phone-api v1 sign")
SEAL = derive(APP_KEY, "phone-api v1 seal")
NOW = 1_795_713_600
# The listener's start, well before NOW unless a test moves it.
START = NOW - 3600


class FakeSources:
    def __init__(self):
        self.calls = []
        self.messages = [
            {
                "id": 13,
                "at": "2026-11-26T15:31:07Z",
                "from": "owner",
                "answers": None,
                "settles": None,
                "text": "Where is it at?",
            }
        ]
        self.failing = set()

    def record(self, name, *arguments):
        self.calls.append((name, *arguments))
        if name in self.failing:
            raise SourceError(f"{name} failed")

    def projects(self):
        self.record("projects")
        return ["deck", "meadow"]

    def messageable(self):
        self.record("messageable")
        return {"deck"}

    def thread(self, project, after):
        self.record("thread", project, after)
        return [m for m in self.messages if after is None or m["id"] > after]

    def send(self, project, text):
        self.record("send", project, text)
        return 15

    def overview(self):
        self.record("overview")
        return {
            "at": f"build {len(self.calls)}",
            "needs": [],
            "projects": [],
            "warnings": [],
        }


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def phone():
    sources, clock = FakeSources(), Clock()
    listener = PhoneApp(wire.Keys.from_app_key(APP_KEY), sources, START, clock=clock)
    return listener, sources, clock


def sealed_body(plaintext, aad, key=SEAL):
    data = (
        plaintext
        if isinstance(plaintext, bytes)
        else json.dumps(plaintext, ensure_ascii=False).encode()
    )
    data += b" " * (-len(data) % 256)
    nonce = os.urandom(12)
    return json.dumps(
        {"sealed": b64(nonce + ChaCha20Poly1305(key).encrypt(nonce, data, aad))}
    ).encode()


def answer(listener, frame):
    """The listener's response frame for this request frame, parsed, or None."""
    raw = asyncio.run(listener.answer(frame))
    if raw is None:
        return None
    response = json.loads(raw)
    # Compact JSON, in the framing table's field order.
    assert list(response) == ["type", "nonce", "status", "signature", "body"]
    assert raw == json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode()
    return response


def request_frame(
    method,
    target,
    plaintext=None,
    *,
    time=NOW,
    nonce=None,
    body=None,
    fields=None,
    aad=None,
    signing_key=SIGN,
):
    nonce = nonce or b64(os.urandom(16))
    if plaintext is not None:
        body = sealed_body(
            plaintext, aad or f"request\n{method}\n{target}\n{time}\n{nonce}".encode()
        )
    body = body or b""
    signature = hmac.digest(
        signing_key,
        f"{method}\n{target}\n{time}\n{nonce}\n{hashlib.sha256(body).hexdigest()}".encode(),
        "sha256",
    )
    frame = {
        "type": "request",
        "method": method,
        "target": target,
        "time": str(time),
        "nonce": nonce,
        "signature": b64(signature),
        "body": body.decode(),
    }
    frame.update(fields or {})
    return {name: value for name, value in frame.items() if value is not None}, nonce


def call(listener, method, target, plaintext=None, **options):
    frame, nonce = request_frame(method, target, plaintext, **options)
    return answer(listener, frame), nonce


def opened(response, nonce, padded=True):
    """The plaintext of a response frame, after checking its signature and opening its seal."""
    assert response["type"] == "response"
    assert response["nonce"] == nonce
    status, body = response["status"], response["body"].encode()
    digest = hashlib.sha256(body).hexdigest()
    expected = hmac.digest(
        SIGN, f"response\n{status}\n{nonce}\n{digest}".encode(), "sha256"
    )
    assert response["signature"] == b64(expected)
    envelope = json.loads(body)
    assert list(envelope) == ["sealed"]
    assert body == json.dumps(envelope, separators=(",", ":")).encode()
    sealed = unb64(envelope["sealed"])
    aad = f"response\n{status}\n{nonce}".encode()
    plaintext = ChaCha20Poly1305(SEAL).decrypt(sealed[:12], sealed[12:], aad)
    assert not padded or len(plaintext) % 256 == 0
    return json.loads(plaintext)


# The checks, in the contract's order.


def test_nothing_is_served_before_the_signature(phone):
    listener, sources, _ = phone
    response, nonce = call(
        listener, "GET", "/phone/v1/overview", fields={"signature": b64(bytes(32))}
    )
    assert response["status"] == 401
    assert opened(response, nonce)["error"] == "signature_invalid"
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 200
    assert sources.calls == [("overview",)]


@pytest.mark.parametrize(
    "nonce",
    [
        None,
        12,
        "short",
        b64(bytes(15)),
        b64(bytes(17)),
        "AAAAAAAAAAAAAAAAAAAAAA==",
        "AAAAAAAAAAAAAAAAAAAAA+",
        "AAAAAAAAAAAAAAAAAAAAAB",
    ],
)
def test_a_missing_or_malformed_nonce_gets_no_answer(phone, nonce, caplog):
    """The last nonce decodes only with non-zero trailing bits: a second spelling of a value."""
    listener, sources, _ = phone
    frame = {
        "type": "request",
        "method": "GET",
        "target": "/phone/v1/overview",
        "time": str(NOW),
        "signature": b64(bytes(32)),
        "body": "",
    } | ({"nonce": nonce} if nonce is not None else {})
    for _ in range(3):
        assert answer(listener, frame) is None
    assert caplog.text.count("without a well-formed nonce") == 1
    assert sources.calls == []


@pytest.mark.parametrize(
    "fields",
    [
        {"time": None},
        {"time": "-1"},
        {"time": "1795713600.5"},
        {"time": "+1795713600"},
        {"time": "١٧٩٥٧١٣٦٠٠"},
        {"time": NOW},
        {"signature": None},
        {"signature": "not base64"},
        {"signature": b64(bytes(31))},
        {"method": None},
        {"method": 1},
        {"target": None},
        {"target": ["/phone/v1/overview"]},
        {"target": "/phone/v1/\ud800"},
        {"body": None},
        {"body": {}},
        {"body": "\ud800"},
    ],
)
def test_any_other_missing_or_malformed_field_is_a_signed_401(phone, fields):
    listener, sources, _ = phone
    response, nonce = call(listener, "GET", "/phone/v1/overview", fields=fields)
    assert response["status"] == 401
    assert opened(response, nonce)["error"] == "signature_missing"
    assert sources.calls == []


def test_an_unknown_field_is_ignored(phone):
    listener, *_ = phone
    response, _ = call(
        listener, "GET", "/phone/v1/overview", fields={"id": 7, "priority": "high"}
    )
    assert response["status"] == 200


def test_time_skew_beyond_60_seconds_either_way(phone):
    listener, *_ = phone
    for skew in (61, -61):
        response, nonce = call(listener, "GET", "/phone/v1/overview", time=NOW + skew)
        assert response["status"] == 401
        assert opened(response, nonce) == {
            "error": "time_skew",
            "detail": "The phone's clock is more than 60 seconds off the Mac's.",
            "server_time": "2026-11-26T17:20:00Z",
        }
    for skew in (60, -60):
        response, _ = call(listener, "GET", "/phone/v1/overview", time=NOW + skew)
        assert response["status"] == 200


def test_a_reused_nonce_is_refused_and_recorded_only_after_its_signature_passed(phone):
    listener, sources, clock = phone
    nonce = b64(os.urandom(16))
    response, _ = call(
        listener, "GET", "/phone/v1/overview", nonce=nonce, signing_key=bytes(32)
    )
    assert opened(response, nonce)["error"] == "signature_invalid"
    response, _ = call(listener, "GET", "/phone/v1/overview", nonce=nonce)
    assert response["status"] == 200
    response, _ = call(listener, "GET", "/phone/v1/overview", nonce=nonce)
    assert response["status"] == 401
    assert opened(response, nonce)["error"] == "nonce_reused"
    # Kept 120 seconds, then forgotten.
    clock.now += 119
    response, _ = call(
        listener, "GET", "/phone/v1/overview", nonce=nonce, time=clock.now
    )
    assert opened(response, nonce)["error"] == "nonce_reused"
    clock.now += 2
    response, _ = call(
        listener, "GET", "/phone/v1/overview", nonce=nonce, time=clock.now
    )
    assert response["status"] == 200


def test_a_request_stamped_at_the_window_edge_cannot_be_replayed_at_the_other_edge(
    phone,
):
    """Stamped now + 60 is accepted now and again at now + 120 by the time check: the nonce must
    still be known then (an integer clock, as the edges are)."""
    listener, sources, clock = phone
    nonce = b64(os.urandom(16))
    response, _ = call(
        listener, "GET", "/phone/v1/overview", nonce=nonce, time=NOW + 60
    )
    assert response["status"] == 200
    clock.now = NOW + 120
    response, _ = call(
        listener, "GET", "/phone/v1/overview", nonce=nonce, time=NOW + 60
    )
    assert response["status"] == 401
    assert opened(response, nonce)["error"] == "nonce_reused"
    # One second later the time check refuses it anyway.
    clock.now = NOW + 121
    response, _ = call(
        listener, "GET", "/phone/v1/overview", nonce=nonce, time=NOW + 60
    )
    assert opened(response, nonce)["error"] == "time_skew"


def test_a_request_signed_before_the_listeners_start_is_nonce_reused():
    """docs/phone-api.md: a time earlier than the start is refused, one at the start accepted.
    The new process's nonce cache is empty, so this is what refuses a replay across a restart."""
    sources = FakeSources()
    listener = PhoneApp(wire.Keys.from_app_key(APP_KEY), sources, NOW, clock=lambda: NOW)
    for method, target, plaintext in (
        ("GET", "/phone/v1/overview", None),
        ("POST", "/phone/v1/send", {"project": "deck", "text": "hi"}),
    ):
        response, nonce = call(listener, method, target, plaintext, time=NOW - 1)
        assert response["status"] == 401
        assert opened(response, nonce) == {
            "error": "nonce_reused",
            "detail": "This request was already received, or was signed before the listener started: a new request needs a new nonce and time.",
        }
    assert sources.calls == []
    response, _ = call(listener, "GET", "/phone/v1/overview", time=NOW)
    assert response["status"] == 200


def test_the_signature_covers_the_exact_target_and_the_body(phone):
    listener, *_ = phone
    nonce = b64(os.urandom(16))
    body = sealed_body(
        {"project": "deck", "after": None},
        f"request\nPOST\n/phone/v1/thread\n{NOW}\n{nonce}".encode(),
    )
    signature = hmac.digest(
        SIGN,
        f"POST\n/phone/v1/thread\n{NOW}\n{nonce}\n{hashlib.sha256(body).hexdigest()}".encode(),
        "sha256",
    )
    frame = {
        "type": "request",
        "method": "POST",
        "target": "/phone/v1/thread",
        "time": str(NOW),
        "nonce": nonce,
        "signature": b64(signature),
        "body": body.decode(),
    }
    # Signed for /phone/v1/thread, sent to a percent-encoded spelling of it.
    response = answer(listener, frame | {"target": "/phone/v1/%74hread"})
    assert opened(response, nonce)["error"] == "signature_invalid"
    response = answer(listener, frame | {"body": body.decode() + " "})
    assert opened(response, nonce)["error"] == "signature_invalid"
    response = answer(listener, frame)
    assert response["status"] == 200


def test_another_target_is_404_only_once_signed(phone):
    listener, *_ = phone
    response, nonce = call(listener, "GET", "/api/health", signing_key=bytes(32))
    assert opened(response, nonce)["error"] == "signature_invalid"
    for method, target in (
        ("GET", "/api/health"),
        ("GET", "/phone/v1/thread"),
        ("POST", "/phone/v1/overview"),
        ("GET", "/phone/v1/overview?x=1"),
        ("get", "/phone/v1/overview"),
    ):
        response, nonce = call(listener, method, target)
        assert response["status"] == 404
        assert opened(response, nonce)["error"] == "not_found"


# Seals.


def test_a_sealed_send_round_trip(phone):
    listener, sources, _ = phone
    response, nonce = call(
        listener,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "  Pause the contract. Café ✓  "},
    )
    assert response["status"] == 201
    assert opened(response, nonce) == {"id": 15, "project": "deck"}
    assert sources.calls[-1] == ("send", "deck", "Pause the contract. Café ✓")


@pytest.mark.parametrize(
    "aad",
    [
        "request\nPOST\n/phone/v1/thread\n{time}\n{nonce}",
        "request\nPOST\n/phone/v1/send\n{time}\nAAAAAAAAAAAAAAAAAAAAAA",
        "request\nPOST\n/phone/v1/send\n1795713599\n{nonce}",
        "response\n201\n{nonce}",
    ],
)
def test_a_body_sealed_for_another_exchange_is_refused(phone, aad):
    listener, sources, _ = phone
    nonce = b64(os.urandom(16))
    response, _ = call(
        listener,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        nonce=nonce,
        aad=aad.format(time=NOW, nonce=nonce).encode(),
    )
    assert response["status"] == 400
    assert opened(response, nonce)["error"] == "seal_invalid"
    assert ("send", "deck", "hi") not in sources.calls


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b'{"sealed":"AAAA"}',
        b'{"sealed":"' + b64(bytes(40)).encode() + b'"}',
        b'["sealed"]',
    ],
)
def test_a_body_that_does_not_open_is_seal_invalid(phone, body):
    listener, *_ = phone
    response, nonce = call(listener, "POST", "/phone/v1/send", body=body)
    assert opened(response, nonce)["error"] == "seal_invalid"


def test_an_envelope_with_another_key_or_a_plaintext_that_is_no_object_is_seal_invalid(
    phone,
):
    listener, *_ = phone
    nonce = b64(os.urandom(16))
    aad = f"request\nPOST\n/phone/v1/send\n{NOW}\n{nonce}".encode()
    envelope = json.loads(sealed_body({"project": "deck", "text": "hi"}, aad))
    response, _ = call(
        listener,
        "POST",
        "/phone/v1/send",
        body=json.dumps({**envelope, "more": 1}).encode(),
        nonce=nonce,
    )
    assert opened(response, nonce)["error"] == "seal_invalid"
    response, nonce = call(listener, "POST", "/phone/v1/send", b'["deck", "hi"]')
    assert opened(response, nonce)["error"] == "seal_invalid"
    response, nonce = call(listener, "POST", "/phone/v1/send", b"\xff\xfe")
    assert opened(response, nonce)["error"] == "seal_invalid"


def test_whitespace_in_the_envelope_is_accepted(phone):
    listener, *_ = phone
    nonce = b64(os.urandom(16))
    aad = f"request\nPOST\n/phone/v1/send\n{NOW}\n{nonce}".encode()
    spaced = json.dumps(
        json.loads(sealed_body({"project": "deck", "text": "hi"}, aad)), indent=2
    ).encode()
    response, _ = call(listener, "POST", "/phone/v1/send", body=spaced, nonce=nonce)
    assert response["status"] == 201


def test_padding_rounds_up_to_256_bytes():
    keys = wire.Keys.from_app_key(APP_KEY)
    for length, padded in ((0, 0), (1, 256), (255, 256), (256, 256), (257, 512)):
        body = wire.seal(keys, b"x" * length, b"aad")
        sealed = unb64(json.loads(body)["sealed"])
        assert len(sealed) == 12 + padded + 16
        assert wire.envelope_size(length) == len(body)


def test_the_listeners_own_code_reproduces_the_contracts_vectors():
    rows = doc_rows()
    app_key = unb64(rows["App key (base64url)"][0])
    keys = wire.Keys.from_app_key(app_key)
    assert keys.signing.hex() == rows["Signing key (hex)"][0]
    assert keys.sealing.hex() == rows["Sealing key (hex)"][0]
    assert relay.pairing(app_key) == (
        rows["Session id (Crockford base32)"][0],
        rows["Phone token (base64url)"][0],
    )
    request_line, time, nonce = rows["Request"]
    method, target = request_line.split(" ")
    text = wire.request_string(
        method,
        target,
        time.removeprefix("X-Phone-Time: "),
        nonce.removeprefix("X-Phone-Nonce: "),
        b"",
    )
    assert b64(wire.sign(keys, text)) == rows["`X-Phone-Signature`"][0]

    method, target = rows["Request: method and target"][0].split(" ")
    time, nonce = (
        rows["Request: `X-Phone-Time`"][0],
        rows["Request: `X-Phone-Nonce`"][0],
    )
    aad = wire.request_aad(method, target, time, nonce)
    assert aad == lines(rows["Request: associated data"][0])
    plaintext = rows["Request: plaintext"][0].encode()
    body = wire.seal(
        keys, plaintext, aad, bytes.fromhex(rows["Request: AEAD nonce (hex)"][0])
    )
    assert body.decode() == rows["Request: body as sent"][0]
    assert wire.open_envelope(keys, body, aad).rstrip(b" ") == plaintext
    assert (
        b64(wire.sign(keys, wire.request_string(method, target, time, nonce, body)))
        == rows["Request: `X-Phone-Signature`"][0]
    )

    status = rows["Response: status"][0]
    aad = wire.response_aad(status, nonce)
    assert aad == lines(rows["Response: associated data"][0])
    plaintext = wire.dumps(json.loads(rows["Response: plaintext"][0]))
    body = wire.seal(
        keys, plaintext, aad, bytes.fromhex(rows["Response: AEAD nonce (hex)"][0])
    )
    assert body.decode() == rows["Response: body as sent"][0]
    assert (
        wire.sign_response(keys, status, nonce, body)
        == rows["Response: `X-Phone-Signature`"][0]
    )


def test_the_framing_vectors_request_frame_gets_its_response_frame_byte_for_byte(
    monkeypatch,
):
    """The doc's request frame through the listener, with the vector's AEAD nonce for its seal."""
    rows = doc_rows()
    request_frame, response_frame = doc_frames()
    time = int(rows["Request: `X-Phone-Time`"][0])
    aead_nonce = bytes.fromhex(rows["Response: AEAD nonce (hex)"][0])
    monkeypatch.setattr(wire, "os", types.SimpleNamespace(urandom=lambda n: aead_nonce))
    sources = FakeSources()
    listener = PhoneApp(
        wire.Keys.from_app_key(unb64(rows["App key (base64url)"][0])),
        sources,
        time,
        clock=lambda: time,
    )
    raw = asyncio.run(listener.answer(json.loads(request_frame)))
    assert raw == response_frame.encode()
    assert len(raw) == int(rows["Response frame: bytes"][0])
    assert hashlib.sha256(raw).hexdigest() == rows["Response frame: SHA-256 (hex)"][0]
    assert sources.calls[-1] == ("send", "deck", json.loads(rows["Request: plaintext"][0])["text"])


# Request bodies and their errors.


def test_413_and_422_bodies(phone):
    listener, sources, _ = phone
    response, nonce = call(
        listener, "POST", "/phone/v1/send", body=b"x" * (32 * 1024 + 1)
    )
    assert response["status"] == 413
    assert opened(response, nonce)["error"] == "too_large"
    for plaintext in (
        {"project": "deck", "text": " \n\t "},
        {"project": "deck", "text": "x" * 4001},
        {"project": "deck", "text": 12},
        {"project": "deck"},
        {"project": "deck", "text": "hi", "urgent": True},
    ):
        response, nonce = call(listener, "POST", "/phone/v1/send", plaintext)
        assert response["status"] == 422, plaintext
        assert opened(response, nonce) == {
            "error": "text_invalid",
            "detail": "The text must be 1 to 4000 characters and at most 16 KiB once trimmed, with no other field.",
        }
    response, nonce = call(
        listener, "POST", "/phone/v1/send", {"project": "deck", "text": "😀" * 4000}
    )
    assert response["status"] == 201
    response, nonce = call(listener, "POST", "/phone/v1/send", {"text": "hi"})
    assert opened(response, nonce)["error"] == "bad_request"
    assert [c for c in sources.calls if c[0] == "send"] == [("send", "deck", "😀" * 4000)]


@pytest.mark.parametrize("text", [b"a\\ud800b", b"\\udfff", b"\\ud83d"])
def test_a_lone_surrogate_in_the_text_is_422_and_reaches_no_command(phone, text):
    listener, sources, _ = phone
    plaintext = b'{"project":"deck","text":"' + text + b'"}'
    response, nonce = call(listener, "POST", "/phone/v1/send", plaintext)
    assert response["status"] == 422
    assert opened(response, nonce)["error"] == "text_invalid"
    assert not [c for c in sources.calls if c[0] == "send"]


def test_an_unknown_project_reaches_no_command(phone):
    listener, sources, _ = phone
    for target, plaintext in (
        ("/phone/v1/send", {"project": "--all", "text": "hi"}),
        ("/phone/v1/thread", {"project": "--all", "after": None}),
    ):
        response, nonce = call(listener, "POST", target, plaintext)
        assert response["status"] == 404
        assert opened(response, nonce)["error"] == "unknown_project"
    assert sources.calls == [("projects",), ("projects",)]


def test_a_send_to_a_project_without_a_cos_is_409(phone):
    listener, sources, _ = phone
    response, nonce = call(
        listener, "POST", "/phone/v1/send", {"project": "meadow", "text": "hi"}
    )
    assert response["status"] == 409
    assert opened(response, nonce)["error"] == "no_cos"
    assert not [c for c in sources.calls if c[0] == "send"]


@pytest.mark.parametrize("after", [True, 0, -1, 10**18, "12", 1.5])
def test_a_bad_after_or_an_extra_field_is_400(phone, after):
    listener, sources, _ = phone
    response, nonce = call(
        listener, "POST", "/phone/v1/thread", {"project": "deck", "after": after}
    )
    assert opened(response, nonce)["error"] == "bad_request"
    response, nonce = call(
        listener,
        "POST",
        "/phone/v1/thread",
        {"project": "deck", "after": None, "limit": 5},
    )
    assert opened(response, nonce)["error"] == "bad_request"
    assert not [c for c in sources.calls if c[0] == "thread"]


def test_thread_keeps_the_newest_200_or_the_first_200_after(phone):
    listener, sources, _ = phone
    sources.messages = [
        {
            "id": n,
            "at": "2026-11-26T15:31:07Z",
            "from": "cos",
            "answers": None,
            "settles": None,
            "text": f"m{n}",
        }
        for n in range(1, 251)
    ]
    response, nonce = call(
        listener, "POST", "/phone/v1/thread", {"project": "deck", "after": None}
    )
    thread = opened(response, nonce)
    assert [m["id"] for m in thread["messages"]] == list(range(51, 251))
    assert thread["truncated"] is True
    assert thread["messages"][0] == sources.messages[50]
    response, nonce = call(
        listener, "POST", "/phone/v1/thread", {"project": "deck", "after": 10}
    )
    thread = opened(response, nonce)
    assert [m["id"] for m in thread["messages"]] == list(range(11, 211))
    assert thread["truncated"] is True
    assert sources.calls[-1] == ("thread", "deck", 10)
    response, nonce = call(
        listener, "POST", "/phone/v1/thread", {"project": "deck", "after": 240}
    )
    assert opened(response, nonce) == {
        "project": "deck",
        "messages": sources.messages[240:],
        "truncated": False,
    }
    response, nonce = call(listener, "POST", "/phone/v1/thread", {"project": "deck"})
    assert opened(response, nonce)["truncated"] is True


def thread_of(text):
    return [
        {
            "id": n,
            "at": "2026-11-26T15:31:07Z",
            "from": "cos",
            "answers": None,
            "settles": None,
            "text": text,
        }
        for n in range(1, 201)
    ]


@pytest.mark.parametrize("character", ["a", "😀", "\x01"])
def test_a_long_thread_is_cut_to_the_envelope_cap_from_the_far_end(character):
    """200 messages of 4000 characters are over 1,048,439 bytes whatever the characters
    (docs/phone-api.md, "Size": at most 190 such messages fit)."""
    messages = thread_of(character * 4000)
    newest = fit_thread("deck", messages, False, keep_newest=True)
    assert newest["truncated"] is True
    assert newest["messages"] == messages[-len(newest["messages"]) :]
    first = fit_thread("deck", messages, False, keep_newest=False)
    assert first["messages"] == messages[: len(first["messages"])]
    for fitted in (newest, first):
        assert wire.envelope_size(len(wire.dumps(fitted))) <= 1_048_439
        # One more message would not have fitted.
        assert (
            wire.envelope_size(
                len(wire.dumps(fitted)) + len(wire.dumps(messages[0])) + 1
            )
            > 1_048_439
        )


def test_a_cut_thread_is_answered_within_the_relays_frame_limit(phone):
    listener, sources, _ = phone
    sources.messages = thread_of("\x01" * 4000)
    response, nonce = call(
        listener, "POST", "/phone/v1/thread", {"project": "deck", "after": None}
    )
    assert response["status"] == 200
    assert len(wire.dumps(response)) <= 1 << 20
    thread = opened(response, nonce)
    assert thread["truncated"] is True
    assert thread["messages"][-1]["id"] == 200


def test_json_is_utf8_not_escaped(phone):
    listener, sources, _ = phone
    sources.messages = [
        {
            "id": 1,
            "at": "2026-11-26T15:31:07Z",
            "from": "cos",
            "answers": None,
            "text": "Café ✓",
        }
    ]
    response, nonce = call(
        listener, "POST", "/phone/v1/thread", {"project": "deck", "after": None}
    )
    keys = wire.Keys.from_app_key(APP_KEY)
    raw = wire.open_envelope(
        keys, response["body"].encode(), wire.response_aad(200, nonce)
    )
    assert "Café ✓".encode() in raw


# The size of a response frame.


def big_overview(sources, length):
    sources.overview = lambda: {"at": "x", "needs": [], "projects": [], "warnings": ["w" * length]}


def test_an_overview_over_the_envelope_cap_is_a_sealed_502(phone):
    listener, sources, _ = phone
    big_overview(sources, 1_048_439)
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 502
    assert opened(response, nonce)["error"] == "source_failed"


def test_no_real_response_frame_reaches_the_relays_limit():
    """Padding moves an envelope in 256-byte steps: the largest within the cap is 1,048,285
    bytes, so its frame is 1,048,422 bytes. A frame of exactly 1 MiB is tested in
    test_phone_relay.py with a frame written for it."""
    largest = max(
        wire.envelope_size(n)
        for n in range(0, 1_048_439, 256)
        if wire.envelope_size(n) <= phone_app.MAX_ENVELOPE
    )
    assert largest == 1_048_285
    assert largest + 137 == 1_048_422 < phone_app.MAX_FRAME == 1 << 20


def test_a_response_frame_over_the_relays_limit_is_replaced_by_a_502(phone, monkeypatch):
    """The frame check stands alone: with the envelope cap lifted, a frame that would be over
    1 MiB is never sent; the sealed 502 of an answer over the cap goes instead. At exactly the
    limit, the frame goes as it is."""
    listener, sources, _ = phone
    monkeypatch.setattr(phone_app, "MAX_ENVELOPE", 4 << 20)
    big_overview(sources, 1 << 20)
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 502
    assert opened(response, nonce)["error"] == "source_failed"

    big_overview(sources, 1000)
    listener.overview_cache = None
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    size = len(wire.dumps(response))
    monkeypatch.setattr(phone_app, "MAX_FRAME", size)
    listener.overview_cache = None
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 200
    monkeypatch.setattr(phone_app, "MAX_FRAME", size - 1)
    listener.overview_cache = None
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 502


# Limits, sources and failures.


def test_rate_limits_with_a_sealed_retry_after(phone):
    listener, sources, clock = phone
    for _ in range(10):
        response, _ = call(
            listener, "POST", "/phone/v1/send", {"project": "deck", "text": "hi"}
        )
        assert response["status"] == 201
    clock.now += 30
    response, nonce = call(
        listener,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        time=clock.now,
    )
    assert response["status"] == 429
    assert opened(response, nonce) == {
        "error": "rate_limited",
        "detail": "Too many requests: wait before trying again.",
        "retry_after": 30,
    }
    for _ in range(50):
        response, _ = call(listener, "GET", "/phone/v1/overview", time=clock.now)
        assert response["status"] == 200
    response, nonce = call(listener, "GET", "/phone/v1/overview", time=clock.now)
    assert opened(response, nonce)["retry_after"] == 30
    clock.now += 29.5
    response, nonce = call(listener, "GET", "/phone/v1/overview", time=int(clock.now))
    assert opened(response, nonce)["retry_after"] == 1
    clock.now += 0.5
    response, _ = call(
        listener,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        time=int(clock.now),
    )
    assert response["status"] == 201


def test_refused_requests_do_not_count_toward_the_limit(phone):
    listener, *_ = phone
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    for _ in range(70):
        call(listener, "GET", "/phone/v1/overview", signing_key=bytes(32))
        call(listener, "GET", "/phone/v1/overview", nonce=nonce)
    response, _ = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 200


def test_the_overview_is_built_at_most_once_every_15_seconds(phone, monkeypatch):
    listener, sources, _ = phone
    tick = [1000.0]
    monkeypatch.setattr(phone_app.time, "monotonic", lambda: tick[0])
    first, nonce = call(listener, "GET", "/phone/v1/overview")
    tick[0] += 14.9
    again, again_nonce = call(listener, "GET", "/phone/v1/overview")
    assert opened(again, again_nonce) == opened(first, nonce)
    assert sources.calls == [("overview",)]
    tick[0] += 0.2
    later, later_nonce = call(listener, "GET", "/phone/v1/overview")
    assert opened(later, later_nonce)["at"] != opened(first, nonce)["at"]
    assert sources.calls == [("overview",), ("overview",)]


def test_a_failing_source_is_a_sealed_502_with_a_fixed_sentence(phone):
    listener, sources, _ = phone
    sources.failing = {"projects", "overview"}
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 502
    assert opened(response, nonce) == {
        "error": "source_failed",
        "detail": "A source on the Mac failed or timed out: try again later.",
    }
    response, nonce = call(
        listener, "POST", "/phone/v1/send", {"project": "deck", "text": "hi"}
    )
    assert opened(response, nonce)["error"] == "source_failed"


def test_a_bug_is_a_sealed_500_without_its_text(phone):
    listener, sources, _ = phone
    sources.overview = lambda: 1 / 0
    response, nonce = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 500
    assert opened(response, nonce) == {
        "error": "internal_error",
        "detail": "The listener failed on this request: its log on the Mac says why.",
    }


def test_the_log_has_no_body_text_nonce_or_signature(phone, caplog):
    listener, *_ = phone
    caplog.set_level("INFO")
    response, nonce = call(
        listener, "POST", "/phone/v1/send", {"project": "deck", "text": "secret words"}
    )
    assert response["status"] == 201
    assert "'POST' '/phone/v1/send' 201" in caplog.text
    for leaked in ("secret words", "deck", nonce, response["signature"]):
        assert leaked not in caplog.text


def test_a_logged_field_is_quoted_and_cut(phone, caplog):
    """The method and target are logged before any check: a long or multi-line one is cut."""
    listener, *_ = phone
    caplog.set_level("INFO")
    call(listener, "GET", "/phone/v1/\n" + "x" * 5000)
    line = next(r.getMessage() for r in caplog.records if "ms" in r.getMessage())
    assert "\n" not in line
    assert len(line) < 300


def test_refusals_before_the_limits_are_logged_at_most_once_a_minute_each(phone, caplog):
    """Security m1: they are not counted by the rate limits, so each one may not write a line."""
    listener, *_ = phone
    caplog.set_level("INFO")
    for _ in range(5):
        call(listener, "GET", "/phone/v1/overview", signing_key=bytes(32))
        call(listener, "GET", "/phone/v1/overview", time=NOW + 61)
    response, _ = call(listener, "GET", "/phone/v1/overview")
    assert response["status"] == 200
    lines = [r.getMessage() for r in caplog.records if "ms" in r.getMessage() or "minute" in r.getMessage()]
    assert lines == [
        "'GET' '/phone/v1/overview' 401 signature_invalid (logged at most once a minute)",
        "'GET' '/phone/v1/overview' 401 time_skew (logged at most once a minute)",
        lines[-1],
    ]
    assert " 200 " in lines[-1]
