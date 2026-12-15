"""Deck backends: real Stream Deck+ (via python-elgato-streamdeck + pyusb transport) or mock."""
import io
import logging
import time
from queue import SimpleQueue

from PIL import Image

from . import render

log = logging.getLogger("sparkdeck.deck")

SWIPE_FRAMES = 9        # total frames in a page swipe (first + middles + settled)
SWIPE_FRAME_MS = 30.0   # minimum pacing per intermediate frame (~30fps ceiling)


class DeckBackend:
    name = "none"
    events = None

    def present(self, store, key_images, dial_metrics, dial_cfgs, strip_img, brightness=90, navigation=None, swipe_from=None):
        raise NotImplementedError

    def last_screen_image(self):
        """The last composed touchscreen image (swipe source), or None."""
        return None

    def close(self):
        pass


class MockDeck(DeckBackend):
    name = "mock"

    def __init__(self):
        self.last_screen = None

    def present(self, store, key_images, dial_metrics, dial_cfgs, strip_img, brightness=90, navigation=None, swipe_from=None):
        self.last = {"keys": [im.copy() for im in key_images], "strip": strip_img.copy()}
        self.last_screen = strip_img.copy()

    def last_screen_image(self):
        return self.last_screen


def _make_manager():
    from StreamDeck.DeviceManager import DeviceManager
    from .pyusb_transport import PyUsbTransport
    DeviceManager._get_transport = staticmethod(lambda transport=None: PyUsbTransport())
    return DeviceManager()


class RealDeck(DeckBackend):
    name = "real"

    def __init__(self):
        self.events = SimpleQueue()
        self.frame_updates = 0
        self.last_write = None
        self._sent = {}  # dedupe identical frames per slot
        self.last_screen = None
        self._connect()

    def _connect(self):
        mgr = _make_manager()
        decks = mgr.enumerate()
        if not decks:
            raise RuntimeError("no Stream Deck found")
        self.deck = decks[0]
        self.deck.open()
        self.deck.set_key_callback(
            lambda device, key, pressed: self.events.put(("key", key, pressed)))
        if hasattr(self.deck, "set_dial_callback"):
            self.deck.set_dial_callback(
                lambda device, dial, kind, value: self.events.put((kind.name.lower(), dial, value)))
        self.brightness = None
        from StreamDeck.ImageHelpers import PILHelper
        self._to_key = lambda img: PILHelper.to_native_key_format(self.deck, img)
        self._to_strip = lambda img: PILHelper.to_native_touchscreen_format(self.deck, img)
        log.info("Stream Deck opened: %s", type(self.deck).__name__)

    def set_brightness(self, value):
        if value != self.brightness:
            self.deck.set_brightness(value)
            self.brightness = value

    def _send(self, slot, data, fn):
        if self._sent.get(slot) == data:
            return
        fn(data)
        self._sent[slot] = data
        self.frame_updates += 1
        self.last_write = time.time()

    def present(self, store, key_images, dial_metrics, dial_cfgs, strip_img, brightness=90, navigation=None, swipe_from=None):
        import usb.core
        from StreamDeck.Transport.Transport import TransportError
        try:
            if not self.deck.is_open():
                raise TransportError("reader closed the device")
            self.set_brightness(brightness)
            self._present(store, key_images, dial_metrics, dial_cfgs, strip_img, navigation, swipe_from)
        except (TransportError, usb.core.USBError) as error:
            log.warning("Stream Deck USB connection lost (%s)", error)
            self.close()
            raise

    def _present(self, store, key_images, dial_metrics, dial_cfgs, strip_img, navigation, swipe_from=None):
        writes_before = self.frame_updates
        for i, img in enumerate(key_images):
            data = self._to_key(img)
            self._send(f"key{i}", data, lambda d, i=i: self.deck.set_key_image(i, d))
        # The Plus knobs have no LED ring: draw the 4 dial gauges into the
        # touchscreen segments above them (compose_real_strip).
        pairs = list(zip(dial_metrics, dial_cfgs))
        real_strip = render.compose_real_strip(store, strip_img, pairs, navigation) if pairs else strip_img
        if swipe_from is not None:
            old_img, next_dir = swipe_from
            if old_img is not None and old_img.size == real_strip.size:
                self._animate_screen(old_img, real_strip, next_dir)
        jpeg = self._to_strip(real_strip)
        refresh_debug = self._sent.get("strip") != jpeg
        self._send("strip", jpeg, lambda data: self.deck.set_touchscreen_image(
            data, 0, 0, real_strip.width, real_strip.height))
        self.last_screen = real_strip
        if self.frame_updates != writes_before:
            with io.BytesIO() as buffer:
                render.compose_display(key_images, real_strip).save(buffer, "PNG", compress_level=2)
                store.publish_live_frame(buffer.getvalue())
        if refresh_debug:
            try:
                real_strip.save("/tmp/sparkdeck_strip.png")
            except OSError:
                log.warning("Could not save Stream Deck frame preview")

    def _animate_screen(self, old, new, next_dir):
        """Swipe `old` out and `new` in across the touchscreen.

        Pushes the intermediate frames only (t in (0, 1)); the caller's
        final strip send lands the settled page. Paced to SWIPE_FRAME_MS so
        the swipe reads as motion instead of a flicker.
        """
        for i in range(1, SWIPE_FRAMES - 1):
            started = time.monotonic()
            frame = render.swipe_frame(old, new, i / (SWIPE_FRAMES - 1), next_dir)
            data = self._to_strip(frame)
            self._send("strip", data, lambda d: self.deck.set_touchscreen_image(d, 0, 0, new.width, new.height))
            elapsed_ms = (time.monotonic() - started) * 1000
            if elapsed_ms < SWIPE_FRAME_MS:
                time.sleep((SWIPE_FRAME_MS - elapsed_ms) / 1000)

    def last_screen_image(self):
        return self.last_screen

    def close(self):
        try:
            self.deck.run_read_thread = False
            reader = self.deck.read_thread
            if reader is not None:
                reader.join(timeout=0.5)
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
