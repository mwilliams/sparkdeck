"""HTTP server: config UI (static) + JSON API + on-the-fly PNG renders."""
import base64
import io
import json
import logging
import urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import render
from .catalog_api import catalog_payload
from .config import ConfigError, DEFAULT_CONFIG, KEY_STYLES, validate_config
from .panels import default_panels, page_navigation

log = logging.getLogger("sparkdeck.server")

UI_HTML_PATH = None  # set by daemon


class Handler(BaseHTTPRequestHandler):
    store = None
    config = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json", cache=False, etag=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache" if etag else ("max-age=5" if cache else "no-store"))
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/":
                with open(UI_HTML_PATH, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            assets = {
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
                "/vendor/pico.min.css": ("vendor/pico.min.css", "text/css; charset=utf-8"),
            }
            if path in assets:
                name, content_type = assets[path]
                return self._send(200, Path(UI_HTML_PATH).parent.joinpath(name).read_bytes(),
                                  content_type)
            if path == "/api/live-frame":
                frame = self.store.get_live_frame()
                if frame is None:
                    return self._send(503, b'{"error":"Waiting for a physical deck frame"}')
                version, png = frame
                etag = f'"{version}"'
                if self.headers.get("If-None-Match") == etag:
                    return self._send(304, b"", "image/png", etag=etag)
                return self._send(200, png, "image/png", etag=etag)
            if path == "/api/catalog":
                return self._send(200, json.dumps(catalog_payload(KEY_STYLES)).encode())
            if path == "/api/snapshot":
                return self._send(200, json.dumps(self.store.snapshot()).encode())
            if path == "/api/panels":
                return self._send(200, json.dumps(default_panels()))
            if path == "/api/defaults":
                return self._send(200, json.dumps(DEFAULT_CONFIG))
            if path == "/api/config":
                return self._send(200, json.dumps(self.config.get()).encode())
            if path == "/api/render":
                return self._render(qs)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            log.exception("GET %s failed", path)
            return self._send(500, json.dumps({"error": str(e)}).encode())
        return self._send(404, b'{"error":"not found"}')

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/api/deck/page":
            return self._send(404, b'{"error":"not found"}')
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
            self.close_connection = True
            return self._send(403, b'{"error":"Cross-origin deck controls are disabled"}')
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 128 or self.headers.get_content_type() != "application/json":
                self.close_connection = True
                raise ValueError("Expected a short JSON page command")
            command = json.loads(self.rfile.read(length))
            if isinstance(command, dict) and isinstance(command.get("lock"), bool):
                self.store.request_lock(command["lock"])
                return self._send(202, json.dumps({"ok": True, "locked": command["lock"]}).encode())
            step = command.get("step") if isinstance(command, dict) else None
            if type(step) is not int or step not in (-1, 1):
                raise ValueError("Page step must be -1 or 1")
        except (ValueError, TypeError) as error:
            return self._send(400, json.dumps({"error": str(error)}))
        if not self.store.queue_page_step(step):
            return self._send(503, b'{"error":"Physical deck unavailable"}')
        return self._send(202, b'{"ok":true}')

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/config":
            length = int(self.headers.get("Content-Length", 0))
            try:
                data = json.loads(self.rfile.read(length))
                validate_config(data)
                self.config.save(data)
                return self._send(200, json.dumps({"ok": True}))
            except (ConfigError, ValueError, TypeError) as e:
                return self._send(400, json.dumps({"error": str(e)}).encode())
            except Exception as e:
                log.exception("PUT /api/config failed")
                return self._send(500, json.dumps({"error": "Could not save layout"}).encode())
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
        page = max(0, min(page, len(pages) - 1))
        page_cfg = pages[page]
        if kind == "key":
            if page_cfg.get("view") == "streams":
                img = render.stream_keys(self.store, page_cfg)[min(idx, 7)]
            else:
                item = cfg or render.themed(page_cfg["keys"][min(idx, 7)], page_cfg)
                mid = item.get("metric", "sys.cpu")
                img = render.draw_key(self.store, mid, item)
        elif kind == "dial":
            item = cfg or page_cfg["dials"][min(idx, 3)]
            img = render.draw_dial(self.store, item.get("metric", "sys.cpu"), item)
        elif kind == "strip":
            overrides = cfg or {}
            layout = {**page_cfg, **overrides}
            if "metrics" in overrides:
                layout["strip"] = overrides["metrics"]
            navigation = overrides.get("navigation") or page_navigation(pages, page)
            img = render.draw_touchscreen(self.store, layout, navigation)
        elif kind == "deck":
            layout = cfg or page_cfg
            state = self.store.snapshot()["deck"]
            if cfg is None and state.get("page") == layout.get("name"):
                layout = {**layout, "keys": [
                    {**item, "window": state["window"], "mode": state["mode"]}
                    if item.get("style") in ("sparkline", "heatmap") else item
                    for item in layout["keys"]
                ]}
            navigation = page_navigation(pages, page) if cfg is None else None
            img = render.compose_deck(self.store, layout, navigation=navigation)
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
