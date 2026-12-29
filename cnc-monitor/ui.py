#!/usr/bin/env python3
"""Web UI for the CNC Monitor add-on, served through HA ingress.

Ingress means Home Assistant proxies this panel behind its own auth, so no
port is exposed on the LAN. All paths in the page must be relative - HA
serves it under a generated prefix that changes.
"""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("INGRESS_PORT", "8099"))
HERE = Path(__file__).parent
# The installer's own logo, used instead of the bundled one when present.
CUSTOM_LOGO = Path("/share/cnc-monitor/logo.svg")

# Served from their own routes. osifont is LGPL v3 with font exception:
# https://github.com/hikikomori82/osifont
ASSETS = {
    "/font.woff": ("osifont-lgpl3fe.woff", "font/woff"),
}

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CNC Monitor</title>
<style>
@font-face { font-family: 'osifont'; src: url(./font.woff) format('woff'); font-display: swap; }
:root { color-scheme: light dark; --bg: #f4f5f7; --card: #fff; --text: #1c2430; --muted: #5d6878; --line: #dde1e8; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111418; --card: #1a1f26; --text: #e8ebf0; --muted: #9aa5b5; --line: #2b323c; }
}
body { margin: 0; padding: 24px 16px; background: var(--bg); color: var(--text);
       font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 640px; margin: 0 auto; }
header { display: flex; align-items: center; gap: 16px; margin-bottom: 20px; }
header img { width: 72px; height: 72px; }
header.banner { display: block; text-align: center; }
header.banner img { width: 100%; max-width: 480px; height: auto; }
header.banner h1 { margin-top: 8px; font-size: 1.2rem; color: var(--muted); }
h1 { margin: 0; font-family: 'osifont', system-ui, sans-serif; font-size: 1.8rem; }
section { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 16px; }
h2 { margin: 0 0 6px; font-size: 1rem; }
p { margin: 0; color: var(--muted); }
</style>
</head>
<body>
<main>
__HEADER__
  <section>
    <h2>Machine status</h2>
    <p>Not connected yet. Live status arrives in a later version.</p>
  </section>
</main>
</body>
</html>
"""


DEFAULT_HEADER = """  <header>
    <img src="./logo.svg" alt="EasyPz CNC Monitor logo">
    <h1>EasyPz CNC Monitor</h1>
  </header>"""

# A custom logo is usually wide and carries its own name, so it gets a banner.
CUSTOM_HEADER = """  <header class="banner">
    <img src="./logo.svg" alt="Logo">
    <h1>CNC Monitor</h1>
  </header>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            header = CUSTOM_HEADER if CUSTOM_LOGO.is_file() else DEFAULT_HEADER
            self._send(PAGE.replace("__HEADER__", header).encode(),
                       "text/html; charset=utf-8", "no-store")
        elif path == "/logo.svg":
            logo = CUSTOM_LOGO if CUSTOM_LOGO.is_file() else HERE / "logo.svg"
            self._send(logo.read_bytes(), "image/svg+xml", "no-cache")
        elif path in ASSETS:
            name, content_type = ASSETS[path]
            self._send((HERE / name).read_bytes(), content_type, "max-age=86400")
        else:
            self.send_error(404)

    def _send(self, body, content_type, cache):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # one log line per page load is noise in the add-on log


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
