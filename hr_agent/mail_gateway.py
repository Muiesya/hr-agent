"""Mail gateway abstraction with a safe unknown outcome on interrupted sends."""

import json
from dataclasses import dataclass
from http.client import HTTPException
from typing import Literal, Protocol
from urllib.parse import urlsplit

from .model_gateway import allowed_gateway_url, gateway_request


@dataclass(frozen=True)
class MailOutcome:
    status: Literal["sent", "failed", "unknown"]
    receipt: str | None = None


class MailProvider(Protocol):
    def send(self, payload: dict) -> MailOutcome: ...

    def reconcile(self, payload: dict) -> MailOutcome: ...


class MailGateway:
    def __init__(self, endpoint=None, token=None):
        if endpoint:
            parsed = urlsplit(endpoint)
            if not allowed_gateway_url(parsed):
                raise ValueError("mail gateway must be an HTTPS URL without embedded credentials")
            if parsed.query or parsed.fragment or not token:
                raise ValueError("mail gateway URL or credentials are invalid")
        self.endpoint = endpoint.rstrip("/") if endpoint else None
        self.token = token

    def send(self, payload):
        return self.call("send", payload)

    def reconcile(self, payload):
        return self.call("reconcile", payload)

    def call(self, operation, payload):
        if not self.endpoint:
            return MailOutcome("unknown")
        try:
            opener, request = gateway_request(
                f"{self.endpoint}/{operation}", {"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
                json.dumps(payload).encode(),
            )
            with opener.open(request, timeout=15) as response:
                body = response.read(65537)
                if len(body) > 65536:
                    return MailOutcome("unknown")
                result = json.loads(body)
            status = result["status"]
            receipt = result.get("receipt")
            if status == "sent" and isinstance(receipt, str) and 0 < len(receipt) <= 255:
                return MailOutcome("sent", receipt)
            if status == "failed":
                return MailOutcome("failed")
        except (OSError, HTTPException, KeyError, TypeError, ValueError):
            pass
        return MailOutcome("unknown")


def build_mail_gateway(endpoint=None, token=None, *, provider="gateway") -> MailProvider:
    if provider == "gateway":
        return MailGateway(endpoint, token)
    raise ValueError("unsupported mail gateway provider")
