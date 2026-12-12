"""Built-in monitoring pages that follow the user's editable pages."""
import threading
import time

WINDOWS = (60, 300, 900)
MODES = ("live", "peak", "avg")


def page_navigation(pages, index):
    return tuple(pages[(index + offset) % len(pages)]["name"] for offset in (-1, 0, 1))


def key(metric, style="number", **options):
    return dict(metric=metric, style=style, **options)


def panel(panel_id, name, keys, strip):
    return dict(panel_id=panel_id, name=name, theme="neon", keys=keys,
                dials=[{"metric": metric} for metric in strip[:4]], strip=strip)


def builtin_pages(alerts):
    inference = ["eng.waiting", "eng.streams", "eng.tps", "eng.ttft", "eng.uptime"]
    return [
        panel("inference", "Inference", [
            key("eng.tps", "heatmap"), key("eng.streams", "split", secondary="eng.waiting"),
            key("eng.ttft", "sparkline"), key("eng.online", "uptime"), key("eng.prefill", "sparkline"),
            key("eng.kv", "ring"), key("eng.cachehit", "ring"), key("alert.count"),
        ], inference),
        panel("gpu", "GPU Headroom", [
            key("sys.gpu", "heatmap"), key("sys.gputemp", "ring"), key("sys.thermalhead"),
            key("sys.gpupower", "split", secondary="sys.gpulimit"), key("sys.powerhead"),
            key("sys.throttle", "text"), key("sys.mem", "ring"), key("alert.count"),
        ], ["sys.gpu", "sys.gputemp", "sys.gpupower", "sys.powerhead"]),
        panel("network", "Network", [
            key("sys.netdown", "bar", direction="left"), key("sys.netup", "bar"),
            key("gw.latency", "heatmap"), key("gw.jitter"), key("gw.failure", "heatmap"),
            key("gw.failrate"), key("gw.status", "status"), key("alert.count"),
        ], ["sys.netdown", "sys.netup", "gw.latency", "gw.failrate"]),
        panel("disk", "Disk Pressure", [
            key("disk.free"), key("disk.used", "ring"), key("disk.read", "sparkline"),
            key("disk.write", "sparkline"), key("disk.iowait", "heatmap"), key("disk.hours"),
            key("sys.load"), key("alert.count"),
        ], ["disk.free", "disk.read", "disk.write", "disk.iowait"]),
        panel("alerts", "Alerts", [
            key("alert.count"),
            *[key("alert.count", "text", label=time.strftime("Since %H:%M:%S", time.localtime(a["since"])),
                  text=a["label"], custom_color="#ffae54") for a in alerts[:7]],
            *[key("alert.count", "text", label="Alerts", text="No active alerts" if not alerts else "—")
              for _ in range(7 - min(7, len(alerts)))],
        ], ["alert.count", "sys.gputemp", "gw.status", "sys.online"]),
    ]



def visible_pages(config, alerts):
    hidden = config.get("hidden_panels") or []
    return config["pages"] + [panel for panel in builtin_pages(alerts)
                              if panel["panel_id"] not in hidden]


class Alerts(threading.Thread):
    def __init__(self, store):
        super().__init__(daemon=True)
        self.store = store

    def run(self):
        pending = {}
        while True:
            snapshot = self.store.snapshot()
            values = snapshot["values"]
            now = time.time()
            conditions = {
                "GPU temperature high": (values.get("sys.gputemp") or 0) >= 85,
                "sparkDash telemetry stale": now - (snapshot["updated_at"] or snapshot["started_at"]) >= 20,
                "Inference endpoint unavailable": values.get("eng.online") is False,
                "Hermes gateway unavailable": values.get("gw.status") is False,
            }
            for label, active in conditions.items():
                if active:
                    pending.setdefault(label, now)
                else:
                    pending.pop(label, None)
            self.store.set_alerts([{"label": label, "since": since}
                                   for label, since in pending.items() if now - since >= 10])
            time.sleep(1)
