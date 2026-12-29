"""deck.json: the one config file. Hot-reloaded on change."""
import json
import os
import re
import threading
from copy import deepcopy

from .panels import default_panels, streams_panel
from .store import CATALOG

CONFIG_PATH = os.environ.get("SPARKDECK_CONFIG", os.path.expanduser("~/.config/sparkdeck/deck.json"))

KEY_STYLES = ["number", "bar", "ring", "sparkline", "status", "text", "split", "heatmap", "uptime", "segments", "needle", "fill"]
MAX_PAGES = 32
MAX_STRIP_ITEMS = 8


class ConfigError(ValueError):
    """A layout change that cannot be applied safely."""



def key_style_choices(metric, kind, vtype=None):
    if metric == "eng.online":
        return ("uptime", "status", "text", "split")
    if kind == "bool":
        return ("status", "text", "split")
    if kind == "text":
        return ("text", "number", "split")
    if vtype in ("percent", "bounded", "activity"):
        return ("number", "segments", "needle", "fill", "bar", "ring", "sparkline", "heatmap", "split")
    # monotonic / uncalibrated / unknown type: a gauge would misrepresent the value
    return ("number", "sparkline", "heatmap", "split")


def cycle_key_style(item, kind, current, vtype=None):
    choices = key_style_choices(item["metric"], kind, vtype)
    original = item.get("style", "number")
    if not item.get("secondary") and original != "split":
        choices = tuple(style for style in choices if style != "split")
    if original not in choices:
        choices = (original, *choices)
    return choices[(choices.index(current) + 1) % len(choices)] if current in choices else choices[0]


def _key(mid, style="number", **kw):
    return dict(metric=mid, style=style, **kw)


def _d(mid):
    return {"metric": mid}


DEFAULT_CONFIG = {
    "brightness": 90,
    "swipe": True,
    "pages": [
        {
            "name": "Engine",
            "keys": [
                _key("eng.streams", "number"),
                _key("eng.waiting", "number"),
                _key("eng.tps", "sparkline"),
                _key("eng.kv", "ring"),
                _key("eng.cachehit", "ring"),
                _key("eng.decode", "status"),
                _key("eng.mtp", "ring"),
                _key("eng.model", "text"),
            ],
            "dials": [_d("sys.cpu"), _d("sys.gpu"), _d("sys.mem"), _d("sys.gputemp")],
            "strip": ["eng.streams", "eng.waiting", "eng.tps", "eng.kv", "eng.model", "gw.status", "sys.gpu", "sys.mem"],
        },
        streams_panel(),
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
            "dials": [_d("sys.cputemp"), _d("sys.gpupower"), _d("sys.netdown"), _d("sys.load")],
            "strip": ["sys.cpu", "sys.gpu", "sys.mem", "sys.memavail", "sys.load", "sys.netdown", "sys.uptime", "eng.tps"],
        },
        {
            "name": "Hermes",
            "keys": [
                _key("gw.status", "status"),
                _key("gw.latency", "number"),
                _key("gw.since", "text"),
                _key("eng.decode", "status"),
                _key("eng.tps", "number"),
                _key("eng.outtok", "number"),
                _key("eng.version", "text"),
                _key("sys.online", "status"),
            ],
            "dials": [_d("sys.cpu"), _d("sys.gpu"), _d("sys.mem"), _d("sys.gputemp")],
            "strip": ["gw.status", "gw.latency", "eng.model", "eng.streams", "eng.tps", "sys.cpu", "sys.mem", "sys.uptime"],
        },
    ],
}


def validate_config(data):
    """Validate the public layout format before it reaches the disk or daemon."""
    if not isinstance(data, dict) or not isinstance(data.get("pages"), list) or not data["pages"]:
        raise ConfigError("Layout must contain at least one page.")
    if len(data["pages"]) > MAX_PAGES:
        raise ConfigError(f"A deck can have at most {MAX_PAGES} pages.")
    names = set()
    for page_index, page in enumerate(data["pages"]):
        where = f"Page {page_index + 1}"
        if not isinstance(page, dict):
            raise ConfigError(f"{where} must be an object.")
        name = page.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"{where} needs a name.")
        if len(name) > 60:
            raise ConfigError(f"{where} name must be 60 characters or fewer.")
        if name in names:
            raise ConfigError(f"Page names must be unique: “{name}”.")
        names.add(name)
        for kind, expected in (("keys", 8), ("dials", 4)):
            items = page.get(kind)
            if not isinstance(items, list) or len(items) != expected:
                raise ConfigError(f"{where} needs exactly {expected} {kind}.")
            for item_index, item in enumerate(items):
                _validate_widget(item, f"{where} {kind[:-1]} {item_index + 1}", kind == "keys")
        strip = page.get("strip")
        if not isinstance(strip, list) or len(strip) > MAX_STRIP_ITEMS:
            raise ConfigError(f"{where} touch strip needs 0–{MAX_STRIP_ITEMS} metrics.")
        for item_index, metric in enumerate(strip):
            if metric not in CATALOG:
                raise ConfigError(f"{where} touch strip item {item_index + 1} has unknown metric “{metric}”.")
    brightness = data.get("brightness", 90)
    if isinstance(brightness, bool) or not isinstance(brightness, (int, float)) or not 10 <= brightness <= 100:
        raise ConfigError("Brightness must be between 10 and 100.")
    if "swipe" in data and not isinstance(data["swipe"], bool):
        raise ConfigError("Swipe must be true or false.")
    return data


def _validate_widget(item, where, key):
    if not isinstance(item, dict) or item.get("metric") not in CATALOG:
        raise ConfigError(f"{where} has an unknown metric.")
    if key:
        style = item.get("style", "number")
        if style not in KEY_STYLES:
            raise ConfigError(f"{where} has unknown style “{style}”.")
        if item.get("secondary") is not None and item["secondary"] not in CATALOG:
            raise ConfigError(f"{where} has an unknown secondary metric.")
    for option in ("label", "text"):
        if option in item and (not isinstance(item[option], str) or len(item[option]) > 120):
            raise ConfigError(f"{where} {option} must be text of 120 characters or fewer.")
    for option in ("lo", "hi", "warn", "critical"):
        value = item.get(option)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise ConfigError(f"{where} {option} must be a number.")
    color = item.get("color")
    if color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ConfigError(f"{where} color must be a six-digit hex color.")


def _apply_defaults(cfg):
    if cfg.get("layout_version") != 2:
        hidden = cfg.pop("hidden_panels", [])
        existing = {page.get("panel_id") for page in cfg["pages"]}
        cfg["pages"] += [page for page in default_panels()
                         if page["panel_id"] not in hidden and page["panel_id"] not in existing]
        cfg["layout_version"] = 2
    cfg["pages"] = [page for page in cfg["pages"] if page.get("panel_id") != "alerts"]
    if not cfg["pages"]:
        cfg["pages"] = deepcopy(DEFAULT_CONFIG["pages"][:1])
    for page in cfg["pages"]:
        page.setdefault("keys", [_key("sys.cpu") for _ in range(8)])
        page.setdefault("dials", [_d("sys.cpu") for _ in range(4)])
        page.setdefault("strip", ["sys.cpu", "sys.gpu", "sys.mem"] + ["sys.load"] * 5)
        for key in page["keys"]:
            key.setdefault("style", "number")
            if key.get("metric") == "alert.count":
                key.update(metric="eng.online", style="uptime")
            if key.get("secondary") == "alert.count":
                key["secondary"] = "eng.online"
        for dial in page["dials"]:
            if dial.get("metric") == "alert.count":
                dial["metric"] = "eng.online"
        page["strip"] = ["eng.online" if metric == "alert.count" else metric
                         for metric in page["strip"]]
    return cfg


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._mtime = 0
        self.data = _apply_defaults(deepcopy(DEFAULT_CONFIG))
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
        # unique tmp per writer: the daemon (dial theme/swipe) and the web UI
        # can save concurrently; a shared tmp path could interleave writes
        tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with self._lock:
            self.data = _apply_defaults(validate_config(data))
        with open(tmp, "w") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)
        self._mtime = os.path.getmtime(self.path)
