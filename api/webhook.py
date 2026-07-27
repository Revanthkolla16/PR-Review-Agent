import os
import json
import hmac
import hashlib
from http.server import BaseHTTPRequestHandler
from qstash import QStash

def verify_github_signature(payload_bytes: bytes, signature_header: str, secret: str) -> bool:
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected_signature = signature_header.split("sha256=")[1]
    mac = hmac.new(secret.encode("utf-8"), msg=payload_bytes, digestmod=hashlib.sha256)
    return hmac.compare_digest(mac.hexdigest(), expected_signature)

class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body_bytes = self.rfile.read(content_length)

        webhook_secret = os.environ.get("GH_WEBHOOK_SECRET")
        if not webhook_secret:
            self._send_response(500, {"error": "GH_WEBHOOK_SECRET is not configured."})
            return

        # 1. Verify X-Hub-Signature-256
        signature_header = self.headers.get("X-Hub-Signature-256", "")
        if not verify_github_signature(body_bytes, signature_header, webhook_secret):
            self._send_response(401, {"error": "Invalid signature."})
            return

        # 2. Parse event and action
        event_type = self.headers.get("X-GitHub-Event", "")
        if event_type != "pull_request":
            self._send_response(200, {"message": f"Ignored event type: {event_type}"})
            return

        try:
            payload = json.loads(body_bytes.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_response(400, {"error": "Invalid JSON payload."})
            return

        action = payload.get("action")
        allowed_actions = {"opened", "synchronize", "reopened"}
        if action not in allowed_actions:
            self._send_response(200, {"message": f"Ignored action: {action}"})
            return

        # 3. Determine process endpoint URL & Enqueue to QStash
        qstash_token = os.environ.get("QSTASH_TOKEN")
        if not qstash_token:
            self._send_response(500, {"error": "QSTASH_TOKEN is not configured."})
            return

        host = self.headers.get("Host") or os.environ.get("VERCEL_URL", "")
        process_url = f"https://{host}/api/process"

        try:
            client = QStash(token=qstash_token)
            client.message.publish_json(
                url=process_url,
                body=payload
            )
        except Exception as e:
            self._send_response(500, {"error": f"Failed to enqueue to QStash: {str(e)}"})
            return

        # 4. Return 200 immediately
        self._send_response(200, {"message": "Enqueued successfully for processing."})

    def do_GET(self):
        self._send_response(200, {"status": "PR Review Agent Webhook Entrypoint Operational"})

    def _send_response(self, status_code: int, data: dict):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))
