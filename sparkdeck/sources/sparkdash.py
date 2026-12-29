"""sparkDash WebSocket consumer: the single source of truth for engine + vitals."""
import asyncio
import json
import logging
import math
import os
import threading

import websockets

log = logging.getLogger("sparkdeck.sparkdash")


def _read_token(path):
    try:
        with open(os.path.expanduser(path)) as f:
            for line in f:
                line = line.strip()
                if line.startswith("SPARKDASH_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return os.environ.get("SPARKDASH_TOKEN", "")


def _dig(d, path, default=None):
    for part in path.split("."):
        if isinstance(d, dict):
            d = d.get(part)
        elif isinstance(d, list) and part.isdigit() and int(part) < len(d):
            d = d[int(part)]
        else:
            return default
    return d if d is not None else default


def _scalar(v):
    """sparkDash fields may be scalars or {'used':..,'percentage':..} dicts."""
    if isinstance(v, dict):
        for k in ("percentage", "draw", "value", "used"):
            if k in v and isinstance(v[k], (int, float)):
                return v[k]
        return None
    return v if isinstance(v, (int, float)) else None


def feed_snapshot(store, msg):
    sparks = msg.get("sparks") or []
    unit = next((u for u in sparks if u.get("id") == "this-spark"), sparks[0] if sparks else None)
    if not unit:
        return
    m = unit.get("metrics") or {}
    llm = _dig(m, "llm.0") or {}
    eng = [
        ("eng.streams", llm.get("requestsRunning")),
        ("eng.waiting", llm.get("requestsWaiting")),
        ("eng.tps", llm.get("generationTps")),
        ("eng.perstream", llm.get("perStreamTps")),
        ("eng.prefill", llm.get("prefillTps")),
        ("eng.ttft", llm.get("ttftSeconds")),
    ]
    kv = llm.get("kvCacheUsage")
    if isinstance(kv, (int, float)):
        eng.append(("eng.kv", kv * 100 if kv <= 1.0 else kv))
    hit = llm.get("prefixCacheHitRate")
    if isinstance(hit, (int, float)):
        eng.append(("eng.cachehit", hit * 100 if hit <= 1.0 else hit))
    mtp = llm.get("mtpAcceptanceRate")
    if isinstance(mtp, (int, float)):
        eng.append(("eng.mtp", mtp * 100 if mtp <= 1.0 else mtp))
    for mid, v in eng:
        if v is not None:
            store.set(mid, v, source="sparkdash")
    if llm.get("totalOutputTokens") is not None:
        store.set("eng.outtok", llm["totalOutputTokens"], source="sparkdash")
    store.set_text("eng.model", (llm.get("modelId") or "no model").split("/")[-1][:24], source="sparkdash")
    store.set_text("eng.version", f"{llm.get('backend','?')} {llm.get('engineVersion','')}", source="sparkdash")
    a, t = llm.get("slotsActive"), llm.get("slotsTotal")
    store.set_text("eng.slots", f"{a}/{t}" if a is not None and t else "-", source="sparkdash")
    busy = bool(llm.get("decodeActive")) or bool(llm.get("prefillActive")) or (llm.get("requestsRunning") or 0) > 0
    store.set("eng.decode", busy, source="sparkdash")

    latency_samples = llm.get("requestLatencySamplesSeconds")
    if isinstance(latency_samples, list):
        samples = sorted(v for v in latency_samples
                         if isinstance(v, (int, float)) and math.isfinite(v) and v >= 0)
    else:
        samples = []
    p95 = samples[math.ceil(len(samples) * .95) - 1] if samples else _scalar(llm.get("requestLatencyP95Seconds"))
    store.set("eng.latency_p95", p95)

    gpu = m.get("gpu") or {}
    for mid, key in [("sys.gpu", "usage"), ("sys.gputemp", "temperature"), ("sys.gpupower", "power")]:
        v = _scalar(gpu.get(key))
        if v is not None:
            store.set(mid, v)
    temp = _scalar(gpu.get("temperature"))
    power = _scalar(gpu.get("power"))
    driver_limit, driver_throttle = store.driver_gpu
    power_limit = _scalar(gpu.get("powerLimit")) or driver_limit
    store.set("sys.thermalhead", 70 - temp if temp is not None else None)
    store.set("sys.gpulimit", power_limit)
    store.set("sys.powerhead", power_limit - power
              if power_limit is not None and power is not None else None)
    throttle = gpu.get("throttleReasons")
    if isinstance(throttle, list):
        throttle = ", ".join(str(reason) for reason in throttle) or "No active limits"
    store.set_text("sys.throttle", throttle if isinstance(throttle, str) else driver_throttle)
    cpu = m.get("cpu") or {}
    for mid, key in [("sys.cpu", "usage"), ("sys.cputemp", "temperature"), ("sys.cpuw", "draw")]:
        v = _scalar(cpu.get(key))
        if v is not None:
            store.set(mid, v)
    um = m.get("unifiedMemory") or {}
    if isinstance(um.get("percentage"), (int, float)):
        store.set("sys.mem", um["percentage"])
    if isinstance(um.get("available"), (int, float)):
        store.set("sys.memavail", um["available"] / 1024.0)  # MiB->GB
    up = unit.get("uptime")
    if isinstance(up, (int, float)):
        d, rem = divmod(int(up), 86400)
        h, rem = divmod(rem, 3600)
        mins = rem // 60
        store.set_text("sys.uptime", f"{d}d {h}h" if d else f"{h}h {mins}m")
    store.set("sys.online", bool(unit.get("online")))
    store.mark()


class SparkdashClient(threading.Thread):
    def __init__(self, store, url="ws://127.0.0.1:5555/ws", env_file="~/.config/sparkdeck/env"):
        super().__init__(daemon=True, name="sparkdash-ws")
        self.store = store
        self.url = url
        self.env_file = env_file

    def run(self):
        try:
            asyncio.run(self._run())
        except Exception:
            log.exception("sparkdash client died")

    async def _run(self):
        backoff = 1
        while True:
            token = _read_token(self.env_file)
            try:
                async with websockets.connect(f"{self.url}?token={token}", ping_interval=20) as ws:
                    self.store.sparkdash_connected = True
                    backoff = 1
                    log.info("sparkdash WS connected")
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if msg.get("type") == "snapshot":
                            feed_snapshot(self.store, msg)
            except Exception as e:
                self.store.sparkdash_connected = False
                log.warning("sparkdash WS lost: %s (retry in %ss)", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
