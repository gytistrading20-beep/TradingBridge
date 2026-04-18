import unittest

from mt5_manager import MT5Manager


class Mt5PauseTests(unittest.TestCase):
    def test_periodic_position_management_is_skipped_when_paused(self):
        manager = MT5Manager.__new__(MT5Manager)
        manager._connected = True
        manager._automation_paused = lambda: True
        manager._check_connection = lambda: None
        calls = []
        manager._manage_open_positions = lambda: calls.append("managed")

        MT5Manager._run_periodic_tasks(manager)

        self.assertEqual(calls, [])

    def test_periodic_position_management_runs_when_unpaused(self):
        manager = MT5Manager.__new__(MT5Manager)
        manager._connected = True
        manager._automation_paused = lambda: False
        manager._check_connection = lambda: None
        calls = []
        manager._manage_open_positions = lambda: calls.append("managed")

        MT5Manager._run_periodic_tasks(manager)

        self.assertEqual(calls, ["managed"])


if __name__ == "__main__":
    unittest.main()
