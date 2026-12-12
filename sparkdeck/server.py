"""HTTP server: config UI (static) + JSON API + on-the-fly PNG renders."""
import base64
import io
import json
import logging
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import render
from .catalog_api import catalog_payload
from .config import KEY_STYLES

log = logging.getLogger("sparkdeck.server")

UI_HTML_PATH = None  # set by daemon


class Handler(BaseHTTPRequestHandler):
    store = None
    config = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json", cache=False):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if not cache else "max-age=5")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/":
                with open(UI_HTML_PATH, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if path == "/api/catalog":
                return self._send(200, json.dumps(catalog_payload(KEY_STYLES)).encode())
            if path == "/api/snapshot":
                return self._send(200, json.dumps(self.store.snapshot()).encode())
            if path == "/api/config":
                return self._send(200, json.dumps(self.config.get()).encode())
            if path == "/api/render":
                return self._render(qs)
        except Exception as e:
            log.exception("GET %s failed", path)
            return self._send(500, json.dumps({"error": str(e)}).encode())
        return self._send(404, b'{"error":"not found"}')

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/config":
            length = int(self.headers.get("Content-Length", 0))
            try:
                data = json.loads(self.rfile.read(length))
                assert isinstance(data.get("pages"), list) and data["pages"]
                self.config.save(data)
                return self._send(200, json.dumps({"ok": True}))
            except Exception as e:
                return self._send(400, json.dumps({"error": str(e)}).encode())
        return self._send(404, b'{"error":"not found"}')

    def _render(self, qs):
        kind = qs.get("type", ["key"])[0]
        page = int(qs.get("page", [0])[0])
        idx = int(qs.get("i", [0])[0])
        cfg = None
        if "cfg" in qs:  # unsaved-edit preview: base64 JSON of the item
            raw = qs["cfg"][0]
            raw += "=" * (-len(raw) % 4)
            cfg = json.loads(base64.urlsafe_b64decode(raw))
        pages = self.config.get()["pages"]
        page_cfg = pages[min(page, len(pages) - 1)]
        if kind == "key":
            item = cfg or page_cfg["keys"][min(idx, 7)]
            mid = item.get("metric", "sys.cpu")
            img = render.draw_key(self.store, mid, item)
        elif kind == "dial":
            item = cfg or page_cfg["dials"][min(idx, 3)]
            img = render.draw_dial(self.store, item.get("metric", "sys.cpu"), item)
        elif kind == "strip":
            ids = cfg.get("metrics") if cfg else page_cfg.get("strip", [])
            img = render.draw_strip(self.store, ids, page_name=page_cfg.get("name", ""))
        elif kind == "deck":
            img = render.compose_deck(self.store, cfg or page_cfg)
        else:
            return self._send(400, b'{"error":"bad type"}')
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return self._send(200, buf.getvalue(), "image/png")


def serve(store, config, port=5660, ui_html="ui/index.html"):
    Handler.store = store
    Handler.config = config
    global UI_HTML_PATH
    UI_HTML_PATH = ui_html
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    log.info("config UI on http://0.0.0.0:%d", port)
    httpd.serve_forever()
