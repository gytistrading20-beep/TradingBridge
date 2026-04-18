import unittest

from ngrok_manager import NgrokManager


class NgrokManagerTests(unittest.TestCase):
    def test_select_public_url_prefers_matching_port(self):
        manager = NgrokManager(port=8000, url_callback=lambda url: None, log_callback=lambda level, message: None)
        tunnels = [
            {"proto": "https", "public_url": "https://wrong.ngrok.app", "config": {"addr": "http://127.0.0.1:3000"}},
            {"proto": "https", "public_url": "https://right.ngrok.app", "config": {"addr": "http://127.0.0.1:8000"}},
        ]

        selected = manager._select_public_url(tunnels)

        self.assertEqual(selected, "https://right.ngrok.app")


if __name__ == "__main__":
    unittest.main()
