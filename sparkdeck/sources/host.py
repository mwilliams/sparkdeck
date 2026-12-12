"""Host-side sources that sparkDash doesn't cover: net rates, loadavg, gateway health."""
import json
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

    def run(self):
        while True:
            up, ms = False, None
            try:
                req = urllib.request.Request(self.url, method="GET")
                t0 = time.time()
                opener = urllib.request.build_opener(_NoRedirect())
                opener.open(req, timeout=2).close()
                ms = (time.time() - t0) * 1000
                up = True
            except urllib.error.HTTPError:
                up = True  # 3xx/4xx still proves the gateway is alive
            except Exception:
                pass
            self.store.set("gw.status", up)
            if up:
                if self._up_since is None:
                    self._up_since = time.time()
                if ms is not None:
                    self.store.set("gw.latency", ms)
                self.store.set_text("gw.since", time.strftime("%H:%M", time.localtime(self._up_since)))
            time.sleep(self.interval)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
