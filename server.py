"""Web server cho Event Feedback Analysis — chỉ dùng thư viện chuẩn Python.

Chạy:  python server.py            (mặc định http://127.0.0.1:8000, tự mở trình duyệt)
       python server.py --port 9000 --no-browser
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from analyzer import DEFAULT_SETTINGS, analyze, parse_records
from analyzer.io import incidents_csv, issues_csv

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")
SAMPLE = os.path.join(ROOT, "data", "sample_feedback.csv")
MAX_BODY = 10 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    server_version = "FeedbackAnalyzer/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("  %s %s\n" % (self.command, self.path))

    # ------------------------------------------------------------ helpers
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status=200):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, msg, status=400):
        self._json({"error": msg}, status)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("Request too large (max 10 MB).")
        raw = self.rfile.read(n) if n else b"{}"
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    # ------------------------------------------------------------ routes
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/sample":
            with open(SAMPLE, encoding="utf-8") as f:
                return self._json({"records": parse_records(f.read(), "sample.csv"),
                                   "event": "Tech Summit 2025"})
        if path == "/api/defaults":
            return self._json({"settings": DEFAULT_SETTINGS})
        if path == "/":
            path = "/index.html"
        full = os.path.normpath(os.path.join(STATIC, path.lstrip("/")))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            return self._error("Not found", 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._body()
            if path == "/api/analyze":
                records = body.get("records") or []
                if not isinstance(records, list):
                    raise ValueError("'records' must be a list.")
                return self._json(analyze(records, body.get("settings")))
            if path == "/api/import":
                return self._json({"records": parse_records(body.get("content", ""),
                                                            body.get("filename", ""))})
            if path == "/api/export":
                result = analyze(body.get("records") or [], body.get("settings"))
                kind = body.get("kind", "incidents")
                text = incidents_csv(result) if kind == "incidents" else issues_csv(result)
                return self._send(200, ("﻿" + text).encode("utf-8"), "text/csv; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="{kind}.csv"'})
            return self._error("Not found", 404)
        except (ValueError, KeyError, TypeError) as e:
            return self._error(str(e), HTTPStatus.BAD_REQUEST)
        except Exception as e:  # pragma: no cover
            return self._error(f"Server error: {e}", 500)


def main():
    ap = argparse.ArgumentParser(description="Event Feedback Analysis web app")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"Event Feedback Analysis running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
