"""Host-side sources that sparkDash doesn't cover: net rates, loadavg, gateway health."""
import json
import os
import shutil
import subprocess
import urllib.error
from collections import deque
import threading
import time
import urllib.request


class ProcSource(threading.Thread):
    """Net throughput + load average from /proc (1 Hz)."""

    def __init__(self, store, interval=1.0):
        super().__init__(daemon=True, name="proc")
        self.store = store
        self.interval = interval

    @staticmethod
    def _net_bytes():
        rx = tx = 0
        with open("/proc/net/dev") as f:
            for line in f.readlines()[2:]:
                iface, rest = line.split(":", 1)
                iface = iface.strip()
                if iface == "lo" or not iface:
                    continue
                cols = rest.split()
                rx += int(cols[0])
                tx += int(cols[8])
        return rx, tx

    def run(self):
        prev = None
        prev_t = None
        while True:
            try:
                rx, tx = self._net_bytes()
                now = time.time()
                if prev is not None:
                    dt = max(now - prev_t, 1e-6)
                    self.store.set("sys.netdown", (rx - prev[0]) * 8 / 1e6 / dt)
                    self.store.set("sys.netup", (tx - prev[1]) * 8 / 1e6 / dt)
                prev, prev_t = (rx, tx), now
                with open("/proc/loadavg") as f:
                    self.store.set("sys.load", float(f.read().split()[0]))
            except Exception:
                pass
            time.sleep(self.interval)


class GatewaySource(threading.Thread):
    """Hermes gateway liveness + latency. Any HTTP response = up.

    Probes /api/health (unauthenticated); older gateways only have /health,
    which may redirect to the login page — a redirect still counts as up.
    """

    def __init__(self, store, url="http://127.0.0.1:9119/api/health", interval=5.0):
        super().__init__(daemon=True, name="gateway")
        self.store = store
        self.url = url
        self.interval = interval
        self._up_since = None
        self._results = deque(maxlen=60)
        self._jitter = deque(maxlen=59)
        self._last_latency = None

    def run(self):
        while True:
            up, ms = False, None
            t0 = time.monotonic()
            try:
                req = urllib.request.Request(self.url, method="GET")
                opener = urllib.request.build_opener(_NoRedirect())
                with opener.open(req, timeout=2) as response:
                    body = response.read()
                ms = (time.monotonic() - t0) * 1000
                up = True
                try:
                    payload = json.loads(body)
                except ValueError:
                    payload = None
                if isinstance(payload, dict) and isinstance(payload.get("ok"), bool):
                    up = payload["ok"]
            except urllib.error.HTTPError as error:
                up = error.code < 500
                if up:
                    ms = (time.monotonic() - t0) * 1000
                error.close()
            except Exception:
                pass
            self._results.append(not up)
            self.store.set("gw.failure", int(not up))
            self.store.set("gw.failrate", 100 * sum(self._results) / len(self._results))
            self.store.set("gw.status", up)
            self.store.set("gw.latency", ms)
            if ms is not None and self._last_latency is not None:
                self._jitter.append(abs(ms - self._last_latency))
                self.store.set("gw.jitter", sum(self._jitter) / len(self._jitter))
            self._last_latency = ms
            if up:
                if self._up_since is None:
                    self._up_since = time.time()
                self.store.set_text("gw.since", time.strftime("%H:%M", time.localtime(self._up_since)))
            else:
                self._up_since = None
                self.store.set_text("gw.since", None)
            time.sleep(self.interval)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DiskSource(threading.Thread):
    """Track the filesystem backing the config directory and its block device."""

    def __init__(self, store, interval=2.0):
        super().__init__(daemon=True, name="disk")
        from ..config import CONFIG_PATH
        self.store = store
        self.path = os.environ.get("SPARKDECK_DISK_PATH", os.path.dirname(CONFIG_PATH) or ".")
        self.interval = interval

    def _sample(self, device):
        fs = os.statvfs(self.path)
        free = fs.f_bavail * fs.f_frsize
        available = fs.f_blocks - fs.f_bfree + fs.f_bavail
        self.store.set("disk.free", free / 2**30)
        if available:
            self.store.set("disk.used", 100 * (1 - fs.f_bavail / available))
        with open("/proc/stat") as source:
            cpu = list(map(int, source.readline().split()[1:9]))
        self._sectors = None
        with open("/proc/diskstats") as source:
            for row in source:
                fields = row.split()
                if fields[:2] == device:
                    self._sectors = (int(fields[5]), int(fields[9]))
                    break
        return free, sum(cpu), cpu[4], self._sectors

    def run(self):
        growth = deque()
        previous = None
        while True:
            try:
                dev = os.stat(self.path).st_dev
                device = [str(os.major(dev)), str(os.minor(dev))]
                free, cpu, wait, sectors = self._sample(device)
                now = time.monotonic()
                growth.append((now, free))
                while len(growth) > 1 and now - growth[0][0] > 900:
                    growth.popleft()
                age, used = now - growth[0][0], growth[0][1] - free
                # Wait for at least five minutes and 64 MiB of net growth.
                self.store.set("disk.hours", free * age / used / 3600
                               if age >= 300 and used >= 64 * 2**20 else None)
                if previous is not None:
                    stamp, last_cpu, last_wait, last_sectors = previous
                    if cpu > last_cpu:
                        self.store.set("disk.iowait", max(0, 100 * (wait - last_wait) / (cpu - last_cpu)))
                    if sectors is not None and last_sectors is not None:
                        for metric, current, old in zip(("disk.read", "disk.write"), sectors, last_sectors):
                            self.store.set(metric, max(0, current - old) / (2048 * (now - stamp)))
                previous = now, cpu, wait, sectors
            except OSError:
                previous = None
            time.sleep(self.interval)


class GpuSource(threading.Thread):
    """Optional NVIDIA driver readings on hosts or CDI-enabled containers."""

    REASONS = {
        "sw_power_cap": "Power cap",
        "hw_thermal_slowdown": "Hardware thermal",
        "hw_power_brake_slowdown": "Power brake",
        "sw_thermal_slowdown": "Thermal limit",
        "hw_slowdown": "Hardware slowdown",
    }

    def __init__(self, store, interval=5):
        super().__init__(daemon=True, name="gpu-driver")
        self.store = store
        self.interval = interval

    def run(self):
        import shutil
        import subprocess
        tool = shutil.which("nvidia-smi")
        if not tool:
            return
        fields = ["enforced.power.limit", "power.limit"]
        fields.extend(f"clocks_event_reasons.{reason}" for reason in self.REASONS)
        while True:
            try:
                output = subprocess.check_output(
                    [tool, f"--query-gpu={','.join(fields)}", "--format=csv,noheader,nounits"],
                    text=True, timeout=3, stderr=subprocess.DEVNULL)
                enforced, requested, *flags = (part.strip() for part in output.splitlines()[0].split(","))
                limit = next((float(value) for value in (enforced, requested)
                              if value.replace(".", "", 1).isdigit()), None)
                reasons = [label for label, flag in zip(self.REASONS.values(), flags)
                           if flag == "Active"]
                throttle = ", ".join(reasons) if reasons else (
                    "No active limits" if "Not Active" in flags else None)
                self.store.set_driver_gpu(limit, throttle)
                if not self.store.sparkdash_connected:
                    # sparkDash normally publishes these; keep them live without it.
                    self.store.set_text("sys.throttle", throttle)
                    if limit is not None:
                        self.store.set("sys.gpulimit", limit)
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                self.store.set_driver_gpu(None, None)
            time.sleep(self.interval)


class InferenceSource(threading.Thread):
    """Read engine health, identity and load directly from its HTTP API.

    Supports Tessera, vLLM-style engines and NemoChonk's native health and
    Prometheus fields. Engines without a process start time are tracked by
    observation: an offline/online transition or generation-counter reset
    marks a restart.
    """

    IDENTITY_INTERVAL = 30.0

    def __init__(self, store, base_url, interval=3):
        super().__init__(daemon=True, name="inference-health")
        self.store = store
        self.base_url = base_url.rstrip("/")
        self.interval = interval
        self.started = None        # epoch seconds of the observed engine start
        self._last = None          # (generation_tokens counter, monotonic)
        self._max_slots = None

    # -- HTTP helpers -----------------------------------------------------
    def _get(self, opener, path, timeout=2):
        try:
            with opener.open(self.base_url + path, timeout=timeout) as response:
                return response.status, response.read()
        except (OSError, ValueError):
            return None, None

    @staticmethod
    def parse_prometheus(body):
        """name -> float for every sample line; comments and labels ignored."""
        out = {}
        for line in body.decode("utf-8", "replace").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.rsplit(None, 1)
            if len(parts) != 2:
                continue
            name = parts[0].split("{", 1)[0]
            try:
                out[name] = float(parts[1])
            except ValueError:
                continue
        return out

    @staticmethod
    def _pick(metrics, suffix):
        for name, value in metrics.items():
            if name.endswith(suffix):
                return value
        return None

    @staticmethod
    def pretty_model(model_id):
        """'qwen4-35b-a3b' -> 'Qwen4-35B-A3B' (cap segment starts + digit-suffix letters)."""
        out = []
        for index, char in enumerate(model_id):
            previous = model_id[index - 1] if index else ""
            if char.isalpha() and (index == 0 or previous.isdigit() or previous in "-_. "):
                out.append(char.upper())
            else:
                out.append(char)
        return "".join(out)[:24]

    @staticmethod
    def _number(value):
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def _set_engine(self, mid, value, text=False):
        """Record a direct engine reading so sparkDash cannot overwrite it."""
        if value is None:
            return
        if text:
            self.store.set_text(mid, value, source="direct")
        else:
            self.store.set(mid, value, source="direct")

    def _feed_health(self, health):
        """Read NemoChonk's native health payload when it is present."""
        if not isinstance(health, dict) or health.get("status") != "ok":
            return
        active = self._number(health.get("active_sessions"))
        waiting = self._number(health.get("pending_requests"))
        maximum = self._number(health.get("max_slots"))
        if maximum is not None:
            self._max_slots = maximum
        self._set_engine("eng.streams", active)
        self._set_engine("eng.waiting", waiting)
        self._set_engine("eng.decode", bool((active or 0) > 0 or (waiting or 0) > 0))
        used = self._number(health.get("kv_used_tokens"))
        capacity = self._number(health.get("kv_capacity_tokens"))
        if used is not None and capacity:
            self._set_engine("eng.kv", 100.0 * used / capacity)
        hits = self._number(health.get("prefix_cache_hits"))
        queries = self._number(health.get("prefix_cache_queries"))
        if hits is not None and queries:
            self._set_engine("eng.cachehit", 100.0 * hits / queries)
        drafted = self._number(health.get("mtp_drafted_total"))
        accepted = self._number(health.get("mtp_accepted_total"))
        if drafted:
            self._set_engine("eng.mtp", 100.0 * (accepted or 0) / drafted)
        generated = self._number(health.get("generation_tokens_total"))
        self._set_engine("eng.outtok", generated)
        if active is not None and self._max_slots is not None:
            self._set_engine("eng.slots", f"{active:g}/{self._max_slots:g}", text=True)

    # -- identity ----------------------------------------------------------
    def _identity(self, opener):
        backend, model = None, None
        status, body = self._get(opener, "/v1/models")
        if status is not None and 200 <= status < 300:
            try:
                data = json.loads(body).get("data") or []
            except ValueError:
                data = []
            if data:
                model = data[0].get("id")
                backend = data[0].get("owned_by")
        if model:
            self._set_engine("eng.model", self.pretty_model(model), text=True)
        is_nemochonk = bool(model and "nemochonk" in model.lower())
        status, body = self._get(opener, "/health")
        health = None
        if status is not None and 200 <= status < 300:
            try:
                health = json.loads(body)
            except ValueError:
                pass
            if isinstance(health, dict) and health.get("status") == "ok":
                is_nemochonk = is_nemochonk or any(
                    key in health for key in (
                        "kv_capacity_tokens", "prefix_cache_queries",
                        "mtp_drafted_total", "copy_draft_accepted_total",
                    )
                )
                self._feed_health(health)
        if is_nemochonk:
            self._set_engine("eng.version", "NemoChonk", text=True)
            return
        status, body = self._get(opener, "/version")
        version = None
        if status is not None and 200 <= status < 300:
            try:
                version = json.loads(body).get("version")
            except ValueError:
                pass
        if version:
            self._set_engine("eng.version", f"{backend or 'engine'} {version}", text=True)

    # -- metrics -----------------------------------------------------------
    def _feed(self, metrics, now):
        store = self.store
        is_nemochonk = "nemochonk_up" in metrics or "nemochonk_max_slots" in metrics
        if is_nemochonk:
            store.set_direct_engine_online(True)
        # Authoritative start time when an engine exports one.
        for name, stamp in metrics.items():
            if name.endswith("process_start_time_seconds") and 0 < stamp <= time.time():
                self.started = stamp
                break
        tokens = self._pick(metrics, "generation_tokens_total")
        tps = None
        if tokens is not None:
            if self._last is not None:
                previous, previous_at = self._last
                if tokens < previous:          # counter reset => engine restarted
                    self.started = time.time()
                else:
                    elapsed = now - previous_at
                    if elapsed > 0:
                        tps = (tokens - previous) / elapsed
                        self._set_engine("eng.tps", tps)
            self._last = (tokens, now)
            self._set_engine("eng.outtok", tokens)
        streams = self._pick(metrics, "requests_running")
        waiting = self._pick(metrics, "requests_waiting")
        if streams is not None:
            self._set_engine("eng.streams", streams)
        if waiting is not None:
            self._set_engine("eng.waiting", waiting)
        if streams is not None or waiting is not None:
            self._set_engine("eng.decode", (streams or 0) > 0 or (waiting or 0) > 0)
        if tps is not None and streams:
            self._set_engine("eng.perstream", tps / streams)
        active = self._pick(metrics, "kv_active_tokens")
        size = self._pick(metrics, "kv_cache_size_tokens")
        if active is not None and size:
            self._set_engine("eng.kv", 100.0 * active / size)
        elif is_nemochonk:
            ratio = self._pick(metrics, "gpu_cache_usage_perc")
            if ratio is not None:
                self._set_engine("eng.kv", 100.0 * ratio)
        hits = self._pick(metrics, "kv_hits_total")
        misses = self._pick(metrics, "kv_misses_total")
        if hits is not None and misses is not None and hits + misses > 0:
            self._set_engine("eng.cachehit", 100.0 * hits / (hits + misses))
        elif is_nemochonk:
            prefix_hits = self._pick(metrics, "prefix_cache_hits_total")
            queries = self._pick(metrics, "prefix_cache_queries_total")
            if prefix_hits is not None and queries:
                self._set_engine("eng.cachehit", 100.0 * prefix_hits / queries)
        drafted = self._pick(metrics, "spec_draft_tokens_total") or 0
        accepted = self._pick(metrics, "spec_accepted_tokens_total") or 0
        if not drafted:
            drafted = self._pick(metrics, "dfly_drafted_total") or 0
            accepted = self._pick(metrics, "dfly_accepted_total") or 0
        if not drafted and is_nemochonk:
            drafted = self._pick(metrics, "mtp_drafted_total") or 0
            accepted = self._pick(metrics, "mtp_accepted_total") or 0
        if drafted:
            self._set_engine("eng.mtp", 100.0 * accepted / drafted)
        maximum = self._pick(metrics, "max_slots")
        if maximum is not None:
            self._max_slots = maximum
        if streams is not None and self._max_slots is not None:
            self._set_engine("eng.slots", f"{streams:g}/{self._max_slots:g}", text=True)

    def run(self):
        identity_at = 0.0
        opener = urllib.request.build_opener(_NoRedirect())
        while True:
            status, _ = self._get(opener, "/health")
            online = status is not None and 200 <= status < 300
            self.store.set_direct_engine_online(online)
            self.store.set("eng.online", online)
            now = time.monotonic()
            if online:
                if now >= identity_at:
                    identity_at = now + self.IDENTITY_INTERVAL
                    self._identity(opener)
                status, body = self._get(opener, "/metrics")
                if status is not None and 200 <= status < 300:
                    self._feed(self.parse_prometheus(body), now)
            else:
                self.started, self._last = None, None
                self.store.set("eng.decode", False)
            self.store.set_text("eng.uptime",
                                format_uptime(time.time() - self.started) if self.started else None)
            time.sleep(self.interval)


class HostVitalsSource(threading.Thread):
    """Vitals collected directly from the host when sparkDash is not feeding.

    sparkDash (WS :5555) stays the source of truth while it is connected;
    this source only fills in when it is not, so the deck never shows frozen
    numbers from a dead collector. CPU/memory come from /proc (host-wide even
    inside the container), GPU readings from nvidia-smi, and CPU temperature
    from the board's ACPI thermal zones (best-effort SoC proxy).
    """

    def __init__(self, store, interval=2.0):
        super().__init__(daemon=True, name="host-vitals")
        self.store = store
        self.interval = interval

    def _cpu(self, previous):
        with open("/proc/stat") as source:
            fields = [int(value) for value in source.readline().split()[1:9]]
        current = (time.monotonic(), fields[3] + fields[4], sum(fields))
        if previous is not None:
            total = current[2] - previous[2]
            if total > 0:
                self.store.set("sys.cpu", 100.0 * (1.0 - (current[1] - previous[1]) / total))
        return current

    def _memory(self):
        info = {}
        with open("/proc/meminfo") as source:
            for line in source:
                key, _, rest = line.partition(":")
                if rest:
                    info[key] = int(rest.split()[0]) * 1024
        total = info.get("MemTotal")
        available = info.get("MemAvailable")
        if total and available is not None:
            self.store.set("sys.mem", 100.0 * (1.0 - available / total))
            self.store.set("sys.memavail", available / 2**30)

    def _uptime(self):
        with open("/proc/uptime") as source:
            seconds = float(source.read().split()[0])
        days, remainder = divmod(int(seconds), 86400)
        hours, remainder = divmod(remainder, 3600)
        self.store.set_text("sys.uptime",
                            f"{days}d {hours}h" if days else f"{hours}h {remainder // 60}m")

    def _soc_temp(self):
        best = None
        try:
            zones = os.listdir("/sys/class/thermal")
        except OSError:
            return
        for zone in zones:
            try:
                with open(f"/sys/class/thermal/{zone}/temp") as handle:
                    value = int(handle.read()) / 1000.0
            except (OSError, ValueError):
                continue
            if 0 < value < 120 and (best is None or value > best):
                best = value
        if best is not None:
            self.store.set("sys.cputemp", best)

    def _gpu(self):
        tool = shutil.which("nvidia-smi")
        if not tool:
            return
        output = subprocess.check_output(
            [tool, "--query-gpu=utilization.gpu,temperature.gpu,power.draw",
             "--format=csv,noheader,nounits"],
            text=True, timeout=5, stderr=subprocess.DEVNULL)
        utilization, temperature, power = (
            float(part) for part in output.splitlines()[0].split(","))
        self.store.set("sys.gpu", utilization)
        self.store.set("sys.gputemp", temperature)
        self.store.set("sys.gpupower", power)
        self.store.set("sys.thermalhead", 70.0 - temperature)

    def run(self):
        previous = None
        gpu_every = max(1, int(6.0 / self.interval))
        tick = 0
        while True:
            if not self.store.sparkdash_connected:
                try:
                    previous = self._cpu(previous)
                    self._memory()
                    self._uptime()
                    self._soc_temp()
                    tick += 1
                    if tick % gpu_every == 1:
                        self._gpu()
                    self.store.set("sys.online", True)
                    self.store.mark()
                except Exception:
                    pass
            time.sleep(self.interval)


def format_uptime(seconds):
    days, remainder = divmod(int(max(0, seconds)), 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m" if minutes else "<1m"
