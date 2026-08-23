"""In-memory HTTP server that serves the latest Amap map HTML.

The flet_webview ``load_html`` method only works on Android/iOS/macOS, so on
web/desktop platforms the map is opened in a new browser tab instead. This
module publishes the most recent map document at a stable URL.
"""

from __future__ import annotations

import http.server
import threading

_latest_html = "<!doctype html><html><body>no map yet</body></html>"
_server: http.server.ThreadingHTTPServer | None = None


class _MapHandler(http.server.BaseHTTPRequestHandler):
    """Serve the latest map HTML on every GET request."""

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        body = _latest_html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        """Silence request logging."""


def _ensure_server() -> http.server.ThreadingHTTPServer:
    global _server
    if _server is None:
        _server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MapHandler)
        threading.Thread(target=_server.serve_forever, daemon=True).start()
    return _server


def publish(html: str) -> str:
    """Store the latest map HTML and return its stable URL."""
    global _latest_html
    _latest_html = html
    port = _ensure_server().server_port
    return f"http://127.0.0.1:{port}/map"
