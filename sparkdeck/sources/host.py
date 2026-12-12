"""Host-side sources that sparkDash doesn't cover: net rates, loadavg, gateway health."""
import os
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
    """Hermes gateway liveness + latency (:9119). Any HTTP response = up."""

    def __init__(self, store, url="http://127.0.0.1:9119/health", interval=5.0):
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
                opener.open(req, timeout=2).close()
                ms = (time.monotonic() - t0) * 1000
                up = True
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
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                self.store.set_driver_gpu(None, None)
            time.sleep(self.interval)


class InferenceSource(threading.Thread):
    """Read engine health and process uptime directly, including while idle."""

    def __init__(self, store, base_url, interval=3):
        super().__init__(daemon=True, name="inference-health")
        self.store = store
        self.base_url = base_url.rstrip("/")
        self.interval = interval

    def run(self):
        started = None
        refresh_at = 0
        opener = urllib.request.build_opener(_NoRedirect())
        while True:
            try:
                with opener.open(self.base_url + "/health", timeout=2) as response:
                    online = 200 <= response.status < 300
            except (OSError, ValueError):
                online = False
            self.store.set("eng.online", online)
            now = time.monotonic()
            if online and now >= refresh_at:
                refresh_at = now + 15
                started = None
                try:
                    with opener.open(self.base_url + "/metrics", timeout=2) as response:
                        for line in response:
                            if line.startswith(b"tensorfold:process_start_time_seconds "):
                                stamp = float(line.split()[1])
                                if 0 < stamp <= time.time():
                                    started = stamp
                                break
                except (OSError, ValueError, IndexError):
                    pass
            if not online:
                started, refresh_at = None, 0
            self.store.set_text("eng.uptime", format_uptime(time.time() - started) if started else None)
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
