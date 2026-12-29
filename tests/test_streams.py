"""Per-stream telemetry and Stream Deck slot assignment tests."""
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from sparkdeck.config import Config
from sparkdeck.store import Store


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def fake_opener(responses):
    opener = Mock()
    opener.open.side_effect = lambda url, timeout: FakeResponse(*responses[url.removeprefix("http://engine.invalid")])
    return opener


class StreamStoreTests(unittest.TestCase):
    def test_stream_slots_are_stable_and_reused(self):
        store = Store()
        store.update_streams({"streams": [
            {"id": "a", "request_id": "req-a", "state": "decode", "decode_tok_s": 12.5,
             "prompt_tokens": 100, "ttft_ms": 250},
            {"id": "b", "request_id": "req-b", "state": "prefill", "prompt_tokens": 200},
        ]})

        first = store.stream_snapshot()
        self.assertEqual([item["slot"] for item in first["streams"]], [0, 1])
        self.assertEqual(first["streams"][0]["id"], "a")

        store.update_streams({"streams": [
            {"id": "b", "request_id": "req-b", "state": "decode", "decode_tok_s": 8.0,
             "prompt_tokens": 200, "ttft_ms": 400},
            {"id": "c", "request_id": "req-c", "state": "decode", "decode_tok_s": 4.0,
             "prompt_tokens": 300, "ttft_ms": 500},
        ]})

        second = store.stream_snapshot()
        self.assertEqual([(item["id"], item["slot"]) for item in second["streams"]],
                         [("b", 1), ("c", 0)])
        self.assertEqual(second["last_stream"]["id"], "a")
        self.assertEqual(store.values["eng.stream_slots"], "2/8")
        self.assertEqual(store.values["eng.last_context"], 100)
        self.assertEqual(store.values["eng.last_ttft"], 0.25)

    def test_empty_telemetry_clears_last_request_metrics(self):
        store = Store()
        store.update_streams({"streams": [], "last_stream": {
            "id": "old", "state": "complete", "prompt_tokens": 100,
            "cached_tokens": 50, "ttft_ms": 250,
        }})
        store.update_streams({"streams": [], "last_stream": None})

        self.assertIsNone(store.values["eng.last_context"])
        self.assertIsNone(store.values["eng.last_cached"])
        self.assertIsNone(store.values["eng.last_ttft"])


class StreamTelemetrySourceTests(unittest.TestCase):
    def test_poll_reads_engine_stream_payload(self):
        from sparkdeck.sources.streams import StreamTelemetrySource

        store = Store()
        source = StreamTelemetrySource(store, "http://engine.invalid")
        opener = fake_opener({"/streams": (200, json.dumps({
            "streams": [{"id": "req-1", "state": "decode", "decode_tok_s": 17.25,
                         "prompt_tokens": 1234, "ttft_ms": 375}],
            "last_stream": None,
        }).encode())})

        source.poll(opener)

        snapshot = store.stream_snapshot()
        self.assertTrue(snapshot["telemetry"])
        self.assertEqual(snapshot["streams"][0]["id"], "req-1")
        self.assertEqual(snapshot["streams"][0]["decode_tok_s"], 17.25)
        self.assertEqual(store.values["eng.stream_slots"], "1/8")
        self.assertEqual(store.snapshot()["streams"]["streams"][0]["id"], "req-1")

    def test_404_clears_stale_streams_immediately(self):
        from sparkdeck.sources.streams import StreamTelemetrySource

        store = Store()
        store.update_streams({"streams": [{"id": "old", "state": "decode", "decode_tok_s": 70}]})
        source = StreamTelemetrySource(store, "http://engine.invalid")

        self.assertFalse(source.poll(fake_opener({"/streams": (404, b"not found")})))

        snapshot = store.stream_snapshot()
        self.assertFalse(snapshot["telemetry"])
        self.assertEqual(snapshot["streams"], [])
        self.assertIsNone(snapshot["last_stream"])
        self.assertEqual(store.values["eng.stream_slots"], "—")
        self.assertIsNone(store.values["eng.last_context"])

    def test_connection_failures_clear_after_three_polls(self):
        from sparkdeck.sources.streams import StreamTelemetrySource

        store = Store()
        store.update_streams({"streams": [{"id": "old", "state": "decode", "decode_tok_s": 70}]})
        source = StreamTelemetrySource(store, "http://engine.invalid")
        opener = Mock()
        opener.open.side_effect = urllib.error.URLError("offline")

        for _ in range(2):
            self.assertFalse(source.poll(opener))
            self.assertEqual(len(store.stream_snapshot()["streams"]), 1)
        self.assertFalse(source.poll(opener))
        self.assertEqual(store.stream_snapshot()["streams"], [])


class StreamRenderTests(unittest.TestCase):
    def test_fresh_config_does_not_duplicate_stream_panel(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Config(str(Path(directory) / "deck.json"))
            pages = config.get()["pages"]
            self.assertEqual(sum(page.get("view") == "streams" for page in pages), 1)

    def test_default_layout_includes_stream_view(self):
        from sparkdeck.config import DEFAULT_CONFIG
        from sparkdeck.panels import default_panels

        for pages in (DEFAULT_CONFIG["pages"], default_panels()):
            page = next(item for item in pages if item.get("view") == "streams")
            self.assertEqual(page["name"], "Streams")
            self.assertEqual(len(page["keys"]), 8)
            self.assertIn("eng.last_context", page["strip"])

    def test_stream_page_renders_one_key_per_slot(self):
        from sparkdeck import render

        store = Store()
        store.update_streams({"streams": [{
            "id": "req-1", "state": "decode", "decode_tok_s": 17.25,
            "prompt_tokens": 1234, "ttft_ms": 375,
        }]})
        keys = render.stream_keys(store, {"view": "streams", "theme": "neon"})

        self.assertEqual(len(keys), 8)
        self.assertTrue(all(key.size == (120, 120) for key in keys))
        self.assertNotEqual(keys[0].tobytes(), keys[1].tobytes())

    def test_compose_deck_uses_stream_view(self):
        from sparkdeck import render

        store = Store()
        store.update_streams({"streams": [{"id": "req-1", "state": "decode", "decode_tok_s": 9.5}]})
        page = {"view": "streams", "theme": "neon", "keys": [], "dials": [], "strip": []}

        actual = render.compose_deck(store, page, scale=1)
        expected = render.compose_display(render.stream_keys(store, page),
                                          render.draw_touchscreen(store, page), scale=1)

        self.assertEqual(actual.tobytes(), expected.tobytes())


class StreamDaemonTests(unittest.TestCase):
    def test_streams_page_completes_one_deck_iteration(self):
        from sparkdeck.daemon import deck_loop
        from sparkdeck.deck import MockDeck

        with tempfile.TemporaryDirectory() as directory:
            config = Config(str(Path(directory) / "deck.json"))
            store = Store()
            deck = MockDeck()
            with patch.dict(os.environ, {"SPARKDECK_START_PAGE": "Streams"}), \
                    patch("sparkdeck.daemon._idle_wait", side_effect=StopIteration):
                with self.assertRaises(StopIteration):
                    deck_loop(store, config, deck, tick=0, force_mock=True)

            self.assertIsNotNone(deck.last)
            self.assertEqual(len(deck.last["keys"]), 8)
            self.assertEqual(store.snapshot()["deck"]["page"], "Streams")


if __name__ == "__main__":
    unittest.main()
