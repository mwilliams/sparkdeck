"""Default monitoring layouts and deck page navigation."""

WINDOWS = (60, 300, 900)
MODES = ("live", "peak", "avg")


def page_navigation(pages, index):
    return tuple(pages[(index + offset) % len(pages)]["name"] for offset in (-1, 0, 1))


def key(metric, style="number", **options):
    return dict(metric=metric, style=style, **options)


def panel(panel_id, name, keys, strip):
    return dict(panel_id=panel_id, name=name, theme="neon", keys=keys,
                dials=[{"metric": metric} for metric in strip[:4]], strip=strip)


def streams_panel():
    """Dynamic page: the daemon replaces these placeholder keys with live requests."""
    return dict(
        panel_id="streams", name="Streams", view="streams", theme="neon",
        keys=[key("eng.stream_slots", "text") for _ in range(8)],
        dials=[{"metric": "eng.kv"}, {"metric": "eng.tps"},
               {"metric": "eng.waiting"}, {"metric": "sys.gpu"}],
        strip=["eng.stream_slots", "eng.waiting", "eng.tps",
               "eng.last_ttft", "eng.last_context"],
    )


def default_panels():
    inference = ["eng.waiting", "eng.streams", "eng.tps", "eng.mtp", "eng.outtok"]
    return [
        panel("inference", "Inference", [
            key("eng.tps", "heatmap"), key("eng.streams", "split", secondary="eng.waiting"),
            key("eng.mtp", "sparkline"), key("eng.online", "uptime"), key("eng.decode", "status"),
            key("eng.kv", "ring"), key("eng.cachehit", "ring"), key("eng.outtok"),
        ], inference),
        streams_panel(),
        panel("gpu", "GPU Headroom", [
            key("sys.gpu", "heatmap"), key("sys.gputemp", "ring"), key("sys.thermalhead"),
            key("sys.gpupower", "split", secondary="sys.gpulimit"), key("sys.powerhead"),
            key("sys.throttle", "text"), key("sys.mem", "ring"), key("eng.online", "uptime"),
        ], ["sys.gpu", "sys.gputemp", "sys.gpupower", "sys.powerhead"]),
        panel("network", "Network", [
            key("sys.netdown", "bar", direction="left"), key("sys.netup", "bar"),
            key("gw.latency", "heatmap"), key("gw.jitter"), key("gw.failure", "heatmap"),
            key("gw.failrate"), key("gw.status", "status"), key("eng.online", "uptime"),
        ], ["sys.netdown", "sys.netup", "gw.latency", "gw.failrate"]),
        panel("disk", "Disk Pressure", [
            key("disk.free"), key("disk.used", "ring"), key("disk.read", "sparkline"),
            key("disk.write", "sparkline"), key("disk.iowait", "heatmap"), key("disk.hours"),
            key("sys.load"), key("eng.online", "uptime"),
        ], ["disk.free", "disk.read", "disk.write", "disk.iowait"]),
    ]
