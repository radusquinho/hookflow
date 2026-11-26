"""HMAC-SHA256 signatures, the same scheme GitHub and Stripe use for webhooks."""

import hashlib
import hmac


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(body: bytes, secret: str, header: str | None) -> bool:
    if not header:
        return False
    # compare_digest takes the same time whatever the input, so the signature cannot be guessed byte by byte.
    return hmac.compare_digest(sign(body, secret), header)
