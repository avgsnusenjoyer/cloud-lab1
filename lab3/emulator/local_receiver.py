"""Local stand-in for the cloud ingest API, used to develop and test the emulator.

Implements the same contract as the cloud receiver:
  POST /measurements  -> 202 {"message_id": ...} | 400 {"error": ..., "details": [...]} | 403
  POST /uploads       -> 200 {"upload_url": ..., "object_key": ...}
  PUT  /blobs/<key>   -> 200 (stores nothing, just counts bytes)

Usage: API_KEY=dev-key python local_receiver.py [port]
"""

from __future__ import annotations

import hmac
import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_KEY = os.environ.get("API_KEY", "dev-key")
SENSOR_TYPES = {"temperature", "humidity", "illuminance", "camera"}

stats = {"accepted": 0, "rejected": 0, "unauthorized": 0, "blob_bytes": 0}
lock = threading.Lock()


def validate(body: object) -> list[str]:
    if not isinstance(body, dict):
        return ["body must be a JSON object"]
    errors = []
    if not isinstance(body.get("sensor_id"), str) or not body.get("sensor_id"):
        errors.append("sensor_id: required non-empty string")
    if body.get("sensor_type") not in SENSOR_TYPES:
        errors.append(f"sensor_type: must be one of {sorted(SENSOR_TYPES)}")
    if isinstance(body.get("value"), bool) or not isinstance(body.get("value"), (int, float)):
        errors.append("value: required number")
    if not isinstance(body.get("unit"), str) or not body.get("unit"):
        errors.append("unit: required non-empty string")
    loc = body.get("location")
    if not isinstance(loc, dict) or not all(isinstance(loc.get(k), (int, float)) for k in ("lat", "lon")):
        errors.append("location: object with numeric lat and lon required")
    ts = body.get("measured_at")
    try:
        if not isinstance(ts, str) or datetime.fromisoformat(ts).utcoffset() is None:
            raise ValueError
    except ValueError:
        errors.append("measured_at: ISO 8601 timestamp with UTC offset required")
    return errors


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("content-length", 0)))

    def _authorized(self) -> bool:
        if hmac.compare_digest(self.headers.get("x-api-key", ""), API_KEY):
            return True
        with lock:
            stats["unauthorized"] += 1
        self._send(403, {"message": "Forbidden"})
        return False

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            return
        raw = self._body()
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = None
        if self.path == "/measurements":
            errors = validate(body) if body is not None else ["body must be valid JSON"]
            with lock:
                stats["rejected" if errors else "accepted"] += 1
            if errors:
                self._send(400, {"error": "validation_failed", "details": errors})
            else:
                self._send(202, {"message_id": str(uuid.uuid4()), "status": "queued"})
        elif self.path == "/uploads":
            key = f"camera/{(body or {}).get('sensor_id', 'unknown')}/{uuid.uuid4()}.png"
            host = self.headers.get("host")
            self._send(200, {"upload_url": f"http://{host}/blobs/{key}", "object_key": key, "expires_in": 300})
        else:
            self._send(404, {"message": "Not Found"})

    def do_PUT(self) -> None:  # noqa: N802
        size = len(self._body())
        with lock:
            stats["blob_bytes"] += size
        self._send(200, {"stored": size})

    def log_message(self, *args) -> None:  # silence per-request logging
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 256  # listen backlog; the default 5 drops bursts of new connections
    daemon_threads = True


def report() -> None:
    while True:
        time.sleep(5)
        with lock:
            print(f"[receiver] {stats}", flush=True)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    threading.Thread(target=report, daemon=True).start()
    print(f"[receiver] listening on http://127.0.0.1:{port} (API_KEY={API_KEY!r})", flush=True)
    Server(("127.0.0.1", port), Handler).serve_forever()
