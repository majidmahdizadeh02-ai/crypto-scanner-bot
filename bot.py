"""Retired Render entrypoint (v4-v7). Signals now come from bot8.py on GitHub Actions (scan8.yml).
This stub only answers the health check and sends nothing to Telegram."""
import os
from http.server import BaseHTTPRequestHandler, HTTPServer


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ok - retired; v8 runs on GitHub Actions")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), Health).serve_forever()
