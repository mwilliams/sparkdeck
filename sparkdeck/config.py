"""deck.json: the one config file. Hot-reloaded on change."""
import json
import os
import threading
import time

CONFIG_PATH = os.environ.get("SPARKDECK_CONFIG", os.path.expanduser("~/.config/sparkdeck/deck.json"))

KEY_STYLES = ["number", "bar", "ring", "sparkline", "status", "text", "split", "heatmap", "uptime"]


def _key(mid, style="number", **kw):
    return dict(metric=mid, style=style, **kw)


def _d(mid):
    return {"metric": mid}


DEFAULT_CONFIG = {
    "brightness": 90,
    "pages": [
        {
            "name": "Engine",
            "keys": [
                _key("eng.streams", "number"),
                _key("eng.waiting", "number"),
                _key("eng.tps", "sparkline"),
                _key("eng.kv", "ring"),
                _key("eng.cachehit", "ring"),
                _key("eng.ttft", "number"),
                _key("eng.mtp", "ring"),
                _key("eng.model", "text"),
            ],
            "dials": [_d("sys.cpu"), _d("sys.gpu"), _d("sys.mem"), _d("sys.gputemp")],
            "strip": ["eng.streams", "eng.waiting", "eng.tps", "eng.kv", "eng.model", "gw.status", "sys.gpu", "sys.mem"],
        },
        {
            "name": "Spark",
            "keys": [
                _key("sys.cpu", "bar"),
                _key("sys.gpu", "bar"),
                _key("sys.mem", "ring"),
                _key("sys.memavail", "number"),
                _key("sys.load", "number"),
                _key("sys.gputemp", "ring"),
                _key("sys.gpupower", "number"),
                _key("sys.netdown", "number"),
            ],
            "dials": [_d("sys.cpuw"), _d("sys.gpupower"), _d("sys.netdown"), _d("sys.load")],
            "strip": ["sys.cpu", "sys.gpu", "sys.mem", "sys.memavail", "sys.load", "sys.netdown", "sys.uptime", "eng.tps"],
        },
        {
            "name": "Hermes",
            "keys": [
                _key("gw.status", "status"),
                _key("gw.latency", "number"),
                _key("gw.since", "text"),
                _key("eng.decode", "status"),
                _key("eng.slots", "text"),
                _key("eng.outtok", "number"),
                _key("eng.version", "text"),
                _key("sys.online", "status"),
            ],
            "dials": [_d("sys.cpu"), _d("sys.gpu"), _d("sys.mem"), _d("sys.gputemp")],
            "strip": ["gw.status", "gw.latency", "eng.model", "eng.streams", "eng.tps", "sys.cpu", "sys.mem", "sys.uptime"],
        },
    ],
}


def _apply_defaults(cfg):
    for page in cfg.get("pages", []):
        page.setdefault("keys", [_key("sys.cpu") for _ in range(8)])
        page.setdefault("dials", [_d("sys.cpu") for _ in range(4)])
        page.setdefault("strip", ["sys.cpu", "sys.gpu", "sys.mem"] + ["sys.load"] * 5)
        for k in page["keys"]:
            k.setdefault("style", "number")
    return cfg


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._mtime = 0
        self.data = _apply_defaults(DEFAULT_CONFIG)
        self.load()

    def load(self):
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2)
            self._mtime = os.path.getmtime(self.path)
            return True
        if mtime == self._mtime:
            return False
        try:
            with open(self.path) as f:
                data = json.load(f)
            with self._lock:
                self.data = _apply_defaults(data)
            self._mtime = mtime
            return True
        except (ValueError, OSError) as e:
            print(f"sparkdeck: bad config {self.path}: {e}")
            return False

    def get(self):
        with self._lock:
            return json.loads(json.dumps(self.data))

    def save(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with self._lock:
            self.data = _apply_defaults(data)
        with open(tmp, "w") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)
        self._mtime = os.path.getmtime(self.path)
