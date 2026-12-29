"""SparkDeck daemon entry point."""
import argparse
import logging
import os
import threading
import time

from .autopage import DWELL, choose_page
from . import render
from .config import Config, cycle_key_style
from .deck import MockDeck, RealDeck, open_deck
from .render import STRIP_H, THEME_LABELS, draw_key, draw_strip, palette_for, themed
from .server import serve
from .sources.host import (DiskSource, GatewaySource, GpuSource, HostVitalsSource,
                           InferenceSource, ProcSource)
from .sources.sparkdash import SparkdashClient
from .sources.streams import StreamTelemetrySource
from .store import CATALOG, Store
from .panels import MODES, WINDOWS, page_navigation

log = logging.getLogger("sparkdeck")

STORE = Store()


def _idle_wait(deck, store, tick):
    """Wait for the next tick — or wake immediately when input is pending.

    Dial/key events and queued web page steps would otherwise sit for up to
    a full tick (the 'second pause' on dial turns); polling the queues every
    15ms keeps input-to-screen latency down to one render cycle.
    """
    deadline = time.monotonic() + tick
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 0.015))
        if ((deck.events is not None and not deck.events.empty())
                or store.page_steps):
            return


def swipe_direction(page_before, page, count):
    """True when the move is 'next' (swipe left) — shortest path around the ring."""
    delta = (page - page_before) % count
    return delta <= count // 2


def deck_loop(store, config, deck, tick=1.0, force_mock=False):
    page = None
    window = mode = 0
    next_retry = 0
    brightness_preview = None
    feedback, feedback_until = "", 0
    locked = False          # dial 2 press: freeze the screen against auto page
    auto_next = 0.0         # monotonic deadline for the next automatic switch
    themes = tuple(THEME_LABELS)
    key_views = {}
    last_screen = None      # last composed touchscreen image (swipe source)

    def key_identity(index, slot, layout, item):
        return (index, slot, layout.get("panel_id") or layout["name"], item["metric"], item["style"])

    while True:
        try:
            if not force_mock and deck.name == "mock" and time.monotonic() >= next_retry:
                try:
                    deck = RealDeck()
                except Exception:
                    next_retry = time.monotonic() + 5
            config.load()
            cfg = config.get()
            pages = cfg["pages"]
            if page is None:
                startup = os.environ.get("SPARKDECK_START_PAGE")
                page = next((i for i, layout in enumerate(pages) if layout["name"] == startup), 0)
            page = min(page, len(pages) - 1)
            page_before = page
            steps = store.take_page_steps()
            if steps and deck.name == "real":
                page = (page + steps) % len(pages)
                feedback = ""
                auto_next = time.monotonic() + DWELL
            while deck.events is not None and not deck.events.empty():
                kind, index, value = deck.events.get()
                if not value:
                    continue
                if kind == "turn":
                    if index == 0:
                        page = (page + value) % len(pages)
                        feedback = ""
                        auto_next = time.monotonic() + DWELL
                    elif index == 2:
                        # dial 3 turn: change this page's theme for good
                        current = pages[page].get("theme", themes[0])
                        if current not in themes:
                            current = themes[0]
                        new_theme = themes[(themes.index(current) + value) % len(themes)]
                        pages[page]["theme"] = new_theme
                        config.save(cfg)
                        feedback = THEME_LABELS[new_theme]
                    elif index == 3:
                        brightness = cfg.get("brightness", 90) if brightness_preview is None else brightness_preview
                        brightness_preview = max(10, min(100, brightness + 10 * value))
                        feedback = f"Brightness {brightness_preview}%"
                    else:
                        continue
                elif kind == "push":
                    if index == 1:
                        store.queue_lock_toggle()  # dial 2 press: lock/unlock auto page
                    elif index == 0:
                        page = 0
                        feedback = ""
                        auto_next = time.monotonic() + DWELL
                    elif index == 2:
                        # dial 3 press: toggle the page swipe animation
                        cfg["swipe"] = not cfg.get("swipe", True)
                        config.save(cfg)
                        feedback = f"Swipe {'on' if cfg['swipe'] else 'off'}"
                    elif index == 3:
                        brightness_preview = None
                        feedback = f"Brightness {cfg.get('brightness', 90)}%"
                elif kind == "key" and 0 <= index < len(pages[page]["keys"]):
                    layout = pages[page]
                    item = layout["keys"][index]
                    identity = key_identity(page, index, layout, item)
                    meta = CATALOG.get(item["metric"], {})
                    current = key_views.get(identity, item["style"])
                    style = cycle_key_style(item, meta.get("kind"), current, meta.get("vtype"))
                    key_views[identity] = style
                    feedback = f"Key {index + 1}: {style.title()}"
                feedback_until = time.monotonic() + 2.5
            toggles, lock_request = store.take_lock_requests()
            if lock_request is not None:
                locked = lock_request
            elif toggles:
                locked ^= toggles % 2
            if lock_request is not None or toggles:
                feedback = "" if locked else "Auto page on"
                feedback_until = time.monotonic() + 2.5
            if not locked and time.monotonic() >= auto_next:
                target = choose_page(pages, store, page)
                if target is not None and target != page:
                    page = target
                    auto_next = time.monotonic() + DWELL
                    feedback = "Auto page"
                    feedback_until = time.monotonic() + 2.5
            page_cfg = pages[page]
            frame_t0 = time.monotonic()
            theme = page_cfg.get("theme", themes[0])
            brightness = cfg.get("brightness", 90) if brightness_preview is None else brightness_preview
            keys = []
            if page_cfg.get("view") == "streams":
                keys = render.stream_keys(store, page_cfg)
            else:
                for slot, item in enumerate(page_cfg["keys"]):
                    identity = key_identity(page, slot, page_cfg, item)
                    style = key_views.get(identity, item["style"])
                    view = {**item, "style": style}
                    if style in ("heatmap", "sparkline"):
                        view.update(window=WINDOWS[window], mode=MODES[mode])
                    keys.append(draw_key(store, item["metric"], themed(view, page_cfg)))
            dials = [item["metric"] for item in page_cfg["dials"]]
            dial_cfgs = [themed(item, page_cfg) for item in page_cfg["dials"]]
            strip_h = 24 if deck.name == "real" else STRIP_H
            strip = draw_strip(store, page_cfg["strip"], page_name=page_cfg.get("name", ""), h=strip_h, theme=palette_for(page_cfg))
            navigation = page_navigation(pages, page)
            center = f"{navigation[1]} · LOCKED" if locked else navigation[1]
            display_navigation = (navigation[0], center, navigation[2])
            if feedback and time.monotonic() < feedback_until:
                display_navigation = navigation[0], f"{center} · {feedback}", navigation[2]
            swipe_from = None
            if (cfg.get("swipe", True) and page != page_before
                    and last_screen is not None and deck.name == "real"):
                swipe_from = (last_screen, swipe_direction(page_before, page, len(pages)))
            deck.present(store, keys, dials, dial_cfgs, strip, brightness, display_navigation, swipe_from)
            frame_ms = (time.monotonic() - frame_t0) * 1000
            last_screen = deck.last_screen_image()
            store.set_deck_state({
                "page": page_cfg["name"], "panel_id": page_cfg.get("panel_id"),
                "page_index": page, "page_count": len(pages), "previous": navigation[0], "next": navigation[2],
                "window": WINDOWS[window], "mode": MODES[mode], "locked": locked,
                "frame_ms": round(frame_ms, 1), "swipe": cfg.get("swipe", True),
                "theme": theme, "theme_label": THEME_LABELS.get(theme, THEME_LABELS[themes[0]]),
                "brightness": brightness, "backend": deck.name, "usb_writes": getattr(deck, "frame_updates", 0),
                "last_usb_write": getattr(deck, "last_write", None),
            })
        except Exception:
            log.exception("deck loop iteration failed")
            if deck.name == "real":
                deck.close()
                deck = MockDeck()
                next_retry = time.monotonic() + 3
        _idle_wait(deck, store, tick)


def main():
    ap = argparse.ArgumentParser(prog="sparkdeck")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SPARKDECK_PORT", 5660)))
    ap.add_argument("--mock", action="store_true", help="force mock deck")
    ap.add_argument("--sparkdash-url", default=os.environ.get("SPARKDECK_SPARKDASH", "ws://127.0.0.1:5555/ws"))
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = Config()
    SparkdashClient(STORE, url=args.sparkdash_url).start()
    ProcSource(STORE).start()
    GatewaySource(STORE).start()
    InferenceSource(STORE, os.environ.get("SPARKDECK_INFERENCE_URL", "http://127.0.0.1:8888")).start()
    StreamTelemetrySource(STORE, os.environ.get("SPARKDECK_INFERENCE_URL", "http://127.0.0.1:8888")).start()
    DiskSource(STORE).start()
    GpuSource(STORE).start()
    HostVitalsSource(STORE).start()

    deck = open_deck(force_mock=args.mock)
    log.info("deck backend: %s", deck.name)

    threading.Thread(target=deck_loop, args=(STORE, config, deck), kwargs={"force_mock": args.mock}, daemon=True).start()
    serve(STORE, config, port=args.port, ui_html=os.path.join(base, "ui", "index.html"))


if __name__ == "__main__":
    main()
