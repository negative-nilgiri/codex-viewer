"""Recompute docs/phone-api.md's test vectors from their inputs, so the doc cannot drift."""

import base64
import hashlib
import hmac
import json
import re
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from session_viewer_backend.phone import app as phone_app
from session_viewer_backend.phone import wire

DOC = Path(__file__).parents[2] / "docs" / "phone-api.md"


def doc_rows():
    """Each table row of the "Test vector" part, label -> its backquoted values."""
    text = DOC.read_text(encoding="utf-8")
    section = text[text.index("**Test vector**") : text.index("**What the app does with an answer")]
    rows = {}
    for line in section.splitlines():
        if match := re.match(r"\| (.+?) \| (.+) \|$", line):
            label, value = match.groups()
            rows[label] = re.findall(r"`([^`]*)`", value)
    return rows


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def derive(app_key, info, length=32):
    return HKDF(hashes.SHA256(), length, b"", info.encode()).derive(app_key)


CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def crockford(data):
    """A canonical ULID: the bytes as one big-endian integer, in 26 base-32 digits."""
    number = int.from_bytes(data, "big")
    return "".join(CROCKFORD[(number >> 5 * i) & 31] for i in reversed(range(26)))


def lines(value):
    return value.replace("\\n", "\n").encode()


def test_chacha20poly1305_matches_rfc_8439_section_2_8_2():
    plaintext = (
        b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the"
        b" future, sunscreen would be it."
    )
    sealed = ChaCha20Poly1305(bytes(range(0x80, 0xA0))).encrypt(
        bytes.fromhex("070000004041424344454647"),
        plaintext,
        bytes.fromhex("50515253c0c1c2c3c4c5c6c7"),
    )
    assert sealed.hex() == (
        "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d6"
        "3dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b36"
        "92ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc"
        "3ff4def08e4b7a9de576d26586cec64b6116"
        "1ae10b594f09e26a7e902ecbd0600691"
    )


def test_key_derivation_and_get_signature():
    rows = doc_rows()
    app_key = unb64(rows["App key (base64url)"][0])
    assert app_key == bytes(range(32))
    assert derive(app_key, "phone-api v1 sign").hex() == rows["Signing key (hex)"][0]
    assert derive(app_key, "phone-api v1 seal").hex() == rows["Sealing key (hex)"][0]

    request_line, time, nonce = rows["Request"]
    method, target = request_line.split(" ")
    time = time.removeprefix("X-Phone-Time: ")
    nonce = nonce.removeprefix("X-Phone-Nonce: ")
    assert unb64(nonce) == bytes(range(0xA0, 0xB0))
    request_string = f"{method}\n{target}\n{time}\n{nonce}\n{hashlib.sha256(b'').hexdigest()}"
    signature = hmac.digest(derive(app_key, "phone-api v1 sign"), request_string.encode(), "sha256")
    assert b64(signature) == rows["`X-Phone-Signature`"][0]


def check_sealed(rows, side, sealing_key, aad):
    """Seal the side's plaintext with its fixed nonce, padded, and compare every row."""
    plaintext = rows[f"{side}: plaintext"][0].encode()
    assert len(plaintext) == int(rows[f"{side}: plaintext bytes, unpadded"][0])
    assert len(plaintext) % 256
    padded = plaintext + b" " * (-len(plaintext) % 256)
    assert len(padded) == int(rows[f"{side}: plaintext bytes, padded"][0])
    assert aad == lines(rows[f"{side}: associated data"][0])

    nonce = bytes.fromhex(rows[f"{side}: AEAD nonce (hex)"][0])
    sealed = nonce + ChaCha20Poly1305(sealing_key).encrypt(nonce, padded, aad)
    body = json.dumps({"sealed": b64(sealed)}, separators=(",", ":")).encode()
    assert body.decode() == rows[f"{side}: body as sent"][0]
    assert hashlib.sha256(body).hexdigest() == rows[f"{side}: body SHA-256 (hex)"][0]

    # The receiving side's view: parse the envelope, open it, strip the padding.
    envelope = json.loads(body)
    assert list(envelope) == ["sealed"]
    opened = unb64(envelope["sealed"])
    assert ChaCha20Poly1305(sealing_key).decrypt(opened[:12], opened[12:], aad) == padded
    assert json.loads(padded) == json.loads(plaintext)
    return plaintext, body


def test_sealed_send_and_its_response():
    rows = doc_rows()
    app_key = unb64(rows["App key (base64url)"][0])
    signing_key = derive(app_key, "phone-api v1 sign")
    sealing_key = derive(app_key, "phone-api v1 seal")

    method, target = rows["Request: method and target"][0].split(" ")
    time = rows["Request: `X-Phone-Time`"][0]
    nonce = rows["Request: `X-Phone-Nonce`"][0]
    assert unb64(nonce) == bytes(range(0xB0, 0xC0))

    plaintext, body = check_sealed(
        rows, "Request", sealing_key, f"request\n{method}\n{target}\n{time}\n{nonce}".encode()
    )
    assert hashlib.sha256(plaintext).hexdigest() == rows["Request: plaintext SHA-256 (hex)"][0]
    # Multi-byte UTF-8, so padding by a character count gives other bytes.
    assert len(plaintext.decode()) < len(plaintext)
    assert plaintext == json.dumps(
        json.loads(plaintext), ensure_ascii=False, separators=(",", ":")
    ).encode()
    request_string = f"{method}\n{target}\n{time}\n{nonce}\n{hashlib.sha256(body).hexdigest()}"
    signature = hmac.digest(signing_key, request_string.encode(), "sha256")
    assert b64(signature) == rows["Request: `X-Phone-Signature`"][0]

    status = rows["Response: status"][0]
    _, body = check_sealed(rows, "Response", sealing_key, f"response\n{status}\n{nonce}".encode())
    response_string = f"response\n{status}\n{nonce}\n{hashlib.sha256(body).hexdigest()}"
    signature = hmac.digest(signing_key, response_string.encode(), "sha256")
    assert b64(signature) == rows["Response: `X-Phone-Signature`"][0]


def test_relay_token_and_session_id_derive_from_the_app_key():
    rows = doc_rows()
    app_key = unb64(rows["App key (base64url)"][0])

    token = b64(derive(app_key, "phone-api v1 relay token"))
    assert token == rows["Phone token (base64url)"][0]
    # The shape the relay accepts (marchu relay/src/conn.rs, is_token).
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)

    session = derive(app_key, "phone-api v1 relay session", 16)
    assert session.hex() == rows["Session id (hex, before base32)"][0]
    session_id = crockford(session)
    assert session_id == rows["Session id (Crockford base32)"][0]
    # The shape the relay accepts (conn.rs, is_ulid), and a canonical ULID's first digit.
    assert len(session_id) == 26 and set(session_id) <= set(CROCKFORD)
    assert session_id[0] in "01234567"
    assert int("".join(f"{CROCKFORD.index(c):05b}" for c in session_id), 2) == int(session.hex(), 16)


def doc_frames():
    """The framing vector's two frames, as written in the doc."""
    text = DOC.read_text(encoding="utf-8")
    section = text[text.index("**Framing vector:**") : text.index("**What the app does with an answer")]
    return [line for line in section.splitlines() if line.startswith('{"type":')]


def frame(fields):
    return json.dumps(fields, separators=(",", ":"))


def test_framing_vector_carries_the_sealed_envelope_vector_unchanged():
    rows = doc_rows()
    request_frame, response_frame = doc_frames()
    method, target = rows["Request: method and target"][0].split(" ")
    nonce = rows["Request: `X-Phone-Nonce`"][0]
    request_body = rows["Request: body as sent"][0]
    response_body = rows["Response: body as sent"][0]

    assert request_frame == frame({
        "type": "request",
        "method": method,
        "target": target,
        "time": rows["Request: `X-Phone-Time`"][0],
        "nonce": nonce,
        "signature": rows["Request: `X-Phone-Signature`"][0],
        "body": request_body,
    })
    assert response_frame == frame({
        "type": "response",
        "nonce": nonce,
        "status": int(rows["Response: status"][0]),
        "signature": rows["Response: `X-Phone-Signature`"][0],
        "body": response_body,
    })

    for side, text in (("Request", request_frame), ("Response", response_frame)):
        assert len(text.encode()) == int(rows[f"{side} frame: bytes"][0])
        assert hashlib.sha256(text.encode()).hexdigest() == rows[f"{side} frame: SHA-256 (hex)"][0]
        # What is hashed and signed is the decoded body: v0.5's bytes, so its signatures hold.
        body = json.loads(text)["body"].encode()
        assert len(body) == int(rows[f"{side} frame: decoded `body` bytes"][0])
        assert hashlib.sha256(body).hexdigest() == rows[f"{side}: body SHA-256 (hex)"][0]


def test_size_cap_keeps_every_response_frame_within_the_relays_1_mib(monkeypatch):
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    _, response_frame = doc_frames()
    overhead = len(response_frame) - len(json.loads(response_frame)["body"])
    cap = (1 << 20) - overhead  # conn.rs: MAX_FRAME = 1 << 20
    assert f"minus the {overhead} bytes a response frame adds" in text
    assert f"no response envelope exceeds **{cap:,} bytes** as sent" in text

    # The overhead is the same for any sealed answer: a 3-digit status, a 22-character nonce
    # and a 43-character signature around an envelope whose only escapes are its 4 quotes.
    largest = max(p for p in range(0, cap, 256) if wire.envelope_size(p) <= cap)
    envelope = '{"sealed":"' + "A" * (wire.envelope_size(largest) - 13) + '"}'
    widest = frame({
        "type": "response",
        "nonce": "A" * 22,
        "status": 502,
        "signature": "A" * 43,
        "body": envelope,
    })
    assert len(widest.encode()) - len(envelope) == overhead
    assert len(widest.encode()) <= 1 << 20

    # How many of the longest messages one thread answer holds under the cap.
    monkeypatch.setattr(phone_app, "MAX_ENVELOPE", cap)
    fit = {}
    for kind, character in (("ascii", "a"), ("four_bytes", "\U0001f680"), ("control", "\x01")):
        message = {
            "id": 10**17,
            "at": "2026-11-26T15:31:07Z",
            "from": "cos",
            "answers": 10**17,
            "settles": None,
            "text": character * 4000,
        }
        fit[kind] = len(phone_app.fit_thread("p" * 64, [message] * 200, False, True)["messages"])
    assert (
        f"{fit['ascii']} messages fit when the text is ASCII, {fit['four_bytes']} when every"
        f" character takes 4 bytes, and {fit['control']} when every character is a control"
        " character"
    ) in text
