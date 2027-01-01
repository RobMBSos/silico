"""Serve Tiny Tapeout Explorer on its own loopback origin, without the studio API."""

import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from harness import cli, lab, litho

STATIC = {
    "viewer.html",
    "web/main.js",
    "web/circuit_viewer.js",
    "web/viewer_ui.js",
    "web/animator.js",
    "web/draggable.js",
    "web/store.js",
    "web/monitor.html",
    "web/gds_worker.js",
    "web/explorer.wasm",
    "vendor/brotli_dec_wasm.js",
    "vendor/brotli_dec_wasm_bg.wasm",
    "vendor/browser_wasi_shim.js",
}
TYPES = {
    ".png": "image/png",
    ".js": "text/javascript",
    ".html": "text/html",
    ".wasm": "application/wasm",
    ".csv": "text/csv",
}


def artifact(name):
    m = re.fullmatch(
        rf"(digital|openems|palace|schematic-(?:{'|'.join(cli.RF_TASKS)}))/([a-f0-9]{{12}})/([\w.]+)",
        name,
    )
    if not m or m[3] not in (
        "mul16.gds",
        "mul16.png",
        "view.png",
        "spiral.s1p",
        "spiral.gds",
        "port-S.csv",
    ):
        return None
    path = lab.LAB / name
    return (
        path
        if path.resolve().is_relative_to(lab.LAB.resolve()) and path.is_file()
        else None
    )


class Viewer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            return self.send_error(403)
        name = urlsplit(self.path).path[1:]
        page = re.fullmatch(r"litho/([a-f0-9]{16})\.html", name)
        if page:
            path = litho.PAGES.get(page[1])
        else:
            path = lab.DEPS / "tiny_explorer" / name if name in STATIC else artifact(name)
        if not path or path.is_symlink() or not path.is_file():
            return self.send_error(404)
        self.send_response(200)
        self.send_header(
            "Content-Type", TYPES.get(path.suffix, "application/octet-stream")
        )
        # A page of LithoView is one file with its own scripts. It may load nothing and reach nothing.
        self.send_header(
            "Content-Security-Policy",
            (
                "default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; "
                "img-src data: blob:; frame-ancestors "
                if page
                else "default-src 'self'; connect-src 'self' blob:; style-src 'unsafe-inline'; "
                "script-src 'self' 'wasm-unsafe-eval'; frame-ancestors "
            )
            + self.server.parent_origin,
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(path.read_bytes())


def serve(port):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Viewer)
    server.parent_origin = f"http://127.0.0.1:{port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
