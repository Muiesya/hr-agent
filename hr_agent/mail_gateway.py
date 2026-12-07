"""Mail gateway abstraction with a safe unknown outcome on interrupted sends."""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from .model_gateway import NoRedirect


@dataclass(frozen=True)
class MailOutcome:
    status: Literal["sent", "failed", "unknown"]
    receipt: str | None = None


class MailGateway:
    def __init__(self, endpoint=None, token=None):
        if endpoint:
            parsed = urlsplit(endpoint)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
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
        request = urllib.request.Request(
            f"{self.endpoint}/{operation}", data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
        )
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as response:
                result = json.loads(response.read(65536))
            status = result["status"]
            receipt = result.get("receipt")
            if status == "sent" and isinstance(receipt, str) and 0 < len(receipt) <= 255:
                return MailOutcome("sent", receipt)
            if status == "failed":
                return MailOutcome("failed")
        except (OSError, KeyError, TypeError, ValueError):
            pass
        return MailOutcome("unknown")
