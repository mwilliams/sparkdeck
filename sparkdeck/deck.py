"""Deck backends: real Stream Deck+ (via python-elgato-streamdeck + pyusb transport) or mock."""
import io
import logging

from PIL import Image

from . import render

log = logging.getLogger("sparkdeck.deck")


class DeckBackend:
    name = "none"

    def present(self, store, key_images, dial_metrics, dial_cfgs, strip_img):
        raise NotImplementedError

    def close(self):
        pass


class MockDeck(DeckBackend):
    name = "mock"

    def present(self, store, key_images, dial_metrics, dial_cfgs, strip_img):
        self.last = {"keys": [im.copy() for im in key_images], "strip": strip_img.copy()}


def _make_manager():
    from StreamDeck.DeviceManager import DeviceManager
    from .pyusb_transport import PyUsbTransport
    DeviceManager._get_transport = staticmethod(lambda transport=None: PyUsbTransport())
    return DeviceManager()


class RealDeck(DeckBackend):
    name = "real"

    def __init__(self):
        self._sent = {}  # dedupe identical frames per slot
        self._connect()

    def _connect(self):
        mgr = _make_manager()
        decks = mgr.enumerate()
        if not decks:
            raise RuntimeError("no Stream Deck found")
        self.deck = decks[0]
        self.deck.open()
        self.deck.set_brightness(90)
        from StreamDeck.ImageHelpers import PILHelper
        self._to_key = lambda img: PILHelper.to_native_key_format(self.deck, img)
        self._to_strip = lambda img: PILHelper.to_native_touchscreen_format(self.deck, img)
        log.info("Stream Deck opened: %s", type(self.deck).__name__)

    def _send(self, slot, data, fn):
        if self._sent.get(slot) == data:
            return
        self._sent[slot] = data
        fn(data)

    def present(self, store, key_images, dial_metrics, dial_cfgs, strip_img):
        import usb.core
        from StreamDeck.Transport.Transport import TransportError
        try:
            self._present(store, key_images, dial_metrics, dial_cfgs, strip_img)
        except (TransportError, usb.core.USBError) as e:
            # The lib closes the device when its read thread sees a hard USB
            # error; recover by re-enumerating and re-pushing everything.
            log.warning("deck transport error (%s) — reopening", e)
            try:
                self.deck.close()
            except Exception:
                pass
            self._sent.clear()
            self._connect()
            self._present(store, key_images, dial_metrics, dial_cfgs, strip_img)

    def _present(self, store, key_images, dial_metrics, dial_cfgs, strip_img):
        for i, img in enumerate(key_images):
            data = self._to_key(img)
            self._send(f"key{i}", data, lambda d, i=i: self.deck.set_key_image(i, d))
        # The Plus knobs have no LED ring: draw the 4 dial gauges into the
        # touchscreen segments above them (compose_real_strip).
        pairs = list(zip(dial_metrics, dial_cfgs))
        real_strip = render.compose_real_strip(store, strip_img, pairs) if pairs else strip_img
        jpeg = self._to_strip(real_strip)
        if self._sent.get("strip") != jpeg:
            try:  # debug: expose the last frame actually pushed to the deck
                real_strip.save("/tmp/sparkdeck_strip.png")
            except Exception:
                pass
        self._send("strip", jpeg, lambda d: self.deck.set_touchscreen_image(d, 0, 0, real_strip.width, real_strip.height))

    def close(self):
        try:
            self.deck.close()
        except Exception:
            pass


def open_deck(force_mock=False):
    if force_mock:
        return MockDeck()
    try:
        return RealDeck()
    except Exception as e:
        log.warning("real deck unavailable (%s) — falling back to mock", e)
        return MockDeck()
