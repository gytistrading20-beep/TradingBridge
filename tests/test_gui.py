import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QAbstractScrollArea, QScrollArea

import config
import gui


class _DummyMt5:
    def __init__(self):
        self.connected = False
        self.automation_calls = 0
        self.account_calls = 0
        self.position_calls = 0

    def get_automation_snapshot(self, open_positions=None):
        self.automation_calls += 1
        return {
            "connected": self.connected,
            "automation_paused": False,
            "lot_mode": "fixed",
            "fixed_lot": 0.1,
            "risk_percent": 1.0,
            "hybrid_lot_cap": 0.03,
            "stop_loss_enabled": True,
            "stop_loss_mode": "fixed_pips",
            "take_profit_enabled": True,
            "take_profit_mode": "risk_reward",
            "trailing_enabled": True,
            "trailing_mode": "fixed",
            "max_open_trades": 10,
            "cooldown_seconds": 15,
            "open_positions": 0,
        }

    def get_account_snapshot(self):
        self.account_calls += 1
        return {}

    def get_positions_snapshot(self):
        self.position_calls += 1
        return []

    def shutdown(self):
        return None

    def connect(self):
        self.connected = True
        return None

    def disconnect(self):
        self.connected = False
        return None


class _DummyNgrok:
    authtoken = ""

    def stop(self):
        return None

    def start(self):
        return None


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.original_update = config.update_config_path
        self.original_config_file = config.CONFIG_FILE
        self.temp_dir = tempfile.TemporaryDirectory()
        config.CONFIG_FILE = str(Path(self.temp_dir.name) / "config.json")
        self.update_calls = 0

        def wrapped(path, value):
            self.update_calls += 1
            return self.original_update(path, value)

        config.update_config_path = wrapped
        self.mt5 = _DummyMt5()
        self.window = gui.MainWindow(gui.UIBridge(), self.mt5, _DummyNgrok(), None)

    def tearDown(self):
        self.window.close_app()
        config.update_config_path = self.original_update
        config.CONFIG_FILE = self.original_config_file
        self.temp_dir.cleanup()

    def test_initial_load_does_not_write_config(self):
        self.assertEqual(self.update_calls, 0)

    def test_dashboard_uses_single_screen_shell(self):
        self.assertNotIsInstance(self.window.centralWidget(), QScrollArea)
        self.window.resize(gui.APP_WIDTH, gui.APP_HEIGHT)

        self.assertLessEqual(gui.APP_WIDTH, 1920)
        self.assertLessEqual(gui.APP_HEIGHT, 1080)
        self.assertLessEqual(self.window.minimumWidth(), 1280)
        self.assertLessEqual(self.window.minimumHeight(), 760)

    def test_control_center_widgets_exist(self):
        for name in (
            "command_webhook_pill",
            "command_broker_pill",
            "command_mt5_pill",
            "command_execution_pill",
            "command_risk_pill",
            "public_url_edit",
            "pause_button",
            "trading_status_card",
            "status_execution_pill",
            "test_webhook_button",
            "account_labels",
            "account_empty_state",
            "account_secondary_card",
            "automation_labels",
            "positions_empty_state",
            "positions_table",
            "text_log",
            "_log_filter_buttons",
            "integrations_card",
            "symbol_mapping_edit",
            "alert_payload_view",
            "alert_copy_button",
        ):
            self.assertTrue(hasattr(self.window, name), name)

        removed_tab_attr = "settings" + "_tabs"
        self.assertFalse(hasattr(self.window, removed_tab_attr))
        self.assertFalse(hasattr(self.window, "status_connect_button"))
        self.assertIn("Lot Size", self.window.automation_labels)
        self.assertIn("Strategy", self.window._alert_buttons)
        self.assertIn("ERROR", self.window._log_filter_buttons)

    def test_disconnected_state_locks_execution_controls(self):
        self.assertTrue(self.window.btn_connect.isEnabled())
        self.assertFalse(self.window.lot_mode_combo.isEnabled())
        self.assertFalse(self.window.apply_changes_button.isEnabled())
        self.assertIn("connect MT5", self.window.next_action_label.text())
        self.assertIn("Controls locked", self.window.control_state_label.text())

    def test_connected_state_unlocks_execution_controls(self):
        self.window.set_mt5_status(True)

        self.assertTrue(self.window.lot_mode_combo.isEnabled())
        self.assertTrue(self.window.apply_changes_button.isEnabled())
        self.assertIn("Disconnect MT5", self.window.btn_connect.text())
        self.assertEqual(self.window._refresh_timer.interval(), gui.REFRESH_CONNECTED_MS)

    def test_connect_request_shows_loading_feedback(self):
        self.window._toggle_connection()

        self.assertEqual(self.window.btn_connect.text(), "Connecting...")
        self.assertFalse(self.window.btn_connect.isEnabled())
        self.assertIn("Connecting MT5", self.window.status_feedback_label.text())

    def test_disconnected_refresh_skips_account_and_positions_calls(self):
        self.window._refresh_mt5_data()

        self.assertGreaterEqual(self.mt5.automation_calls, 1)
        self.assertEqual(self.mt5.account_calls, 0)
        self.assertEqual(self.mt5.position_calls, 0)

    def test_monitoring_cards_keep_sensible_geometry(self):
        self.window.resize(gui.APP_WIDTH, gui.APP_HEIGHT)
        self.window.show()
        self.app.processEvents()

        self.assertGreaterEqual(self.window.control_card.width(), 280)
        self.assertGreaterEqual(self.window.control_card.height(), 220)
        self.assertGreaterEqual(self.window.trading_status_card.width(), 420)
        self.assertGreaterEqual(self.window.trading_status_card.height(), 180)
        self.assertGreaterEqual(self.window.webhook_card.height(), 180)

    def _global_rect(self, widget):
        rect = widget.geometry()
        return QRect(widget.mapTo(self.window, rect.topLeft()), rect.size())

    def test_dashboard_has_no_visible_scrollbars_or_card_collisions(self):
        self.window.resize(gui.APP_WIDTH, gui.APP_HEIGHT)
        self.window.show()
        self.app.processEvents()

        visible_scrollers = [
            scroller.objectName()
            for scroller in self.window.findChildren(QAbstractScrollArea)
            if scroller.isVisible()
            and (scroller.verticalScrollBar().isVisible() or scroller.horizontalScrollBar().isVisible())
        ]
        self.assertEqual(visible_scrollers, [])

        footer_top = self._global_rect(self.window.footer_version_lbl.parentWidget()).top()
        for card in (
            self.window.control_card,
            self.window.positions_card,
            self.window.trading_status_card,
            self.window.account_card,
            self.window.webhook_card,
            self.window.account_secondary_card,
            self.window.integrations_card,
        ):
            self.assertLess(self._global_rect(card).bottom(), footer_top)

        right_cards = [
            self.window.webhook_card,
            self.window.account_secondary_card,
            self.window.integrations_card,
        ]
        right_rects = [self._global_rect(card) for card in right_cards]
        for previous, current in zip(right_rects, right_rects[1:]):
            self.assertLess(previous.bottom(), current.top())

    def test_log_messages_are_html_escaped(self):
        self.window.append_log("INFO", "<b>unsafe</b>")

        self.assertIn("&lt;b&gt;unsafe&lt;/b&gt;", self.window.text_log.toHtml())

    def test_log_filter_shows_only_selected_severity(self):
        self.window.append_log("INFO", "starting")
        self.window.append_log("ERROR", "failed")

        self.window._set_log_filter("ERROR")

        html = self.window.text_log.toHtml()
        self.assertIn("failed", html)
        self.assertNotIn("starting", html)

    def test_dashboard_log_is_bounded_with_view_more(self):
        for index in range(gui.INLINE_LOG_ROWS + 4):
            self.window.append_log("INFO", f"entry {index}")

        visible_rows = sum(1 for row, *_ in self.window.log_rows if row.isVisible())
        self.assertLessEqual(visible_rows, gui.INLINE_LOG_ROWS)
        self.assertIn("older entries", self.window.log_more_label.text())

    def test_pause_button_persists_and_updates_execution_state(self):
        self.window._toggle_pause_automation()

        self.assertTrue(config.load_config()["automation"]["paused"])
        self.assertEqual(self.window.pause_button.text(), "Resume Automation")
        self.assertIn("BLOCKED", self.window.command_execution_pill.text())

    def test_webhook_url_clear_marks_endpoint_offline(self):
        self.window.set_public_url("https://example.ngrok.dev")
        self.assertTrue(self.window.copy_button.isEnabled())

        self.window.set_public_url("")

        self.assertFalse(self.window.copy_button.isEnabled())
        self.assertIn("Offline", self.window.command_webhook_pill.text())
        self.assertIn("offline", self.window.public_url_edit.text().lower())

    def test_long_webhook_url_keeps_full_copy_value(self):
        long_url = "https://very-long-subdomain-for-layout-verification-with-extra-details.ngrok-free.dev"
        self.window.set_public_url(long_url)

        self.assertEqual(self.window.public_url_edit.text(), f"{long_url}/webhook")
        self.assertEqual(self.window.public_url_edit.toolTip(), f"{long_url}/webhook")

        self.window._copy_webhook_url()

        self.assertEqual(self.window.clipboard.text(), f"{long_url}/webhook")

    def test_copy_actions_provide_feedback(self):
        self.window.set_public_url("https://example.ngrok.dev")

        self.window._copy_webhook_url()

        self.assertEqual(self.window.clipboard.text(), "https://example.ngrok.dev/webhook")
        self.assertIn("copied", self.window.status_feedback_label.text().lower())

        self.window._select_alert_example("Buy")
        self.window._copy_alert_example()

        self.assertIn('"buy"', self.window.clipboard.text())
        self.assertIn("copied", self.window.integration_feedback_label.text().lower())

    def test_alert_example_switcher_updates_payload(self):
        self.window._select_alert_example("Sell")

        self.assertTrue(self.window._alert_buttons["Sell"].isChecked())
        self.assertIn('"sell"', self.window.alert_payload_view.toPlainText())

    def test_disconnect_clears_positions(self):
        self.window._update_positions_ui(
            [
                {
                    "symbol": "EURUSD",
                    "type": "BUY",
                    "volume": 0.1,
                    "digits": 5,
                    "price_open": 1.12345,
                    "price_current": 1.12456,
                    "profit": 10.0,
                    "sl": 1.12000,
                    "tp": 1.13000,
                    "duration_seconds": 65,
                }
            ]
        )

        self.assertEqual(self.window.positions_table.columnCount(), 7)
        self.assertEqual(self.window.positions_table.item(0, 6).text(), "1m 05s")

        self.window.set_mt5_status(False)

        self.assertEqual(self.window.positions_table.rowCount(), 0)
        self.assertEqual(self.window.pos_count_lbl.text(), "No open positions")

    def test_positions_table_is_bounded_on_dashboard(self):
        positions = []
        for index in range(gui.INLINE_POSITION_ROWS + 3):
            positions.append(
                {
                    "symbol": f"EURUSD{index}",
                    "type": "BUY",
                    "volume": 0.1,
                    "digits": 5,
                    "price_open": 1.12345,
                    "profit": 10.0,
                    "sl": 1.12000,
                    "tp": 1.13000,
                    "duration_seconds": 65,
                }
            )

        self.window._update_positions_ui(positions)

        self.assertEqual(self.window.positions_table.rowCount(), gui.INLINE_POSITION_ROWS)
        self.assertEqual(len(self.window._positions_snapshot), gui.INLINE_POSITION_ROWS + 3)
        self.assertTrue(self.window.positions_view_button.isEnabled())
        self.assertEqual(self.window.positions_view_button.text(), "View All")


if __name__ == "__main__":
    unittest.main()
