"""Short-lived, signed intake claims issued by the trusted identity gateway."""

import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Actor:
    kind: str
    subject: str
    org_id: int
    job_id: int | None
    receipt_id: int | None
    expires_at: int


def encode(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class TokenCodec:
    def __init__(self, secret):
        if len(secret) < 32:
            raise ValueError("intake signing key must be at least 32 bytes")
        self.secret = secret

    def issue(self, *, kind, subject, org_id, job_id=None, receipt_id=None, ttl=900, expires_at=None):
        expiry = expires_at if expires_at is not None else int(time.time()) + ttl
        actor = Actor(kind, subject, org_id, job_id, receipt_id, expiry)
        payload = encode(json.dumps({"aud": "hr-agent:intake:v1", **asdict(actor)}, separators=(",", ":")).encode())
        return payload + "." + encode(hmac.digest(self.secret, payload.encode("ascii"), hashlib.sha256))

    def verify(self, token):
        if len(token) > 4096:
            raise ValueError("invalid token")
        try:
            payload, supplied = token.split(".")
            expected = encode(hmac.digest(self.secret, payload.encode("ascii"), hashlib.sha256))
            if not hmac.compare_digest(supplied, expected):
                raise ValueError("invalid token")
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            if claims.pop("aud") != "hr-agent:intake:v1":
                raise ValueError("invalid audience")
            actor = Actor(**claims)
            if actor.expires_at <= time.time() or actor.kind not in ("hr", "admin", "candidate", "receipt"):
                raise ValueError("invalid claims")
            if not isinstance(actor.org_id, int) or actor.org_id < 1 or not actor.subject:
                raise ValueError("invalid claims")
            return actor
        except (AttributeError, binascii.Error, KeyError, TypeError, UnicodeError) as error:
            raise ValueError("invalid token") from error
