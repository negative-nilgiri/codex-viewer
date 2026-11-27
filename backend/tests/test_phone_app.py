"""The phone listener's app: the checks in the contract's order, signing and sealing, the routes.

Requests are built and responses checked with this file's own HMAC and the vector test's HKDF, not
with the listener's code, so a shared bug cannot hide (docs/phone-api.md)."""

import asyncio
import hashlib
import hmac
import json
import os

import pytest
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from fastapi.testclient import TestClient
from test_phone_vector import b64, derive, doc_rows, lines, unb64

from session_viewer_backend.phone import app as phone_app
from session_viewer_backend.phone import wire
from session_viewer_backend.phone.app import PhoneApp, fit_thread
from session_viewer_backend.phone.sources import SourceError

APP_KEY = bytes(range(32))
SIGN = derive(APP_KEY, "phone-api v1 sign")
SEAL = derive(APP_KEY, "phone-api v1 seal")
# Made-up addresses inside Tailscale's ranges.
PHONE6 = "fd7a:115c:a1e0::2"
PHONE4 = "100.100.0.2"
NOW = 1_795_713_600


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
    listener = PhoneApp(
        wire.Keys.from_app_key(APP_KEY), [PHONE4, PHONE6], sources, clock=clock
    )
    client = TestClient(
        listener,
        base_url="http://example-mac.tailnet.ts.net:41732",
        client=(PHONE6, 50000),
    )
    return client, sources, clock, listener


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


def call(
    client,
    method,
    target,
    plaintext=None,
    *,
    time=NOW,
    nonce=None,
    body=None,
    headers=None,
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
    sent = {
        "X-Phone-Time": str(time),
        "X-Phone-Nonce": nonce,
        "X-Phone-Signature": b64(signature),
    }
    if method == "POST":
        sent["Content-Type"] = "application/json"
    sent.update(headers or {})
    sent = {name: value for name, value in sent.items() if value is not None}
    return client.request(method, target, content=body, headers=sent), nonce


def opened(response, nonce):
    """The plaintext of a response, after checking its signature and opening its seal."""
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    digest = hashlib.sha256(response.content).hexdigest()
    expected = hmac.digest(
        SIGN, f"response\n{response.status_code}\n{nonce}\n{digest}".encode(), "sha256"
    )
    assert response.headers["x-phone-signature"] == b64(expected)
    envelope = json.loads(response.content)
    assert list(envelope) == ["sealed"]
    assert response.content == json.dumps(envelope, separators=(",", ":")).encode()
    sealed = unb64(envelope["sealed"])
    aad = f"response\n{response.status_code}\n{nonce}".encode()
    padded = ChaCha20Poly1305(SEAL).decrypt(sealed[:12], sealed[12:], aad)
    assert len(padded) % 256 == 0
    return json.loads(padded)


def unsigned(response, status, code):
    assert response.status_code == status
    assert "x-phone-signature" not in response.headers
    assert response.json()["error"] == code


# The checks, in the contract's order.


def test_peer_then_origin_then_signature(phone):
    client, sources, *_ = phone
    stranger = TestClient(client.app, client=("100.100.0.9", 50000))
    response, _ = call(
        stranger,
        "GET",
        "/phone/v1/overview",
        headers={"Origin": "https://example.com", "X-Phone-Signature": "x"},
    )
    unsigned(response, 403, "peer_refused")
    # The Mac's own loopback is no pinned phone either.
    response, _ = call(
        TestClient(client.app, client=("127.0.0.1", 50000)), "GET", "/phone/v1/overview"
    )
    unsigned(response, 403, "peer_refused")
    response, _ = call(
        client,
        "GET",
        "/phone/v1/overview",
        headers={"Origin": "null", "X-Phone-Signature": "x"},
    )
    unsigned(response, 403, "origin_refused")
    response, nonce = call(
        client,
        "GET",
        "/phone/v1/overview",
        headers={"X-Phone-Signature": b64(bytes(32))},
    )
    assert response.status_code == 401
    assert opened(response, nonce)["error"] == "signature_invalid"
    response, nonce = call(client, "GET", "/phone/v1/overview")
    assert response.status_code == 200
    assert sources.calls == [("overview",)]


def test_both_pinned_families_are_served(phone):
    client, *_ = phone
    response, _ = call(
        TestClient(client.app, client=(PHONE4, 50000)), "GET", "/phone/v1/overview"
    )
    assert response.status_code == 200


def test_a_403_is_never_signed_even_with_a_well_formed_nonce(phone):
    client, *_ = phone
    response, _ = call(
        TestClient(client.app, client=("100.100.0.9", 1)), "GET", "/phone/v1/overview"
    )
    unsigned(response, 403, "peer_refused")
    response, _ = call(
        client, "GET", "/phone/v1/overview", headers={"Origin": "https://example.com"}
    )
    unsigned(response, 403, "origin_refused")


@pytest.mark.parametrize(
    "nonce",
    [
        None,
        "short",
        b64(bytes(15)),
        b64(bytes(17)),
        "AAAAAAAAAAAAAAAAAAAAAA==",
        "AAAAAAAAAAAAAAAAAAAAA+",
        "AAAAAAAAAAAAAAAAAAAAAB",
    ],
)
def test_a_missing_or_malformed_nonce_gets_an_unsigned_401(phone, nonce):
    """The last nonce decodes only with non-zero trailing bits: a second spelling of a value."""
    client, *_ = phone
    response = client.get(
        "/phone/v1/overview",
        headers={"X-Phone-Time": str(NOW), "X-Phone-Signature": b64(bytes(32))}
        | ({"X-Phone-Nonce": nonce} if nonce else {}),
    )
    unsigned(response, 401, "signature_missing")


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Phone-Time": None},
        {"X-Phone-Time": "-1"},
        {"X-Phone-Time": "1795713600.5"},
        {"X-Phone-Time": "+1795713600"},
        {"X-Phone-Signature": None},
        {"X-Phone-Signature": "not base64"},
        {"X-Phone-Signature": b64(bytes(31))},
    ],
)
def test_a_missing_or_malformed_time_or_signature_is_signed_once_the_nonce_is_good(
    phone, headers
):
    client, *_ = phone
    response, nonce = call(client, "GET", "/phone/v1/overview", headers=headers)
    assert response.status_code == 401
    assert opened(response, nonce)["error"] == "signature_missing"


def test_a_repeated_header_counts_as_missing(phone):
    client, *_ = phone
    nonce = b64(os.urandom(16))
    response = client.get(
        "/phone/v1/overview",
        headers=[
            ("X-Phone-Nonce", nonce),
            ("X-Phone-Nonce", nonce),
            ("X-Phone-Time", str(NOW)),
            ("X-Phone-Signature", b64(bytes(32))),
        ],
    )
    unsigned(response, 401, "signature_missing")


def test_time_skew_beyond_60_seconds_either_way(phone):
    client, sources, clock, _ = phone
    for skew in (61, -61):
        response, nonce = call(client, "GET", "/phone/v1/overview", time=NOW + skew)
        assert response.status_code == 401
        assert opened(response, nonce) == {
            "error": "time_skew",
            "detail": "The phone's clock is more than 60 seconds off the Mac's.",
            "server_time": "2026-11-26T17:20:00Z",
        }
    for skew in (60, -60):
        response, _ = call(client, "GET", "/phone/v1/overview", time=NOW + skew)
        assert response.status_code == 200


def test_a_reused_nonce_is_refused_and_recorded_only_after_its_signature_passed(phone):
    client, sources, clock, _ = phone
    nonce = b64(os.urandom(16))
    response, _ = call(
        client, "GET", "/phone/v1/overview", nonce=nonce, signing_key=bytes(32)
    )
    assert opened(response, nonce)["error"] == "signature_invalid"
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce)
    assert response.status_code == 200
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce)
    assert response.status_code == 401
    assert opened(response, nonce)["error"] == "nonce_reused"
    # Kept 120 seconds, then forgotten.
    clock.now += 119
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce, time=clock.now)
    assert opened(response, nonce)["error"] == "nonce_reused"
    clock.now += 2
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce, time=clock.now)
    assert response.status_code == 200


def test_a_request_stamped_at_the_window_edge_cannot_be_replayed_at_the_other_edge(
    phone,
):
    """Stamped now + 60 is accepted now and again at now + 120 by the time check: the nonce must
    still be known then (an integer clock, as the edges are)."""
    client, sources, clock, _ = phone
    nonce = b64(os.urandom(16))
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce, time=NOW + 60)
    assert response.status_code == 200
    clock.now = NOW + 120
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce, time=NOW + 60)
    assert response.status_code == 401
    assert opened(response, nonce)["error"] == "nonce_reused"
    # One second later the time check refuses it anyway.
    clock.now = NOW + 121
    response, _ = call(client, "GET", "/phone/v1/overview", nonce=nonce, time=NOW + 60)
    assert opened(response, nonce)["error"] == "time_skew"


def test_the_signature_covers_the_exact_target_and_the_body(phone):
    client, *_ = phone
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
    headers = {
        "X-Phone-Time": str(NOW),
        "X-Phone-Nonce": nonce,
        "X-Phone-Signature": b64(signature),
        "Content-Type": "application/json",
    }
    # Signed for /phone/v1/thread, sent to a percent-encoded spelling of it.
    response = client.post("/phone/v1/%74hread", content=body, headers=headers)
    assert opened(response, nonce)["error"] == "signature_invalid"
    response = client.post("/phone/v1/thread", content=body + b" ", headers=headers)
    assert opened(response, nonce)["error"] == "signature_invalid"
    response = client.post("/phone/v1/thread", content=body, headers=headers)
    assert response.status_code == 200


def test_another_path_is_404_only_once_signed(phone):
    client, *_ = phone
    response, nonce = call(client, "GET", "/api/health", signing_key=bytes(32))
    assert opened(response, nonce)["error"] == "signature_invalid"
    for method, target in (
        ("GET", "/api/health"),
        ("GET", "/phone/v1/thread"),
        ("POST", "/phone/v1/overview"),
        ("GET", "/phone/v1/overview?x=1"),
    ):
        response, nonce = call(client, method, target)
        assert response.status_code == 404
        assert opened(response, nonce)["error"] == "not_found"


def test_not_configured_without_the_app_key():
    listener = PhoneApp(None, [PHONE6], FakeSources())
    response, _ = call(
        TestClient(listener, client=(PHONE6, 1)), "GET", "/phone/v1/overview"
    )
    unsigned(response, 503, "not_configured")


# Seals.


def test_a_sealed_send_round_trip(phone):
    client, sources, *_ = phone
    response, nonce = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "  Pause the contract. Café ✓  "},
    )
    assert response.status_code == 201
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
    client, sources, *_ = phone
    nonce = b64(os.urandom(16))
    response, _ = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        nonce=nonce,
        aad=aad.format(time=NOW, nonce=nonce).encode(),
    )
    assert response.status_code == 400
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
    client, *_ = phone
    response, nonce = call(client, "POST", "/phone/v1/send", body=body)
    assert opened(response, nonce)["error"] == "seal_invalid"


def test_an_envelope_with_another_key_or_a_plaintext_that_is_no_object_is_seal_invalid(
    phone,
):
    client, *_ = phone
    nonce = b64(os.urandom(16))
    aad = f"request\nPOST\n/phone/v1/send\n{NOW}\n{nonce}".encode()
    envelope = json.loads(sealed_body({"project": "deck", "text": "hi"}, aad))
    response, _ = call(
        client,
        "POST",
        "/phone/v1/send",
        body=json.dumps({**envelope, "more": 1}).encode(),
        nonce=nonce,
    )
    assert opened(response, nonce)["error"] == "seal_invalid"
    response, nonce = call(client, "POST", "/phone/v1/send", b'["deck", "hi"]')
    assert opened(response, nonce)["error"] == "seal_invalid"
    response, nonce = call(client, "POST", "/phone/v1/send", b"\xff\xfe")
    assert opened(response, nonce)["error"] == "seal_invalid"


def test_whitespace_in_the_envelope_is_accepted(phone):
    client, *_ = phone
    nonce = b64(os.urandom(16))
    aad = f"request\nPOST\n/phone/v1/send\n{NOW}\n{nonce}".encode()
    spaced = json.dumps(
        json.loads(sealed_body({"project": "deck", "text": "hi"}, aad)), indent=2
    ).encode()
    response, _ = call(client, "POST", "/phone/v1/send", body=spaced, nonce=nonce)
    assert response.status_code == 201


def test_padding_rounds_up_to_256_bytes():
    keys = wire.Keys.from_app_key(APP_KEY)
    for length, padded in ((0, 0), (1, 256), (255, 256), (256, 256), (257, 512)):
        body = wire.seal(keys, b"x" * length, b"aad")
        sealed = unb64(json.loads(body)["sealed"])
        assert len(sealed) == 12 + padded + 16
        assert wire.envelope_size(length) == len(body)


def test_the_listeners_own_code_reproduces_the_contracts_vectors():
    rows = doc_rows()
    keys = wire.Keys.from_app_key(unb64(rows["App key (base64url)"][0]))
    assert keys.signing.hex() == rows["Signing key (hex)"][0]
    assert keys.sealing.hex() == rows["Sealing key (hex)"][0]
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


# Request bodies and their errors.


def test_413_415_and_422_bodies(phone):
    client, sources, *_ = phone
    response, nonce = call(
        client, "POST", "/phone/v1/send", body=b"x" * (32 * 1024 + 1)
    )
    assert response.status_code == 413
    assert opened(response, nonce)["error"] == "too_large"
    response, nonce = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        headers={"Content-Type": "text/plain"},
    )
    assert response.status_code == 415
    assert opened(response, nonce)["error"] == "not_json"
    response, nonce = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        headers={"Content-Type": None},
    )
    assert opened(response, nonce)["error"] == "not_json"
    response, nonce = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        headers={"Content-Type": "Application/JSON; charset=utf-8"},
    )
    assert response.status_code == 201
    for plaintext in (
        {"project": "deck", "text": " \n\t "},
        {"project": "deck", "text": "x" * 4001},
        {"project": "deck", "text": 12},
        {"project": "deck"},
        {"project": "deck", "text": "hi", "urgent": True},
    ):
        response, nonce = call(client, "POST", "/phone/v1/send", plaintext)
        assert response.status_code == 422, plaintext
        assert opened(response, nonce) == {
            "error": "text_invalid",
            "detail": "The text must be 1 to 4000 characters and at most 16 KiB once trimmed, with no other field.",
        }
    response, nonce = call(
        client, "POST", "/phone/v1/send", {"project": "deck", "text": "😀" * 4000}
    )
    assert response.status_code == 201
    response, nonce = call(client, "POST", "/phone/v1/send", {"text": "hi"})
    assert opened(response, nonce)["error"] == "bad_request"
    assert [c for c in sources.calls if c[0] == "send"] == [
        ("send", "deck", "hi"),
        ("send", "deck", "😀" * 4000),
    ]


@pytest.mark.parametrize("text", [b"a\\ud800b", b"\\udfff", b"\\ud83d"])
def test_a_lone_surrogate_in_the_text_is_422_and_reaches_no_command(phone, text):
    client, sources, *_ = phone
    plaintext = b'{"project":"deck","text":"' + text + b'"}'
    response, nonce = call(client, "POST", "/phone/v1/send", plaintext)
    assert response.status_code == 422
    assert opened(response, nonce)["error"] == "text_invalid"
    assert not [c for c in sources.calls if c[0] == "send"]


def test_an_unknown_project_reaches_no_command(phone):
    client, sources, *_ = phone
    for target, plaintext in (
        ("/phone/v1/send", {"project": "--all", "text": "hi"}),
        ("/phone/v1/thread", {"project": "--all", "after": None}),
    ):
        response, nonce = call(client, "POST", target, plaintext)
        assert response.status_code == 404
        assert opened(response, nonce)["error"] == "unknown_project"
    assert sources.calls == [("projects",), ("projects",)]


def test_a_send_to_a_project_without_a_cos_is_409(phone):
    client, sources, *_ = phone
    response, nonce = call(
        client, "POST", "/phone/v1/send", {"project": "meadow", "text": "hi"}
    )
    assert response.status_code == 409
    assert opened(response, nonce)["error"] == "no_cos"
    assert not [c for c in sources.calls if c[0] == "send"]


@pytest.mark.parametrize("after", [True, 0, -1, 10**18, "12", 1.5])
def test_a_bad_after_or_an_extra_field_is_400(phone, after):
    client, sources, *_ = phone
    response, nonce = call(
        client, "POST", "/phone/v1/thread", {"project": "deck", "after": after}
    )
    assert opened(response, nonce)["error"] == "bad_request"
    response, nonce = call(
        client,
        "POST",
        "/phone/v1/thread",
        {"project": "deck", "after": None, "limit": 5},
    )
    assert opened(response, nonce)["error"] == "bad_request"
    assert not [c for c in sources.calls if c[0] == "thread"]


def test_thread_keeps_the_newest_200_or_the_first_200_after(phone):
    client, sources, *_ = phone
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
        client, "POST", "/phone/v1/thread", {"project": "deck", "after": None}
    )
    thread = opened(response, nonce)
    assert [m["id"] for m in thread["messages"]] == list(range(51, 251))
    assert thread["truncated"] is True
    assert thread["messages"][0] == sources.messages[50]
    response, nonce = call(
        client, "POST", "/phone/v1/thread", {"project": "deck", "after": 10}
    )
    thread = opened(response, nonce)
    assert [m["id"] for m in thread["messages"]] == list(range(11, 211))
    assert thread["truncated"] is True
    assert sources.calls[-1] == ("thread", "deck", 10)
    response, nonce = call(
        client, "POST", "/phone/v1/thread", {"project": "deck", "after": 240}
    )
    assert opened(response, nonce) == {
        "project": "deck",
        "messages": sources.messages[240:],
        "truncated": False,
    }
    response, nonce = call(client, "POST", "/phone/v1/thread", {"project": "deck"})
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


def test_a_thread_of_control_characters_is_cut_to_6_mib_from_the_far_end():
    """200 messages of 4000 escaped control characters seal to about 6.13 MiB (F2368)."""
    messages = thread_of("\x01" * 4000)
    newest = fit_thread("deck", messages, False, keep_newest=True)
    assert newest["truncated"] is True
    assert newest["messages"] == messages[-len(newest["messages"]) :]
    first = fit_thread("deck", messages, False, keep_newest=False)
    assert first["messages"] == messages[: len(first["messages"])]
    for fitted in (newest, first):
        assert 150 < len(fitted["messages"]) < 200
        assert wire.envelope_size(len(wire.dumps(fitted))) <= 6 * 1024 * 1024
        # One more message would not have fitted.
        assert (
            wire.envelope_size(
                len(wire.dumps(fitted)) + len(wire.dumps(messages[0])) + 1
            )
            > 6 * 1024 * 1024
        )


def test_the_worst_case_thread_of_four_byte_characters_is_answered_whole(phone):
    client, sources, *_ = phone
    sources.messages = thread_of("😀" * 4000)
    response, nonce = call(
        client, "POST", "/phone/v1/thread", {"project": "deck", "after": None}
    )
    assert response.status_code == 200
    assert 4_000_000 < len(response.content) <= 6 * 1024 * 1024
    thread = opened(response, nonce)
    assert len(thread["messages"]) == 200
    assert thread["truncated"] is False


def test_json_is_utf8_not_escaped(phone):
    client, sources, *_ = phone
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
        client, "POST", "/phone/v1/thread", {"project": "deck", "after": None}
    )
    keys = wire.Keys.from_app_key(APP_KEY)
    raw = wire.open_envelope(keys, response.content, wire.response_aad(200, nonce))
    assert "Café ✓".encode() in raw


# Limits, sources and failures.


def test_rate_limits_with_a_sealed_retry_after(phone):
    client, sources, clock, _ = phone
    for _ in range(10):
        response, _ = call(
            client, "POST", "/phone/v1/send", {"project": "deck", "text": "hi"}
        )
        assert response.status_code == 201
    clock.now += 30
    response, nonce = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        time=clock.now,
    )
    assert response.status_code == 429
    assert opened(response, nonce) == {
        "error": "rate_limited",
        "detail": "Too many requests: wait before trying again.",
        "retry_after": 30,
    }
    for _ in range(50):
        response, _ = call(client, "GET", "/phone/v1/overview", time=clock.now)
        assert response.status_code == 200
    response, nonce = call(client, "GET", "/phone/v1/overview", time=clock.now)
    assert opened(response, nonce)["retry_after"] == 30
    clock.now += 29.5
    response, nonce = call(client, "GET", "/phone/v1/overview", time=int(clock.now))
    assert opened(response, nonce)["retry_after"] == 1
    clock.now += 0.5
    response, _ = call(
        client,
        "POST",
        "/phone/v1/send",
        {"project": "deck", "text": "hi"},
        time=int(clock.now),
    )
    assert response.status_code == 201


def test_refused_requests_do_not_count_toward_the_limit(phone):
    client, *_ = phone
    for _ in range(70):
        call(client, "GET", "/phone/v1/overview", signing_key=bytes(32))
        call(
            TestClient(client.app, client=("100.100.0.9", 1)),
            "GET",
            "/phone/v1/overview",
        )
    response, _ = call(client, "GET", "/phone/v1/overview")
    assert response.status_code == 200


def test_the_overview_is_built_at_most_once_every_15_seconds(phone, monkeypatch):
    client, sources, *_ = phone
    tick = [1000.0]
    monkeypatch.setattr(phone_app.time, "monotonic", lambda: tick[0])
    first, nonce = call(client, "GET", "/phone/v1/overview")
    tick[0] += 14.9
    again, again_nonce = call(client, "GET", "/phone/v1/overview")
    assert opened(again, again_nonce) == opened(first, nonce)
    assert sources.calls == [("overview",)]
    tick[0] += 0.2
    later, later_nonce = call(client, "GET", "/phone/v1/overview")
    assert opened(later, later_nonce)["at"] != opened(first, nonce)["at"]
    assert sources.calls == [("overview",), ("overview",)]


def test_a_failing_source_is_a_sealed_502_with_a_fixed_sentence(phone):
    client, sources, *_ = phone
    sources.failing = {"projects", "overview"}
    response, nonce = call(client, "GET", "/phone/v1/overview")
    assert response.status_code == 502
    assert opened(response, nonce) == {
        "error": "source_failed",
        "detail": "A source on the Mac failed or timed out: try again later.",
    }
    response, nonce = call(
        client, "POST", "/phone/v1/send", {"project": "deck", "text": "hi"}
    )
    assert opened(response, nonce)["error"] == "source_failed"


def test_a_bug_is_a_sealed_500_without_its_text(phone):
    client, sources, *_ = phone
    sources.overview = lambda: 1 / 0
    response, nonce = call(client, "GET", "/phone/v1/overview")
    assert response.status_code == 500
    assert opened(response, nonce) == {
        "error": "internal_error",
        "detail": "The listener failed on this request: its log on the Mac says why.",
    }


def test_the_log_has_no_header_body_or_text(phone, caplog):
    client, *_ = phone
    caplog.set_level("INFO")
    response, nonce = call(
        client, "POST", "/phone/v1/send", {"project": "deck", "text": "secret words"}
    )
    assert response.status_code == 201
    assert "POST '/phone/v1/send' 201" in caplog.text
    for leaked in (
        "secret words",
        "deck",
        nonce,
        PHONE6,
        response.headers["x-phone-signature"],
    ):
        assert leaked not in caplog.text


def test_a_client_that_leaves_mid_body_is_one_log_line_a_minute_without_a_traceback(
    phone, caplog
):
    """A disconnect is not a listener failure: no 'failed', no traceback, no answer."""
    _, _, _, listener = phone
    caplog.set_level("INFO")
    sent = []

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    async def leave():
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/phone/v1/send",
            "raw_path": b"/phone/v1/send",
            "query_string": b"",
            "client": (PHONE6, 50000),
            "headers": [
                (b"x-phone-time", str(NOW).encode()),
                (b"x-phone-nonce", b64(os.urandom(16)).encode()),
                (b"x-phone-signature", b64(bytes(32)).encode()),
            ],
        }
        await listener(scope, receive, send)

    for _ in range(3):
        asyncio.run(leave())
    assert sent == []
    assert caplog.text.count("A client left before its request had arrived") == 1
    assert "Traceback" not in caplog.text
    assert "failed" not in caplog.text
