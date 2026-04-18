import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import config
import server


class ServerPauseTests(unittest.TestCase):
    def setUp(self):
        self.original_config_file = config.CONFIG_FILE
        self.temp_dir = tempfile.TemporaryDirectory()
        config.CONFIG_FILE = str(Path(self.temp_dir.name) / "config.json")
        config.update_config_path("automation.paused", True)
        self.original_log_callback = server.log_callback_ref
        self.original_mt5_manager = server.mt5_manager_ref
        self.original_signal_parser = server.signal_parser
        self.messages = []
        server.log_callback_ref = lambda level, message: self.messages.append((level, message))
        server.mt5_manager_ref = object()
        server.signal_parser = None

    def tearDown(self):
        server.log_callback_ref = self.original_log_callback
        server.mt5_manager_ref = self.original_mt5_manager
        server.signal_parser = self.original_signal_parser
        config.CONFIG_FILE = self.original_config_file
        self.temp_dir.cleanup()

    def test_paused_automation_blocks_webhook_before_execution(self):
        response = asyncio.run(server.receive_webhook(object()))
        payload = json.loads(response.body.decode("utf-8"))

        self.assertEqual(payload["status"], "ignored")
        self.assertEqual(payload["message"], "Automation paused")
        self.assertEqual(self.messages[-1][0], "WARNING")
        self.assertIn("Automation paused", self.messages[-1][1])


if __name__ == "__main__":
    unittest.main()
