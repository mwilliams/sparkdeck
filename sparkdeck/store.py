"""Metric catalog + thread-safe value store with history for sparklines."""
import threading
import time
from collections import deque

# id, group, label, unit, lo, hi, kind, fmt, warn, alert, invert, texts
METRICS = [
    dict(id="eng.streams",   group="Engine", label="Streams",       unit="",    lo=0, hi=4,   kind="num", fmt="%.0f", warn=2, alert=3),
    dict(id="eng.waiting",   group="Engine", label="Queued",        unit="",    lo=0, hi=10,  kind="num", fmt="%.0f", warn=1, alert=3),
    dict(id="eng.tps",       group="Engine", label="Decode tok/s",  unit="",    lo=0, hi=80,  kind="num", fmt="%.0f"),
    dict(id="eng.perstream", group="Engine", label="Per-stream",    unit="t/s", lo=0, hi=80,  kind="num", fmt="%.0f"),
    dict(id="eng.prefill",   group="Engine", label="Prefill",       unit="t/s", lo=0, hi=2000, kind="num", fmt="%.0f"),
    dict(id="eng.kv",        group="Engine", label="KV cache",      unit="%",   lo=0, hi=100, kind="num", fmt="%.0f", warn=75, alert=90),
    dict(id="eng.ttft",      group="Engine", label="TTFT",          unit="s",   lo=0, hi=30,  kind="num", fmt="%.1f", warn=5, alert=15),
    dict(id="eng.cachehit",  group="Engine", label="Cache hit",     unit="%",   lo=0, hi=100, kind="num", fmt="%.0f"),
    dict(id="eng.mtp",       group="Engine", label="MTP accept",    unit="%",   lo=0, hi=100, kind="num", fmt="%.0f"),
    dict(id="eng.outtok",    group="Engine", label="Gen tokens",    unit="",    lo=0, hi=1e9, kind="num", fmt="short"),
    dict(id="eng.model",     group="Engine", label="Model",         unit="",    lo=0, hi=1,   kind="text"),
    dict(id="eng.version",   group="Engine", label="Engine",        unit="",    lo=0, hi=1,   kind="text"),
    dict(id="eng.slots",     group="Engine", label="Lanes",         unit="",    lo=0, hi=1,   kind="text"),
    dict(id="eng.decode",    group="Engine", label="Activity",      unit="",    lo=0, hi=1,   kind="bool",
         texts={"on": "DECODING", "off": "IDLE"}),
    dict(id="sys.gpu",       group="Spark",  label="GPU",           unit="%",   lo=0, hi=100, kind="num", fmt="%.0f"),
    dict(id="sys.gputemp",   group="Spark",  label="GPU temp",      unit="C",   lo=0, hi=100, kind="num", fmt="%.0f", warn=70, alert=85),
    dict(id="sys.gpupower",  group="Spark",  label="GPU power",     unit="W",   lo=0, hi=140, kind="num", fmt="%.0f"),
    dict(id="sys.cpu",       group="Spark",  label="CPU",           unit="%",   lo=0, hi=100, kind="num", fmt="%.0f"),
    dict(id="sys.cputemp",   group="Spark",  label="CPU temp",      unit="C",   lo=0, hi=100, kind="num", fmt="%.0f", warn=70, alert=85),
    dict(id="sys.cpuw",      group="Spark",  label="CPU power",     unit="W",   lo=0, hi=65,  kind="num", fmt="%.0f"),
    dict(id="sys.mem",       group="Spark",  label="Memory",        unit="%",   lo=0, hi=100, kind="num", fmt="%.0f", warn=85, alert=95),
    dict(id="sys.memavail",  group="Spark",  label="Mem free",      unit="GB",  lo=0, hi=128, kind="num", fmt="%.0f", warn=20, alert=8, invert=True),
    dict(id="sys.load",      group="Spark",  label="Load 1m",       unit="",    lo=0, hi=20,  kind="num", fmt="%.1f"),
    dict(id="sys.netdown",   group="Spark",  label="Net down",      unit="Mb/s", lo=0, hi=1000, kind="num", fmt="%.1f"),
    dict(id="sys.netup",     group="Spark",  label="Net up",        unit="Mb/s", lo=0, hi=1000, kind="num", fmt="%.1f"),
    dict(id="sys.uptime",    group="Spark",  label="Uptime",        unit="",    lo=0, hi=1,   kind="text"),
    dict(id="sys.online",    group="Spark",  label="Spark",         unit="",    lo=0, hi=1,   kind="bool",
         texts={"on": "ONLINE", "off": "OFFLINE"}),
    dict(id="gw.status",     group="Hermes", label="Gateway",       unit="",    lo=0, hi=1,   kind="bool",
         texts={"on": "UP", "off": "DOWN"}),
    dict(id="gw.latency",    group="Hermes", label="GW latency",    unit="ms",  lo=0, hi=1000, kind="num", fmt="%.0f", warn=200, alert=800),
    dict(id="gw.since",      group="Hermes", label="Up since",      unit="",    lo=0, hi=1,   kind="text"),
]

CATALOG = {m["id"]: m for m in METRICS}
HISTORY_LEN = 120


class Store:
    def __init__(self):
        self._lock = threading.Lock()
        self.values = {}          # id -> value
        self.texts = {}           # id -> display text override
        self.history = {m["id"]: deque(maxlen=HISTORY_LEN) for m in METRICS}
        self.updated_at = 0.0
        self.sparkdash_connected = False

    def set(self, mid, value):
        with self._lock:
            self.values[mid] = value
            h = self.history.get(mid)
            if h is not None and isinstance(value, (int, float)):
                h.append(float(value))

    def set_text(self, mid, text):
        with self._lock:
            self.texts[mid] = text

    def snapshot(self):
        with self._lock:
            return {
                "values": dict(self.values),
                "texts": dict(self.texts),
                "sparkdash": self.sparkdash_connected,
                "updated_at": self.updated_at,
            }

    def hist(self, mid):
        with self._lock:
            return list(self.history.get(mid, ()))

    def mark(self):
        self.updated_at = time.time()
