"""Seal a secret value into the repo so only holders of another secret can open it.

Used for the renewed YouTube refresh token: the re-authorisation workflow exchanges the sign-in
code and stores the new token here, sealed with a key derived from YT_CLIENT_SECRET (a GitHub
secret), so nobody has to copy the token by hand. Stdlib only: HMAC-SHA256 keystream + MAC.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os


def _keys(secret: str) -> tuple[bytes, bytes]:
    root = hashlib.sha256(("sealed-v1:" + secret).encode()).digest()
    return (hmac.new(root, b"enc", hashlib.sha256).digest(),
            hmac.new(root, b"mac", hashlib.sha256).digest())


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out, i = b"", 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return out[:n]


def seal(value: str, secret: str) -> str:
    ek, mk = _keys(secret)
    nonce = os.urandom(16)
    data = value.encode()
    ct = bytes(a ^ b for a, b in zip(data, _stream(ek, nonce, len(data))))
    tag = hmac.new(mk, nonce + ct, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ct).decode()


def unseal(blob: str, secret: str) -> str:
    ek, mk = _keys(secret)
    raw = base64.urlsafe_b64decode(blob.strip())
    nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
    if not hmac.compare_digest(tag, hmac.new(mk, nonce + ct, hashlib.sha256).digest()):
        raise ValueError("sealed value does not match this secret")
    return bytes(a ^ b for a, b in zip(ct, _stream(ek, nonce, len(ct)))).decode()
