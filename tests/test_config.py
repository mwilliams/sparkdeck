"""Tests for the versioned SparkDeck layout API contract."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from sparkdeck.config import DEFAULT_CONFIG, Config, ConfigError, validate_config
from sparkdeck.store import Store


class LayoutValidationTests(unittest.TestCase):
    def setUp(self):
        self.layout = copy.deepcopy(DEFAULT_CONFIG)
        self.layout["layout_version"] = 2

    def test_starter_layout_is_valid(self):
        self.assertIs(validate_config(self.layout), self.layout)

    def test_rejects_duplicate_page_names(self):
        self.layout["pages"][1]["name"] = self.layout["pages"][0]["name"]
        with self.assertRaisesRegex(ConfigError, "unique"):
            validate_config(self.layout)

    def test_rejects_wrong_key_count(self):
        self.layout["pages"][0]["keys"].pop()
        with self.assertRaisesRegex(ConfigError, "exactly 8 keys"):
            validate_config(self.layout)

    def test_rejects_unknown_metric_and_style(self):
        self.layout["pages"][0]["keys"][0]["metric"] = "not.a.metric"
        with self.assertRaisesRegex(ConfigError, "unknown metric"):
            validate_config(self.layout)
        self.layout = copy.deepcopy(DEFAULT_CONFIG)
        self.layout["pages"][0]["keys"][0]["style"] = "hologram"
        with self.assertRaisesRegex(ConfigError, "unknown style"):
            validate_config(self.layout)

    def test_rejects_too_many_strip_items_and_bad_brightness(self):
        self.layout["pages"][0]["strip"] = ["sys.cpu"] * 9
        with self.assertRaisesRegex(ConfigError, "0–8"):
            validate_config(self.layout)
        self.layout = copy.deepcopy(DEFAULT_CONFIG)
        self.layout["brightness"] = 101
        with self.assertRaisesRegex(ConfigError, "Brightness"):
            validate_config(self.layout)

    def test_save_rejects_invalid_layout_without_touching_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deck.json"
            config = Config(str(path))
            before = path.read_text()
            invalid = copy.deepcopy(config.get())
            invalid["pages"] = []
            with self.assertRaises(ConfigError):
                config.save(invalid)
            self.assertEqual(path.read_text(), before)


if __name__ == "__main__":
    unittest.main()
