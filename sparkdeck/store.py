"""Metric catalog + thread-safe value store with history for sparklines."""
import math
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
    dict(id="eng.stream_slots", group="Engine", label="Stream slots", unit="",  lo=0, hi=1,   kind="text"),
    dict(id="eng.last_ttft", group="Engine", label="Last TTFT",     unit="s",   lo=0, hi=30,  kind="num", fmt="%.2f"),
    dict(id="eng.last_context", group="Engine", label="Last context", unit="tok", lo=0, hi=1e9, kind="num", fmt="short"),
    dict(id="eng.last_cached", group="Engine", label="Last cached", unit="tok", lo=0, hi=1e9, kind="num", fmt="short"),
    dict(id="eng.decode",    group="Engine", label="Activity",      unit="",    lo=0, hi=1,   kind="bool",
         texts={"on": "DECODING", "off": "IDLE"}),
    dict(id="sys.gpu",       group="Spark",  label="GPU",           unit="%",   lo=0, hi=100, kind="num", fmt="%.0f", warn=75, alert=95),
    dict(id="sys.gputemp",   group="Spark",  label="GPU temp",      unit="C",   lo=0, hi=100, kind="num", fmt="%.0f", warn=70, alert=85),
    dict(id="sys.gpupower",  group="Spark",  label="GPU power",     unit="W",   lo=0, hi=140, kind="num", fmt="%.0f"),
    dict(id="sys.cpu",       group="Spark",  label="CPU",           unit="%",   lo=0, hi=100, kind="num", fmt="%.0f", warn=75, alert=95),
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

for metric, group, label, unit, hi in [
    ("eng.latency_p95", "Engine", "Latency p95", "s", 30),
    ("sys.thermalhead", "Spark", "Thermal margin", "°C", 40),
    ("sys.gpulimit", "Spark", "GPU limit", "W", 150),
    ("sys.powerhead", "Spark", "Power margin", "W", 100),
    ("gw.jitter", "Hermes", "Probe jitter", "ms", 100),
    ("gw.failure", "Hermes", "Probe failure", "", 1),
    ("gw.failrate", "Hermes", "Probe failures", "%", 100),
    ("disk.free", "Disk", "Disk free", "GiB", 1000),
    ("disk.used", "Disk", "Disk used", "%", 100),
    ("disk.read", "Disk", "Disk read", "MiB/s", 500),
    ("disk.write", "Disk", "Disk write", "MiB/s", 500),
    ("disk.iowait", "Disk", "I/O wait", "%", 100),
    ("disk.hours", "Disk", "Until full", "h", 72),
]:
    METRICS.append(dict(id=metric, group=group, label=label, unit=unit, lo=0, hi=hi,
                        kind="num", fmt="%.1f"))
next(metric for metric in METRICS if metric["id"] == "disk.used").update(warn=80, alert=95)
METRICS.append(dict(id="sys.throttle", group="Spark", label="GPU throttle", unit="", kind="text"))

METRICS.extend([
    dict(id="eng.online", group="Engine", label="Inference", unit="", kind="bool",
         texts={"on": "ONLINE", "off": "OFFLINE"}),
    dict(id="eng.uptime", group="Engine", label="Engine uptime", unit="", kind="text"),
])

# Semantic value types — what kind of number is this? Drives which key
# styles are honest for it (config.key_style_choices):
#   percent       0-100 utilization / occupancy / ratio
#   bounded       known lo..hi scale (capacity counters, calibrated ranges)
#   activity      starts at 0, rises with load, returns to 0
#   monotonic     only ever increases — a gauge would lie
#   uncalibrated  no meaningful zero or ceiling (latency, free space, forecasts)
#   state/label   non-numeric (style choice is kind-driven)
VTYPE = {
    "percent": ("sys.gpu", "sys.cpu", "sys.mem", "eng.kv", "eng.cachehit",
                "eng.mtp", "disk.used", "disk.iowait", "gw.failrate"),
    "bounded": ("eng.streams", "eng.waiting", "sys.load", "sys.gputemp",
                "sys.cputemp", "sys.gpupower", "sys.cpuw", "sys.gpulimit",
                "sys.thermalhead", "sys.powerhead", "sys.memavail"),
    "activity": ("eng.tps", "eng.perstream", "eng.prefill", "sys.netdown",
                 "sys.netup", "disk.read", "disk.write", "gw.failure"),
    "monotonic": ("eng.outtok",),
    "uncalibrated": ("eng.ttft", "eng.latency_p95", "gw.latency", "gw.jitter",
                     "disk.free", "disk.hours"),
}
for _vtype, _ids in VTYPE.items():
    for _metric in METRICS:
        if _metric["id"] in _ids:
            _metric["vtype"] = _vtype
for _metric in METRICS:
    _metric.setdefault("vtype", "state" if _metric["kind"] == "bool" else "label")

CATALOG = {m["id"]: m for m in METRICS}
HISTORY_LEN = 3600


class Store:
    def __init__(self):
        self._lock = threading.Lock()
        self.values = {}          # id -> value
        self.texts = {}           # id -> display text override
        self.history = {m["id"]: deque(maxlen=HISTORY_LEN) for m in METRICS}
        self.updated_at = 0.0
        self.started_at = time.time()
        self.page_steps = 0
        self._lock_toggles = 0
        self._lock_request = None
        self.deck_state = {}
        self.live_frame = None
        self.driver_gpu = (None, None)
        self.sparkdash_connected = False
        # Field-level source precedence. Direct NemoChonk readings win over
        # sparkDash's less-specific compatibility metrics while it is online.
        self.direct_engine_fields = set()
        self.direct_engine_online = False
        # Per-request telemetry is keyed by the engine's stable request ID.
        # Slots are assigned in SparkDeck so a stream keeps its button until it ends.
        self.stream_values = {}
        self.stream_slot_map = {}
        self.last_stream = None
        self.stream_overflow = 0
        self.stream_telemetry = False

    @staticmethod
    def _stream_copy(stream):
        return dict(stream) if isinstance(stream, dict) else None

    def update_streams(self, payload):
        """Replace the active request set and retain the most recently finished one."""
        if not isinstance(payload, dict) or not isinstance(payload.get("streams"), list):
            return
        with self._lock:
            incoming = {}
            for item in payload["streams"]:
                if not isinstance(item, dict):
                    continue
                stream_id = item.get("id") or item.get("request_id")
                if stream_id is None:
                    continue
                stream = dict(item)
                stream["id"] = str(stream_id)
                stream["active"] = True
                incoming[stream["id"]] = stream

            for stream_id in list(self.stream_values):
                if stream_id not in incoming:
                    finished = self.stream_values.pop(stream_id)
                    finished["active"] = False
                    self.last_stream = finished
                    self.stream_slot_map.pop(stream_id, None)
            self.stream_values = incoming

            last = payload.get("last_stream", payload.get("last_completed"))
            if isinstance(last, dict):
                last = dict(last)
                last["active"] = False
                self.last_stream = last
            elif "last_stream" in payload or "last_completed" in payload:
                self.last_stream = None

            used = set(self.stream_slot_map.values())
            for stream_id, stream in self.stream_values.items():
                if stream_id in self.stream_slot_map:
                    continue
                free = next((slot for slot in range(8) if slot not in used), None)
                if free is None:
                    continue
                self.stream_slot_map[stream_id] = free
                used.add(free)
            self.stream_overflow = max(0, len(self.stream_values) - len(self.stream_slot_map))
            self.stream_telemetry = True
            self.texts["eng.stream_slots"] = f"{len(self.stream_values)}/8"
            self.values["eng.stream_slots"] = self.texts["eng.stream_slots"]
            if self.last_stream:
                ttft_ms = self.last_stream.get("ttft_ms")
                self.values["eng.last_ttft"] = ttft_ms / 1000.0 if isinstance(ttft_ms, (int, float)) else None
                self.values["eng.last_context"] = self.last_stream.get("prompt_tokens")
                self.values["eng.last_cached"] = self.last_stream.get("cached_tokens")
            else:
                self.values["eng.last_ttft"] = None
                self.values["eng.last_context"] = None
                self.values["eng.last_cached"] = None

    def invalidate_streams(self):
        """Drop stale request state when the engine telemetry source is unavailable."""
        with self._lock:
            self.stream_values.clear()
            self.stream_slot_map.clear()
            self.last_stream = None
            self.stream_overflow = 0
            self.stream_telemetry = False
            self.texts["eng.stream_slots"] = "—"
            self.values["eng.stream_slots"] = "—"
            self.values["eng.last_ttft"] = None
            self.values["eng.last_context"] = None
            self.values["eng.last_cached"] = None

    def stream_snapshot(self):
        with self._lock:
            streams = sorted(self.stream_values.values(),
                             key=lambda item: (item.get("started_at", 0), item["id"]))
            return {
                "streams": [dict(item, slot=self.stream_slot_map[item["id"]])
                            for item in streams if item["id"] in self.stream_slot_map],
                "last_stream": self._stream_copy(self.last_stream),
                "overflow": self.stream_overflow,
                "telemetry": self.stream_telemetry,
            }

    def set(self, mid, value, source=None):
        with self._lock:
            if source == "direct":
                self.direct_engine_fields.add(mid)
            elif source == "sparkdash":
                if mid in self.direct_engine_fields and self.direct_engine_online:
                    return
            self.values[mid] = value
            h = self.history.get(mid)
            if h is not None and isinstance(value, (int, float)):
                if math.isfinite(value):
                    now = time.monotonic()
                    sample = (now, float(value))
                    if h and int(h[-1][0]) == int(now):
                        h[-1] = sample
                    else:
                        h.append(sample)

    def set_text(self, mid, text, source=None):
        with self._lock:
            if source == "direct":
                self.direct_engine_fields.add(mid)
            elif source == "sparkdash":
                if mid in self.direct_engine_fields and self.direct_engine_online:
                    return
            self.texts[mid] = text

    def set_direct_engine_online(self, online):
        with self._lock:
            self.direct_engine_online = bool(online)
            if not online:
                self.direct_engine_fields.clear()

    def snapshot(self):
        stream_snapshot = self.stream_snapshot()
        with self._lock:
            return {
                "values": dict(self.values),
                "texts": dict(self.texts),
                "sparkdash": self.sparkdash_connected,
                "updated_at": self.updated_at,
                "started_at": self.started_at,
                "deck": dict(self.deck_state),
                "streams": stream_snapshot,
            }

    def series(self, mid, seconds):
        cutoff = time.monotonic() - seconds
        with self._lock:
            return [(stamp, value) for stamp, value in self.history.get(mid, ()) if stamp >= cutoff]

    def hist(self, mid, seconds=60):
        return [value for _, value in self.series(mid, seconds)]

    def queue_page_step(self, step):
        with self._lock:
            if self.deck_state.get("backend") != "real":
                return False
            self.page_steps += step
            return True

    def take_page_steps(self):
        with self._lock:
            steps, self.page_steps = self.page_steps, 0
            return steps

    def queue_lock_toggle(self):
        with self._lock:
            self._lock_toggles += 1

    def request_lock(self, locked):
        with self._lock:
            self._lock_request = bool(locked)

    def take_lock_requests(self):
        with self._lock:
            toggles, self._lock_toggles = self._lock_toggles, 0
            request, self._lock_request = self._lock_request, None
            return toggles, request

    def set_driver_gpu(self, limit, throttle):
        with self._lock:
            self.driver_gpu = limit, throttle

    def publish_live_frame(self, frame):
        with self._lock:
            self.live_frame = (time.time_ns(), frame)

    def get_live_frame(self):
        with self._lock:
            return self.live_frame

    def set_deck_state(self, state):
        with self._lock:
            self.deck_state = state

    def mark(self):
        self.updated_at = time.time()
