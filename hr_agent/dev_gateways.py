"""Explicitly launched loopback model and mail fixtures for local integration."""

import argparse
import hashlib
import hmac
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .evaluation_rules import ModelResult
from .model_gateway import LOOPBACK_HOSTS, gateway_request

OUTCOMES = ("sent", "unknown", "failed")
MAX_REQUEST = 2 * 1024 * 1024


def model_result(payload):
    source = next((item for item in payload["evidence"] if item["excerpt"].strip()), None)
    citations = [{"id": source["id"], "quote": source["excerpt"].strip()[:8000].rstrip()}] if source else []
    rationale = "Local fixture using supplied evidence." if source else "No evidence supplied."
    return ModelResult.model_validate({
        "requirements": [{"id": item["id"], "result": "met" if source else "unknown",
                          "rationale": rationale, "citations": citations} for item in payload["requirements"]],
        "dimensions": [{"id": item["id"], "status": "scored" if source else "unknown",
                        "score": 50 if source else None, "rationale": rationale,
                        "strengths": "", "limitations": "Synthetic test output.", "citations": citations}
                       for item in payload["dimensions"]],
    }).model_dump()


class LocalGateways(HTTPServer):
    def __init__(self, port, token, *, send_outcome="sent", reconcile_outcome="sent"):
        self.token = token.encode()
        self.send_outcome = send_outcome
        self.reconcile_outcome = reconcile_outcome
        self.deliveries = {}
        super().__init__(("127.0.0.1", port), GatewayHandler)

    def mail(self, operation, payload):
        key = (payload["accountKey"], payload["idempotencyKey"])
        if not all(isinstance(part, str) and part for part in key):
            raise ValueError("invalid mail key")
        if operation == "/send":
            # An unknown response represents a committed delivery with a lost acknowledgement.
            self.deliveries.setdefault(key, "failed" if self.send_outcome == "failed" else "sent")
            status = self.send_outcome
        else:
            known = self.deliveries.get(key)
            status = (self.reconcile_outcome if known == "sent" else known) or "unknown"
        receipt = "sandbox-" + hashlib.sha256(json.dumps(key).encode()).hexdigest()
        return {"status": status, **({"receipt": receipt} if status == "sent" else {})}


class GatewayHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # No evidence, addresses, request headers or bodies in logs.
        return

    def do_POST(self):
        method = self.path
        if method not in ("/model", "/v1/chat/completions", "/send", "/reconcile"):
            self.send_error(404)
            return
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), b"Bearer " + self.server.token):
            self.send_error(401)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_REQUEST:
                self.send_error(413)
                return
            self.connection.settimeout(5)
            payload = json.loads(self.rfile.read(size))
            if method == "/model":
                result = model_result(payload)
            elif method == "/v1/chat/completions":
                data = json.loads(next(message["content"] for message in payload["messages"] if message["role"] == "user"))
                result = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(model_result(data))}}]}
            else:
                result = self.server.mail(method, payload)
                if method == "/send" and result["status"] == "unknown":
                    self.close_connection = True
                    return
        except (KeyError, TypeError, ValueError, StopIteration, TimeoutError, RecursionError):
            self.send_error(400)
            return
        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def send_reply(base, provider, payload, secret):
    parsed = urlsplit(base)
    if (parsed.hostname not in LOOPBACK_HOSTS or parsed.scheme != "http"
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("reply target must be a local HTTP application base URL")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", provider) or len(secret) < 32:
        raise ValueError("invalid fixture provider or webhook secret")
    body = json.dumps(payload, ensure_ascii=False).encode()
    timestamp = str(int(time.time()))
    signature = hmac.digest(secret, timestamp.encode() + b"." + body, "sha256").hex()
    opener, request = gateway_request(base.rstrip("/") + "/api/v1/webhooks/mail/" + provider, {
        "Content-Type": "application/json", "X-HR-Timestamp": timestamp, "X-HR-Signature": signature,
    }, body)
    with opener.open(request, timeout=10) as response:
        return response.status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--send-outcome", choices=OUTCOMES, default="sent")
    serve.add_argument("--reconcile-outcome", choices=OUTCOMES, default="sent")
    reply = commands.add_parser("reply")
    reply.add_argument("--app", required=True)
    reply.add_argument("--provider", required=True)
    reply.add_argument("--payload", required=True, type=Path)
    args = parser.parse_args(argv)
    if os.getenv("HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY") != "1":
        parser.error("set HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY=1 for local fixtures")
    if args.command == "serve":
        token = os.getenv("HR_AGENT_DEV_GATEWAY_TOKEN")
        if not token:
            parser.error("set HR_AGENT_DEV_GATEWAY_TOKEN to a local test credential")
        with LocalGateways(args.port, token, send_outcome=args.send_outcome,
                           reconcile_outcome=args.reconcile_outcome) as server:
            print(f"Local fixtures on http://127.0.0.1:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    else:
        try:
            print(send_reply(args.app, args.provider, json.loads(args.payload.read_text(encoding="utf-8")),
                             os.getenv("HR_AGENT_MAIL_WEBHOOK_SECRET", "").encode()))
        except (OSError, ValueError):
            parser.exit(1, "Sandbox reply failed. Check the local URL, payload and test secret.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
