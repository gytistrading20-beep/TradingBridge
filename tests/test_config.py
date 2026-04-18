import json
import tempfile
import unittest
from pathlib import Path

import config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.original_config_file = config.CONFIG_FILE
        self.temp_dir = tempfile.TemporaryDirectory()
        config.CONFIG_FILE = str(Path(self.temp_dir.name) / "config.json")

    def tearDown(self):
        config.CONFIG_FILE = self.original_config_file
        self.temp_dir.cleanup()

    def test_load_config_rewrites_legacy_shape(self):
        raw_config = {
            "execution": {"fixed_lot": 0.03},
            "lot_size": 0.05,
            "auto_reverse": False,
        }
        Path(config.CONFIG_FILE).write_text(json.dumps(raw_config), encoding="utf-8")

        loaded = config.load_config()
        persisted = json.loads(Path(config.CONFIG_FILE).read_text(encoding="utf-8"))

        self.assertEqual(loaded["execution"]["fixed_lot"], 0.03)
        self.assertFalse(loaded["execution"]["auto_reverse"])
        self.assertNotIn("lot_size", persisted)
        self.assertNotIn("auto_reverse", persisted)

    def test_load_config_recovers_from_invalid_json(self):
        Path(config.CONFIG_FILE).write_text("{invalid json", encoding="utf-8")

        loaded = config.load_config()
        persisted = json.loads(Path(config.CONFIG_FILE).read_text(encoding="utf-8"))

        self.assertEqual(loaded["execution"]["lot_mode"], "fixed")
        self.assertEqual(persisted["execution"]["lot_mode"], "fixed")

    def test_automation_pause_defaults_to_false(self):
        loaded = config.load_config()

        self.assertFalse(loaded["automation"]["paused"])

    def test_automation_pause_is_persisted_and_normalized(self):
        Path(config.CONFIG_FILE).write_text(json.dumps({"automation": {"paused": "yes"}}), encoding="utf-8")

        loaded = config.load_config()
        persisted = json.loads(Path(config.CONFIG_FILE).read_text(encoding="utf-8"))

        self.assertTrue(loaded["automation"]["paused"])
        self.assertTrue(persisted["automation"]["paused"])


if __name__ == "__main__":
    unittest.main()
