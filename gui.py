import html
import os
import sys
import textwrap
import threading
from datetime import datetime

import requests

from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QColor, QClipboard, QIcon, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QLayout,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import config


SPACE_4 = 4
SPACE_6 = 6
SPACE_8 = 8
SPACE_10 = 10
SPACE_12 = 12
SPACE_14 = 14
SPACE_16 = 16
SPACE_20 = 20
SPACE_24 = 24
SPACE_32 = 32
EMPTY_VALUE = "-"

SHELL_MARGIN = SPACE_12
SHELL_GAP = SPACE_12
CARD_PADDING = SPACE_14
CARD_BODY_GAP = SPACE_10
CONTROL_HEIGHT = 32
FIELD_WIDTH = 124
MODE_FIELD_WIDTH = 144
BUTTON_MIN_WIDTH = 118
SIDE_RAIL_WIDTH = 72
TOP_BAR_HEIGHT = 60
FOOTER_HEIGHT = 32
DASHBOARD_MARGIN = 14
DASHBOARD_GAP = 14
INLINE_LOG_ROWS = 7
INLINE_POSITION_ROWS = 3
DETAIL_LOG_ROWS = 12
DETAIL_POSITION_ROWS = 8
MAPPING_ROWS_PER_PAGE = 6

APP_WIDTH = 1920
APP_HEIGHT = 1080
REFRESH_CONNECTED_MS = 2000
REFRESH_DISCONNECTED_MS = 5000
CONNECTION_PENDING_TIMEOUT_MS = 15000


def resource_path(relative_path: str) -> str:
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


class UIBridge(QObject):
    log_signal = Signal(str, str)
    url_signal = Signal(str)
    mt5_status_signal = Signal(bool)
    account_signal = Signal(dict)
    positions_signal = Signal(list)
    webhook_test_signal = Signal(str, str)


class StatusCard(QFrame):
    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("statusCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(2, 8, 23, 90))
        self.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(CARD_PADDING, CARD_PADDING, CARD_PADDING, CARD_PADDING)
        layout.setSpacing(CARD_BODY_GAP)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("cardTitle")
        layout.addWidget(self.title_label)

        self.subtitle_label = None
        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setWordWrap(True)
            self.subtitle_label.setObjectName("cardSubtitle")
            layout.addWidget(self.subtitle_label)

        self.body_layout = QVBoxLayout()
        self.body_layout.setSpacing(CARD_BODY_GAP)
        layout.addLayout(self.body_layout)
        self.card_layout = layout


class MainWindow(QMainWindow):
    def __init__(self, app_bridge, mt5_mgr, ngrok_mgr, server_inst):
        super().__init__()
        self.bridge = app_bridge
        self.mt5_mgr = mt5_mgr
        self.ngrok_mgr = ngrok_mgr
        self.server_inst = server_inst
        self.clipboard: QClipboard = QApplication.clipboard()
        self._is_mt5_connected = False
        self._is_webhook_live = False
        self._automation_paused = False
        self._last_signal_text = EMPTY_VALUE
        self._open_position_count = 0
        self._latest_automation = {}
        self._account_views = []
        self._log_entries = []
        self._log_filter = "ALL"
        self._log_filter_buttons = {}
        self._alert_buttons = {}
        self._active_alert_key = "Strategy"
        self._mt5_pending_action = ""
        self._webhook_test_running = False
        self._positions_snapshot = []
        self._last_symbol_mapping_text = ""
        self._symbol_mapping_timer = QTimer(self)
        self._symbol_mapping_timer.setSingleShot(True)
        self._symbol_mapping_timer.setInterval(400)
        self._symbol_mapping_timer.timeout.connect(self._flush_symbol_mapping_save)

        self._control_feedback_pending: tuple[str, str] | None = None
        self._control_feedback_timer = QTimer(self)
        self._control_feedback_timer.setSingleShot(True)
        self._control_feedback_timer.setInterval(350)
        self._control_feedback_timer.timeout.connect(self._flush_control_feedback)

        self.setWindowTitle("TradingView -> MT5 Control Center")
        self.resize(APP_WIDTH, APP_HEIGHT)
        self.setMinimumSize(1280, 760)
        self.setWindowIcon(QIcon(resource_path("icon.ico")))

        self.bridge.log_signal.connect(self.append_log)
        self.bridge.url_signal.connect(self.set_public_url)
        self.bridge.mt5_status_signal.connect(self.set_mt5_status)
        self.bridge.account_signal.connect(self._update_account_ui)
        self.bridge.positions_signal.connect(self._update_positions_ui)
        self.bridge.webhook_test_signal.connect(self._finish_webhook_test)

        self._build_ui()
        self._init_tray()
        self._load_config_to_ui()
        self._clear_account_ui()
        self._clear_automation_ui()
        self._clear_positions_ui()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(REFRESH_DISCONNECTED_MS)
        self._refresh_timer.timeout.connect(self._refresh_mt5_data)
        self._refresh_timer.start()

    def _refresh_widget_style(self, widget: QWidget):
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    def _set_button_tone(self, button: QPushButton, tone: str):
        button.setProperty("tone", tone)
        self._refresh_widget_style(button)

    def _set_elided_label_text(self, label: QLabel, text: str, reserve_px: int = 28):
        full_text = str(text or "")
        label.setToolTip(full_text)
        max_width = label.maximumWidth()
        if max_width and max_width < 16000:
            available = max(32, max_width - reserve_px)
            full_text = label.fontMetrics().elidedText(full_text, Qt.TextElideMode.ElideRight, available)
        label.setText(full_text)

    def _create_status_pill(self, text: str, tone: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("statusPill")
        label.setAlignment(Qt.AlignCenter)
        label.setProperty("tone", tone)
        label.setMinimumHeight(24)
        label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        label.setToolTip(text)
        return label

    def _set_pill_state(self, label: QLabel, text: str, tone: str):
        non_elided = {
            getattr(self, "command_webhook_pill", None),
            getattr(self, "command_broker_pill", None),
            getattr(self, "command_mode_pill", None),
            getattr(self, "command_risk_pill", None),
        }
        if label in non_elided:
            label.setToolTip(text)
            label.setText(text)
        else:
            self._set_elided_label_text(label, text)
        label.setProperty("tone", tone)
        self._refresh_widget_style(label)

    def _set_label_tone(self, label: QLabel, tone: str = "neutral"):
        label.setProperty("tone", tone)
        self._refresh_widget_style(label)

    def _set_feedback(self, label: QLabel, message: str, tone: str = "neutral"):
        label.setText(message)
        label.setProperty("tone", tone)
        self._refresh_widget_style(label)

    def _set_footer_url_text(self, value: str):
        if not hasattr(self, "footer_url_lbl"):
            return
        text = f"WEBHOOK: {value}" if value else "WEBHOOK: offline"
        self.footer_url_lbl.setToolTip(text)
        width = self.footer_url_lbl.maximumWidth()
        if not width or width > 16000:
            width = 720
        self.footer_url_lbl.setText(
            self.footer_url_lbl.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, max(120, width))
        )

    def _plain_label(self, text: str = "", object_name: str = "") -> QLabel:
        label = QLabel(text)
        if object_name:
            label.setObjectName(object_name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(False)
        return label

    def _truncate_for_label(self, label: QLabel, text: str, width: int) -> str:
        return label.fontMetrics().elidedText(str(text or ""), Qt.TextElideMode.ElideRight, max(32, width))

    def _dialog_shell(self, title: str, width: int = 760, height: int = 520) -> tuple[QDialog, QVBoxLayout]:
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setFixedSize(width, height)
        dialog.setStyleSheet(self.styleSheet())
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(SPACE_16, SPACE_16, SPACE_16, SPACE_16)
        layout.setSpacing(SPACE_10)
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        layout.addWidget(title_label)
        return dialog, layout

    def _show_paged_text_dialog(self, title: str, lines: list[str], page_size: int = 12, width: int = 820, height: int = 560):
        dialog, layout = self._dialog_shell(title, width, height)
        page = {"index": 0}
        rows: list[QLabel] = []
        total_pages = max(1, (len(lines) + page_size - 1) // page_size)

        for _ in range(page_size):
            row = self._plain_label("", "logMessage")
            row.setMinimumHeight(26)
            row.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rows.append(row)
            layout.addWidget(row)

        pager = QHBoxLayout()
        prev_btn = QPushButton("Previous")
        next_btn = QPushButton("Next")
        close_btn = QPushButton("Close")
        page_lbl = QLabel("")
        page_lbl.setObjectName("metricLabel")
        self._set_button_tone(prev_btn, "secondary")
        self._set_button_tone(next_btn, "secondary")
        self._set_button_tone(close_btn, "primary")
        pager.addWidget(prev_btn)
        pager.addWidget(next_btn)
        pager.addStretch(1)
        pager.addWidget(page_lbl)
        pager.addWidget(close_btn)
        layout.addLayout(pager)

        def render():
            start = page["index"] * page_size
            chunk = lines[start:start + page_size]
            for index, row in enumerate(rows):
                text = chunk[index] if index < len(chunk) else ""
                row.setText(text)
                row.setVisible(bool(text))
            page_lbl.setText(f"Page {page['index'] + 1} of {total_pages}")
            prev_btn.setEnabled(page["index"] > 0)
            next_btn.setEnabled(page["index"] + 1 < total_pages)

        prev_btn.clicked.connect(lambda: (page.__setitem__("index", max(0, page["index"] - 1)), render()))
        next_btn.clicked.connect(lambda: (page.__setitem__("index", min(total_pages - 1, page["index"] + 1)), render()))
        close_btn.clicked.connect(dialog.accept)
        render()
        dialog.exec()

    def _set_compact_field(self, widget: QWidget, width: int = FIELD_WIDTH):
        widget.setMinimumHeight(CONTROL_HEIGHT)
        widget.setMinimumWidth(width)
        widget.setMaximumWidth(width)
        widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _set_action_button_width(self, *buttons: QPushButton):
        for button in buttons:
            button.setMinimumWidth(BUTTON_MIN_WIDTH)

    def _create_metric_row(self, title: str, emphasize: bool = False) -> tuple[QWidget, QLabel]:
        row = QWidget()
        row.setMinimumHeight(30)
        row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout = QGridLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(SPACE_16)
        layout.setVerticalSpacing(SPACE_4)
        layout.setColumnMinimumWidth(0, 96)
        layout.setColumnStretch(0, 0)
        layout.setColumnStretch(1, 1)

        label = QLabel(title.upper())
        label.setObjectName("metricLabel")
        label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)

        value = QLabel(EMPTY_VALUE)
        value.setObjectName("metricValueStrong" if emphasize else "metricValue")
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setWordWrap(True)
        value.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        layout.addWidget(label, 0, 0)
        layout.addWidget(value, 0, 1)
        return row, value

    def _create_toggle_tile(self, title: str, subtitle: str, checkbox: QCheckBox) -> QFrame:
        tile = QFrame()
        tile.setObjectName("toggleTile")
        layout = QHBoxLayout(tile)
        layout.setContentsMargins(SPACE_12, SPACE_8, SPACE_12, SPACE_8)
        layout.setSpacing(SPACE_12)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(SPACE_4)
        title_label = QLabel(title.upper())
        title_label.setObjectName("metricLabel")
        title_label.setWordWrap(True)
        text_layout.addWidget(title_label)

        if subtitle:
            subtitle_label = QLabel(subtitle)
            subtitle_label.setObjectName("cardHint")
            subtitle_label.setStyleSheet("font-size: 10px; color: #858fa6;")
            subtitle_label.setWordWrap(True)
            text_layout.addWidget(subtitle_label)
        text_layout.addStretch(1)

        layout.addLayout(text_layout, 1)
        layout.addWidget(checkbox, 0, Qt.AlignRight | Qt.AlignVCenter)
        return tile

    def _build_account_snapshot_card(self, title: str, compact: bool = False, prefix: str = "primary") -> StatusCard:
        card = StatusCard(title)
        card.setObjectName("compactAccountCard" if compact else "statusCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card.setMaximumHeight(184 if compact else 216)
        card.body_layout.setSpacing(SPACE_8 if compact else SPACE_10)

        empty_state = QLabel("Not Connected" if compact else "Not Connected\nConnect MT5 to load account data")
        empty_state.setObjectName("emptyStatePanel")
        empty_state.setAlignment((Qt.AlignLeft | Qt.AlignVCenter) if compact else Qt.AlignCenter)
        empty_state.setWordWrap(True)
        card.body_layout.addWidget(empty_state)

        grid_widget = QWidget()
        labels = {}
        account_grid = QGridLayout(grid_widget)
        account_grid.setContentsMargins(0, 0, 0, 0)
        account_grid.setHorizontalSpacing(SPACE_14 if compact else SPACE_16)
        account_grid.setVerticalSpacing(SPACE_6 if compact else SPACE_8)
        account_grid.setColumnMinimumWidth(0, 94 if compact else 104)
        account_grid.setColumnStretch(1, 1)

        rows = (
            ("Name", False),
            ("Server", False),
            ("Balance", False if compact else True),
            ("Equity", False if compact else True),
            ("Free Margin", False),
            ("Float P&L", True),
        )
        for row_index, (key, emphasize) in enumerate(rows):
            label = QLabel(key.upper())
            label.setObjectName("metricLabel")
            value_label = QLabel(EMPTY_VALUE)
            value_label.setObjectName("metricValueStrong" if emphasize else "metricValue")
            value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value_label.setWordWrap(True)
            value_label.setMinimumWidth(0)
            value_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            labels[key] = value_label
            account_grid.addWidget(label, row_index, 0)
            account_grid.addWidget(value_label, row_index, 1)
        card.body_layout.addWidget(grid_widget)

        self._account_views.append({"empty": empty_state, "grid": grid_widget, "labels": labels})
        if prefix == "primary":
            self.account_empty_state = empty_state
            self.account_grid_widget = grid_widget
            self.account_labels = labels
        else:
            setattr(self, f"{prefix}_account_empty_state", empty_state)
            setattr(self, f"{prefix}_account_grid_widget", grid_widget)
            setattr(self, f"{prefix}_account_labels", labels)
        return card

    def _build_status_list_row(self, title: str, value: str = EMPTY_VALUE) -> tuple[QFrame, QLabel]:
        row = QFrame()
        row.setObjectName("statusListRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(SPACE_12, SPACE_10, SPACE_12, SPACE_10)
        layout.setSpacing(SPACE_8)

        label = QLabel(f"{title}:")
        label.setObjectName("metricLabel")
        value_label = QLabel(value)
        value_label.setObjectName("metricValue")
        value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value_label.setWordWrap(True)
        value_label.setMinimumWidth(0)
        value_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        layout.addWidget(label)
        layout.addStretch(1)
        layout.addWidget(value_label)
        return row, value_label

    def _build_workspace_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("workspaceHeader")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_16)

        title = QLabel("TradingView -> MT5 Dashboard")
        title.setObjectName("pageTitle")
        layout.addWidget(title, 0, Qt.AlignVCenter)
        layout.addStretch(1)

        status_strip = QFrame()
        status_strip.setObjectName("dashboardStatusStrip")
        strip_layout = QHBoxLayout(status_strip)
        strip_layout.setContentsMargins(SPACE_14, SPACE_8, SPACE_14, SPACE_8)
        strip_layout.setSpacing(SPACE_10)

        for widget in (
            self.command_webhook_pill,
            self.command_broker_pill,
            self.command_mode_pill,
            self.command_risk_pill,
            self.command_last_signal_pill,
        ):
            strip_layout.addWidget(widget, 0, Qt.AlignVCenter)

        divider = QLabel("|")
        divider.setObjectName("statusStripDivider")
        strip_layout.addWidget(divider)
        strip_layout.addWidget(self.pause_button, 0, Qt.AlignVCenter)

        layout.addWidget(status_strip, 0, Qt.AlignRight)
        return header

    def _build_ui(self):
        self.setStyleSheet(
            """
            QMainWindow {
                background-color: #0b0f19;
            }
            QWidget {
                color: #eef2f8;
                font-family: 'Segoe UI';
                font-size: 12px;
            }
            /* ── Top Nav ───────────────────────────────────────── */
            QFrame#navBar {
                background-color: rgba(10, 14, 28, 0.98);
                border-bottom: 1px solid rgba(85, 99, 128, 0.30);
            }
            QLabel#navLogo {
                color: #9ca8bf;
                font-size: 13px;
                font-weight: 600;
                letter-spacing: 0px;
            }
            QLabel#navLogoAccent {
                color: #3b82f6;
                font-size: 11px;
                font-weight: 800;
                letter-spacing: 0px;
            }
            /* ── Sidebar ───────────────────────────────────────── */
            QFrame#sideBar {
                background-color: rgba(8, 13, 26, 0.98);
                border-right: 1px solid rgba(85, 99, 128, 0.22);
            }
            QLabel#sideSection {
                color: #5a6480;
                font-size: 10px;
                font-weight: 800;
                letter-spacing: 0px;
                padding: 10px 4px 4px 4px;
            }
            QPushButton#sideNavItem {
                text-align: left;
                padding: 0 12px;
                min-height: 38px;
                border-radius: 8px;
                border: 1px solid transparent;
                background-color: transparent;
                color: #8a96b0;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#sideNavItem:hover {
                background-color: rgba(37, 99, 235, 0.10);
                color: #c7d2fe;
            }
            QPushButton#sideNavItem[active="true"] {
                background-color: rgba(37, 99, 235, 0.16);
                border-color: rgba(99, 130, 255, 0.30);
                color: #c7d2fe;
            }
            QLabel#sideFooterText {
                color: #505a74;
                font-size: 11px;
            }
            /* ── Stat Cards ────────────────────────────────────── */
            QFrame#statCard {
                background-color: rgba(12, 18, 36, 0.82);
                border: 1px solid rgba(85, 99, 128, 0.30);
                border-radius: 8px;
            }
            QLabel#statCardLabel {
                color: #5a6480;
                font-size: 10px;
                font-weight: 800;
                letter-spacing: 0px;
            }
            QLabel#statCardHero {
                color: #f0f4ff;
                font-size: 20px;
                font-weight: 700;
            }
            QLabel#statCardHero[tone="success"] { color: #4ade80; }
            QLabel#statCardHero[tone="danger"]  { color: #f87171; }
            QLabel#statCardHero[tone="warning"] { color: #fbbf24; }
            QLabel#statCardHero[tone="info"]    { color: #93c5fd; }
            QLabel#statCardSub {
                color: #6e7a96;
                font-size: 11px;
            }
            /* ── Footer ────────────────────────────────────────── */
            QFrame#footerBar {
                background-color: rgba(5, 8, 18, 0.96);
                border-top: 1px solid rgba(85, 99, 128, 0.22);
            }
            QLabel#footerText {
                color: #4a5368;
                font-size: 11px;
            }
            QLabel#footerUrl {
                color: #3b6baa;
                font-size: 11px;
                font-family: 'Consolas';
            }
            /* ── Right Panel ───────────────────────────────────── */
            QFrame#rightPanel {
                background-color: rgba(8, 13, 26, 0.92);
                border-left: 1px solid rgba(85, 99, 128, 0.22);
            }
            QLabel#panelSectionTitle {
                color: #f0f4ff;
                font-size: 11px;
                font-weight: 800;
                letter-spacing: 0px;
                padding: 6px 0 2px 0;
            }
            QFrame#panelSep {
                background-color: rgba(85, 99, 128, 0.20);
                max-height: 1px;
                border: none;
            }
            /* ── Shared elements ─────────────────────────────── */
            QLabel#pageEyebrow { color: #8a93aa; font-size: 11px; font-weight: 700; }
            QLabel#pageTitle   { color: #f6f7fb; font-size: 20px; font-weight: 700; }
            QLabel#pageSubtitle { color: #a5acbd; font-size: 13px; }
            QLabel#muted, QLabel#cardSubtitle, QLabel#sectionSubtitle,
            QLabel#cardHint, QLabel#statusMeta { color: #9aa3b8; font-size: 12px; }
            QLabel#cardTitle    { font-size: 14px; font-weight: 700; color: #f6f7fb; }
            QLabel#metricLabel, QLabel#tileLabel { color: #858fa6; font-size: 11px; font-weight: 700; }
            QLabel#metricValue      { color: #eff3fb; font-size: 13px; font-weight: 600; }
            QLabel#metricValueStrong{ color: #f7fbff; font-size: 16px; font-weight: 700; }
            QLabel#monoValue        { color: #eff3fb; font-family: 'Consolas'; font-size: 12px; font-weight: 600; }
            QLabel#sectionTitle     { color: #f6f7fb; font-size: 11px; font-weight: 800; }
            QLabel#actionFeedback   { color: #9aa3b8; font-size: 12px; padding: 2px 0; }
            QLabel#actionFeedback[tone="success"] { color: #94f2b7; }
            QLabel#actionFeedback[tone="danger"]  { color: #ffb4b4; }
            QLabel#actionFeedback[tone="warning"] { color: #f8d878; }
            QLabel#actionFeedback[tone="info"]    { color: #cbd5e1; }
            QLabel#summaryText {
                color: #e2e8f0; background-color: rgba(13,23,40,0.84);
                border: 1px solid rgba(148,163,184,0.12); border-radius:8px; padding:10px 12px;
            }
            QLabel#statusHero       { color: #f7fbff; font-size: 22px; font-weight: 700; }
            QLabel#tileValue        { color: #f7fbff; font-size: 13px; font-weight: 600; }
            QLabel#emptyState       { color:#9aa3b8; font-size:12px; font-style:italic; padding:2px 0 4px 0; }
            QLabel#emptyStatePanel  {
                color:#aab4c8; background-color:rgba(7,11,21,0.72);
                border:1px solid rgba(85,99,128,0.24); border-radius:8px;
                padding:18px 12px; font-size:13px; font-weight:600;
            }
            QLabel#statusPill { border-radius:8px; padding:2px 10px; font-size:11px; font-weight:700; color:#f6f7fb; }
            QLabel#statusPill[tone="neutral"] { background-color:rgba(111,122,145,0.13); border:1px solid rgba(154,163,184,0.22); }
            QLabel#statusPill[tone="success"] { color:#94f2b7; background-color:rgba(34,197,94,0.18); border:1px solid rgba(87,222,132,0.34); }
            QLabel#statusPill[tone="danger"]  { color:#ffb4b4; background-color:rgba(180,54,54,0.2); border:1px solid rgba(248,113,113,0.3); }
            QLabel#statusPill[tone="warning"] { color:#f8d878; background-color:rgba(197,138,35,0.16); border:1px solid rgba(245,158,11,0.28); }
            QLabel#statusPill[tone="info"]    { color:#cbd5e1; background-color:rgba(111,122,145,0.13); border:1px solid rgba(154,163,184,0.22); }
            QLabel#tileValue[tone="success"], QLabel#metricValue[tone="success"],
            QLabel#metricValueStrong[tone="success"], QLabel#monoValue[tone="success"] { color:#94f2b7; }
            QLabel#tileValue[tone="danger"],  QLabel#metricValue[tone="danger"],
            QLabel#metricValueStrong[tone="danger"],  QLabel#monoValue[tone="danger"]  { color:#ffb4b4; }
            QLabel#tileValue[tone="warning"], QLabel#monoValue[tone="warning"]          { color:#f8d878; }
            QLabel#tileValue[tone="info"],    QLabel#metricValue[tone="info"],
            QLabel#metricValueStrong[tone="info"], QLabel#statusHero[tone="info"],
            QLabel#monoValue[tone="info"]    { color:#cbd5e1; }
            QLabel#metricValue[tone="warning"], QLabel#metricValueStrong[tone="warning"],
            QLabel#statusHero[tone="warning"]{ color:#f8d878; }
            QLabel#statusHero[tone="success"]{ color:#94f2b7; }
            QLabel#statusHero[tone="danger"] { color:#ffb4b4; }
            QFrame#statusCard {
                background-color:rgba(12,18,36,0.92); border:1px solid rgba(85,99,128,0.24); border-radius:8px;
            }
            QFrame#commandBar {
                background-color:rgba(11,16,30,0.94); border:1px solid rgba(148,163,184,0.22); border-radius:8px;
            }
            QFrame#tradingStatusCard {
                background-color:rgba(12,16,31,0.92); border:1px solid rgba(245,158,11,0.26); border-radius:8px;
            }
            QFrame#webhookEndpointCard {
                background-color:rgba(10,16,31,0.94); border:1px solid rgba(59,130,246,0.28); border-radius:8px;
            }
            QFrame#compactLogRow {
                background-color:rgba(5,9,18,0.68); border:1px solid rgba(92,106,136,0.14); border-radius:7px;
            }
            QLabel#logTimestamp { color:#8ea0bc; font-family:'Consolas'; font-size:11px; }
            QLabel#logLevel { font-family:'Consolas'; font-size:11px; font-weight:800; }
            QLabel#logLevel[tone="success"] { color:#94f2b7; }
            QLabel#logLevel[tone="danger"] { color:#ffb4b4; }
            QLabel#logLevel[tone="warning"] { color:#f8d878; }
            QLabel#logLevel[tone="info"] { color:#cbd5e1; }
            QLabel#logMessage { color:#e2e8f0; font-family:'Consolas'; font-size:11px; }
            QLabel#codePreview {
                color:#e2e8f0; background-color:rgba(5,9,18,0.72);
                border:1px solid rgba(92,106,136,0.22); border-radius:7px;
                padding:8px 10px; font-family:'Consolas'; font-size:11px;
            }
            QFrame#workspaceHeader {
                padding: 4px 0 8px 0;
            }
            QFrame#dashboardStatusStrip {
                background-color: rgba(18, 24, 42, 0.92);
                border: 1px solid rgba(92, 106, 136, 0.22);
                border-radius: 10px;
            }
            QFrame#dashboardStatusStrip QLabel#statusPill {
                background: transparent;
                border: none;
                border-radius: 0;
                padding: 0;
                font-size: 12px;
                font-weight: 600;
            }
            QLabel#statusStripDivider {
                color: rgba(138, 150, 176, 0.58);
                font-size: 12px;
                padding: 0 2px;
            }
            QFrame#topStatusCluster {
                background-color:rgba(5,9,18,0.36); border:1px solid rgba(85,99,128,0.18); border-radius:8px;
            }
            QFrame#sectionBody {
                background-color:rgba(9,13,25,0.62); border:1px solid rgba(85,99,128,0.28); border-radius:8px;
            }
            QFrame#statusSummaryPanel, QFrame#statusListPanel {
                background-color: rgba(17, 23, 41, 0.84);
                border: 1px solid rgba(85, 99, 128, 0.24);
                border-radius: 10px;
            }
            QFrame#statusListRow {
                border-bottom: 1px solid rgba(85, 99, 128, 0.18);
            }
            QFrame#compactAccountCard {
                background-color: rgba(12, 18, 36, 0.92);
                border: 1px solid rgba(85, 99, 128, 0.24);
                border-radius: 8px;
            }
            QFrame#tilePanel, QFrame#toggleTile, QFrame#exampleRow,
            QFrame#inlineToggle, QFrame#controlSection {
                background-color:rgba(7,11,21,0.72); border:1px solid rgba(85,99,128,0.24); border-radius:8px;
            }
            QPushButton {
                min-height:32px; padding:0 12px; border-radius:7px;
                border:1px solid transparent; font-size:12px; font-weight:700;
            }
            QPushButton[tone="primary"]  { color:#f6f7fb; background-color:#2563eb; border-color:rgba(113,170,255,0.36); }
            QPushButton[tone="primary"]:hover  { background-color:#3b82f6; }
            QPushButton[tone="primary"]:pressed{ background-color:#1d4ed8; }
            QPushButton[tone="secondary"]{ color:#eff3fb; background-color:rgba(28,37,58,0.76); border-color:rgba(123,137,166,0.3); }
            QPushButton[tone="secondary"]:hover{ background-color:rgba(28,43,70,0.98); }
            QPushButton[tone="danger"]   { color:#fee2e2; background-color:rgba(127,29,29,0.76); border-color:rgba(248,113,113,0.36); }
            QPushButton[tone="danger"]:hover   { background-color:rgba(153,27,27,0.95); }
            QPushButton[tone="warning"]  { color:#111827; background-color:#f59e0b; border-color:rgba(251,191,36,0.55); }
            QPushButton[tone="warning"]:hover  { background-color:#fbbf24; }
            QPushButton:checked {
                color:#f6f7fb; background-color:rgba(55,65,81,0.96); border-color:rgba(148,163,184,0.42);
            }
            QPushButton#logFilterBtn:checked {
                color:#c7d2fe; background-color:rgba(99,130,255,0.20); border-color:rgba(99,130,255,0.55);
            }
            QPushButton:disabled         { color:#677187; background-color:rgba(12,18,31,0.62); border-color:rgba(91,104,128,0.16); }
            QLineEdit, QComboBox, QDoubleSpinBox {
                min-height:32px; padding:0 10px;
                background-color:rgba(5,9,18,0.88); border:1px solid rgba(92,106,136,0.28);
                border-radius:7px; selection-background-color:#2563eb;
            }
            QTextEdit {
                padding:8px 10px; background-color:rgba(5,9,18,0.86);
                border:1px solid rgba(92,106,136,0.26); border-radius:7px;
                selection-background-color:#2563eb;
            }
            QLineEdit#publicUrlEdit { min-height:34px; font-size:12px; font-weight:600; color:#f6f7fb; }
            QTextEdit#eventLog { min-height:160px; }
            QTextEdit#eventLog, QTextEdit#codeBlock, QTextEdit#alertPayload { font-family:'Consolas'; font-size:12px; }
            QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color:rgba(88,166,255,0.78); }
            QLineEdit:disabled, QTextEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {
                color:#6f7a91; background-color:rgba(8,12,22,0.58); border-color:rgba(91,104,128,0.14);
            }
            QComboBox::drop-down { width:26px; border:none; }
            QCheckBox { spacing:8px; font-size:12px; font-weight:600; color:#eff3fb; }
            QCheckBox:disabled { color:#677187; }
            QCheckBox::indicator { width:32px; height:18px; border-radius:8px; background-color:rgba(9,14,26,0.96); border:1px solid rgba(85,99,128,0.40); margin-top: 1px; }
            QCheckBox::indicator:checked { background-color:#2563eb; border-color:rgba(37,99,235,0.80); }
            QTableWidget {
                background-color:rgba(5,9,18,0.82); alternate-background-color:rgba(14,21,34,0.72);
                border:1px solid rgba(92,106,136,0.22); border-radius:8px;
                gridline-color:rgba(92,106,136,0.12);
            }
            QTableWidget::item { padding:5px 8px; }
            QTableWidget::item:selected { background-color:rgba(37,99,235,0.22); }
            QHeaderView::section {
                background-color:rgba(12,18,31,0.96); color:#9aa8c1;
                padding:5px 8px; border:none;
                border-bottom:1px solid rgba(92,106,136,0.22);
                font-size:10px; font-weight:700;
            }
            QScrollBar:vertical { width:6px; background:transparent; }
            QScrollBar::handle:vertical { background:rgba(85,99,128,0.35); border-radius:3px; min-height:24px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
            QMenu { background-color:rgba(10,18,32,0.98); border:1px solid rgba(148,163,184,0.18); padding:6px; }
            QMenu::item { padding:8px 14px; border-radius:8px; }
            QMenu::item:selected { background-color:rgba(37,99,235,0.18); }
            """
        )

        container = QWidget()
        self.main_layout = QVBoxLayout(container)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

        self._build_topnav()           # top nav bar (adds to main_layout)
        self._build_dashboard_row()    # builds all control/account widgets
        self.integrations_card = self._build_integrations_section()

        # ── Body: sidebar | workspace ───────────────────
        body = QWidget()
        body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        sidebar = self._build_sidebar()
        workspace = self._build_workspace()

        body_layout.addWidget(sidebar)
        body_layout.addWidget(workspace, 1)

        self.main_layout.addWidget(body, 1)
        self._build_footer()           # footer bar (adds to main_layout)
        self.setCentralWidget(container)

    def _build_topnav(self):
        """Top navigation bar: compact app breadcrumb only."""
        nav = QFrame()
        nav.setObjectName("navBar")
        nav.setFixedHeight(TOP_BAR_HEIGHT)
        nav.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(nav)
        layout.setContentsMargins(SPACE_20, 0, SPACE_20, 0)
        layout.setSpacing(SPACE_12)

        # Sidebar Toggle & Logo
        self.sidebar_toggle_btn = QPushButton("☰")
        self.sidebar_toggle_btn.setObjectName("sideToggleBtn")
        self.sidebar_toggle_btn.setText("TB")
        self.sidebar_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.sidebar_toggle_btn.setFixedSize(36, 36)
        self.sidebar_toggle_btn.setToolTip("TradingBridge dashboard")
        self.sidebar_toggle_btn.setStyleSheet("background: rgba(37,99,235,0.14); border: 1px solid rgba(99,130,255,0.26); border-radius: 8px; font-size: 18px; color: #f6f7fb;")
        self.sidebar_toggle_btn.clicked.connect(self._toggle_sidebar)
        layout.addWidget(self.sidebar_toggle_btn)

        logo = QLabel("TradingView -> MT5 Rule Dashboard")
        logo.setObjectName("navLogo")
        layout.addWidget(logo)

        layout.addStretch(1)

        self.command_webhook_pill = self._create_status_pill("Webhook: Offline", "danger")
        self.command_mt5_pill = self._create_status_pill("MT5: Offline", "danger")
        self.command_broker_pill = self._create_status_pill("Broker: Offline", "danger")
        self.command_execution_pill = self._create_status_pill("Execution: BLOCKED", "danger")
        self.command_mode_pill = self._create_status_pill("Mode: Auto", "neutral")
        self.command_risk_pill = self._create_status_pill("Risk: Fixed", "neutral")
        self.command_last_signal_pill = self._create_status_pill("Last Signal: None", "neutral")

        for pill, width in (
            (self.command_webhook_pill, 190),
            (self.command_broker_pill, 170),
            (self.command_mode_pill, 132),
            (self.command_risk_pill, 210),
            (self.command_last_signal_pill, 240),
        ):
            pill.setMaximumWidth(width)
            pill.setMinimumWidth(min(width, 88))

        self.command_webhook_pill.setToolTip("TradingView webhook endpoint readiness.")
        self.command_broker_pill.setToolTip("MetaTrader 5 / broker connection state.")
        self.command_mt5_pill.setToolTip("MetaTrader 5 terminal connection state.")
        self.command_execution_pill.setToolTip("Overall execution state. BLOCKED means webhook trades cannot run.")
        self.command_mode_pill.setToolTip("Automation mode. Paused blocks webhook execution.")
        self.command_risk_pill.setToolTip("Current lot sizing mode and value.")
        self.command_last_signal_pill.setToolTip("Most recent signal recorded by the automation pipeline.")

        self.btn_connect = QPushButton("Connect MT5")
        self.btn_connect.setCursor(Qt.PointingHandCursor)
        self.btn_connect.setToolTip("Connect or disconnect the MetaTrader 5 terminal.")
        self.btn_connect.clicked.connect(self._toggle_connection)
        self._set_button_tone(self.btn_connect, "primary")

        self.pause_button = QPushButton("Pause Automation")
        self.pause_button.setCursor(Qt.PointingHandCursor)
        self.pause_button.setToolTip("Kill switch. Pausing blocks webhook trade execution.")
        self.pause_button.clicked.connect(self._toggle_pause_automation)
        self._set_button_tone(self.pause_button, "warning")
        self._set_action_button_width(self.btn_connect, self.pause_button)

        self.main_layout.addWidget(nav)

    def _build_sidebar(self) -> QFrame:
        """Left navigation sidebar with module groups."""
        sidebar = QFrame()
        self.sidebar_panel = sidebar
        sidebar.setObjectName("sideBar")
        sidebar.setFixedWidth(SIDE_RAIL_WIDTH)
        sidebar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(SPACE_12, SPACE_14, SPACE_12, SPACE_12)
        layout.setSpacing(SPACE_4)

        nav_sections = [
            ("MAIN",      [("■", "Dashboard", True), ("≡", "System Log", False), ("◈", "Positions", False)]),
            ("EXECUTION", [("⚙", "Controls", False), ("⟳", "Automation", False), ("◎", "Protection", False)]),
            ("SYSTEM",    [("⥁", "Integrations", False), ("≋", "Settings", False)]),
        ]
        self._sidebar_buttons: list[QPushButton] = []
        for section_title, items in nav_sections:
            for icon, label, active in items:
                btn = QPushButton(label[:2].upper())
                btn.setObjectName("sideNavItem")
                btn.setProperty("active", "true" if active else "false")
                btn.setToolTip(label)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setFixedSize(44, 38)
                btn.clicked.connect(lambda _=False, b=btn: self._on_sidebar_click(b))
                layout.addWidget(btn, 0, Qt.AlignHCenter)
                self._sidebar_buttons.append(btn)
            layout.addSpacing(SPACE_8)

        layout.addStretch(1)

        # Footer: version + status dot
        sep = QFrame()
        sep.setObjectName("panelSep")
        sep.setFixedHeight(1)
        layout.addWidget(sep)
        layout.addSpacing(SPACE_8)
        self.sidebar_footer_lbl = QLabel("v2.1")
        self.sidebar_footer_lbl.setObjectName("sideFooterText")
        self.sidebar_footer_lbl.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.sidebar_footer_lbl)
        self.sidebar_status_lbl = QLabel("● Disconnected")
        self.sidebar_status_lbl.setObjectName("sideFooterText")
        self.sidebar_status_lbl.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.sidebar_status_lbl)
        self._sidebar_footers = [sep, self.sidebar_footer_lbl, self.sidebar_status_lbl]
        return sidebar

    def _toggle_sidebar(self):
        pass

    def _on_sidebar_click(self, clicked_btn: QPushButton):
        """Highlight the clicked sidebar item; no page switching needed for single-view dashboard."""
        for btn in getattr(self, "_sidebar_buttons", []):
            btn.setProperty("active", "true" if btn is clicked_btn else "false")
            self._refresh_widget_style(btn)

    def _build_trading_status_card(self) -> QWidget:
        """Primary center card combining readiness, broker state, and MT5 actions."""
        card = StatusCard("Trading Status")
        self.trading_status_card = card
        card.setObjectName("tradingStatusCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        card.setMaximumHeight(236)
        card.body_layout.setSpacing(SPACE_8)

        summary_panel = QFrame()
        summary_panel.setObjectName("statusSummaryPanel")
        summary_layout = QGridLayout(summary_panel)
        summary_layout.setContentsMargins(SPACE_14, SPACE_12, SPACE_14, SPACE_12)
        summary_layout.setHorizontalSpacing(SPACE_16)
        summary_layout.setVerticalSpacing(SPACE_8)
        summary_layout.setColumnStretch(1, 1)
        summary_layout.setColumnStretch(3, 1)

        broker_label = QLabel("BROKER")
        broker_label.setObjectName("metricLabel")
        self.center_broker_value = QLabel("Offline")
        self.center_broker_value.setObjectName("metricValueStrong")

        mt5_label = QLabel("MT5")
        mt5_label.setObjectName("metricLabel")
        self.center_mt5_value = QLabel("Blocked")
        self.center_mt5_value.setObjectName("metricValueStrong")

        mode_label = QLabel("MODE")
        mode_label.setObjectName("metricLabel")
        self.center_mode_value = QLabel("Demo")
        self.center_mode_value.setObjectName("metricValue")

        execution_label = QLabel("EXECUTION")
        execution_label.setObjectName("metricLabel")
        self.center_execution_value = QLabel("Blocked")
        self.center_execution_value.setObjectName("metricValueStrong")

        self.stat_webhook_sub = QLabel("Endpoint offline")
        self.stat_webhook_sub.setObjectName("cardSubtitle")
        self.stat_webhook_sub.setWordWrap(True)
        self.stat_mt5_sub = QLabel("Broker disconnected")
        self.stat_mt5_sub.setObjectName("cardSubtitle")
        self.stat_mt5_sub.setWordWrap(True)
        self.stat_exec_sub = QLabel("Signals blocked")
        self.stat_exec_sub.setObjectName("cardSubtitle")
        self.stat_exec_sub.setWordWrap(True)
        self.stat_mode_hero = QLabel("AUTO")
        self.stat_mode_hero.setObjectName("statusHero")
        self.stat_mode_hero.setVisible(False)
        self.stat_mode_sub = QLabel("Automation enabled")
        self.stat_mode_sub.setObjectName("cardSubtitle")
        self.stat_mode_sub.setVisible(False)

        summary_layout.addWidget(broker_label, 0, 0)
        summary_layout.addWidget(self.center_broker_value, 0, 1)
        summary_layout.addWidget(mode_label, 0, 2)
        summary_layout.addWidget(self.center_mode_value, 0, 3)
        summary_layout.addWidget(mt5_label, 1, 0)
        summary_layout.addWidget(self.center_mt5_value, 1, 1)
        summary_layout.addWidget(execution_label, 1, 2)
        summary_layout.addWidget(self.center_execution_value, 1, 3)
        summary_layout.addWidget(self.stat_webhook_sub, 2, 0, 1, 2)
        summary_layout.addWidget(self.stat_exec_sub, 2, 2, 1, 2)
        card.body_layout.addWidget(summary_panel)

        self.next_action_label.setMinimumHeight(34)
        card.body_layout.addWidget(self.next_action_label)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(SPACE_8)
        action_row.addStretch(1)
        action_row.addWidget(self.btn_connect)
        action_row.addWidget(self.copy_button)
        card.body_layout.addLayout(action_row)
        return card

    def _build_workspace(self) -> QWidget:
        """Central workspace: title strip plus dense 3-column dashboard."""
        workspace = QWidget()
        workspace.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        shell_layout = QVBoxLayout(workspace)
        shell_layout.setContentsMargins(DASHBOARD_MARGIN, DASHBOARD_MARGIN, DASHBOARD_MARGIN, DASHBOARD_MARGIN)
        shell_layout.setSpacing(DASHBOARD_GAP)
        shell_layout.addWidget(self._build_workspace_header())

        self.positions_card = self._build_positions_card()
        self.account_secondary_card = self._build_account_snapshot_card("Account Snapshot", compact=True, prefix="secondary")

        board = QWidget()
        layout = QGridLayout(board)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(DASHBOARD_GAP)
        layout.setVerticalSpacing(DASHBOARD_GAP)
        layout.setColumnStretch(0, 28)
        layout.setColumnStretch(1, 40)
        layout.setColumnStretch(2, 32)
        layout.setColumnMinimumWidth(0, 300)
        layout.setColumnMinimumWidth(1, 480)
        layout.setColumnMinimumWidth(2, 340)

        left_col = QFrame()
        left_col.setObjectName("dashboardColumn")
        left_col.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        left_col_layout = QVBoxLayout(left_col)
        left_col_layout.setContentsMargins(0, 0, 0, 0)
        left_col_layout.setSpacing(DASHBOARD_GAP)

        left_col_layout.addWidget(self.control_card)
        left_col_layout.addWidget(self.positions_card)
        left_col_layout.addStretch(1)
        layout.addWidget(left_col, 0, 0)

        center_col = QFrame()
        center_col.setObjectName("dashboardColumn")
        center_col.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        center_col_layout = QVBoxLayout(center_col)
        center_col_layout.setContentsMargins(0, 0, 0, 0)
        center_col_layout.setSpacing(DASHBOARD_GAP)
        center_col_layout.addWidget(self._build_trading_status_card(), 0)
        center_col_layout.addWidget(self.account_card, 0)
        center_col_layout.addWidget(self._build_event_log(), 1)
        layout.addWidget(center_col, 0, 1)

        right_col = QFrame()
        right_col.setObjectName("dashboardColumn")
        right_col.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        right_col_layout = QVBoxLayout(right_col)
        right_col_layout.setContentsMargins(0, 0, 0, 0)
        right_col_layout.setSpacing(DASHBOARD_GAP)

        right_col_layout.addWidget(self.webhook_card)
        right_col_layout.addWidget(self.account_secondary_card)
        right_col_layout.addWidget(self.integrations_card, 1)
        layout.addWidget(right_col, 0, 2)

        shell_layout.addWidget(board, 1)
        return workspace

    def _build_footer(self):
        """Footer bar: version + connection state | webhook URL | clock."""
        footer = QFrame()
        footer.setObjectName("footerBar")
        footer.setFixedHeight(FOOTER_HEIGHT)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(SPACE_20, 0, SPACE_20, 0)
        layout.setSpacing(SPACE_12)

        self.footer_version_lbl = QLabel("TradingBridge v2.1")
        self.footer_version_lbl.setObjectName("footerText")
        layout.addWidget(self.footer_version_lbl)

        sep1 = QLabel("·")
        sep1.setObjectName("footerText")
        sep1.setText("|")
        layout.addWidget(sep1)

        self.footer_status_lbl = QLabel("Disconnected")
        self.footer_status_lbl.setObjectName("footerText")
        layout.addWidget(self.footer_status_lbl)

        layout.addStretch(1)

        self.footer_url_lbl = QLabel("Webhook endpoint offline")
        self.footer_url_lbl.setObjectName("footerUrl")
        self.footer_url_lbl.setAlignment(Qt.AlignCenter)
        self.footer_url_lbl.setMaximumWidth(760)
        self.footer_url_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.footer_url_lbl)

        layout.addStretch(1)

        self.footer_clock_lbl = QLabel("")
        self.footer_clock_lbl.setObjectName("footerText")
        self.footer_clock_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.footer_clock_lbl)

        self._footer_clock_timer = QTimer(self)
        self._footer_clock_timer.setInterval(30_000)
        self._footer_clock_timer.timeout.connect(self._tick_footer_clock)
        self._tick_footer_clock()
        self._footer_clock_timer.start()

        self.main_layout.addWidget(footer)

    def _tick_footer_clock(self):
        if hasattr(self, "footer_clock_lbl"):
            self.footer_clock_lbl.setText(datetime.now().strftime("%H:%M  %d/%m/%Y"))

    def _build_dashboard_row(self):
        """Initializes all component widgets but does not assemble them.
        The structural assembly is performed by _build_workspace and _build_right_panel.
        """
        def make_section(title: str, helper: str = "") -> tuple[QFrame, QVBoxLayout]:
            frame = QFrame()
            frame.setObjectName("controlSection")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(SPACE_12, SPACE_12, SPACE_12, SPACE_12)
            layout.setSpacing(SPACE_8)

            title_label = QLabel(title.upper())
            title_label.setObjectName("sectionTitle")
            layout.addWidget(title_label)

            if helper:
                helper_label = QLabel(helper)
                helper_label.setObjectName("cardHint")
                helper_label.setWordWrap(True)
                layout.addWidget(helper_label)

            return frame, layout

        # Rules checkboxes
        self.auto_reverse_check = QCheckBox("")
        self.auto_reverse_check.toggled.connect(
            lambda value: self._update_bool_config("execution.auto_reverse", bool(value), "Auto Reverse")
        )
        self.auto_sl_check = QCheckBox("")
        self.auto_sl_check.toggled.connect(
            lambda value: self._update_bool_config("stop_loss.enabled", bool(value), "Stop Loss")
        )
        self.auto_tp_check = QCheckBox("")
        self.auto_tp_check.toggled.connect(
            lambda value: self._update_bool_config("take_profit.enabled", bool(value), "Take Profit")
        )
        self.trailing_check = QCheckBox("")
        self.trailing_check.toggled.connect(self._on_trailing_toggle)

        # ── Execution Controls Card ───────────────────────────────────
        self.control_card = StatusCard("Execution Controls")
        self.control_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.control_card.setMaximumHeight(510)
        control_form = QVBoxLayout()
        control_form.setContentsMargins(0, 0, 0, 0)
        control_form.setSpacing(SPACE_4)

        self.control_state_label = QLabel("Connect MT5 to unlock controls.")
        self.control_state_label.setObjectName("actionFeedback")
        self.control_state_label.setWordWrap(True)
        control_form.addWidget(self.control_state_label)

        # Position Sizing Section
        position_section, position_layout = make_section("Lot Setup", "")
        position_layout.setSpacing(SPACE_4)
        lot_grid = QGridLayout()
        lot_grid.setContentsMargins(0, 0, 0, 0)
        lot_grid.setHorizontalSpacing(SPACE_12)
        lot_grid.setVerticalSpacing(SPACE_6)
        lot_grid.setColumnMinimumWidth(0, 96)

        lot_mode_label = QLabel("LOT MODE")
        lot_mode_label.setObjectName("metricLabel")
        self.lot_mode_combo = QComboBox()
        self.lot_mode_combo.addItem("Fixed", "fixed")
        self.lot_mode_combo.addItem("Risk %", "risk_percent")
        self.lot_mode_combo.addItem("Hybrid", "hybrid")
        self.lot_mode_combo.currentIndexChanged.connect(self._on_lot_mode_changed)
        self._set_compact_field(self.lot_mode_combo, MODE_FIELD_WIDTH)

        self.primary_lot_label = QLabel("FIXED LOT")
        self.primary_lot_label.setObjectName("metricLabel")

        self.fixed_lot_spin = QDoubleSpinBox()
        self.fixed_lot_spin.setDecimals(2)
        self.fixed_lot_spin.setRange(0.01, 100.0)
        self._set_compact_field(self.fixed_lot_spin, FIELD_WIDTH)
        self.fixed_lot_spin.valueChanged.connect(
            lambda value: self._update_numeric_config("execution.fixed_lot", float(value))
        )

        self.risk_percent_spin = QDoubleSpinBox()
        self.risk_percent_spin.setDecimals(2)
        self.risk_percent_spin.setRange(0.0, 100.0)
        self._set_compact_field(self.risk_percent_spin, FIELD_WIDTH)
        self.risk_percent_spin.valueChanged.connect(
            lambda value: self._update_numeric_config("execution.risk_percent", float(value))
        )

        self.hybrid_cap_spin = QDoubleSpinBox()
        self.hybrid_cap_spin.setDecimals(2)
        self.hybrid_cap_spin.setRange(0.01, 100.0)
        self._set_compact_field(self.hybrid_cap_spin, FIELD_WIDTH)
        self.hybrid_cap_spin.valueChanged.connect(
            lambda value: self._update_numeric_config("execution.hybrid_lot_cap", float(value))
        )

        self.lot_value_stack = QStackedWidget()
        self.lot_value_stack.setFixedHeight(CONTROL_HEIGHT)
        for widget in (self.fixed_lot_spin, self.risk_percent_spin):
            self.lot_value_stack.addWidget(widget)

        self.hybrid_cap_row = QWidget()
        hybrid_cap_layout = QHBoxLayout(self.hybrid_cap_row)
        hybrid_cap_layout.setContentsMargins(0, 0, 0, 0)
        hybrid_cap_layout.setSpacing(SPACE_12)
        hybrid_cap_label = QLabel("LOT CAP")
        hybrid_cap_label.setObjectName("metricLabel")
        hybrid_cap_label.setMinimumWidth(96)
        hybrid_cap_layout.addWidget(hybrid_cap_label)
        hybrid_cap_layout.addWidget(self.hybrid_cap_spin, 0, Qt.AlignLeft)
        hybrid_cap_layout.addStretch(1)

        lot_grid.addWidget(lot_mode_label, 0, 0)
        lot_grid.addWidget(self.lot_mode_combo, 0, 1, Qt.AlignLeft)
        lot_grid.addWidget(self.primary_lot_label, 1, 0)
        lot_grid.addWidget(self.lot_value_stack, 1, 1, Qt.AlignLeft)
        lot_grid.addWidget(self.hybrid_cap_row, 2, 0, 1, 2)
        position_layout.addLayout(lot_grid)
        control_form.addWidget(position_section)

        # Rules sections
        entry_section, entry_layout = make_section("Entry Rules", "Grouped controls for entry, exit, and protection.")
        entry_layout.addWidget(
            self._create_toggle_tile("Auto Reverse", "Flip position on opposite signal.", self.auto_reverse_check)
        )
        entry_layout.addWidget(
            self._create_toggle_tile("Auto Stop Loss", "Apply stop loss as soon as the trade opens.", self.auto_sl_check)
        )
        entry_layout.addWidget(
            self._create_toggle_tile("Auto Take Profit", "Apply take profit automatically on entry.", self.auto_tp_check)
        )
        control_form.addWidget(entry_section)

        protection_section, protection_layout = make_section("Protection", "Keep a trailing rule ready for live positions.")
        protection_layout.addWidget(
            self._create_toggle_tile("Trailing Protection", "Trail or break even once the trade moves in your favour.", self.trailing_check)
        )
        
        # Compact trailing config
        trailing_cfg_row = QWidget()
        trailing_cfg_layout = QHBoxLayout(trailing_cfg_row)
        trailing_cfg_layout.setContentsMargins(0, 0, 0, 0)
        trailing_cfg_layout.setSpacing(SPACE_8)
        
        self.trailing_mode_combo = QComboBox()
        self.trailing_mode_combo.addItem("Fixed", "fixed")
        self.trailing_mode_combo.addItem("BE -> Trail", "break_even_then_trail")
        self.trailing_mode_combo.currentIndexChanged.connect(self._on_trailing_mode_changed)
        self._set_compact_field(self.trailing_mode_combo, 110)
        
        self.trailing_pips_spin = QDoubleSpinBox()
        self.trailing_pips_spin.setRange(0.1, 500.0)
        self._set_compact_field(self.trailing_pips_spin, 70)
        self.trailing_pips_spin.valueChanged.connect(lambda v: self._update_numeric_trailing_pips(float(v)))
        
        trailing_cfg_layout.addWidget(self.trailing_mode_combo)
        trailing_cfg_layout.addWidget(self.trailing_pips_spin)
        trailing_cfg_layout.addStretch(1)
        protection_layout.addWidget(trailing_cfg_row)
        self.trailing_cfg_row = trailing_cfg_row
        control_form.addWidget(protection_section)

        self.apply_changes_button = QPushButton("Apply Changes")
        self.apply_changes_button.clicked.connect(self._apply_execution_changes)
        self._set_button_tone(self.apply_changes_button, "secondary")
        self.apply_changes_button.setFixedHeight(CONTROL_HEIGHT)
        control_form.addWidget(self.apply_changes_button, 0, Qt.AlignRight)
        self.control_card.body_layout.addLayout(control_form)

        # ── Automation Summary Card ───────────────────────────────────
        self.automation_card = StatusCard("Automation Summary")
        self.automation_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.automation_card.setMaximumHeight(210)
        self.automation_card.body_layout.setSpacing(SPACE_8)
        automation_grid = QGridLayout()
        automation_grid.setContentsMargins(0, 0, 0, 0)
        automation_grid.setHorizontalSpacing(SPACE_12)
        automation_grid.setVerticalSpacing(SPACE_8)
        self.automation_labels = {}
        automation_titles = ("Lot Mode", "Lot Size", "SL Mode", "TP Mode", "Reverse", "Trailing", "Safeguards", "Activity")
        for index, title in enumerate(automation_titles):
            row_index = index % 4
            column_offset = 0 if index < 4 else 2
            title_label = QLabel(title.upper())
            title_label.setObjectName("metricLabel")
            value_label = QLabel(EMPTY_VALUE)
            value_label.setObjectName("monoValue")
            value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value_label.setWordWrap(True)
            value_label.setMinimumWidth(0)
            value_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.automation_labels[title] = value_label
            automation_grid.addWidget(title_label, row_index, column_offset)
            automation_grid.addWidget(value_label, row_index, column_offset + 1)
        automation_grid.setColumnMinimumWidth(0, 78)
        automation_grid.setColumnMinimumWidth(2, 78)
        automation_grid.setColumnStretch(1, 1)
        automation_grid.setColumnStretch(3, 1)
        self.automation_card.body_layout.addLayout(automation_grid)
        self.automation_card.setVisible(False)

        # ── Account Snapshot Card ─────────────────────────────────────
        self.account_card = self._build_account_snapshot_card("Account Snapshot", compact=False, prefix="primary")

        # ── Endpoint Widgets (pills + inputs + actions) ────────────────
        self.status_webhook_pill = self._create_status_pill("Offline", "danger")
        self.status_mt5_pill = self._create_status_pill("Not Connected", "danger")
        self.status_execution_pill = self._create_status_pill("BLOCKED", "danger")
        self.next_action_label = QLabel("Next step: connect MT5 from the Trading Status card.")
        self.next_action_label.setObjectName("actionFeedback")
        self.next_action_label.setWordWrap(True)
        self.public_url_edit = QLineEdit("Webhook endpoint offline")
        self.public_url_edit.setObjectName("publicUrlEdit")
        self.public_url_edit.setReadOnly(True)
        self.test_webhook_button = QPushButton("Test Webhook")
        self.test_webhook_button.clicked.connect(self._test_webhook)
        self._set_button_tone(self.test_webhook_button, "secondary")
        self.copy_button = QPushButton("Copy URL")
        self.copy_button.clicked.connect(self._copy_webhook_url)
        self.copy_button.setEnabled(False)
        self._set_button_tone(self.copy_button, "secondary")
        self._set_action_button_width(self.test_webhook_button, self.copy_button)
        self.status_feedback_label = QLabel("Use Test Webhook to verify the current endpoint without placing a trade.")
        self.status_feedback_label.setObjectName("actionFeedback")
        self.status_feedback_label.setWordWrap(True)
        self.webhook_card = self._build_webhook_card()

    def _build_webhook_card(self):
        card = StatusCard("Trading Status")
        card.setObjectName("webhookEndpointCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card.setMaximumHeight(236)
        card.body_layout.setSpacing(SPACE_8)

        state_panel = QFrame()
        state_panel.setObjectName("statusListPanel")
        state_layout = QVBoxLayout(state_panel)
        state_layout.setContentsMargins(0, 0, 0, 0)
        state_layout.setSpacing(0)

        row, self.right_broker_value = self._build_status_list_row("Broker", "Offline")
        state_layout.addWidget(row)
        row, self.right_webhook_value = self._build_status_list_row("Webhook", "Offline")
        state_layout.addWidget(row)
        row, self.right_mt5_value = self._build_status_list_row("MT5 Terminal", "Not Connected")
        state_layout.addWidget(row)
        card.body_layout.addWidget(state_panel)

        self.webhook_card_webhook_pill = self._create_status_pill("Offline", "danger")
        self.webhook_card_mt5_pill = self._create_status_pill("Not Connected", "danger")
        self.webhook_card_execution_pill = self._create_status_pill("BLOCKED", "danger")

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(SPACE_8)
        actions_row.addWidget(self.status_execution_pill, 0, Qt.AlignLeft)
        actions_row.addStretch(1)
        actions_row.addWidget(self.test_webhook_button)
        card.body_layout.addLayout(actions_row)

        self.status_feedback_label.setMinimumHeight(34)
        card.body_layout.addWidget(self.status_feedback_label)
        return card

    def _build_positions_card(self):
        card = StatusCard("Open Positions")
        self.positions_card = card
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card.setMaximumHeight(310)
        card.body_layout.setSpacing(SPACE_8)

        summary_row = QHBoxLayout()
        summary_row.setContentsMargins(0, 0, 0, 0)
        summary_row.setSpacing(SPACE_8)

        self.pos_count_lbl = QLabel("No open positions")
        self.pos_count_lbl.setObjectName("metricValue")
        self.positions_state_pill = self._create_status_pill("Flat", "neutral")
        self.positions_view_button = QPushButton("View Positions")
        self.positions_view_button.clicked.connect(self._show_positions_detail)
        self._set_button_tone(self.positions_view_button, "secondary")
        summary_row.addWidget(self.pos_count_lbl)
        summary_row.addStretch(1)
        summary_row.addWidget(self.positions_state_pill, 0, Qt.AlignRight)
        summary_row.addWidget(self.positions_view_button, 0, Qt.AlignRight)
        card.body_layout.addLayout(summary_row)

        self.positions_empty_state = QLabel("No open positions\nStatus: Flat")
        self.positions_empty_state.setObjectName("emptyStatePanel")
        self.positions_empty_state.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.positions_empty_state.setWordWrap(True)
        card.body_layout.addWidget(self.positions_empty_state)

        self.positions_metrics_widget = QWidget()
        exposure_grid = QGridLayout()
        exposure_grid.setContentsMargins(0, 0, 0, 0)
        exposure_grid.setHorizontalSpacing(SPACE_12)
        exposure_grid.setVerticalSpacing(SPACE_8)
        exposure_grid.setColumnMinimumWidth(0, 92)
        exposure_grid.setColumnStretch(0, 0)
        exposure_grid.setColumnStretch(1, 1)

        self.pos_total_pnl_lbl = QLabel(EMPTY_VALUE)
        self.pos_total_pnl_lbl.setObjectName("metricValueStrong")
        self.pos_total_pnl_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pos_total_pnl_lbl.setMinimumWidth(0)
        self.pos_total_pnl_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.pos_exposure_lbl = QLabel("0.00 lots")
        self.pos_exposure_lbl.setObjectName("metricValue")
        self.pos_exposure_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pos_exposure_lbl.setMinimumWidth(0)
        self.pos_exposure_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.pos_latest_lbl = QLabel("Awaiting live positions")
        self.pos_latest_lbl.setObjectName("metricValue")
        self.pos_latest_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pos_latest_lbl.setWordWrap(True)
        self.pos_latest_lbl.setMinimumWidth(0)
        self.pos_latest_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        for row, (label_text, value_widget) in enumerate((
            ("FLOAT P/L", self.pos_total_pnl_lbl),
            ("EXPOSURE", self.pos_exposure_lbl),
            ("LATEST", self.pos_latest_lbl),
        )):
            label = QLabel(label_text)
            label.setObjectName("metricLabel")
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            exposure_grid.addWidget(label, row, 0)
            exposure_grid.addWidget(value_widget, row, 1)
        self.positions_metrics_widget.setLayout(exposure_grid)
        card.body_layout.addWidget(self.positions_metrics_widget)

        self.positions_table = QTableWidget(0, 7)
        self.positions_table.setHorizontalHeaderLabels(["Symbol", "Side", "Lot", "Entry", "SL / TP", "P/L", "Duration"])
        self.positions_table.verticalHeader().setVisible(False)
        self.positions_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.positions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.positions_table.setAlternatingRowColors(True)
        self.positions_table.setFocusPolicy(Qt.NoFocus)
        self.positions_table.setShowGrid(False)
        self.positions_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.positions_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = self.positions_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in range(1, 7):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        card.body_layout.addWidget(self.positions_table)
        self._set_positions_table_height(0)
        self.positions_metrics_widget.setVisible(False)
        self.positions_table.setVisible(False)
        self.positions_view_button.setVisible(False)
        return card

    def _set_positions_table_height(self, row_count: int):
        header_height = self.positions_table.horizontalHeader().height() or 28
        row_height = self.positions_table.verticalHeader().defaultSectionSize() or 24
        visible_rows = min(max(row_count, 1), INLINE_POSITION_ROWS)
        target_height = max(58, header_height + (row_height * visible_rows) + 8)
        self.positions_table.setMinimumHeight(target_height)
        self.positions_table.setMaximumHeight(target_height + 4)

    def _build_integrations_section(self):
        card = StatusCard("Event Log")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card.setMaximumHeight(308)
        card.body_layout.setSpacing(SPACE_8)

        self.symbol_mapping_edit = QTextEdit()
        self.symbol_mapping_edit.setVisible(False)
        self.symbol_mapping_edit.textChanged.connect(self._schedule_symbol_mapping_save)
        self.symbol_mapping_preview = QLabel("No symbol mappings configured.")
        self.symbol_mapping_preview.setObjectName("codePreview")
        self.symbol_mapping_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.symbol_mapping_preview.setWordWrap(False)
        self.symbol_mapping_preview.setFixedHeight(34)
        self.symbol_mapping_preview.setVisible(False)

        tools_row = QHBoxLayout()
        tools_row.setContentsMargins(0, 0, 0, 0)
        tools_row.setSpacing(SPACE_6)
        for label, tone in (("All", "info"), ("Warning", "warning"), ("Error", "danger")):
            chip = self._create_status_pill(label, tone)
            chip.setMaximumWidth(84)
            tools_row.addWidget(chip, 0, Qt.AlignLeft)
        tools_row.addStretch(1)

        guide_button = QPushButton("Guide")
        guide_button.setToolTip("View TradingView alert JSON examples.")
        guide_button.clicked.connect(self._show_alert_guide)
        self._set_button_tone(guide_button, "secondary")
        guide_button.setFixedHeight(CONTROL_HEIGHT)
        tools_row.addWidget(guide_button)

        edit_mapping_button = QPushButton("Mapping")
        edit_mapping_button.clicked.connect(self._show_mapping_editor)
        self._set_button_tone(edit_mapping_button, "secondary")
        edit_mapping_button.setFixedHeight(CONTROL_HEIGHT)
        tools_row.addWidget(edit_mapping_button)
        card.body_layout.addLayout(tools_row)

        self.alert_examples = {
            "Strategy": '{"passphrase":"CHANGE_ME","ticker":"{{ticker}}","strategy_order_action":"{{strategy.order.action}}","strategy_order_contracts":"{{strategy.order.contracts}}","strategy_market_position":"{{strategy.market_position}}"}',
            "Buy": '{"passphrase":"CHANGE_ME","ticker":"{{ticker}}","action":"buy","volume":0.10}',
            "Sell": '{"passphrase":"CHANGE_ME","ticker":"{{ticker}}","action":"sell","volume":0.10}',
            "Close": '{"passphrase":"CHANGE_ME","ticker":"{{ticker}}","action":"close"}',
        }
        selector_row = QHBoxLayout()
        selector_row.setContentsMargins(0, 0, 0, 0)
        selector_row.setSpacing(SPACE_6)
        self._alert_buttons = {}
        for key in ("Strategy", "Buy", "Sell", "Close"):
            button = QPushButton(key)
            button.setCheckable(True)
            button.setObjectName("logFilterBtn")
            button.clicked.connect(lambda checked=False, selected=key: self._select_alert_example(selected))
            selector_row.addWidget(button)
            self._alert_buttons[key] = button
        card.body_layout.addLayout(selector_row)

        self.alert_payload_view = QTextEdit()
        self.alert_payload_view.setObjectName("alertPayload")
        self.alert_payload_view.setReadOnly(True)
        self.alert_payload_view.setUndoRedoEnabled(False)
        self.alert_payload_view.setVisible(False)
        self.alert_payload_preview = QLabel("")
        self.alert_payload_preview.setObjectName("codePreview")
        self.alert_payload_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.alert_payload_preview.setWordWrap(True)
        self.alert_payload_preview.setFixedHeight(92)
        card.body_layout.addWidget(self.alert_payload_preview)

        alert_actions = QHBoxLayout()
        alert_actions.setContentsMargins(0, 0, 0, 0)
        alert_actions.setSpacing(SPACE_8)
        self.alert_copy_button = QPushButton("Copy JSON")
        self.alert_copy_button.clicked.connect(self._copy_alert_example)
        self._set_button_tone(self.alert_copy_button, "secondary")
        alert_actions.addWidget(self.alert_copy_button)
        self.alert_view_button = QPushButton("View JSON")
        self.alert_view_button.clicked.connect(self._show_alert_json_detail)
        self._set_button_tone(self.alert_view_button, "secondary")
        alert_actions.addWidget(self.alert_view_button)
        alert_actions.addStretch(1)
        card.body_layout.addLayout(alert_actions)

        self.integration_feedback_label = QLabel("Use these payloads in TradingView alerts. Copy JSON when you need the full payload.")
        self.integration_feedback_label.setObjectName("actionFeedback")
        self.integration_feedback_label.setWordWrap(True)
        card.body_layout.addWidget(self.integration_feedback_label)
        self._select_alert_example("Strategy")
        return card

    def _show_alert_guide(self):
        lines = ["Use these JSON payloads in TradingView alerts:", ""]
        for key in ("Strategy", "Buy", "Sell", "Close"):
            lines.append(f"{key.upper()} ALERT")
            lines.extend(textwrap.wrap(self.alert_examples[key], width=96))
            lines.append("")
        self._show_paged_text_dialog("Webhook Setup Guide", lines, 12, 900, 540)

    def _refresh_symbol_mapping_preview(self):
        text = self.symbol_mapping_edit.toPlainText().strip()
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        preview = "No symbol mappings configured." if not lines else " | ".join(lines[:2])
        if len(lines) > 2:
            preview += f" | +{len(lines) - 2} more"
        self.symbol_mapping_preview.setToolTip(text or "No symbol mappings configured.")
        self.symbol_mapping_preview.setText(
            self.symbol_mapping_preview.fontMetrics().elidedText(preview, Qt.TextElideMode.ElideRight, 520)
        )

    def _show_mapping_editor(self):
        dialog, layout = self._dialog_shell("Edit Symbol Mapping", 720, 410)
        lines = [line.strip() for line in self.symbol_mapping_edit.toPlainText().splitlines() if line.strip()]
        if not lines:
            lines = [""]
        while len(lines) % MAPPING_ROWS_PER_PAGE:
            lines.append("")
        page = {"index": 0}
        row_edits: list[QLineEdit] = []
        page_lbl = QLabel("")
        page_lbl.setObjectName("metricLabel")

        hint = QLabel("Use one mapping per row, for example CLOIL = CL-OIL. Leave a row blank to remove it.")
        hint.setObjectName("cardHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_8)
        grid.setVerticalSpacing(SPACE_8)
        for row in range(MAPPING_ROWS_PER_PAGE):
            label = QLabel(f"ROW {row + 1}")
            label.setObjectName("metricLabel")
            edit = QLineEdit()
            edit.setPlaceholderText("SYMBOL = BROKER_SYMBOL")
            row_edits.append(edit)
            grid.addWidget(label, row, 0)
            grid.addWidget(edit, row, 1)
        layout.addLayout(grid)

        actions = QHBoxLayout()
        prev_btn = QPushButton("Previous")
        next_btn = QPushButton("Next")
        add_btn = QPushButton("Add Row")
        save_btn = QPushButton("Save Mapping")
        close_btn = QPushButton("Cancel")
        for btn, tone in ((prev_btn, "secondary"), (next_btn, "secondary"), (add_btn, "secondary"), (save_btn, "primary"), (close_btn, "secondary")):
            self._set_button_tone(btn, tone)
        actions.addWidget(prev_btn)
        actions.addWidget(next_btn)
        actions.addWidget(add_btn)
        actions.addStretch(1)
        actions.addWidget(page_lbl)
        actions.addWidget(close_btn)
        actions.addWidget(save_btn)
        layout.addLayout(actions)

        def total_pages():
            return max(1, (len(lines) + MAPPING_ROWS_PER_PAGE - 1) // MAPPING_ROWS_PER_PAGE)

        def commit_page():
            start = page["index"] * MAPPING_ROWS_PER_PAGE
            for offset, edit in enumerate(row_edits):
                target = start + offset
                if target < len(lines):
                    lines[target] = edit.text().strip()

        def render():
            start = page["index"] * MAPPING_ROWS_PER_PAGE
            while start + MAPPING_ROWS_PER_PAGE > len(lines):
                lines.append("")
            for offset, edit in enumerate(row_edits):
                edit.setText(lines[start + offset])
            page_lbl.setText(f"Page {page['index'] + 1} of {total_pages()}")
            prev_btn.setEnabled(page["index"] > 0)
            next_btn.setEnabled(page["index"] + 1 < total_pages())

        def add_row():
            commit_page()
            lines.append("")
            while len(lines) % MAPPING_ROWS_PER_PAGE:
                lines.append("")
            page["index"] = total_pages() - 1
            render()

        def save():
            commit_page()
            cleaned = [line for line in lines if line.strip()]
            self.symbol_mapping_edit.setPlainText("\n".join(cleaned))
            self._flush_symbol_mapping_save()
            dialog.accept()

        prev_btn.clicked.connect(lambda: (commit_page(), page.__setitem__("index", max(0, page["index"] - 1)), render()))
        next_btn.clicked.connect(lambda: (commit_page(), page.__setitem__("index", min(total_pages() - 1, page["index"] + 1)), render()))
        add_btn.clicked.connect(add_row)
        close_btn.clicked.connect(dialog.reject)
        save_btn.clicked.connect(save)
        render()
        dialog.exec()

    def _show_alert_json_detail(self):
        payload = self.alert_payload_view.toPlainText()
        if not payload:
            self._set_feedback(self.integration_feedback_label, "No alert example is selected.", "warning")
            return
        wrapped = textwrap.wrap(payload, width=96) or [payload]
        dialog, layout = self._dialog_shell(f"{self._active_alert_key} Alert JSON", 860, 430)
        preview_lines = []
        for line in wrapped[:9]:
            label = self._plain_label(line, "logMessage")
            label.setMinimumHeight(24)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            preview_lines.append(label)
            layout.addWidget(label)
        if len(wrapped) > len(preview_lines):
            more = QLabel(f"+{len(wrapped) - len(preview_lines)} wrapped lines hidden. Copy JSON for the complete payload.")
            more.setObjectName("emptyState")
            layout.addWidget(more)
        actions = QHBoxLayout()
        copy_btn = QPushButton("Copy JSON")
        close_btn = QPushButton("Close")
        self._set_button_tone(copy_btn, "primary")
        self._set_button_tone(close_btn, "secondary")
        actions.addStretch(1)
        actions.addWidget(close_btn)
        actions.addWidget(copy_btn)
        layout.addLayout(actions)
        copy_btn.clicked.connect(lambda: (self._copy_alert_example(), dialog.accept()))
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()

    def _build_event_log(self):
        card = StatusCard("Event Log")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card.setMaximumHeight(610)
        
        segment_frame = QFrame()
        segment_frame.setStyleSheet("background-color: rgba(7, 11, 21, 0.72); border: 1px solid rgba(85,99,128,0.24); border-radius: 8px;")
        segment_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        segment_layout = QHBoxLayout(segment_frame)
        segment_layout.setContentsMargins(SPACE_4, SPACE_4, SPACE_4, SPACE_4)
        segment_layout.setSpacing(0)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        
        self._log_filter_buttons = {}
        self._log_filter_labels = {"ALL": "All", "INFO": "Info", "SUCCESS": "Success", "WARNING": "Warning", "ERROR": "Error"}
        for key, label_text in self._log_filter_labels.items():
            button = QPushButton(label_text)
            button.setObjectName("logFilterBtn")
            button.setCheckable(True)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False, selected=key: self._set_log_filter(selected))
            button.setStyleSheet("""
                QPushButton { background-color: transparent; border: none; border-radius: 6px; min-height: 26px; padding: 2px 10px; }
                QPushButton:checked { background-color: rgba(37,99,235,0.25); color: #f6f7fb; font-weight: 800; }
                QPushButton:hover:!checked { background-color: rgba(255,255,255,0.08); }
            """)
            self._log_filter_buttons[key] = button
            segment_layout.addWidget(button)
            
        header_row.addWidget(segment_frame, 1)
        self.view_log_button = QPushButton("View Log")
        self.view_log_button.clicked.connect(self._show_log_detail)
        self._set_button_tone(self.view_log_button, "secondary")
        header_row.addWidget(self.view_log_button)
        card.body_layout.addLayout(header_row)

        # Empty-state label: shown when the active filter matches zero entries
        self.text_log_empty = QLabel("No entries match the current filter.")
        self.text_log_empty.setObjectName("emptyState")
        self.text_log_empty.setAlignment(Qt.AlignCenter)
        self.text_log_empty.setVisible(False)
        card.body_layout.addWidget(self.text_log_empty)

        self.log_rows_widget = QWidget()
        self.log_rows_layout = QVBoxLayout(self.log_rows_widget)
        self.log_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.log_rows_layout.setSpacing(SPACE_6)
        self.log_rows = []
        for _ in range(INLINE_LOG_ROWS):
            row = QFrame()
            row.setObjectName("compactLogRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(SPACE_10, SPACE_4, SPACE_10, SPACE_4)
            row_layout.setSpacing(SPACE_8)
            ts_label = self._plain_label("", "logTimestamp")
            level_label = self._plain_label("", "logLevel")
            message_label = self._plain_label("", "logMessage")
            ts_label.setFixedWidth(64)
            level_label.setFixedWidth(66)
            message_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row_layout.addWidget(ts_label)
            row_layout.addWidget(level_label)
            row_layout.addWidget(message_label, 1)
            row.setMinimumHeight(34)
            row.setMaximumHeight(34)
            self.log_rows_layout.addWidget(row)
            self.log_rows.append((row, ts_label, level_label, message_label))
        card.body_layout.addWidget(self.log_rows_widget)

        self.log_more_label = QLabel("")
        self.log_more_label.setObjectName("emptyState")
        self.log_more_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        card.body_layout.addWidget(self.log_more_label)

        self.text_log = QTextEdit()
        self.text_log.setObjectName("eventLog")
        self.text_log.setReadOnly(True)
        self.text_log.setUndoRedoEnabled(False)
        self.text_log.setVisible(False)
        self.text_log.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text_log.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._set_log_filter("ALL")
        return card

    def _init_tray(self):
        self.tray_icon = QSystemTrayIcon(self)
        icon_path = resource_path("icon.ico")
        if os.path.exists(icon_path):
            self.tray_icon.setIcon(QIcon(icon_path))
        else:
            self.tray_icon.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon))

        menu = QMenu()
        show_action = QAction("Show", self)
        show_action.triggered.connect(self.showNormal)
        menu.addAction(show_action)

        hide_action = QAction("Hide", self)
        hide_action.triggered.connect(self.hide)
        menu.addAction(hide_action)

        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(self.close_app)
        menu.addAction(exit_action)

        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(self._tray_click)
        self.tray_icon.show()

    def _tray_click(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isHidden():
                self.showNormal()
                self.activateWindow()
            else:
                self.hide()

    def _select_alert_example(self, key: str):
        if key not in getattr(self, "alert_examples", {}):
            return
        self._active_alert_key = key
        for name, button in self._alert_buttons.items():
            button.setChecked(name == key)
        payload = self.alert_examples[key]
        self.alert_payload_view.setPlainText(payload)
        if hasattr(self, "alert_payload_preview"):
            wrapped = textwrap.wrap(payload, width=78)
            preview = "\n".join(wrapped[:2])
            if len(wrapped) > 2:
                preview += "\n..."
            self.alert_payload_preview.setToolTip(payload)
            self.alert_payload_preview.setText(preview)

    def _set_log_filter(self, level: str):
        self._log_filter = level
        labels = getattr(self, "_log_filter_labels", {"ALL": "All", "INFO": "Info", "SUCCESS": "Success", "WARNING": "Warning", "ERROR": "Error"})
        for key, button in self._log_filter_buttons.items():
            count = sum(1 for e in self._log_entries if key == "ALL" or e["level"] == key)
            base = labels.get(key, key.title())
            button.setText(f"{base} ({count})" if count else base)
            button.setChecked(key == level)
        self._render_event_log()

    def _update_log_filter_counts(self):
        """Refresh filter button counts without changing the active filter or rebuilding the log."""
        if not hasattr(self, "_log_filter_buttons"):
            return
        labels = getattr(self, "_log_filter_labels", {"ALL": "All", "INFO": "Info", "SUCCESS": "Success", "WARNING": "Warning", "ERROR": "Error"})
        for key, button in self._log_filter_buttons.items():
            count = sum(1 for e in self._log_entries if key == "ALL" or e["level"] == key)
            base = labels.get(key, key.title())
            button.setText(f"{base} ({count})" if count else base)

    def _format_log_entry(self, entry: dict) -> str:
        """Render a single log entry as an HTML block. Used by both incremental append and full rebuild."""
        color_by_level = {
            "SUCCESS": "#94f2b7",
            "ERROR": "#ffb4b4",
            "WARNING": "#f8d878",
            "INFO": "#cbd5e1",
        }
        level = html.escape(entry["level"])
        ts = html.escape(entry["timestamp"])
        # Prefix date if the entry is from a previous day (long or cross-midnight sessions)
        entry_date = entry.get("date", "")
        today = datetime.now().strftime("%Y-%m-%d")
        timestamp = f"{entry_date} {ts}" if entry_date and entry_date != today else ts
        message = html.escape(entry["message"]).replace("\n", "<br/>")
        color = color_by_level.get(entry["level"], "#cbd5e1")
        return (
            "<div style=\"font-family:'Consolas'; font-size:12px; line-height:1.55; "
            "border-bottom:1px solid rgba(92,106,136,0.12); padding:3px 0;\">"
            f"<span style=\"color:#8ea0bc;\">{timestamp}</span>&nbsp;&nbsp;"
            f"<span style=\"color:{color}; font-weight:700; display:inline-block; min-width:72px;\">{level}</span>"
            f"<span style=\"color:#e2e8f0;\">{message}</span></div>"
        )

    def _log_level_tone(self, level: str) -> str:
        return {
            "SUCCESS": "success",
            "ERROR": "danger",
            "WARNING": "warning",
            "INFO": "info",
        }.get(str(level or "INFO").upper(), "info")

    def _format_log_detail_line(self, entry: dict) -> str:
        entry_date = entry.get("date", "")
        ts = entry.get("timestamp", "")
        timestamp = f"{entry_date} {ts}".strip()
        return f"{timestamp:<19} {str(entry.get('level', '')).upper():<8} {entry.get('message', '')}"

    def _show_log_detail(self):
        visible = [
            entry
            for entry in self._log_entries
            if self._log_filter == "ALL" or entry["level"] == self._log_filter
        ]
        lines = [self._format_log_detail_line(entry) for entry in visible[-200:]]
        if not lines:
            lines = ["No log entries for the current filter."]
        self._show_paged_text_dialog("System Log", lines, DETAIL_LOG_ROWS, 900, 540)

    def _render_event_log(self):
        """Full rebuild of the log widget. Called only on filter changes."""
        if not hasattr(self, "text_log"):
            return
        visible = [
            entry
            for entry in self._log_entries
            if self._log_filter == "ALL" or entry["level"] == self._log_filter
        ]
        is_empty = len(visible) == 0
        if hasattr(self, "text_log_empty"):
            empty_msg = "No entries yet." if not self._log_entries else f"No {self._log_filter.title()} entries recorded."
            self.text_log_empty.setText(empty_msg)
            self.text_log_empty.setVisible(is_empty)
        if hasattr(self, "log_rows_widget"):
            self.log_rows_widget.setVisible(not is_empty)
            dashboard_entries = visible[-INLINE_LOG_ROWS:]
            for index, (row, ts_label, level_label, message_label) in enumerate(self.log_rows):
                if index < len(dashboard_entries):
                    entry = dashboard_entries[index]
                    ts_label.setText(entry["timestamp"])
                    level_label.setText(entry["level"])
                    level_label.setProperty("tone", self._log_level_tone(entry["level"]))
                    self._refresh_widget_style(level_label)
                    message_text = str(entry["message"] or "").replace("\n", " ")
                    message_label.setToolTip(message_text)
                    message_label.setText(self._truncate_for_label(message_label, message_text, 480))
                    row.setVisible(True)
                else:
                    row.setVisible(False)
            hidden_count = max(0, len(visible) - INLINE_LOG_ROWS)
            self.log_more_label.setText(f"{hidden_count} older entries hidden. Use View Log." if hidden_count else "")
            self.log_more_label.setVisible(hidden_count > 0)
        self.text_log.setHtml("".join(self._format_log_entry(e) for e in visible[-500:]) if visible else "")

    def _execution_state(self) -> tuple[str, str, str]:
        if self._automation_paused:
            return "BLOCKED", "danger", "Automation is paused. Webhook execution is blocked until resumed."
        if not self._is_mt5_connected:
            return "BLOCKED", "danger", "MT5 is not connected. Connect MT5 before live execution can run."
        if not self._is_webhook_live:
            return "BLOCKED", "danger", "Webhook endpoint is offline. Signals cannot reach the bridge."
        if self._open_position_count:
            return "LIVE", "success", "Live execution is available and open positions are being monitored."
        return "READY", "success", "Ready for TradingView signals. No open positions are currently active."

    def _next_action_text(self) -> tuple[str, str]:
        if self._automation_paused:
            return "Automation is paused — webhook execution is blocked until you resume.", "warning"
        if self._mt5_pending_action == "connect":
            return "Connecting to MT5, please wait\u2026", "info"
        if self._mt5_pending_action == "disconnect":
            return "Disconnecting from MT5\u2026", "info"
        if not self._is_mt5_connected:
            return "Next step: connect MT5 from the Trading Status card.", "danger"
        if not self._is_webhook_live:
            return "Next step: waiting for the webhook endpoint to come online.", "warning"
        if self._open_position_count:
            return "Live \u2014 positions are open. Pause Automation acts as emergency kill switch.", "success"
        return "Ready \u2014 waiting for TradingView signals. No positions are currently open.", "success"

    def _risk_summary_text(self) -> str:
        if not hasattr(self, "lot_mode_combo"):
            return "Risk: Fixed"
        lot_mode = self._format_mode_name(self.lot_mode_combo.currentData())
        if self.lot_mode_combo.currentData() == "fixed":
            return f"Risk: {lot_mode} ({self.fixed_lot_spin.value():.2f})"
        if self.lot_mode_combo.currentData() == "hybrid":
            return f"Risk: {lot_mode} ({self.risk_percent_spin.value():.2f}% cap {self.hybrid_cap_spin.value():.2f})"
        return f"Risk: {lot_mode} ({self.risk_percent_spin.value():.2f}%)"

    def _refresh_status_surfaces(self):
        execution, execution_tone, execution_detail = self._execution_state()
        webhook_tone = "success" if self._is_webhook_live else "danger"
        mt5_tone = "success" if self._is_mt5_connected else "danger"
        mode_text = "Mode: Paused" if self._automation_paused else ("Mode: Live" if self._is_mt5_connected else "Mode: Demo")
        mode_tone = "warning" if self._automation_paused else ("success" if self._is_mt5_connected else "neutral")
        next_action, next_action_tone = self._next_action_text()
        last_signal_text = self._last_signal_text if self._last_signal_text and self._last_signal_text != EMPTY_VALUE else "None"

        if hasattr(self, "command_webhook_pill"):
            self._set_pill_state(self.command_webhook_pill, f"Webhook: {'Live' if self._is_webhook_live else 'Offline'}", webhook_tone)
            self._set_pill_state(self.command_mt5_pill, "MT5: On" if self._is_mt5_connected else "MT5: Off", mt5_tone)
            self._set_pill_state(self.command_broker_pill, f"Broker: {'Live' if self._is_mt5_connected else 'Offline'}", mt5_tone)
            self._set_pill_state(self.command_execution_pill, execution, execution_tone)
            self._set_pill_state(self.command_mode_pill, mode_text, mode_tone)
            self._set_pill_state(self.command_risk_pill, self._risk_summary_text(), "neutral")
            self._set_pill_state(self.command_last_signal_pill, f"Last Signal: {last_signal_text}", "neutral")

        if hasattr(self, "stat_webhook_sub"):
            self.stat_webhook_sub.setText(
                "Endpoint is live and ready for TradingView alerts."
                if self._is_webhook_live
                else "Endpoint offline. Start the webhook tunnel to receive signals."
            )
        if hasattr(self, "stat_mt5_sub"):
            self.stat_mt5_sub.setText(
                "Broker connected and ready for execution."
                if self._is_mt5_connected
                else "Broker disconnected. Connect MT5 to clear the blocked state."
            )
        if hasattr(self, "stat_exec_sub"):
            self.stat_exec_sub.setText(execution_detail)
        if hasattr(self, "stat_mode_hero"):
            self.stat_mode_hero.setText("PAUSED" if self._automation_paused else "AUTO")
            self._set_label_tone(self.stat_mode_hero, "warning" if self._automation_paused else "success")
            self.stat_mode_sub.setText("System paused" if self._automation_paused else "Automation enabled")
        if hasattr(self, "center_broker_value"):
            self.center_broker_value.setText("Live" if self._is_mt5_connected else "Offline")
            self.center_mt5_value.setText("Blocked" if not self._is_mt5_connected else ("Live" if self._open_position_count else "Ready"))
            self.center_mode_value.setText("PAUSED" if self._automation_paused else ("LIVE" if self._is_mt5_connected else "DEMO"))
            self.center_execution_value.setText(execution)
            self._set_label_tone(self.center_broker_value, mt5_tone)
            self._set_label_tone(self.center_mt5_value, execution_tone if not self._is_mt5_connected else "success")
            self._set_label_tone(self.center_mode_value, mode_tone)
            self._set_label_tone(self.center_execution_value, execution_tone)
        if hasattr(self, "right_broker_value"):
            self.right_broker_value.setText("Live" if self._is_mt5_connected else "Offline")
            self.right_webhook_value.setText("Live" if self._is_webhook_live else "Offline")
            self.right_mt5_value.setText("Connected" if self._is_mt5_connected else "Not Connected")
            self._set_label_tone(self.right_broker_value, mt5_tone)
            self._set_label_tone(self.right_webhook_value, webhook_tone)
            self._set_label_tone(self.right_mt5_value, mt5_tone)

        # Update Sidebar & Footer
        if hasattr(self, "sidebar_status_lbl"):
            self.sidebar_status_lbl.setText("● Connected" if self._is_mt5_connected else "○ Disconnected")
            self.sidebar_status_lbl.setText("MT5 ON" if self._is_mt5_connected else "MT5 OFF")
            self._set_label_tone(self.sidebar_status_lbl, "success" if self._is_mt5_connected else "muted")
        
        if hasattr(self, "footer_status_lbl"):
            self.footer_status_lbl.setText("MT5: Connected" if self._is_mt5_connected else "MT5: Disconnected")
            self._set_label_tone(self.footer_status_lbl, "success" if self._is_mt5_connected else "danger")
        
        if hasattr(self, "footer_url_lbl"):
            url = self.public_url_edit.text() if hasattr(self, "public_url_edit") else "Offline"
            self._set_footer_url_text(url)

        if hasattr(self, "status_webhook_pill"):
            self._set_pill_state(self.status_webhook_pill, "Live" if self._is_webhook_live else "Offline", webhook_tone)
            self._set_pill_state(self.status_mt5_pill, "Connected" if self._is_mt5_connected else "Not Connected", mt5_tone)
            self._set_pill_state(self.status_execution_pill, f"Execution: {execution}", execution_tone)
            if hasattr(self, "webhook_card_webhook_pill"):
                self._set_pill_state(self.webhook_card_webhook_pill, "Live" if self._is_webhook_live else "Offline", webhook_tone)
                self._set_pill_state(self.webhook_card_mt5_pill, "Connected" if self._is_mt5_connected else "Not Connected", mt5_tone)
                self._set_pill_state(self.webhook_card_execution_pill, execution, execution_tone)
            self._set_feedback(self.next_action_label, next_action, next_action_tone)
            if hasattr(self, "status_feedback_label") and not self._mt5_pending_action and not self._webhook_test_running:
                self._set_feedback(
                    self.status_feedback_label,
                    execution_detail if execution == "BLOCKED" else "Use Test Webhook to verify the endpoint without placing a trade.",
                    execution_tone if execution == "BLOCKED" else "info",
                )

        # Update Connection Button
        if self._mt5_pending_action == "connect":
            connect_text = "Connecting..."
            connect_tone = "secondary"
            connect_enabled = False
        elif self._mt5_pending_action == "disconnect":
            connect_text = "Disconnecting..."
            connect_tone = "secondary"
            connect_enabled = False
        else:
            connect_text = "Disconnect MT5" if self._is_mt5_connected else "Connect MT5"
            connect_tone = "danger" if self._is_mt5_connected else "primary"
            connect_enabled = True
        
        if hasattr(self, "btn_connect"):
            self.btn_connect.setText(connect_text)
            self.btn_connect.setEnabled(connect_enabled)
            self._set_button_tone(self.btn_connect, connect_tone)

        # Update Pause Button
        if hasattr(self, "pause_button"):
            self.pause_button.setText("Resume Automation" if self._automation_paused else "Pause Automation")
            self._set_button_tone(self.pause_button, "danger" if self._automation_paused else "warning")
            self.pause_button.setEnabled(bool(self._is_mt5_connected) or bool(self._automation_paused))
        
        if hasattr(self, "copy_button"):
            self.copy_button.setEnabled(self._is_webhook_live)
        if hasattr(self, "test_webhook_button"):
            self.test_webhook_button.setEnabled(not self._webhook_test_running)
        
        self._update_control_availability()
        self._set_refresh_interval_for_state()

    def _set_refresh_interval_for_state(self):
        if not hasattr(self, "_refresh_timer"):
            return
        desired = REFRESH_CONNECTED_MS if self._is_mt5_connected or self._mt5_pending_action else REFRESH_DISCONNECTED_MS
        if self._refresh_timer.interval() != desired:
            self._refresh_timer.setInterval(desired)

    def _update_control_availability(self):
        if not hasattr(self, "lot_mode_combo"):
            return
        enabled = bool(self._is_mt5_connected)
        controls = (
            self.lot_mode_combo,
            self.fixed_lot_spin,
            self.risk_percent_spin,
            self.hybrid_cap_spin,
            self.auto_reverse_check,
            self.auto_sl_check,
            self.auto_tp_check,
            self.trailing_check,
            self.apply_changes_button,
        )
        for control in controls:
            control.setEnabled(enabled)
        # Trailing sub-controls are additionally gated by whether trailing itself is on
        trailing_on = enabled and self.trailing_check.isChecked()
        for sub in (self.trailing_mode_combo, self.trailing_pips_spin):
            sub.setEnabled(trailing_on)
        # Only update the state label when the connection state itself changes;
        # numeric spin changes use the debounced _flush_control_feedback path.
        if enabled:
            if self._automation_paused:
                self._set_feedback(
                    self.control_state_label,
                    "Automation is paused. Adjust controls safely, then resume from the top bar.",
                    "warning",
                )
            else:
                self._set_feedback(
                    self.control_state_label,
                    "Controls are active. Changes save immediately; Apply Changes refreshes the summary.",
                    "success",
                )
        else:
            self._set_feedback(
                self.control_state_label,
                "Controls locked \u2014 connect MT5 before changing live execution rules.",
                "danger",
            )

    def _flush_control_feedback(self):
        """Deferred write of feedback after rapid numeric spin changes settle."""
        if self._control_feedback_pending and hasattr(self, "control_state_label"):
            msg, tone = self._control_feedback_pending
            self._set_feedback(self.control_state_label, msg, tone)
            self._control_feedback_pending = None

    def _on_trailing_toggle(self, value: bool):
        """Save trailing enabled/disabled and sync sub-control availability."""
        self._update_bool_config("trailing.enabled", bool(value), "Trailing Stop")
        # Enable sub-controls only when trailing is on AND MT5 is connected
        trailing_on = bool(value) and bool(self._is_mt5_connected)
        if hasattr(self, "trailing_mode_combo"):
            self.trailing_mode_combo.setEnabled(trailing_on)
        if hasattr(self, "trailing_pips_spin"):
            self.trailing_pips_spin.setEnabled(trailing_on)

    def _on_trailing_mode_changed(self):
        """Persist the selected trailing mode to config."""
        if not hasattr(self, "trailing_mode_combo"):
            return
        mode = self.trailing_mode_combo.currentData() or "fixed"
        config.update_config_path("trailing.mode", mode)
        # Update the pips-spin tooltip to match the selected mode
        if mode == "fixed":
            tip = "Pip distance the price must move before the SL follows."
        elif mode == "break_even_then_trail":
            tip = "Pips in profit that must be reached to activate break-even SL."
        else:
            tip = "Pip distance required to trigger the first SL step increment."
        self.trailing_pips_spin.setToolTip(tip)
        self.append_log("INFO", f"Trailing mode changed to: {mode.replace('_', ' ').title()}")
        self._refresh_status_surfaces()

    def _update_numeric_trailing_pips(self, value: float):
        """Save the trailing pip value to the config key that matches the current mode."""
        if not hasattr(self, "trailing_mode_combo"):
            return
        mode = self.trailing_mode_combo.currentData() or "fixed"
        path = {
            "fixed": "trailing.fixed_pips",
            "break_even_then_trail": "trailing.break_even_trigger_pips",
            "step": "trailing.step_trigger_pips",
        }.get(mode, "trailing.fixed_pips")
        self._update_numeric_config(path, value)

    def _toggle_pause_automation(self):
        self._automation_paused = not self._automation_paused
        config.update_config_path("automation.paused", self._automation_paused)
        self.append_log(
            "WARNING" if self._automation_paused else "INFO",
            "Automation paused. Webhook execution is blocked." if self._automation_paused else "Automation resumed.",
        )
        if hasattr(self, "status_feedback_label"):
            self._set_feedback(
                self.status_feedback_label,
                "Automation paused. Incoming webhook trades will be ignored."
                if self._automation_paused
                else "Automation resumed. Webhook trades can execute when all readiness checks pass.",
                "warning" if self._automation_paused else "success",
            )
        self._refresh_status_surfaces()

    def _apply_execution_changes(self):
        if not self._is_mt5_connected:
            self.append_log("WARNING", "Execution controls are locked until MT5 is connected.")
            self._set_feedback(self.control_state_label, "Connect MT5 before applying execution changes.", "danger")
            return
        # Refresh the Automation Summary only — do NOT call _load_config_to_ui which
        # would silently reset every widget the user may have just edited.
        self._update_automation_ui(self._latest_automation)
        self.append_log("SUCCESS", "Execution control settings applied.")
        self._set_feedback(self.control_state_label, "Settings applied \u2014 Automation Summary refreshed.", "success")
        self.apply_changes_button.setText("Applied \u2713")
        self.apply_changes_button.setEnabled(False)
        QTimer.singleShot(1500, self._restore_apply_button)

    def _restore_apply_button(self):
        if not hasattr(self, "apply_changes_button"):
            return
        self.apply_changes_button.setText("Apply Changes")
        self.apply_changes_button.setEnabled(bool(self._is_mt5_connected))

    def _test_webhook(self):
        if self._webhook_test_running:
            return
        endpoint = self.public_url_edit.text().strip()
        if endpoint and endpoint.startswith("http"):
            base_url = endpoint.removesuffix("/webhook/").removesuffix("/webhook").rstrip("/")
        else:
            base_url = "http://127.0.0.1:8000"
        self._webhook_test_running = True
        self.test_webhook_button.setEnabled(False)
        self.test_webhook_button.setText("Testing...")
        self._set_feedback(self.status_feedback_label, f"Testing webhook health at {base_url}...", "info")
        self.append_log("INFO", f"Testing webhook health: {base_url}")

        def worker():
            try:
                response = requests.get(base_url, timeout=3)
                if response.status_code == 200:
                    self.bridge.webhook_test_signal.emit("SUCCESS", f"Webhook health check passed: {base_url}")
                else:
                    self.bridge.webhook_test_signal.emit(
                        "WARNING",
                        f"Webhook health check returned HTTP {response.status_code}: {base_url}",
                    )
            except Exception as exc:
                self.bridge.webhook_test_signal.emit("ERROR", f"Webhook health check failed: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    @Slot(str, str)
    def _finish_webhook_test(self, level: str, message: str):
        self._webhook_test_running = False
        if hasattr(self, "test_webhook_button"):
            self.test_webhook_button.setText("Test Webhook")
            self.test_webhook_button.setEnabled(True)
        if hasattr(self, "status_feedback_label"):
            tone = {
                "SUCCESS": "success",
                "WARNING": "warning",
                "ERROR": "danger",
            }.get(str(level).upper(), "info")
            self._set_feedback(self.status_feedback_label, message, tone)
        self.append_log(level, message)

    def _prompt_auth(self):
        current_token = config.get_config_value("integrations.ngrok_authtoken", "")
        text, ok = QInputDialog.getText(
            self,
            "Ngrok Authtoken",
            "Enter your ngrok authtoken to use a stable endpoint:",
            QLineEdit.EchoMode.Password,
            current_token,
        )
        if ok:
            config.update_config_path("integrations.ngrok_authtoken", text)
            self.ngrok_mgr.authtoken = text
            self._set_feedback(self.integration_feedback_label, "ngrok authtoken saved. Restarting webhook tunnel...", "info")
            self.append_log("INFO", "ngrok authtoken updated. Restarting tunnel.")
            self.ngrok_mgr.stop()
            self.ngrok_mgr.start()

    def _load_config_to_ui(self):
        cfg = config.load_config()
        execution = cfg["execution"]
        stop_loss = cfg["stop_loss"]
        take_profit = cfg["take_profit"]
        trailing = cfg["trailing"]
        integrations = cfg["integrations"]
        automation = cfg["automation"]

        blockers = [
            QSignalBlocker(widget)
            for widget in (
                self.lot_mode_combo,
                self.fixed_lot_spin,
                self.risk_percent_spin,
                self.hybrid_cap_spin,
                self.auto_reverse_check,
                self.auto_sl_check,
                self.auto_tp_check,
                self.trailing_check,
                self.trailing_mode_combo,
                self.trailing_pips_spin,
                self.symbol_mapping_edit,
            )
        ]
        try:
            self._set_combo_data(self.lot_mode_combo, execution.get("lot_mode", "fixed"))
            self.fixed_lot_spin.setValue(execution.get("fixed_lot", 0.01))
            self.risk_percent_spin.setValue(execution.get("risk_percent", 1.0))
            self.hybrid_cap_spin.setValue(execution.get("hybrid_lot_cap", 0.03))
            self.auto_reverse_check.setChecked(execution.get("auto_reverse", True))

            self.auto_sl_check.setChecked(stop_loss.get("enabled", True))
            self.auto_tp_check.setChecked(take_profit.get("enabled", True))
            self.trailing_check.setChecked(trailing.get("enabled", True))

            # Trailing sub-controls
            trailing_mode = trailing.get("mode", "fixed")
            self._set_combo_data(self.trailing_mode_combo, trailing_mode)
            # Pip value is mode-specific
            pip_key_map = {
                "fixed": "fixed_pips",
                "break_even_then_trail": "break_even_trigger_pips",
                "step": "step_trigger_pips",
            }
            pip_key = pip_key_map.get(trailing_mode, "fixed_pips")
            self.trailing_pips_spin.setValue(float(trailing.get(pip_key, 10.0) or 10.0))

            self._last_symbol_mapping_text = integrations.get("symbol_mapping_text", "")
            self.symbol_mapping_edit.setPlainText(self._last_symbol_mapping_text)
        finally:
            del blockers
        self._refresh_symbol_mapping_preview()
        # Re-apply sub-control enable state after loading (trailing may be off)
        trailing_on = trailing.get("enabled", True)
        self.trailing_mode_combo.setEnabled(trailing_on)
        self.trailing_pips_spin.setEnabled(trailing_on)

        self._automation_paused = bool(automation.get("paused", False))
        self.ngrok_mgr.authtoken = integrations.get("ngrok_authtoken", "")
        self._max_log_entries = int(cfg.get("logging", {}).get("max_events", 500) or 500)
        self.text_log.document().setMaximumBlockCount(int(cfg.get("logging", {}).get("max_events", 500) or 500))

        self._sync_main_controls()
        self._refresh_status_surfaces()

    def _set_combo_data(self, combo: QComboBox, value: str):
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _sync_main_controls(self):
        lot_mode = self.lot_mode_combo.currentData()
        if lot_mode == "fixed":
            self.primary_lot_label.setText("FIXED LOT")
            self.lot_value_stack.setCurrentIndex(0)
            self.hybrid_cap_row.setVisible(False)
        else:
            self.primary_lot_label.setText("RISK %")
            self.lot_value_stack.setCurrentIndex(1)
            self.hybrid_cap_row.setVisible(lot_mode == "hybrid")
        self._refresh_status_surfaces()

    def _update_numeric_config(self, path: str, value: float):
        config.update_config_path(path, value)
        self._refresh_status_surfaces()
        if self._is_mt5_connected and hasattr(self, "_control_feedback_timer"):
            # Debounce: don't flicker the label on every keypress — fire after typing settles
            self._control_feedback_pending = (
                "Setting saved. Review the Automation Summary before resuming live execution.",
                "info",
            )
            self._control_feedback_timer.start()

    def _update_bool_config(self, path: str, value: bool, label: str):
        config.update_config_path(path, value)
        state = "enabled" if value else "disabled"
        self._refresh_status_surfaces()
        self._set_feedback(self.control_state_label, f"{label} {state}.", "success" if value else "warning")
        self.append_log("INFO", f"{label} {state}.")

    def _on_lot_mode_changed(self):
        config.update_config_path("execution.lot_mode", self.lot_mode_combo.currentData())
        self._sync_main_controls()
        if hasattr(self, "control_state_label") and self._is_mt5_connected:
            self._set_feedback(self.control_state_label, f"Lot Mode saved: {self.lot_mode_combo.currentText()}.", "info")

    def _toggle_connection(self):
        if self._mt5_pending_action:
            return
        if self._is_mt5_connected:
            self._mt5_pending_action = "disconnect"
            self._set_feedback(self.status_feedback_label, "Disconnecting MT5...", "info")
            self.append_log("INFO", "MT5 disconnect requested.")
            self.mt5_mgr.disconnect()
        else:
            self._mt5_pending_action = "connect"
            self._set_feedback(self.status_feedback_label, "Connecting MT5...", "info")
            self.append_log("INFO", "MT5 connection requested.")
            self.mt5_mgr.connect()
        self._refresh_status_surfaces()
        QTimer.singleShot(CONNECTION_PENDING_TIMEOUT_MS, self._expire_connection_pending)

    def _expire_connection_pending(self):
        if not self._mt5_pending_action:
            return
        action = self._mt5_pending_action
        self._mt5_pending_action = ""
        self._set_feedback(self.status_feedback_label, f"MT5 {action} is taking longer than expected. Check the System Log.", "warning")
        self.append_log("WARNING", f"MT5 {action} did not finish within {CONNECTION_PENDING_TIMEOUT_MS // 1000} seconds.")
        self._refresh_status_surfaces()

    def _schedule_symbol_mapping_save(self):
        self._symbol_mapping_timer.start()

    def _flush_symbol_mapping_save(self):
        current = self.symbol_mapping_edit.toPlainText()
        if current == self._last_symbol_mapping_text:
            self._refresh_symbol_mapping_preview()
            return
        config.update_config_path("integrations.symbol_mapping_text", current)
        self._last_symbol_mapping_text = current
        self._refresh_symbol_mapping_preview()
        self._set_feedback(self.integration_feedback_label, "Symbol mapping saved.", "success")
        self.append_log("INFO", "Symbol mapping saved.")

    def _copy_webhook_url(self):
        endpoint = self.public_url_edit.text().strip()
        if not endpoint or not endpoint.startswith("http"):
            self._set_feedback(self.status_feedback_label, "No live webhook URL is available to copy.", "warning")
            self.append_log("WARNING", "Copy URL ignored: webhook endpoint is offline.")
            return
        self.clipboard.setText(endpoint)
        self._set_feedback(self.status_feedback_label, "Webhook URL copied.", "success")
        self.append_log("SUCCESS", "Webhook URL copied to clipboard.")

    def _copy_alert_example(self):
        payload = self.alert_payload_view.toPlainText()
        if not payload:
            self._set_feedback(self.integration_feedback_label, "No alert example is selected.", "warning")
            return
        self.clipboard.setText(payload)
        self._set_feedback(self.integration_feedback_label, f"{self._active_alert_key} alert JSON copied.", "success")
        self.append_log("SUCCESS", f"{self._active_alert_key} alert JSON copied to clipboard.")

    @Slot(str, str)
    def append_log(self, level, message):
        now = datetime.now()
        entry = {
            "timestamp": now.strftime("%H:%M:%S"),
            "date": now.strftime("%Y-%m-%d"),
            "level": str(level or "INFO").upper(),
            "message": str(message or ""),
        }
        self._log_entries.append(entry)
        max_entries = int(getattr(self, "_max_log_entries", 500) or 500)
        if len(self._log_entries) > max_entries:
            self._log_entries = self._log_entries[-max_entries:]
        # Always refresh button counts so non-visible levels stay accurate
        self._update_log_filter_counts()
        if not hasattr(self, "text_log"):
            return
        self._render_event_log()
        return
        # Incremental O(1) append via QTextCursor — avoids a full setHtml() rebuild.
        if self._log_filter != "ALL" and entry["level"] != self._log_filter:
            return  # entry not visible under current filter
        # If the empty-state was showing, hide it and reveal the log widget first
        if hasattr(self, "text_log_empty") and self.text_log_empty.isVisible():
            self.text_log_empty.setVisible(False)
            self.text_log.setVisible(True)
            self.text_log.clear()  # start fresh — no leftover placeholder text
        cursor = QTextCursor(self.text_log.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        # insertBlock() before every entry prevents Qt from merging the new HTML
        # into the last paragraph of the previous entry (visual corruption).
        if self.text_log.document().characterCount() > 1:
            cursor.insertBlock()
        cursor.insertHtml(self._format_log_entry(entry))
        self.text_log.verticalScrollBar().setValue(self.text_log.verticalScrollBar().maximum())

    @Slot(str)
    def set_public_url(self, url):
        if not url:
            self._is_webhook_live = False
            if hasattr(self, "public_url_edit"):
                self.public_url_edit.setText("Webhook endpoint offline")
                self.public_url_edit.setToolTip("Webhook endpoint offline")
            if hasattr(self, "copy_button"):
                self.copy_button.setEnabled(False)
            if hasattr(self, "status_feedback_label"):
                self._set_feedback(self.status_feedback_label, "Webhook endpoint is offline. Start ngrok or use the local health check.", "danger")
            self._refresh_status_surfaces()
            return
        webhook_url = f"{url}/webhook"
        self.public_url_edit.setText(webhook_url)
        self.public_url_edit.setCursorPosition(0)
        self.public_url_edit.setToolTip(webhook_url)
        self.copy_button.setToolTip(f"Copy {webhook_url}")
        self.copy_button.setEnabled(True)
        self._is_webhook_live = True
        if hasattr(self, "status_feedback_label"):
            self._set_feedback(self.status_feedback_label, "Webhook endpoint is live. Copy this URL into TradingView alerts.", "success")
        self._refresh_status_surfaces()
        self.append_log("SUCCESS", f"Webhook endpoint ready: {webhook_url}")

    @Slot(bool)
    def set_mt5_status(self, is_connected):
        pending = self._mt5_pending_action
        self._mt5_pending_action = ""
        self._is_mt5_connected = bool(is_connected)
        if is_connected:
            if hasattr(self, "status_feedback_label"):
                self._set_feedback(self.status_feedback_label, "MT5 connected. Waiting for webhook readiness.", "success")
            self._refresh_status_surfaces()
        else:
            if hasattr(self, "status_feedback_label"):
                message = "MT5 disconnected. Execution is blocked."
                if pending == "connect":
                    message = "MT5 connection failed or was rejected. Check the System Log."
                self._set_feedback(self.status_feedback_label, message, "danger")
            self._clear_account_ui()
            self._clear_positions_ui(refresh=False)
            self._refresh_status_surfaces()

    def _refresh_mt5_data(self):
        """Poll MT5 for live account, position, and automation data.

        Uses a single automation snapshot per cycle (open_positions passed
        explicitly so get_automation_snapshot does not call get_positions_snapshot
        internally, avoiding a double API round-trip).
        """
        try:
            if not self._is_mt5_connected:
                # While disconnected only check connection state via automation snapshot.
                # This is cheap because open_positions=0 skips the positions API call.
                automation = self.mt5_mgr.get_automation_snapshot(open_positions=0)
                if automation and automation.get("connected", False):
                    # Connection was restored externally; let status_cb handle the UI update.
                    pass
                return
            account = self.mt5_mgr.get_account_snapshot()
            positions = self.mt5_mgr.get_positions_snapshot()
            # Pass position count so get_automation_snapshot skips its own positions call
            automation = self.mt5_mgr.get_automation_snapshot(open_positions=len(positions))
        except Exception as exc:
            self.append_log("ERROR", f"Dashboard refresh failed: {exc}")
            return

        if account:
            self.bridge.account_signal.emit(account)
        else:
            self._clear_account_ui()
        self._update_positions_ui(positions, refresh=False)
        self._update_automation_ui(automation)

    def _clear_account_ui(self):
        for view in getattr(self, "_account_views", []):
            view["empty"].setVisible(True)
            view["grid"].setVisible(False)
            for label in view["labels"].values():
                label.setText(EMPTY_VALUE)
                self._set_label_tone(label, "neutral")

    def _clear_automation_ui(self):
        for label in self.automation_labels.values():
            label.setText(EMPTY_VALUE)
            self._set_label_tone(label, "neutral")

    def _format_mode_name(self, value: str) -> str:
        return str(value or EMPTY_VALUE).replace("_", " ").title()

    def _set_automation_value(self, key: str, value: str, tone: str = "neutral"):
        label = self.automation_labels.get(key)
        if label is None:
            return
        label.setText(value)
        self._set_label_tone(label, tone)

    def _update_automation_ui(self, data: dict):
        if not data:
            self._clear_automation_ui()
            self._latest_automation = {}
            self._refresh_status_surfaces()
            return

        self._latest_automation = data
        self._automation_paused = bool(data.get("automation_paused", self._automation_paused))
        self._is_mt5_connected = bool(data.get("connected", self._is_mt5_connected))
        self._open_position_count = int(data.get("open_positions", self._open_position_count) or 0)
        stop_enabled = bool(data.get("stop_loss_enabled", True))
        tp_enabled = bool(data.get("take_profit_enabled", True))
        trailing_enabled = bool(data.get("trailing_enabled", True))
        reverse_enabled = bool(data.get("auto_reverse", True))

        # T1: Sync toggle checkboxes from backend snapshot so they stay accurate
        # even if config.json was changed externally. QSignalBlocker prevents
        # the toggled() handler from firing a redundant config save.
        if hasattr(self, "trailing_check"):
            with QSignalBlocker(self.trailing_check):
                self.trailing_check.setChecked(trailing_enabled)
        if hasattr(self, "auto_sl_check"):
            with QSignalBlocker(self.auto_sl_check):
                self.auto_sl_check.setChecked(stop_enabled)
        if hasattr(self, "auto_tp_check"):
            with QSignalBlocker(self.auto_tp_check):
                self.auto_tp_check.setChecked(tp_enabled)
        if hasattr(self, "auto_reverse_check"):
            with QSignalBlocker(self.auto_reverse_check):
                self.auto_reverse_check.setChecked(reverse_enabled)
        # Sync trailing mode combo if present
        trailing_mode = data.get("trailing_mode", "")
        if trailing_mode and hasattr(self, "trailing_mode_combo"):
            with QSignalBlocker(self.trailing_mode_combo):
                self._set_combo_data(self.trailing_mode_combo, trailing_mode)
        lot_mode = data.get("lot_mode", "")
        if lot_mode == "fixed":
            lot_size = f"{float(data.get('fixed_lot', self.fixed_lot_spin.value()) or 0):.2f} lots"
        elif lot_mode == "hybrid":
            lot_size = (
                f"{float(data.get('risk_percent', self.risk_percent_spin.value()) or 0):.2f}% / "
                f"cap {float(data.get('hybrid_lot_cap', self.hybrid_cap_spin.value()) or 0):.2f}"
            )
        else:
            lot_size = f"{float(data.get('risk_percent', self.risk_percent_spin.value()) or 0):.2f}%"

        self._set_automation_value("Lot Mode", self._format_mode_name(lot_mode), "neutral")
        self._set_automation_value("Lot Size", lot_size, "neutral")
        self._set_automation_value("Reverse", "On" if reverse_enabled else "Off", "success" if reverse_enabled else "neutral")
        self._set_automation_value(
            "SL Mode",
            f"{'On' if stop_enabled else 'Off'} / {self._format_mode_name(data.get('stop_loss_mode', ''))}",
            "success" if stop_enabled else "neutral",
        )
        self._set_automation_value(
            "TP Mode",
            f"{'On' if tp_enabled else 'Off'} / {self._format_mode_name(data.get('take_profit_mode', ''))}",
            "success" if tp_enabled else "neutral",
        )
        self._set_automation_value(
            "Trailing",
            f"{'On' if trailing_enabled else 'Off'} / {self._format_mode_name(data.get('trailing_mode', ''))}",
            "success" if trailing_enabled else "neutral",
        )
        self._set_automation_value(
            "Safeguards",
            f"{int(data.get('max_open_trades', 0) or 0)} max / {int(data.get('cooldown_seconds', 0) or 0)}s cool",
            "neutral",
        )
        last_signal = str(data.get("last_signal") or EMPTY_VALUE)
        last_signal_at = str(data.get("last_signal_at") or "")
        self._last_signal_text = f"{last_signal_at} {last_signal}".strip() if last_signal != EMPTY_VALUE else EMPTY_VALUE
        self._set_automation_value(
            "Activity",
            (
                f"open {int(data.get('open_positions', 0) or 0)} | "
                f"dup {int(data.get('duplicate_blocks', 0) or 0)} | "
                f"cool {int(data.get('cooldown_blocks', 0) or 0)} | "
                f"risk {int(data.get('risk_blocks', 0) or 0)}"
            ),
            "neutral",
        )
        # _refresh_status_surfaces is intentionally called here only once per data
        # cycle. Calling it again from callers would double-paint the surfaces.
        self._refresh_status_surfaces()

    def _update_account_ui(self, data: dict):
        currency = data.get("currency", "")
        currency_prefix = f"{currency} " if currency else ""
        name = str(data.get("name", "")).strip()
        login = str(data.get("login", "")).strip()
        identity = f"{name} ({login})".strip() if (name or login) else EMPTY_VALUE
        pnl = float(data.get("profit", 0.0) or 0.0)
        pnl_text = f"+{currency_prefix}{pnl:,.2f}" if pnl >= 0 else f"-{currency_prefix}{abs(pnl):,.2f}"
        for view in getattr(self, "_account_views", []):
            labels = view["labels"]
            view["empty"].setVisible(False)
            view["grid"].setVisible(True)
            labels["Name"].setText(identity)
            labels["Server"].setText(str(data.get("server") or EMPTY_VALUE))
            labels["Balance"].setText(f"{currency_prefix}{data.get('balance', 0.0):,.2f}")
            labels["Equity"].setText(f"{currency_prefix}{data.get('equity', 0.0):,.2f}")
            labels["Free Margin"].setText(f"{currency_prefix}{data.get('free_margin', 0.0):,.2f}")
            labels["Float P&L"].setText(pnl_text)
            self._set_label_tone(labels["Balance"], "info")
            self._set_label_tone(labels["Equity"], "info")
            self._set_label_tone(labels["Float P&L"], "success" if pnl >= 0 else "danger")

    def _format_price_for_position(self, position: dict, key: str) -> str:
        value = position.get(key)
        if not value:
            return EMPTY_VALUE
        digits = int(position.get("digits", 5) or 5)
        return f"{float(value):.{digits}f}"

    def _format_duration(self, seconds: int | float | None) -> str:
        total_seconds = max(int(seconds or 0), 0)
        hours, remainder = divmod(total_seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        if hours:
            return f"{hours}h {minutes:02d}m"
        if minutes:
            return f"{minutes}m {secs:02d}s"
        return f"{secs}s"

    def _format_position_detail_line(self, position: dict) -> str:
        symbol = str(position.get("symbol", EMPTY_VALUE))
        side = str(position.get("type", EMPTY_VALUE))
        volume = f"{float(position.get('volume', 0.0) or 0.0):.2f}"
        entry = self._format_price_for_position(position, "price_open")
        sl = self._format_price_for_position(position, "sl")
        tp = self._format_price_for_position(position, "tp")
        pnl = f"{float(position.get('profit', 0.0) or 0.0):+.2f}"
        duration = self._format_duration(position.get("duration_seconds", 0))
        return f"{symbol:<12} {side:<5} {volume:>6}  entry {entry:<12}  SL/TP {sl} / {tp}  P/L {pnl:>9}  {duration}"

    def _show_positions_detail(self):
        positions = list(getattr(self, "_positions_snapshot", []) or [])
        lines = [
            f"{'Symbol':<12} {'Side':<5} {'Lot':>6}  {'Entry':<18} {'SL / TP':<30} {'P/L':>9}  Duration"
        ]
        lines.extend(self._format_position_detail_line(position) for position in positions)
        if len(lines) == 1:
            lines.append("No open positions.")
        self._show_paged_text_dialog("Open Positions", lines, DETAIL_POSITION_ROWS, 980, 470)

    def _clear_positions_ui(self, refresh: bool = True):
        self._open_position_count = 0
        self._positions_snapshot = []
        self.pos_count_lbl.setText("No open positions")
        self._set_pill_state(self.positions_state_pill, "Flat", "neutral")
        self.positions_view_button.setEnabled(False)
        self.positions_view_button.setVisible(False)
        self._set_label_tone(self.pos_count_lbl, "neutral")
        self.pos_total_pnl_lbl.setText(EMPTY_VALUE)
        self.pos_exposure_lbl.setText("0.00 lots")
        self.pos_latest_lbl.setText("Awaiting live positions")
        self.positions_empty_state.setVisible(True)
        self.positions_metrics_widget.setVisible(False)
        self.positions_table.setVisible(False)
        self._set_label_tone(self.pos_total_pnl_lbl, "neutral")
        self._set_label_tone(self.pos_exposure_lbl, "neutral")
        self._set_label_tone(self.pos_latest_lbl, "neutral")
        self.positions_table.setRowCount(0)
        self._set_positions_table_height(0)
        if refresh:
            self._refresh_status_surfaces()

    def _update_positions_ui(self, positions: list, refresh: bool = True):
        self._positions_snapshot = list(positions or [])
        self._open_position_count = len(positions)
        self.pos_count_lbl.setText(f"{len(positions)} open positions" if positions else "No open positions")
        self.positions_view_button.setEnabled(bool(positions))
        self.positions_view_button.setText("View All" if len(positions) > INLINE_POSITION_ROWS else "View")
        self.positions_view_button.setVisible(bool(positions))
        if positions:
            total_pnl = sum(float(p.get("profit", 0) or 0) for p in positions)
            pill_tone = "danger" if total_pnl < 0 else "warning"
            total_volume = sum(float(p.get("volume", 0) or 0) for p in positions)
            focus_position = max(positions, key=lambda p: abs(float(p.get("profit", 0) or 0)))
            focus_symbol = str(focus_position.get("symbol") or EMPTY_VALUE)
            focus_type = str(focus_position.get("type") or EMPTY_VALUE)
            focus_volume = float(focus_position.get("volume", 0) or 0)
            focus_pnl = float(focus_position.get("profit", 0) or 0)
            self.pos_total_pnl_lbl.setText(f"{total_pnl:+,.2f}")
            self.pos_exposure_lbl.setText(f"{total_volume:.2f} lots")
            self.pos_latest_lbl.setText(f"{focus_symbol} {focus_type} {focus_volume:.2f} | {focus_pnl:+,.2f}")
            self._set_label_tone(self.pos_total_pnl_lbl, "success" if total_pnl >= 0 else "danger")
            self._set_label_tone(self.pos_exposure_lbl, "neutral")
            self._set_label_tone(self.pos_latest_lbl, "success" if focus_pnl >= 0 else "danger")
            self.positions_empty_state.setVisible(False)
            self.positions_metrics_widget.setVisible(True)
            self.positions_table.setVisible(True)
        else:
            pill_tone = "neutral"
            self.pos_total_pnl_lbl.setText(EMPTY_VALUE)
            self.pos_exposure_lbl.setText("0.00 lots")
            self.pos_latest_lbl.setText("Awaiting live positions")
            self.positions_empty_state.setVisible(True)
            self.positions_metrics_widget.setVisible(False)
            self.positions_table.setVisible(False)
            self._set_label_tone(self.pos_total_pnl_lbl, "neutral")
            self._set_label_tone(self.pos_exposure_lbl, "neutral")
            self._set_label_tone(self.pos_latest_lbl, "neutral")
        self._set_pill_state(self.positions_state_pill, "Live Exposure" if positions else "Flat", pill_tone)
        self._set_label_tone(self.pos_count_lbl, "info" if positions else "neutral")
        self.positions_table.setRowCount(0)
        for position in positions[:INLINE_POSITION_ROWS]:
            row = self.positions_table.rowCount()
            self.positions_table.insertRow(row)
            values = [
                position.get("symbol", EMPTY_VALUE),
                position.get("type", EMPTY_VALUE),
                f"{float(position.get('volume', 0.0) or 0.0):.2f}",
                self._format_price_for_position(position, "price_open"),
                f"{self._format_price_for_position(position, 'sl')} / {self._format_price_for_position(position, 'tp')}",
                f"{float(position.get('profit', 0.0) or 0.0):+.2f}",
                self._format_duration(position.get("duration_seconds", 0)),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                alignment = Qt.AlignLeft | Qt.AlignVCenter if column == 0 else Qt.AlignCenter
                if column >= 2:
                    alignment = Qt.AlignRight | Qt.AlignVCenter
                item.setTextAlignment(alignment)
                if column == 1:
                    item.setForeground(QColor("#94f2b7") if str(position.get("type", "")).upper() == "BUY" else QColor("#ffb4b4"))
                if column == 5:
                    item.setForeground(QColor("#22c55e") if float(position.get("profit", 0.0) or 0.0) >= 0 else QColor("#ef4444"))
                if column == 6:  # Float P/L — shifted right by the extra TP column
                    item.setForeground(QColor("#22c55e") if float(position.get("profit", 0.0) or 0.0) >= 0 else QColor("#ef4444"))
                if column == 6:
                    item.setForeground(QColor("#cbd5e1"))
                self.positions_table.setItem(row, column, item)
        self._set_positions_table_height(len(positions))
        if refresh:
            self._refresh_status_surfaces()

    def closeEvent(self, event):
        self.close_app()
        event.accept()

    def close_app(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self._refresh_timer.stop()
        self._symbol_mapping_timer.stop()
        self._control_feedback_timer.stop()
        try:
            self.mt5_mgr.shutdown()
        except Exception:
            pass
        try:
            self.ngrok_mgr.stop()
        except Exception:
            pass
        if self.server_inst:
            try:
                self.server_inst.should_exit = True
            except Exception:
                pass
        QApplication.quit()
