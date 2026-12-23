"""v6.0 Tek sayfalık ana kontrol istasyonu: kompakt üst bar, 3 sütun, açılır tanılama günlüğü (CSV'siz)."""

from __future__ import annotations

try:
    import resource
except ImportError:
    resource = None  # Windows ortamı

import os
import sys
import time
from datetime import datetime
from typing import Dict, Optional

import serial.tools.list_ports
from PyQt5.QtCore import QEvent, QMetaObject, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QComboBox,
    QScrollArea,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .config import (
    APP_TITLE,
    APP_VERSION,
    CMD_PING,
    CMD_RESUME,
    CMD_SET_MODE,
    CMD_SET_THRESHOLD,
    ConnectionState,
    LIGHT_THEME,
    MAX_LOG_LINES,
    MODE_AUTO,
    MODE_LOCAL,
    MODE_NAMES,
    MODE_REMOTE,
    MODE_STOP,
    STATUS_BAR_INTERVAL_MS,
)
from .control_panel import ControlPanelWidget
from .i18n import tr
from .platform_view import PlatformViewWidget
from .plot_manager import PlotManagerWidget
from .protocol import TelemetryPacket
from .sensor_widgets import LdrCardGridWidget, MpuCompactStrip, PanTiltGaugeRow
from .serial_worker import SerialWorker
from .telemetry_model import TelemetryModel
from .theme_manager import ThemeManager, make_vector_icon, resolve_ui_font


def _set_if_changed(lbl: QLabel, text: str) -> None:
    if lbl.text() != text:
        lbl.setText(text)


def _get_process_ram_mb() -> Optional[float]:
    """macOS/Linux/Windows üzerinde mevcut sürecin bellek kullanımını (MB) döndürür."""
    if resource is not None:
        try:
            ru_maxrss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return (ru_maxrss / (1024.0 * 1024.0)) if sys.platform == "darwin" else (ru_maxrss / 1024.0)
        except Exception:
            return None

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024.0 * 1024.0)
        except Exception:
            return None
    return None


class DiagnosticsLogDrawer(QFrame):
    """Orta sütun altında varsayılan kapalı açılır 'Sistem günlüğü ve tanılama' paneli."""

    _LEVEL_COLORS = {
        "INFO": "#38BDF8",
        "OK": "#4ADE80",
        "WARNING": "#FBBF24",
        "ERROR": "#F59E0B",
    }

    def __init__(self, parent: Optional[QWidget] = None, lang: str = "tr"):
        super().__init__(parent)
        self._lang = lang
        self._palette: Dict[str, str] = LIGHT_THEME
        self._expanded: bool = False
        self.setObjectName("Panel")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(6)

        # Üst tıklanabilir aç/kapat başlık şeridi
        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        self.btn_toggle = QPushButton(tr("log_drawer_title", self._lang))
        self.btn_toggle.setObjectName("DrawerToggle")
        self.btn_toggle.setCheckable(True)
        self.btn_toggle.setChecked(False)
        self.btn_toggle.setFixedHeight(26)
        self.btn_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_toggle.toggled.connect(self.set_expanded)

        self.lbl_summary = QLabel(tr("log_summary_ok", self._lang, crc=0, to=0))
        self.lbl_summary.setObjectName("PinTag")
        self.lbl_summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.btn_clear = QPushButton(tr("btn_clear", self._lang))
        self.btn_clear.setObjectName("BtnOutline")
        self.btn_clear.setProperty("compact", True)
        self.btn_clear.setFixedHeight(24)

        self.lbl_chev = QLabel()
        self.lbl_chev.setFixedSize(16, 16)

        hdr.addWidget(self.btn_toggle, 1)
        hdr.addWidget(self.lbl_summary)
        hdr.addWidget(self.btn_clear)
        self.btn_clear.hide()
        hdr.addWidget(self.lbl_chev)
        lay.addLayout(hdr)

        # Açılır sistem günlüğü
        self.body = QWidget(self)
        self.body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("SystemLog")
        self.editor.setReadOnly(True)
        self.editor.setFixedHeight(129)
        self.editor.setMaximumBlockCount(MAX_LOG_LINES)
        self.editor.document().setDocumentMargin(2)
        self.editor.setFont(resolve_ui_font(12, QFont.Normal, monospace=True))
        bl.addWidget(self.editor)

        lay.addWidget(self.body)
        self.body.hide()

        self.btn_clear.clicked.connect(self.editor.clear)
        self.apply_theme(LIGHT_THEME)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        exp = bool(expanded)
        self._expanded = exp
        if self.btn_toggle.isChecked() != exp:
            self.btn_toggle.blockSignals(True)
            self.btn_toggle.setChecked(exp)
            self.btn_toggle.blockSignals(False)
        self.btn_clear.setVisible(exp)
        self.body.setVisible(exp)
        self.lbl_chev.setPixmap(
            make_vector_icon(
                "chevron_down" if exp else "chevron_right",
                self._palette["text_muted"],
                14,
            ).pixmap(14, 14)
        )

    def set_language(self, lang: str) -> None:
        self._lang = lang
        self.btn_toggle.setText(tr("log_drawer_title", lang))
        self.btn_clear.setText(tr("btn_clear", lang))

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        self.btn_toggle.setIcon(make_vector_icon("terminal", palette["text_muted"], 14))
        self.btn_clear.setIcon(make_vector_icon("trash", palette["text"], 13))
        self.lbl_chev.setPixmap(
            make_vector_icon(
                "chevron_down" if self._expanded else "chevron_right",
                palette["text_muted"],
                14,
            ).pixmap(14, 14)
        )

    def update_diagnostics(self, crc_errors: int, timeouts: int) -> None:
        t = self._palette
        _set_if_changed(self.lbl_summary, tr("log_summary_ok", self._lang, crc=crc_errors, to=timeouts))
        sum_col = t["warning"] if (crc_errors > 0 or timeouts > 0) else t["text_muted"]
        self.lbl_summary.setStyleSheet(f"color: {sum_col}; background: transparent;")

    def append_entry(self, level: str, message: str) -> None:
        lvl = level.upper()
        col = self._LEVEL_COLORS.get(lvl, "#E2E8F0")
        ts = datetime.now().strftime("%H:%M:%S")

        sb = self.editor.verticalScrollBar()
        at_bottom = sb.value() >= (sb.maximum() - 2)

        safe_msg = (
            message.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        html = (
            f"<span style='color:#64748B;'>[{ts}]</span> "
            f"<span style='color:{col}; font-weight:600;'>[{lvl}]</span> "
            f"<span style='color:#E2E8F0;'>{safe_msg}</span>"
        )
        self.editor.appendHtml(html)

        if at_bottom:
            sb.setValue(sb.maximum())


class SolarTrackerMainWindow(QMainWindow):
    """STM32F411 Çift Eksenli Güneş Takip Sistemi — Tek Sayfalık Kontrol İstasyonu (v6.0)."""

    _sig_connect = pyqtSignal(str)
    _sig_disconnect = pyqtSignal()
    _sig_shutdown = pyqtSignal()
    _sig_send_cmd = pyqtSignal(int, bytes)
    _sig_send_stop = pyqtSignal()
    _sig_send_angle = pyqtSignal(int, int, bool)
    _sig_clear_angles = pyqtSignal()
    _sig_set_lang = pyqtSignal(str)

    def __init__(self, *, serial_factory=serial.Serial):
        super().__init__()
        self._lang: str = "tr"
        self.setWindowTitle(tr("window_title", self._lang, ver=APP_VERSION))
        self.setMinimumSize(1024, 650)
        self.resize(1440, 880)

        self.theme_mgr = ThemeManager(dark=False)
        self.model = TelemetryModel(self)
        self._has_ports: bool = False
        self._prev_mode: int = MODE_AUTO

        self._last_sb_left: str = ""

        self._setup_worker_thread(serial_factory)
        self._build_ui()
        self._connect_signals()
        self._apply_theme()
        self._refresh_ports()
        self.platform_view.set_offline_preview(True)
        self._update_status_bar(force=True)

        self.log_panel.append_entry("INFO", tr("log_ready", self._lang, ver=APP_VERSION))

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(STATUS_BAR_INTERVAL_MS)
        self._status_timer.timeout.connect(self._update_status_bar)
        self._status_timer.start()

    def _msg(self, tr_text: str, en_text: str) -> str:
        return en_text if self._lang == "en" else tr_text

    def _setup_worker_thread(self, serial_factory) -> None:
        self._worker_thread = QThread(self)
        self._worker = SerialWorker(serial_factory=serial_factory)
        self._worker.moveToThread(self._worker_thread)

        self._worker_thread.started.connect(self._worker.initialize)
        self._sig_connect.connect(self._worker.connect_port)
        self._sig_disconnect.connect(self._worker.disconnect_port)
        self._sig_shutdown.connect(self._worker.shutdown)
        self._sig_send_cmd.connect(self._worker.send_command)
        self._sig_send_stop.connect(self._worker.send_stop)
        self._sig_send_angle.connect(self._worker.send_angle)
        self._sig_clear_angles.connect(self._worker.clear_pending_angles)
        self._sig_set_lang.connect(self._worker.set_language)

        self._worker.connection_sig.connect(self._on_worker_connection)
        self._worker.telemetry_sig.connect(self._on_worker_telemetry)
        self._worker.stats_sig.connect(self.model.update_stats)
        self._worker.ping_sig.connect(self.model.update_ping_latency)
        self._worker.cmd_latency_sig.connect(self.model.update_cmd_latency)
        self._worker.angle_sent_sig.connect(self._on_worker_angle_sent)
        self._worker.angle_acked_sig.connect(self._on_worker_angle_acked)
        self._worker.log_sig.connect(self._on_worker_log)

        self._worker_thread.start()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(10)

        # ==================== 1. KOMPAKT ÜST BAĞLANTI ÇUBUĞU ====================
        top = QFrame()
        top.setObjectName("Panel")
        tb = QHBoxLayout(top)
        tb.setContentsMargins(14, 9, 14, 9)
        tb.setSpacing(8)

        self.sun_badge = QLabel()
        self.sun_badge.setFixedSize(36, 36)
        self.sun_badge.setAlignment(Qt.AlignCenter)
        tb.addWidget(self.sun_badge)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        t_row = QHBoxLayout()
        t_row.setSpacing(6)
        self.lbl_app_title = QLabel(APP_TITLE)
        self.lbl_app_title.setObjectName("AppTitle")
        self.lbl_app_ver = QLabel(APP_VERSION)
        self.lbl_app_ver.setObjectName("AppVersionTag")
        self.lbl_app_ver.setAlignment(Qt.AlignLeft | Qt.AlignBottom)
        t_row.addWidget(self.lbl_app_title)
        t_row.addWidget(self.lbl_app_ver)
        t_row.addStretch()

        self.lbl_hw_sub = QLabel(
            f"{tr('app_subtitle', self._lang)}  ·  {tr('hw_subtitle', self._lang)}"
        )
        self.lbl_hw_sub.setObjectName("CardSub")
        self.lbl_hw_sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.lbl_hw_sub.setMinimumWidth(140)

        title_col.addLayout(t_row)
        title_col.addWidget(self.lbl_hw_sub)
        tb.addLayout(title_col, 1)

        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(124)
        self.port_combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.port_combo.currentIndexChanged.connect(self._update_port_tooltip)
        tb.addWidget(self.port_combo)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setObjectName("BtnOutline")
        self.btn_refresh.setFixedSize(32, 32)
        self.btn_refresh.setIconSize(QSize(15, 15))
        self.btn_refresh.setToolTip(tr("btn_refresh_tip", self._lang))
        self.btn_refresh.clicked.connect(self._refresh_ports)
        tb.addWidget(self.btn_refresh)

        self.btn_connect = QPushButton(tr("btn_connect", self._lang))
        self.btn_connect.setObjectName("BtnPrimary")
        self.btn_connect.setFixedSize(142, 32)
        self.btn_connect.clicked.connect(self._toggle_connection)
        tb.addWidget(self.btn_connect)

        self.btn_ping = QPushButton(tr("btn_ping", self._lang))
        self.btn_ping.setObjectName("BtnOutline")
        self.btn_ping.setFixedHeight(32)
        self.btn_ping.setToolTip(tr("btn_ping_tip", self._lang))
        self.btn_ping.clicked.connect(self._send_ping)
        tb.addWidget(self.btn_ping)

        self.conn_pill = QFrame()
        self.conn_pill.setFixedHeight(30)
        cp_lay = QHBoxLayout(self.conn_pill)
        cp_lay.setContentsMargins(10, 0, 10, 0)
        cp_lay.setSpacing(6)
        self.conn_dot = QLabel("●")
        self.conn_dot.setFixedWidth(10)
        self.conn_text = QLabel(tr("conn_offline", self._lang))
        cp_lay.addWidget(self.conn_dot)
        cp_lay.addWidget(self.conn_text)
        tb.addWidget(self.conn_pill)

        self.mode_badge = QLabel("AUTO")
        self.mode_badge.setAlignment(Qt.AlignCenter)
        self.mode_badge.setFixedSize(72, 30)
        tb.addWidget(self.mode_badge)

        self.btn_theme = QPushButton()
        self.btn_theme.setObjectName("BtnOutline")
        self.btn_theme.setFixedSize(32, 32)
        self.btn_theme.setIconSize(QSize(15, 15))
        self.btn_theme.setToolTip(tr("btn_theme_dark_tip", self._lang))
        self.btn_theme.clicked.connect(self._toggle_theme)
        tb.addWidget(self.btn_theme)

        self.btn_lang = QPushButton(tr("btn_lang", self._lang))
        self.btn_lang.setObjectName("BtnOutline")
        self.btn_lang.setFixedSize(44, 32)
        self.btn_lang.setToolTip(tr("btn_lang_tip", self._lang))
        self.btn_lang.clicked.connect(self._toggle_language)
        tb.addWidget(self.btn_lang)

        root.addWidget(top)

        # ==================== 2. TEK SAYFALIK 3 SÜTUNLU GÖVDE (30 : 44 : 26) ====================
        self.body_layout = QHBoxLayout()
        self.body_layout.setSpacing(10)
        root.addLayout(self.body_layout, 1)

        # --- SOL SÜTUN (~%29): 3B Platform + LDR + Birleşik Pan/Tilt Kadranları + Kompakt MPU Şeridi ---
        self.left_panel = QFrame()
        self.left_panel.setObjectName("Panel")
        self.left_panel.setMinimumWidth(290)
        lp = QVBoxLayout(self.left_panel)
        lp.setContentsMargins(12, 10, 12, 10)
        lp.setSpacing(8)

        pos_hdr = QHBoxLayout()
        self.lbl_pos_title = QLabel(tr("platform_title", self._lang))
        self.lbl_pos_title.setObjectName("PanelTitle")
        self.lbl_pos_est = QLabel(tr("platform_est_tag", self._lang))
        self.lbl_pos_est.setObjectName("Muted")
        pos_hdr.addWidget(self.lbl_pos_title)
        pos_hdr.addStretch()
        pos_hdr.addWidget(self.lbl_pos_est)
        lp.addLayout(pos_hdr)

        self.platform_view = PlatformViewWidget()
        self.platform_view.setMinimumHeight(112)
        lp.addWidget(self.platform_view, 1)

        self.ldr_grid = LdrCardGridWidget(lang=self._lang)
        self.ldr_grid.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        lp.addWidget(self.ldr_grid)

        self.gauge_row = PanTiltGaugeRow(lang=self._lang)
        lp.addWidget(self.gauge_row)

        self.mpu_strip = MpuCompactStrip(lang=self._lang)
        lp.addWidget(self.mpu_strip)

        self.body_layout.addWidget(self.left_panel, 29)

        # --- ORTA SÜTUN (~%48): Canlı Grafikler + Açılır Tanılama/Günlük ---
        mid_col = QVBoxLayout()
        mid_col.setSpacing(8)

        self.plot_mgr = PlotManagerWidget()
        plot_scroll = QScrollArea()
        plot_scroll.setFrameShape(QFrame.NoFrame)
        plot_scroll.setWidgetResizable(True)
        plot_scroll.setWidget(self.plot_mgr)
        mid_col.addWidget(plot_scroll, 1)

        self.log_panel = DiagnosticsLogDrawer(lang=self._lang)
        mid_col.addWidget(self.log_panel)

        self.body_layout.addLayout(mid_col, 48)

        # --- SAĞ SÜTUN (~%23): Dinamik Kontrol Merkezi + Sabit STOP/Devam Et ---
        self.control_panel = ControlPanelWidget(lang=self._lang)
        self.control_panel.setMinimumWidth(285)
        self.body_layout.addWidget(self.control_panel, 23)

        # ==================== 3. SADELEŞTİRİLMİŞ ALT DURUM ÇUBUĞU (CSV'siz) ====================
        bot = QHBoxLayout()
        bot.setContentsMargins(4, 0, 4, 0)
        bot.setSpacing(8)

        self.status_dot = QLabel("●")
        self.status_dot.setFixedWidth(10)
        self.status_left_lbl = QLabel()
        self.status_left_lbl.setObjectName("Muted")

        bot.addWidget(self.status_dot)
        bot.addWidget(self.status_left_lbl)
        bot.addStretch(1)
        root.addLayout(bot)

    def _connect_signals(self) -> None:
        self.platform_view.pose_updated.connect(self.gauge_row.update_pose)
        self.platform_view.expand_toggled.connect(self._on_platform_expand_toggled)

        self.control_panel.mode_requested.connect(self._on_mode_requested)
        self.control_panel.user_selection_changed.connect(self._on_user_selection_changed)
        self.control_panel.angle_command_requested.connect(self._on_angle_command_requested)
        self.control_panel.offline_preview_angles.connect(self._on_offline_preview_angles)
        self.control_panel.live_mode_changed.connect(self._on_live_mode_changed)
        self.control_panel.threshold_requested.connect(self._on_threshold_requested)
        self.control_panel.stop_requested.connect(self._on_stop_requested)
        self.control_panel.resume_requested.connect(self._on_resume_requested)

        self.model.telemetry_updated.connect(self._on_model_telemetry)
        self.model.mode_changed.connect(self._on_model_mode_changed)
        self.model.connection_changed.connect(self._on_model_connection_changed)

    def _on_platform_expand_toggled(self, expanded: bool) -> None:
        if expanded:
            self.body_layout.setStretch(0, 44)
            self.body_layout.setStretch(1, 32)
            self.body_layout.setStretch(2, 24)
        else:
            self.body_layout.setStretch(0, 29)
            self.body_layout.setStretch(1, 48)
            self.body_layout.setStretch(2, 23)

    # ==================== TEMA, DİL VE SİMÜLASYON GÖRÜNÜMÜ ====================
    def _apply_theme(self) -> None:
        t = self.theme_mgr.palette
        self.setStyleSheet(self.theme_mgr.build_qss())

        self.sun_badge.setStyleSheet(
            f"background-color: {t['warning_bg']}; border: 1px solid {t['border']}; border-radius: 10px;"
        )
        self.sun_badge.setPixmap(make_vector_icon("sun", t["warning"], 20).pixmap(20, 20))

        self.btn_theme.setIcon(make_vector_icon("sun" if self.theme_mgr.dark else "moon", t["text"], 15))
        self.btn_theme.setToolTip(
            tr("btn_theme_light_tip" if self.theme_mgr.dark else "btn_theme_dark_tip", self._lang)
        )
        self.btn_refresh.setIcon(make_vector_icon("refresh", t["text"], 15))
        self.btn_ping.setIcon(make_vector_icon("ping", t["text"], 15))
        self.btn_connect.setIcon(
            make_vector_icon(
                "link",
                t["text"] if self.btn_connect.objectName() == "BtnOutline" else "#FFFFFF",
                15,
            )
        )

        self.platform_view.set_palette_theme(t)
        self.ldr_grid.apply_theme(t)
        self.gauge_row.apply_theme(t)
        self.mpu_strip.apply_theme(t)
        self.plot_mgr.apply_theme(t)
        self.control_panel.apply_theme(t)
        self.log_panel.apply_theme(t)

        self._update_mode_badge(self.model.current_mode)
        self._update_connection_pill(self.model.connection_state, self.model.connection_message)
        self._update_status_bar(force=True)

    def _toggle_theme(self) -> None:
        self.theme_mgr.toggle()
        self._apply_theme()

    def _toggle_language(self) -> None:
        self.set_language("en" if self._lang == "tr" else "tr")

    def set_language(self, lang: str) -> None:
        norm = "en" if str(lang).lower().startswith("en") else "tr"
        self._lang = norm

        self.setWindowTitle(tr("window_title", norm, ver=APP_VERSION))
        self.lbl_hw_sub.setText(f"{tr('app_subtitle', norm)}  ·  {tr('hw_subtitle', norm)}")
        self.lbl_pos_title.setText(tr("platform_title", norm))
        self.lbl_pos_est.setText(tr("platform_est_tag", norm))

        self.btn_refresh.setToolTip(tr("btn_refresh_tip", norm))
        self.btn_ping.setText(tr("btn_ping", norm))
        self.btn_ping.setToolTip(tr("btn_ping_tip", norm))
        self.btn_theme.setToolTip(
            tr("btn_theme_light_tip" if self.theme_mgr.dark else "btn_theme_dark_tip", norm)
        )
        self.btn_lang.setText(tr("btn_lang", norm))
        self.btn_lang.setToolTip(tr("btn_lang_tip", norm))

        if not self._has_ports and self.port_combo.count() > 0:
            self.port_combo.setItemText(0, tr("port_none", norm))
        self._update_port_tooltip()

        state = self.model.connection_state
        if state == ConnectionState.CONNECTED:
            self.btn_connect.setText(tr("btn_disconnect", norm))
        elif state == ConnectionState.CONNECTING:
            self.btn_connect.setText(tr("btn_cancel", norm))
        else:
            self.btn_connect.setText(tr("btn_connect", norm))

        self.platform_view.set_language(norm)
        self.ldr_grid.set_language(norm)
        self.gauge_row.set_language(norm)
        self.mpu_strip.set_language(norm)
        self.plot_mgr.set_language(norm)
        self.control_panel.set_language(norm)
        self.log_panel.set_language(norm)
        self._sig_set_lang.emit(norm)

        self._update_connection_pill(state, self.model.connection_message)
        self._refresh_angle_audit()
        self._update_status_bar(force=True)
        self.log_panel.append_entry("INFO", tr("log_lang_changed", norm))

    def set_simulation_mode(self, enabled: bool) -> None:
        flag = bool(enabled)
        self.model.set_simulation_mode(flag)
        self.platform_view.set_simulation_mode(flag)
        self._update_connection_pill(self.model.connection_state, self.model.connection_message)
        self._update_status_bar(force=True)

    def _update_mode_badge(self, mode: int) -> None:
        t = self.theme_mgr.palette
        name = MODE_NAMES.get(mode, "?")
        style_map = {
            MODE_AUTO: (t["success"], t["success_bg"]),
            MODE_LOCAL: (t["accent"], t["local_bg"]),
            MODE_REMOTE: (t["remote"], t["remote_bg"]),
            MODE_STOP: (t["danger"], t["danger_bg"]),
        }
        fg, bg = style_map.get(mode, (t["neutral_fg"], t["neutral_bg"]))
        self.mode_badge.setText(name)
        self.mode_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border-radius: 15px; font-weight: 700; font-size: 12px;"
        )

    def _update_connection_pill(self, state: ConnectionState, message: str) -> None:
        t = self.theme_mgr.palette
        if state == ConnectionState.CONNECTED:
            if self.model.simulation_mode:
                fg, bg = t["remote"], t["remote_bg"]
                pill_text = tr("conn_sim", self._lang)
                self.conn_pill.setToolTip(tr("sim_tip", self._lang))
            else:
                fg, bg = t["success"], t["success_bg"]
                pill_text = tr("conn_stm32", self._lang)
                self.conn_pill.setToolTip("")
        elif state == ConnectionState.CONNECTING:
            fg, bg = t["warning"], t["warning_bg"]
            pill_text = tr("conn_connecting", self._lang)
            self.conn_pill.setToolTip("")
        elif state == ConnectionState.ERROR:
            fg, bg = t["warning"], t["warning_bg"]
            pill_text = tr("conn_error", self._lang)
            self.conn_pill.setToolTip(message or "")
        else:
            fg, bg = t["neutral_fg"], t["neutral_bg"]
            pill_text = tr("conn_offline", self._lang)
            self.conn_pill.setToolTip(tr("sim_tip", self._lang) if self.model.simulation_mode else "")

        self.conn_pill.setStyleSheet(f"background-color: {bg}; border-radius: 15px;")
        self.conn_dot.setStyleSheet(f"color: {fg}; font-size: 10px; background: transparent;")
        self.conn_text.setText(pill_text)
        self.conn_text.setStyleSheet(f"color: {fg}; font-weight: 600; font-size: 12px; background: transparent;")

    # ==================== PORT VE BAĞLANTI ====================
    def _refresh_ports(self) -> None:
        current = str(self.port_combo.currentData() or "")
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self._has_ports = bool(ports)
        if not ports:
            self.port_combo.addItem(tr("port_none", self._lang), "")
            model_item = self.port_combo.model().item(0)
            if model_item is not None:
                model_item.setEnabled(False)
            self.port_combo.setEnabled(False)
        else:
            self.port_combo.setEnabled(True)
            for dev in ports:
                self.port_combo.addItem(os.path.basename(dev), dev)
                self.port_combo.setItemData(self.port_combo.count() - 1, dev, Qt.ToolTipRole)
            if current and current in ports:
                idx = self.port_combo.findData(current)
                if idx >= 0:
                    self.port_combo.setCurrentIndex(idx)
            else:
                for idx, dev in enumerate(ports):
                    if "usbmodem" in dev.lower() or "ttyacm" in dev.lower() or "com" in dev.lower():
                        self.port_combo.setCurrentIndex(idx)
                        break
        self.port_combo.blockSignals(False)
        self._update_port_tooltip()

        if self.model.connection_state not in (ConnectionState.CONNECTED, ConnectionState.CONNECTING):
            self.btn_connect.setEnabled(self._has_ports)

    def _update_port_tooltip(self) -> None:
        device = self.port_combo.currentData()
        self.port_combo.setToolTip(str(device or tr("port_none", self._lang)))
        self.port_combo.ensurePolished()
        # Leave room for both style padding and the native dropdown arrow.
        width = self.port_combo.fontMetrics().horizontalAdvance(self.port_combo.currentText())
        self.port_combo.setFixedWidth(max(124, width + 48))

    def _toggle_connection(self) -> None:
        if self.model.connection_state in (ConnectionState.CONNECTED, ConnectionState.CONNECTING):
            self._sig_disconnect.emit()
            return
        port = str(self.port_combo.currentData() or "").strip()
        if not self._has_ports or not port:
            QMessageBox.warning(
                self,
                tr("dlg_no_port_title", self._lang),
                tr("dlg_no_port_msg", self._lang),
            )
            return
        self._sig_connect.emit(port)

    def _send_ping(self) -> None:
        if not self.model.is_connected:
            self.log_panel.append_entry(
                "WARNING",
                self._msg(
                    "PING gönderilemedi: önce STM32'ye bağlanın.",
                    "Cannot send PING: connect to STM32 first.",
                ),
            )
            return
        self._sig_send_cmd.emit(CMD_PING, b"")

    # ==================== WORKER & MODEL OLAYLARI ====================
    def _on_worker_connection(self, state: ConnectionState, message: str, port: str) -> None:
        self.model.set_connection_state(state, message, port)

    def _on_worker_telemetry(self, pkt: TelemetryPacket) -> None:
        self.model.update_telemetry(pkt)

    def _on_worker_angle_sent(self, pan: int, tilt: int) -> None:
        self.model.set_sent_angles(pan, tilt)
        self._refresh_angle_audit()

    def _on_worker_angle_acked(self, pan: int, tilt: int, _cmd_ack_ms: float, ack_mono: float) -> None:
        self.model.apply_acked_target(pan, tilt)
        anim_ms = self.platform_view.apply_stm32_ack_target(pan, tilt, ack_mono)
        self.model.update_ack_to_anim_latency(anim_ms)
        self._refresh_angle_audit()

    def _on_worker_log(self, level: str, message: str) -> None:
        self.log_panel.append_entry(level, message)

    def _on_model_connection_changed(self, state: ConnectionState, message: str) -> None:
        connected = state == ConnectionState.CONNECTED
        self._update_connection_pill(state, message)
        self.platform_view.set_connected(connected)

        if connected:
            self.platform_view.set_offline_preview(False)
            self._sig_clear_angles.emit()
            self.control_panel.clear_guidance()
            self.control_panel.set_connection_and_mode(True, self.model.current_mode)
            self.btn_connect.setText(tr("btn_disconnect", self._lang))
            self.btn_connect.setObjectName("BtnOutline")
            self.btn_connect.setEnabled(True)
        elif state == ConnectionState.CONNECTING:
            self.control_panel.set_connection_and_mode(False, self.model.current_mode)
            self.btn_connect.setText(tr("btn_cancel", self._lang))
            self.btn_connect.setObjectName("BtnOutline")
            self.btn_connect.setEnabled(True)
        else:
            self.platform_view.set_offline_preview(True)
            self.control_panel.set_connection_and_mode(False, self.model.current_mode)
            self.btn_connect.setText(tr("btn_connect", self._lang))
            self.btn_connect.setObjectName("BtnPrimary")
            self.btn_connect.setEnabled(self._has_ports)
            self.mpu_strip.set_offline()
            self.platform_view.set_ghost_target(
                self.model.user_selected_pan, self.model.user_selected_tilt, False
            )

        self.btn_connect.style().unpolish(self.btn_connect)
        self.btn_connect.style().polish(self.btn_connect)
        self.btn_connect.setIcon(
            make_vector_icon(
                "link",
                self.theme_mgr.palette["text"] if self.btn_connect.objectName() == "BtnOutline" else "#FFFFFF",
                15,
            )
        )
        self._refresh_angle_audit()
        self._update_status_bar(force=True)

    def _on_model_mode_changed(self, mode: int) -> None:
        prev_mode = self._prev_mode
        self._prev_mode = mode
        self._update_mode_badge(mode)
        self.control_panel.set_connection_and_mode(self.model.is_connected, mode)

        if self.model.is_connected and mode != prev_mode:
            ts_ref = self.model.last_packet_mono if self.model.last_packet_mono is not None else time.monotonic()
            elapsed_s = self.model.session_elapsed_s(ts_ref)
            self.plot_mgr.add_event_marker(
                elapsed_s,
                MODE_NAMES.get(mode, "?"),
                is_stop=(mode == MODE_STOP),
            )

        if mode == MODE_REMOTE:
            self.control_panel.sync_selected_angles_silently(
                self.model.stm32_target_pan, self.model.stm32_target_tilt
            )
            self.model.set_user_selected_angles(
                self.model.stm32_target_pan, self.model.stm32_target_tilt
            )
            self._refresh_ghost_preview()
        else:
            self._sig_clear_angles.emit()
            self.platform_view.set_ghost_target(
                self.model.user_selected_pan, self.model.user_selected_tilt, False
            )
        self._refresh_angle_audit()

    def _on_model_telemetry(self, pkt: TelemetryPacket) -> None:
        elapsed_s = self.model.session_elapsed_s(pkt.timestamp_mono)

        self.ldr_grid.update_values(pkt.ldr_tl, pkt.ldr_tr, pkt.ldr_bl, pkt.ldr_br)
        self.gauge_row.update_from_telemetry(pkt.pan_target, pkt.tilt_target)
        self.mpu_strip.update_from_packet(pkt)
        self.control_panel.update_telemetry_view(pkt)
        self.platform_view.update_from_telemetry(
            pan_target=pkt.pan_target,
            tilt_target=pkt.tilt_target,
            mpu_present=pkt.mpu_present,
            ldrs=pkt.ldrs,
            joy_x=pkt.joy_x,
            joy_y=pkt.joy_y,
            error_x_pct=pkt.error_x_pct,
            error_y_pct=pkt.error_y_pct,
        )
        self.plot_mgr.append_sample(elapsed_s, pkt)
        self._refresh_angle_audit()

    # ==================== KONTROL MERKEZİ OLAYLARI ====================
    def _on_mode_requested(self, mode: int) -> None:
        if not self.model.is_connected:
            self.log_panel.append_entry(
                "WARNING",
                self._msg(
                    "Mod değiştirilemedi: önce STM32'ye bağlanın.",
                    "Cannot switch mode: connect to STM32 first.",
                ),
            )
            return
        if self.model.current_mode == MODE_STOP:
            self.log_panel.append_entry(
                "WARNING",
                self._msg(
                    "Sistem STOP modunda; mod değişikliği için önce Devam Et (AUTO) kullanın.",
                    "System is in STOP mode; use Resume (AUTO) before changing mode.",
                ),
            )
        self._sig_send_cmd.emit(CMD_SET_MODE, bytes([mode]))

    def _on_user_selection_changed(self, pan: int, tilt: int) -> None:
        t0 = time.perf_counter()
        self.model.set_user_selected_angles(pan, tilt)
        self._refresh_ghost_preview()
        self._refresh_angle_audit()
        self.model.update_slider_latency((time.perf_counter() - t0) * 1000.0)

    def _on_offline_preview_angles(self, pan: int, tilt: int) -> None:
        if self.model.is_connected:
            return
        self.platform_view.set_preview_angles(pan, tilt)
        self.model.set_user_selected_angles(pan, tilt)
        self._refresh_angle_audit()

    def _on_live_mode_changed(self, enabled: bool) -> None:
        if not enabled:
            self._sig_clear_angles.emit()
        self._refresh_ghost_preview()
        self.log_panel.append_entry(
            "INFO",
            self._msg(
                "Canlı servo kontrolü açıldı (≤ 10 Hz)." if enabled else "Onaylı servo kontrolüne geçildi.",
                "Live servo control enabled (≤ 10 Hz)." if enabled else "Switched to approved servo control.",
            ),
        )

    def _on_angle_command_requested(self, pan: int, tilt: int, force: bool) -> None:
        t0 = time.perf_counter()
        if not self.model.is_connected:
            return
        if self.model.current_mode != MODE_REMOTE:
            self.log_panel.append_entry(
                "WARNING",
                self._msg(
                    "Açı komutu yalnızca REMOTE modunda gönderilebilir.",
                    "Angle commands can only be sent in REMOTE mode.",
                ),
            )
            return
        self._sig_send_angle.emit(pan, tilt, force)
        self.model.update_slider_latency((time.perf_counter() - t0) * 1000.0)

    def _on_threshold_requested(self, start_pct: int, stop_pct: int) -> None:
        if not self.model.is_connected:
            return
        self._sig_send_cmd.emit(CMD_SET_THRESHOLD, bytes([start_pct, stop_pct]))

    def _on_stop_requested(self) -> None:
        if not self.model.is_connected:
            return
        if self.control_panel.chk_live.isChecked():
            self.control_panel.chk_live.setChecked(False)
        self._sig_send_stop.emit()

    def _on_resume_requested(self) -> None:
        if not self.model.is_connected:
            return
        self._sig_send_cmd.emit(CMD_RESUME, b"")

    def _refresh_ghost_preview(self) -> None:
        show = self.model.is_connected and self.model.current_mode == MODE_REMOTE
        self.platform_view.set_ghost_target(
            self.model.user_selected_pan,
            self.model.user_selected_tilt,
            show,
        )

    def _refresh_angle_audit(self) -> None:
        self.control_panel.update_angle_audit(
            sel_pan=self.model.user_selected_pan,
            sel_tilt=self.model.user_selected_tilt,
            sent_pan=self.model.sent_pan,
            sent_tilt=self.model.sent_tilt,
            stm_pan=self.model.stm32_target_pan,
            stm_tilt=self.model.stm32_target_tilt,
        )

    # ==================== DURUM ÇUBUĞU, TANILAMA VE KAPANIŞ ====================
    def _update_status_bar(self, force: bool = False) -> None:
        hz = self.model.measured_telem_hz
        crc = self.model.crc_errors
        to = self.model.timeouts

        self.log_panel.update_diagnostics(crc, to)

        t = self.theme_mgr.palette
        pkt = self.model.latest_packet
        warns = []
        if pkt is not None and self.model.is_connected:
            if pkt.comm_timeout:
                warns.append(tr("flag_timeout", self._lang))
            if pkt.estop_held:
                warns.append(tr("flag_estop", self._lang))

        state = self.model.connection_state
        if state == ConnectionState.ERROR:
            dot_col = t["warning"]
            left_txt = tr("sb_alert_err", self._lang, crc=crc, to=to)
        elif state == ConnectionState.CONNECTING:
            dot_col = t["warning"]
            left_txt = tr("sb_connecting", self._lang)
        elif state == ConnectionState.CONNECTED:
            if warns or to > 0:
                dot_col = t["warning"]
                warn_str = ", ".join(warns) if warns else f"Timeout {to}"
                left_txt = tr("sb_alert_warn", self._lang, warn=warn_str, hz=hz, crc=crc, to=to)
            elif self.model.simulation_mode:
                dot_col = t["remote"]
                left_txt = tr("sb_sim_normal", self._lang, hz=hz, crc=crc)
            else:
                dot_col = t["success"]
                left_txt = tr("sb_comm_normal", self._lang, hz=hz, crc=crc)
        else:
            dot_col = t["text_muted"]
            left_txt = tr("sb_offline", self._lang)

        self.status_dot.setStyleSheet(f"color: {dot_col}; font-size: 9px; background: transparent;")
        left_fg = dot_col if (state == ConnectionState.ERROR or warns) else t["text_muted"]
        self.status_left_lbl.setStyleSheet(f"color: {left_fg}; font-size: 12px; background: transparent;")

        if force or left_txt != self._last_sb_left:
            self.status_left_lbl.setText(left_txt)
            self._last_sb_left = left_txt

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.WindowStateChange:
            self.platform_view.set_window_minimized(bool(self.windowState() & Qt.WindowMinimized))
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self._status_timer.stop()
        if self._worker_thread.isRunning():
            QMetaObject.invokeMethod(self._worker, "shutdown", Qt.BlockingQueuedConnection)
            self._worker_thread.quit()
            self._worker_thread.wait(1200)
        event.accept()
