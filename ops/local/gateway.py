"""Offline, bounded selector fixture. Never call an external model."""

import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer

MAX_BODY = 16_384


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok\n")

    def do_POST(self):
        if self.path != "/select":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= size <= MAX_BODY:
                raise ValueError
            request = json.loads(self.rfile.read(size))
            candidates = request.get("candidates")
            if (
                request.get("schema_version") != 1
                or not isinstance(candidates, list)
                or len(candidates) > 10
            ):
                raise ValueError
            keys = [item.get("candidate_key") for item in candidates if isinstance(item, dict)]
            if len(keys) != len(candidates) or any(
                not isinstance(key, str) or re.fullmatch(r"[a-f0-9]{64}", key) is None
                for key in keys
            ):
                raise ValueError
            selected = keys[:1]
            payload = json.dumps(
                {"schema_version": 1, "selected_candidate_keys": selected}
            ).encode()
        except (ValueError, TypeError, json.JSONDecodeError):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
