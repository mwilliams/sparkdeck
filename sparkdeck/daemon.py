"""SparkDeck daemon entry point."""
import argparse
import logging
import os
import threading
import time

from .config import Config
from .deck import open_deck, RealDeck
from .render import draw_key, draw_dial, draw_strip
from .server import serve
from .sources.host import GatewaySource, ProcSource
from .sources.sparkdash import SparkdashClient
from .store import Store

log = logging.getLogger("sparkdeck")

STORE = Store()


def _page_sig(store, page_cfg):
    """Cheap signature of everything rendered on a page (change-detection)."""
    parts = []
    with store._lock:
        for mid in set(page_cfg.get("strip", [])) | {k["metric"] for k in page_cfg["keys"]} | {d["metric"] for d in page_cfg["dials"]}:
            parts.append(f"{mid}={store.values.get(mid)}|{store.texts.get(mid)}")
    parts.append(str(len(store.hist(page_cfg["keys"][0]["metric"]) ) // 4))
    parts.append(str(page_cfg))
    return hash(tuple(parts))


def deck_loop(store, config, deck, tick=1.0):
    page = 0
    strip_offset = 0
    while True:
        try:
            if deck.name == "mock":
                # keep trying to upgrade to the real deck (udev rule may land later)
                try:
                    real = RealDeck()
                    deck.close()
                    deck = real
                    log.info("upgraded to real Stream Deck")
                except Exception as e:
                    _last_retry = 0
                    time.sleep(4)  # don't hammer USB on every tick
            config.load()  # hot reload on mtime change
            cfg = config.get()
            pages = cfg["pages"]
            page = min(page, len(pages) - 1)
            page_cfg = pages[page]
            keys = [draw_key(store, k["metric"], k) for k in page_cfg["keys"]]
            dials = [d["metric"] for d in page_cfg["dials"]]
            from .render import STRIP_H
            strip_h = 24 if deck.name == "real" else STRIP_H
            strip = draw_strip(store, page_cfg["strip"], 0, page_cfg.get("name", ""), h=strip_h)
            deck.present(store, keys, dials, page_cfg["dials"], strip)
        except Exception:
            log.exception("deck loop iteration failed")
        time.sleep(tick)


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

    deck = open_deck(force_mock=args.mock)
    log.info("deck backend: %s", deck.name)

    threading.Thread(target=deck_loop, args=(STORE, config, deck), daemon=True).start()
    serve(STORE, config, port=args.port, ui_html=os.path.join(base, "ui", "index.html"))


if __name__ == "__main__":
    main()
