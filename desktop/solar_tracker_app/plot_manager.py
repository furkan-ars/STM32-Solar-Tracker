"""10 Hz canlı PyQtGraph grafik yöneticisi (v6.0 — NumPy ön-tahsisli tamponlar)."""

from __future__ import annotations

from collections import deque
from typing import Dict, Optional, Tuple

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import QEvent, QPointF, QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QFrame,
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .config import (
    DEFAULT_PLOT_WINDOW_S,
    LIGHT_THEME,
    PLOT_MAX_POINTS,
    PLOT_WINDOWS_S,
)
from .i18n import tr
from .protocol import TelemetryPacket
from .theme_manager import make_vector_icon, resolve_ui_font

_MAX_EVENT_MARKERS = 20


def _make_legend_swatch_icon(color_hex: str, kind: str = "dot", active: bool = True) -> QIcon:
    """Gösterge butonları için keskin renk noktası/çizgisi ikonu üretir."""
    pm = QPixmap(24, 20)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    col = QColor(color_hex)
    if not active:
        col.setAlpha(110)

    if kind == "dot":
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(6.0, 5.0), 3.1, 3.1)
    elif kind == "solid":
        p.setPen(QPen(col, 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(1.2, 5.0), QPointF(10.8, 5.0))
    elif kind == "dash":
        p.setPen(QPen(col, 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(1.2, 5.0), QPointF(4.6, 5.0))
        p.drawLine(QPointF(7.4, 5.0), QPointF(10.8, 5.0))
    elif kind == "dotline":
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        for cx in (2.2, 6.0, 9.8):
            p.drawEllipse(QPointF(cx, 5.0), 1.25, 1.25)

    p.end()
    return QIcon(pm)


class PlotManagerWidget(QFrame):
    """Tek kart içinde bağımsız zaman eksenli LDR (ADC) + Platform Açıları grafikleri."""

    _SERIES_SPECS: Tuple[Tuple[str, str, str, str], ...] = (
        ("tl", "ldr_tl", "ldr_tl", "dot"),
        ("tr", "ldr_tr", "ldr_tr", "dot"),
        ("bl", "ldr_bl", "ldr_bl", "dot"),
        ("br", "ldr_br", "ldr_br", "dot"),
        ("pan", "plot_pan_lbl", "plot_pan", "solid"),
        ("tilt", "plot_tilt_lbl", "plot_tilt", "solid"),
        ("pitch", "plot_pitch_lbl", "plot_pitch", "dash"),
        ("roll", "plot_roll_lbl", "plot_roll", "dotline"),
    )
    _LDR_PINS: Dict[str, str] = {
        "tl": "PA6",
        "tr": "PA1",
        "bl": "PA2",
        "br": "PA3",
    }

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._palette: Dict[str, str] = LIGHT_THEME
        self._lang: str = "tr"
        self._window_s: int = DEFAULT_PLOT_WINDOW_S
        self._paused_plots = set()
        self._auto_y: bool = False

        # Ön-tahsis edilmiş NumPy kayan pencere tamponları (her pakette list() tahsisi yok)
        self._n: int = 0
        self._t_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._tl_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._tr_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._bl_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._br_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._pan_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._tilt_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)

        self._mpu_n: int = 0
        self._mpu_t_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._pitch_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)
        self._roll_arr = np.empty(PLOT_MAX_POINTS, dtype=np.float64)

        self._event_markers: deque[Tuple[pg.InfiniteLine, pg.InfiniteLine, bool]] = deque(
            maxlen=_MAX_EVENT_MARKERS
        )
        self._legend_btns: Dict[str, QPushButton] = {}
        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._last_x_range: Optional[Tuple[float, float]] = None
        pg.setConfigOptions(antialias=True)
        self._build_ui()
        self.apply_theme(LIGHT_THEME)
        self.set_language("tr")

    @property
    def sample_count(self) -> int:
        return self._n

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 8)
        lay.setSpacing(4)

        # Üst başlık + zaman penceresi + Oto-Y + Canlı Takip
        hdr = QHBoxLayout()
        hdr.setSpacing(4)
        self._title_lbl = QLabel(tr("plot_title", self._lang))
        self._title_lbl.setObjectName("PanelTitle")
        self._title_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._title_lbl.setMinimumWidth(0)
        self._plot_header = hdr
        hdr.addWidget(self._title_lbl, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        hdr.addLayout(buttons)

        self._win_btns: Dict[int, QPushButton] = {}
        for sec in PLOT_WINDOWS_S:
            btn = QPushButton(f"{sec} sn")
            btn.setFixedHeight(26)
            btn.setObjectName("BtnChipActive" if sec == self._window_s else "BtnChip")
            btn.clicked.connect(lambda _checked=False, s=sec: self.set_time_window(s))
            buttons.addWidget(btn)
            self._win_btns[sec] = btn

        self._btn_auto_y = QPushButton(tr("plot_auto_y", self._lang))
        self._btn_auto_y.setCheckable(True)
        self._btn_auto_y.setChecked(False)
        self._btn_auto_y.setFixedHeight(26)
        self._btn_auto_y.setObjectName("BtnChip")
        self._btn_auto_y.setToolTip(tr("plot_auto_y_tip", self._lang))
        self._btn_auto_y.toggled.connect(self._on_auto_y_toggled)
        buttons.addWidget(self._btn_auto_y)

        self._btn_live = QPushButton(tr("plot_live", self._lang))
        self._btn_live.setObjectName("BtnOutline")
        self._btn_live.setFixedHeight(26)
        self._btn_live.clicked.connect(self.resume_live_follow)
        buttons.addWidget(self._btn_live)
        lay.addLayout(hdr)

        # 1. Grafik: LDR Sensörleri (0–4095 ADC)
        self.plot_ldr = pg.PlotWidget()
        self.plot_ldr.setMinimumHeight(90)
        self.plot_ldr.setYRange(0, 4150, padding=0.02)
        self.plot_ldr.setLabel("left", tr("plot_ldr_y", self._lang))
        self.plot_ldr.getAxis("left").setWidth(76)
        self.plot_ldr.getAxis("left").setStyle(tickTextOffset=6)
        self.plot_ldr.setLabel("bottom", tr("plot_x_time", self._lang))
        self.plot_ldr.showGrid(x=True, y=True, alpha=0.14)
        self.plot_ldr.getViewBox().sigRangeChangedManually.connect(
            lambda _mask: self._on_manual_zoom(self.plot_ldr)
        )
        self.plot_ldr.installEventFilter(self)

        self.c_tl = self.plot_ldr.plot([], [], name="Sol Üst")
        self.c_tr = self.plot_ldr.plot([], [], name="Sağ Üst")
        self.c_bl = self.plot_ldr.plot([], [], name="Sol Alt")
        self.c_br = self.plot_ldr.plot([], [], name="Sağ Alt")
        lay.addWidget(self.plot_ldr, 3)

        # 1. Grafik tıklanabilir legend şeridi
        ldr_strip = QHBoxLayout()
        ldr_strip.setContentsMargins(0, 0, 0, 2)
        ldr_strip.setSpacing(5)
        ldr_strip.addStretch()
        for key in ("tl", "tr", "bl", "br"):
            ldr_strip.addWidget(self._create_legend_chip(key))
        ldr_strip.addStretch()
        lay.addLayout(ldr_strip)

        div = QFrame()
        div.setObjectName("DividerH")
        lay.addWidget(div)

        # 2. Grafik başlığı + Hover Okuma
        ang_hdr = QHBoxLayout()
        ang_hdr.setContentsMargins(0, 2, 0, 0)
        ang_hdr.setSpacing(6)
        self._ang_title_lbl = QLabel(tr("plot_ang_title", self._lang))
        self._ang_title_lbl.setObjectName("SectionTitle")
        ang_hdr.addWidget(self._ang_title_lbl)

        self._hover_lbl = QLabel("")
        self._hover_lbl.setObjectName("PinTag")
        self._hover_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._hover_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._hover_lbl.setMinimumWidth(0)
        ang_hdr.addWidget(self._hover_lbl, 1)
        lay.addLayout(ang_hdr)

        # 2. Grafik: Pan / Tilt / MPU6050
        self.plot_ang = pg.PlotWidget()
        self.plot_ang.setMinimumHeight(82)
        self.plot_ang.setYRange(-60, 175, padding=0.03)
        self.plot_ang.setLabel("left", tr("plot_ang_y", self._lang))
        self.plot_ang.setLabel("bottom", tr("plot_x_time", self._lang))
        self.plot_ang.getAxis("left").setWidth(62)
        self.plot_ang.getAxis("left").setStyle(tickTextOffset=6)
        self.plot_ang.showGrid(x=True, y=True, alpha=0.14)
        self.plot_ang.getViewBox().sigRangeChangedManually.connect(
            lambda _mask: self._on_manual_zoom(self.plot_ang)
        )
        self.plot_ang.installEventFilter(self)

        self.plot_ldr.setXRange(0.0, float(self._window_s), padding=0.0)
        self.plot_ang.setXRange(0.0, float(self._window_s), padding=0.0)

        self.c_pan = self.plot_ang.plot([], [], name="Pan")
        self.c_tilt = self.plot_ang.plot([], [], name="Tilt")
        self.c_pitch = self.plot_ang.plot([], [], name="Pitch")
        self.c_roll = self.plot_ang.plot([], [], name="Roll")
        lay.addWidget(self.plot_ang, 2)

        # 2. Grafik tıklanabilir legend şeridi
        ang_strip = QHBoxLayout()
        ang_strip.setContentsMargins(0, 0, 0, 0)
        ang_strip.setSpacing(5)
        ang_strip.addStretch()
        for key in ("pan", "tilt", "pitch", "roll"):
            ang_strip.addWidget(self._create_legend_chip(key))
        ang_strip.addStretch()
        lay.addLayout(ang_strip)

        self._curves = {
            "tl": self.c_tl,
            "tr": self.c_tr,
            "bl": self.c_bl,
            "br": self.c_br,
            "pan": self.c_pan,
            "tilt": self.c_tilt,
            "pitch": self.c_pitch,
            "roll": self.c_roll,
        }

        # Fare çizgi artısı (hover crosshair)
        self._cross_ldr_v = pg.InfiniteLine(angle=90, movable=False)
        self._cross_ldr_h = pg.InfiniteLine(angle=0, movable=False)
        self._cross_ang_v = pg.InfiniteLine(angle=90, movable=False)
        self._cross_ang_h = pg.InfiniteLine(angle=0, movable=False)
        for line in (self._cross_ldr_v, self._cross_ldr_h):
            line.setVisible(False)
            self.plot_ldr.addItem(line, ignoreBounds=True)
        for line in (self._cross_ang_v, self._cross_ang_h):
            line.setVisible(False)
            self.plot_ang.addItem(line, ignoreBounds=True)

        self._proxy_ldr = pg.SignalProxy(
            self.plot_ldr.scene().sigMouseMoved,
            rateLimit=30,
            slot=self._on_ldr_mouse_moved,
        )
        self._proxy_ang = pg.SignalProxy(
            self.plot_ang.scene().sigMouseMoved,
            rateLimit=30,
            slot=self._on_ang_mouse_moved,
        )

        self._update_live_btn_style()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        direction = QBoxLayout.TopToBottom if self.width() < 535 else QBoxLayout.LeftToRight
        if self._plot_header.direction() != direction:
            self._plot_header.setDirection(direction)

    def _create_legend_chip(self, key: str) -> QPushButton:
        btn = QPushButton()
        btn.setCheckable(True)
        btn.setChecked(True)
        btn.setFixedHeight(22)
        btn.setIconSize(QSize(12, 10))
        btn.setObjectName("BtnLegendChip")
        btn.toggled.connect(lambda checked, k=key: self._on_legend_toggled(k, checked))
        self._legend_btns[key] = btn
        return btn

    def _legend_label_for(self, key: str) -> str:
        spec_map = {k: text_key for k, text_key, _pal_key, _kind in self._SERIES_SPECS}
        base = tr(spec_map[key], self._lang)
        return base

    def _refresh_legend_icons(self) -> None:
        for key, _text_key, pal_key, kind in self._SERIES_SPECS:
            btn = self._legend_btns.get(key)
            if btn is None:
                continue
            btn.setIcon(_make_legend_swatch_icon(self._palette[pal_key], kind, active=btn.isChecked()))

    def _on_legend_toggled(self, key: str, checked: bool) -> None:
        curve = self._curves.get(key)
        if curve is not None:
            curve.setVisible(checked)
        btn = self._legend_btns.get(key)
        if btn is not None:
            btn.setObjectName("BtnLegendChip" if checked else "BtnLegendChipOff")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._refresh_legend_icons()

    def _on_auto_y_toggled(self, enabled: bool) -> None:
        self._auto_y = bool(enabled)
        self._btn_auto_y.setObjectName("BtnChipActive" if self._auto_y else "BtnChip")
        self._btn_auto_y.style().unpolish(self._btn_auto_y)
        self._btn_auto_y.style().polish(self._btn_auto_y)

        if self._auto_y:
            self.plot_ldr.enableAutoRange(axis="y", enable=True)
            self.plot_ang.enableAutoRange(axis="y", enable=True)
        else:
            self.plot_ldr.enableAutoRange(axis="y", enable=False)
            self.plot_ang.enableAutoRange(axis="y", enable=False)
            self.plot_ldr.setYRange(0, 4150, padding=0.02)
            self.plot_ang.setYRange(-60, 175, padding=0.03)

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        bg = palette["card"]
        fg = palette["text_muted"]

        for pw in (self.plot_ldr, self.plot_ang):
            pw.getPlotItem().hideButtons()
            pw.setFrameShape(QFrame.NoFrame)
            pw.setAttribute(Qt.WA_MacShowFocusRect, False)
            pw.setBackground(bg)
            for axis_name in ("left", "bottom"):
                ax = pw.getAxis(axis_name)
                ax.setPen(fg)
                ax.setTextPen(fg)

        self.c_tl.setPen(pg.mkPen(palette["ldr_tl"], width=1.8))
        self.c_tr.setPen(pg.mkPen(palette["ldr_tr"], width=1.8))
        self.c_bl.setPen(pg.mkPen(palette["ldr_bl"], width=1.8))
        self.c_br.setPen(pg.mkPen(palette["ldr_br"], width=1.8))

        self.c_pan.setPen(pg.mkPen(palette["plot_pan"], width=1.8))
        self.c_tilt.setPen(pg.mkPen(palette["plot_tilt"], width=1.8))
        self.c_pitch.setPen(pg.mkPen(palette["plot_pitch"], width=1.6, style=Qt.DashLine))
        self.c_roll.setPen(pg.mkPen(palette["plot_roll"], width=1.6, style=Qt.DotLine))

        cross_col = QColor(fg)
        cross_col.setAlpha(125)
        cross_pen = pg.mkPen(cross_col, width=1.0, style=Qt.DashLine)
        for line in (
            self._cross_ldr_v,
            self._cross_ldr_h,
            self._cross_ang_v,
            self._cross_ang_h,
        ):
            line.setPen(cross_pen)

        for ang_line, ldr_line, is_stop in self._event_markers:
            col = palette["danger"] if is_stop else palette["accent"]
            ang_line.setPen(pg.mkPen(col, width=1.2, style=Qt.DashLine))
            ldr_col = QColor(col)
            ldr_col.setAlpha(140)
            ldr_line.setPen(pg.mkPen(ldr_col, width=1.0, style=Qt.DashLine))

        self._refresh_legend_icons()
        self._btn_live.setIcon(make_vector_icon("reset", palette["text"], 14))
        self._update_live_btn_style()

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "tr"
        self._title_lbl.setText(tr("plot_title", self._lang))
        self._ang_title_lbl.setText(tr("plot_ang_title", self._lang))

        unit = "s" if self._lang == "en" else "sn"
        for sec, btn in self._win_btns.items():
            btn.setText(f"{sec} {unit}")

        self._btn_auto_y.setText(tr("plot_auto_y", self._lang))
        self._btn_auto_y.setToolTip(tr("plot_auto_y_tip", self._lang))

        for key, btn in self._legend_btns.items():
            btn.setText(self._legend_label_for(key))

        self.plot_ldr.setLabel("left", tr("plot_ldr_y", self._lang))
        self.plot_ang.setLabel("left", tr("plot_ang_y", self._lang))
        self.plot_ldr.setLabel("bottom", tr("plot_x_time", self._lang))
        self.plot_ang.setLabel("bottom", tr("plot_x_time", self._lang))

        self._update_live_btn_style()

    def set_time_window(self, seconds: int) -> None:
        self._window_s = seconds
        for sec, btn in self._win_btns.items():
            btn.setObjectName("BtnChipActive" if sec == seconds else "BtnChip")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._paused_plots.clear()
        self._last_x_range = None
        self._update_live_btn_style()
        self._apply_x_window()

    @property
    def _live_follow(self) -> bool:
        return not self._paused_plots

    def _on_manual_zoom(self, plot) -> None:
        if plot not in self._paused_plots:
            self._paused_plots.add(plot)
            self._update_live_btn_style()

    def resume_live_follow(self) -> None:
        self._paused_plots.clear()
        self._last_x_range = None
        if self._btn_auto_y.isChecked():
            self.plot_ldr.enableAutoRange(axis="y", enable=True)
            self.plot_ang.enableAutoRange(axis="y", enable=True)
        else:
            self.plot_ldr.setYRange(0, 4150, padding=0.02)
            self.plot_ang.setYRange(-60, 175, padding=0.03)
        self._apply_x_window()
        self._update_live_btn_style()

    def _update_live_btn_style(self) -> None:
        if self._live_follow:
            self._btn_live.setText(tr("plot_live", self._lang))
            self._btn_live.setObjectName("BtnOutline")
        else:
            self._btn_live.setText(tr("plot_resume_live", self._lang))
            self._btn_live.setObjectName("BtnPrimary")
        self._btn_live.style().unpolish(self._btn_live)
        self._btn_live.style().polish(self._btn_live)

    def _apply_x_window(self) -> None:
        if self._n == 0:
            rng = (0.0, float(self._window_s))
        else:
            t_end = float(self._t_arr[self._n - 1])
            t_start = max(0.0, t_end - float(self._window_s))
            t_right = max(float(self._window_s), t_end)
            rng = (round(t_start, 3), round(t_right, 3))
        if rng != self._last_x_range:
            self._last_x_range = rng
            for plot in (self.plot_ldr, self.plot_ang):
                if plot not in self._paused_plots:
                    plot.setXRange(*rng, padding=0.0)

    def add_event_marker(self, elapsed_s: float, label: str, is_stop: bool = False) -> None:
        """Grafiklere en fazla 20 adet sınırlı olay/mod işaretçisi ekler."""
        while len(self._event_markers) >= _MAX_EVENT_MARKERS:
            old_ang, old_ldr, _ = self._event_markers.popleft()
            self.plot_ang.removeItem(old_ang)
            self.plot_ldr.removeItem(old_ldr)

        color = self._palette["danger"] if is_stop else self._palette["accent"]
        ang_pen = pg.mkPen(color, width=1.2, style=Qt.DashLine)
        ldr_col = QColor(color)
        ldr_col.setAlpha(140)
        ldr_pen = pg.mkPen(ldr_col, width=1.0, style=Qt.DashLine)

        ang_line = pg.InfiniteLine(
            pos=elapsed_s,
            angle=90,
            movable=False,
            pen=ang_pen,
        )
        ldr_line = pg.InfiniteLine(
            pos=elapsed_s,
            angle=90,
            movable=False,
            pen=ldr_pen,
        )
        for line in (ang_line, ldr_line):
            line.setToolTip(f"{label} · {elapsed_s:.1f} s")
            line.setZValue(-1)
        self.plot_ang.addItem(ang_line, ignoreBounds=True)
        self.plot_ldr.addItem(ldr_line, ignoreBounds=True)
        self._event_markers.append((ang_line, ldr_line, is_stop))

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Leave and obj in (self.plot_ldr, self.plot_ang):
            self._hide_crosshairs()
        return super().eventFilter(obj, event)

    def _hide_crosshairs(self) -> None:
        for line in (
            self._cross_ldr_v,
            self._cross_ldr_h,
            self._cross_ang_v,
            self._cross_ang_h,
        ):
            if line.isVisible():
                line.setVisible(False)
        if self._hover_lbl.text():
            self._hover_lbl.setText("")

    @staticmethod
    def _nearest_index(arr: np.ndarray, count: int, x: float) -> Optional[int]:
        if count == 0:
            return None
        sl = arr[:count]
        pos = int(np.searchsorted(sl, x, side="left"))
        if pos == 0:
            return 0
        if pos >= count:
            return count - 1
        return pos if abs(sl[pos] - x) < abs(x - sl[pos - 1]) else (pos - 1)

    def _on_ldr_mouse_moved(self, evt) -> None:
        self._handle_hover(evt[0], is_ldr=True)

    def _on_ang_mouse_moved(self, evt) -> None:
        self._handle_hover(evt[0], is_ldr=False)

    def _handle_hover(self, pos: QPointF, is_ldr: bool) -> None:
        plot = self.plot_ldr if is_ldr else self.plot_ang
        vb = plot.getViewBox()
        if not vb.sceneBoundingRect().contains(pos):
            self._hide_crosshairs()
            return

        pt = vb.mapSceneToView(pos)
        x = float(pt.x())
        y = float(pt.y())

        for active, vertical, horizontal in (
            (is_ldr, self._cross_ldr_v, self._cross_ldr_h),
            (not is_ldr, self._cross_ang_v, self._cross_ang_h),
        ):
            vertical.setVisible(active)
            horizontal.setVisible(active)
            if active:
                vertical.setPos(x)
                horizontal.setPos(y)

        idx = self._nearest_index(self._t_arr, self._n, x)
        if idx is None:
            unit = "ADC" if is_ldr else "°"
            val_fmt = f"{y:.0f}" if is_ldr else f"{y:.1f}"
            self._hover_lbl.setText(f"t={x:.1f}s · {val_fmt} {unit}")
            return

        t_s = float(self._t_arr[idx])
        if is_ldr:
            self._hover_lbl.setText(
                f"t={t_s:.1f}s · {int(self._tl_arr[idx])}/{int(self._tr_arr[idx])}/"
                f"{int(self._bl_arr[idx])}/{int(self._br_arr[idx])} ADC"
            )
        else:
            txt = f"t={t_s:.1f}s · Pan:{int(self._pan_arr[idx])}° Tilt:{int(self._tilt_arr[idx])}°"
            m_idx = self._nearest_index(self._mpu_t_arr, self._mpu_n, t_s)
            if m_idx is not None and abs(float(self._mpu_t_arr[m_idx]) - t_s) <= 0.25:
                txt += f" P:{self._pitch_arr[m_idx]:.1f}° R:{self._roll_arr[m_idx]:.1f}°"
            self._hover_lbl.setText(txt)

    @staticmethod
    def _push_buf(arr: np.ndarray, count: int, val: float) -> int:
        if count < PLOT_MAX_POINTS:
            arr[count] = val
            return count + 1
        arr[:-1] = arr[1:]
        arr[-1] = val
        return PLOT_MAX_POINTS

    def append_sample(self, elapsed_s: float, pkt: TelemetryPacket) -> None:
        """Yeni 10 Hz telemetri örneğini ön-tahsisli NumPy dilimleriyle mevcut PlotDataItem'lara yazar."""
        n = self._n
        self._n = self._push_buf(self._t_arr, n, elapsed_s)
        self._push_buf(self._tl_arr, n, float(pkt.ldr_tl))
        self._push_buf(self._tr_arr, n, float(pkt.ldr_tr))
        self._push_buf(self._bl_arr, n, float(pkt.ldr_bl))
        self._push_buf(self._br_arr, n, float(pkt.ldr_br))
        self._push_buf(self._pan_arr, n, float(pkt.pan_target))
        self._push_buf(self._tilt_arr, n, float(pkt.tilt_target))

        k = self._n
        t_sl = self._t_arr[:k]
        self.c_tl.setData(t_sl, self._tl_arr[:k], skipFiniteCheck=True)
        self.c_tr.setData(t_sl, self._tr_arr[:k], skipFiniteCheck=True)
        self.c_bl.setData(t_sl, self._bl_arr[:k], skipFiniteCheck=True)
        self.c_br.setData(t_sl, self._br_arr[:k], skipFiniteCheck=True)
        self.c_pan.setData(t_sl, self._pan_arr[:k], skipFiniteCheck=True)
        self.c_tilt.setData(t_sl, self._tilt_arr[:k], skipFiniteCheck=True)

        if pkt.mpu_present and pkt.mpu_pitch_deg is not None and pkt.mpu_roll_deg is not None:
            mn = self._mpu_n
            self._mpu_n = self._push_buf(self._mpu_t_arr, mn, elapsed_s)
            self._push_buf(self._pitch_arr, mn, float(pkt.mpu_pitch_deg))
            self._push_buf(self._roll_arr, mn, float(pkt.mpu_roll_deg))
            mk = self._mpu_n
            mt_sl = self._mpu_t_arr[:mk]
            self.c_pitch.setData(mt_sl, self._pitch_arr[:mk], skipFiniteCheck=True)
            self.c_roll.setData(mt_sl, self._roll_arr[:mk], skipFiniteCheck=True)
        elif self._mpu_n > 0:
            self._mpu_n = 0
            self.c_pitch.setData([], [])
            self.c_roll.setData([], [])

        if len(self._paused_plots) < 2:
            self._apply_x_window()
