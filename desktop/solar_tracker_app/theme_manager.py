"""Tema yöneticisi, QSS üreteci, font yardımcıları ve sade vektörel ikonlar (v6.0)."""

from __future__ import annotations

import math
from typing import Dict, Tuple

from PyQt5.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPen, QPixmap

from .config import DARK_THEME, LIGHT_THEME

_UI_FONT_CANDIDATES: Tuple[str, ...] = (
    "Inter",
    "SF Pro Text",
    "SF Pro Display",
    "Segoe UI",
    "Helvetica Neue",
    "Arial",
)
_MONO_FONT_CANDIDATES: Tuple[str, ...] = (
    "JetBrains Mono",
    "SF Mono",
    "Menlo",
    "Consolas",
    "Monaco",
    "Courier New",
)

_CACHED_FAMILIES: set[str] | None = None


def _installed_font_families() -> set[str]:
    """QApplication hazır olduğunda sistemde kurulu font ailelerini önbellekleyip döndürür."""
    global _CACHED_FAMILIES
    if _CACHED_FAMILIES is not None:
        return _CACHED_FAMILIES
    if QCoreApplication.instance() is None:
        return set()
    _CACHED_FAMILIES = set(QFontDatabase().families())
    return _CACHED_FAMILIES


def resolve_ui_font(size_px: int, weight: int = QFont.Normal, monospace: bool = False) -> QFont:
    """Sistemde kurulu en iyi UI veya monospace fontunu seçer (eksik font taraması yapmaz)."""
    available = _installed_font_families()
    candidates = _MONO_FONT_CANDIDATES if monospace else _UI_FONT_CANDIDATES
    chosen = next(
        (name for name in candidates if name in available),
        "Menlo" if monospace else "Helvetica Neue",
    )
    font = QFont(chosen)
    font.setPixelSize(size_px)
    font.setWeight(weight)
    if monospace:
        font.setStyleHint(QFont.Monospace)
    return font


def _resolved_font_stack(monospace: bool = False) -> str:
    """Yalnızca sistemde gerçekten kurulu font ailelerinden QSS stack üretir (literal generic yok)."""
    available = _installed_font_families()
    candidates = _MONO_FONT_CANDIDATES if monospace else _UI_FONT_CANDIDATES
    installed = [f'"{name}"' for name in candidates if name in available]
    if not installed:
        fallback = "Menlo" if monospace else "Helvetica Neue"
        installed = [f'"{fallback}"']
    return ", ".join(installed)


def make_vector_icon(kind: str, color_hex: str, size: int = 16) -> QIcon:
    """Emoji yerine keskin vektörel UI ikonları üretir."""
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color_hex), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = float(size)
    c = s / 2.0

    if kind == "refresh":
        p.drawArc(QRectF(2.5, 2.5, s - 5.0, s - 5.0), 40 * 16, 275 * 16)
        p.drawLine(QPointF(s - 3.2, 2.4), QPointF(s - 3.2, 6.2))
        p.drawLine(QPointF(s - 3.2, 6.2), QPointF(s - 7.0, 6.2))
    elif kind == "sun":
        p.drawEllipse(QPointF(c, c), 3.0, 3.0)
        for deg in range(0, 360, 45):
            r = math.radians(deg)
            p.drawLine(
                QPointF(c + 4.9 * math.cos(r), c + 4.9 * math.sin(r)),
                QPointF(c + 6.6 * math.cos(r), c + 6.6 * math.sin(r)),
            )
    elif kind == "moon":
        path = QPainterPath()
        path.moveTo(c + 1.5, 2.6)
        path.arcTo(QRectF(2.8, 2.8, s - 5.6, s - 5.6), 75, 225)
        path.quadTo(c - 1.5, c + 1.0, c + 1.5, 2.6)
        p.drawPath(path)
    elif kind == "stop":
        p.drawEllipse(QPointF(c, c), c - 2.2, c - 2.2)
        p.drawRect(QRectF(c - 2.5, c - 2.5, 5.0, 5.0))
    elif kind == "play":
        path = QPainterPath()
        path.moveTo(5.2, 3.2)
        path.lineTo(s - 3.6, c)
        path.lineTo(5.2, s - 3.2)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "ping":
        p.drawArc(QRectF(2.5, 2.5, s - 5.0, s - 5.0), 35 * 16, 110 * 16)
        p.drawArc(QRectF(5.0, 5.0, s - 10.0, s - 10.0), 35 * 16, 110 * 16)
        p.setBrush(QColor(color_hex))
        p.drawEllipse(QPointF(c, c + 2.8), 1.5, 1.5)
    elif kind == "link":
        p.drawRoundedRect(QRectF(2.5, c - 2.4, 6.2, 4.8), 2.3, 2.3)
        p.drawRoundedRect(QRectF(s - 8.7, c - 2.4, 6.2, 4.8), 2.3, 2.3)
        p.drawLine(QPointF(6.8, c), QPointF(s - 6.8, c))
    elif kind == "reset":
        p.drawRect(QRectF(3.0, 3.0, s - 6.0, s - 6.0))
        p.drawLine(QPointF(c, 5.2), QPointF(c, s - 5.2))
        p.drawLine(QPointF(5.2, c), QPointF(s - 5.2, c))
    elif kind == "camera_reset":
        p.drawArc(QRectF(2.8, 2.8, s - 5.6, s - 5.6), 30 * 16, 285 * 16)
        p.drawLine(QPointF(s - 3.6, 2.6), QPointF(s - 3.6, 6.2))
        p.drawLine(QPointF(s - 3.6, 6.2), QPointF(s - 7.0, 5.6))
        p.setBrush(QColor(color_hex))
        p.drawEllipse(QPointF(c, c), 1.7, 1.7)
    elif kind == "expand":
        p.drawLine(QPointF(s - 6.5, 3.0), QPointF(s - 3.0, 3.0))
        p.drawLine(QPointF(s - 3.0, 3.0), QPointF(s - 3.0, 6.5))
        p.drawLine(QPointF(c + 1.0, c - 1.0), QPointF(s - 3.2, 3.2))
        p.drawLine(QPointF(3.0, s - 6.5), QPointF(3.0, s - 3.0))
        p.drawLine(QPointF(3.0, s - 3.0), QPointF(6.5, s - 3.0))
        p.drawLine(QPointF(c - 1.0, c + 1.0), QPointF(3.2, s - 3.2))
    elif kind == "collapse":
        p.drawLine(QPointF(c + 1.0, c - 1.0), QPointF(c + 4.5, c - 1.0))
        p.drawLine(QPointF(c + 1.0, c - 1.0), QPointF(c + 1.0, c - 4.5))
        p.drawLine(QPointF(c + 1.2, c - 1.2), QPointF(s - 2.8, 2.8))
        p.drawLine(QPointF(c - 1.0, c + 1.0), QPointF(c - 4.5, c + 1.0))
        p.drawLine(QPointF(c - 1.0, c + 1.0), QPointF(c - 1.0, c + 4.5))
        p.drawLine(QPointF(c - 1.2, c + 1.2), QPointF(2.8, s - 2.8))
    elif kind == "chevron_down":
        p.drawLine(QPointF(3.5, 5.8), QPointF(c, s - 5.2))
        p.drawLine(QPointF(c, s - 5.2), QPointF(s - 3.5, 5.8))
    elif kind == "chevron_right":
        p.drawLine(QPointF(5.8, 3.5), QPointF(s - 5.2, c))
        p.drawLine(QPointF(s - 5.2, c), QPointF(5.8, s - 3.5))
    elif kind == "terminal":
        p.drawRoundedRect(QRectF(2.2, 3.0, s - 4.4, s - 6.0), 2.2, 2.2)
        p.drawLine(QPointF(4.8, 6.2), QPointF(7.2, c))
        p.drawLine(QPointF(7.2, c), QPointF(4.8, s - 6.2))
        p.drawLine(QPointF(8.6, s - 5.8), QPointF(11.6, s - 5.8))
    elif kind == "chip":
        p.drawRoundedRect(QRectF(4.2, 4.2, s - 8.4, s - 8.4), 1.6, 1.6)
        p.drawRect(QRectF(6.4, 6.4, s - 12.8, s - 12.8))
        for off in (6.2, s - 6.2):
            p.drawLine(QPointF(off, 2.2), QPointF(off, 4.0))
            p.drawLine(QPointF(off, s - 4.0), QPointF(off, s - 2.2))
            p.drawLine(QPointF(2.2, off), QPointF(4.0, off))
            p.drawLine(QPointF(s - 4.0, off), QPointF(s - 2.2, off))
    elif kind == "sliders":
        for y_pos, knob_x in ((4.5, 6.0), (8.0, 10.5), (11.5, 5.2)):
            p.drawLine(QPointF(2.6, y_pos), QPointF(s - 2.6, y_pos))
            p.drawLine(QPointF(knob_x, y_pos - 1.5), QPointF(knob_x, y_pos + 1.5))
    elif kind == "trash":
        p.drawLine(QPointF(3.2, 4.4), QPointF(s - 3.2, 4.4))
        p.drawRect(QRectF(4.6, 4.4, s - 9.2, s - 7.2))
        p.drawLine(QPointF(6.2, 2.6), QPointF(s - 6.2, 2.6))

    p.end()
    return QIcon(pm)


class ThemeManager:
    """Açık (varsayılan) ve koyu tema paletlerini ve v6.0 QSS stilini yönetir."""

    def __init__(self, dark: bool = False):
        self.dark = dark

    @property
    def palette(self) -> Dict[str, str]:
        return DARK_THEME if self.dark else LIGHT_THEME

    def set_dark(self, dark: bool) -> Dict[str, str]:
        self.dark = dark
        return self.palette

    def toggle(self) -> Dict[str, str]:
        self.dark = not self.dark
        return self.palette

    def build_qss(self) -> str:
        t = self.palette
        ui_stack = _resolved_font_stack(monospace=False)
        mono_stack = _resolved_font_stack(monospace=True)
        accent_btn = t.get("accent_btn", t["accent"])
        success_btn = "#16A34A" if self.dark else t["success"]
        danger_btn = "#DC2626" if self.dark else t["danger"]
        chip_fg = t["text_muted"] if self.dark else t["neutral_fg"]
        warn_fg = "#FDE68A" if self.dark else "#92400E"
        info_fg = "#DBEAFE" if self.dark else "#1E40AF"

        return f"""
        QMainWindow, QDialog {{
            background-color: {t["bg"]};
            color: {t["text"]};
            font-family: {ui_stack};
        }}
        QWidget {{
            color: {t["text"]};
            font-family: {ui_stack};
        }}
        QScrollArea {{
            background-color: transparent;
            border: none;
        }}
        QScrollArea > QWidget > QWidget {{
            background-color: transparent;
        }}
        QFrame#Panel {{
            background-color: {t["card"]};
            border: 1px solid {t["border"]};
            border-radius: 14px;
        }}
        QFrame#SurfaceCard {{
            background-color: {t["surface"]};
            border: 1px solid {t["border"]};
            border-radius: 10px;
        }}
        QFrame#SensorCard {{
            background-color: {t["card"]};
            border: 1px solid {t["border"]};
            border-radius: 12px;
        }}
        QFrame#SegContainer {{
            background-color: {t["surface"]};
            border: 1px solid {t["border"]};
            border-radius: 10px;
        }}
        QFrame#ModeStatusAuto {{
            background-color: {t["success_bg"]};
            border: 1px solid {t["success"]};
            border-radius: 10px;
        }}
        QFrame#ModeStatusLocal {{
            background-color: {t["local_bg"]};
            border: 1px solid {t["accent"]};
            border-radius: 10px;
        }}
        QFrame#ModeStatusStop {{
            background-color: {t["danger_bg"]};
            border: 1px solid {t["danger"]};
            border-radius: 10px;
        }}
        QFrame#DividerH {{
            background-color: {t["border"]};
            max-height: 1px;
            min-height: 1px;
        }}
        QFrame#DividerV {{
            background-color: {t["border"]};
            max-width: 1px;
            min-width: 1px;
        }}
        QLabel {{
            background-color: transparent;
            color: {t["text"]};
            font-size: 13px;
            font-weight: 400;
        }}
        QLabel#AppTitle {{
            background-color: transparent;
            color: {t["text"]};
            font-size: 24px;
            font-weight: 700;
        }}
        QLabel#AppVersionTag {{
            background-color: transparent;
            color: {t["text_muted"]};
            font-size: 13px;
            font-weight: 600;
        }}
        QLabel#PanelTitle {{
            background-color: transparent;
            color: {t["text"]};
            font-size: 16px;
            font-weight: 600;
        }}
        QLabel#SectionTitle {{
            background-color: transparent;
            color: {t["text"]};
            font-size: 13px;
            font-weight: 600;
        }}
        QLabel#Muted {{
            background-color: transparent;
            color: {t["text_muted"]};
            font-size: 12px;
            font-weight: 400;
        }}
        QLabel#LdrValue {{
            background-color: transparent;
            color: {t["text"]};
            font-family: {mono_stack};
            font-size: 31px;
            font-weight: 600;
        }}
        QLabel#PanAngleValue {{
            background-color: transparent;
            color: {t["pan_color"]};
            font-family: {mono_stack};
            font-size: 29px;
            font-weight: 600;
        }}
        QLabel#TiltAngleValue {{
            background-color: transparent;
            color: {t["tilt_color"]};
            font-family: {mono_stack};
            font-size: 29px;
            font-weight: 600;
        }}
        QLabel#AngleValue {{
            background-color: transparent;
            color: {t["text"]};
            font-family: {mono_stack};
            font-size: 26px;
            font-weight: 600;
        }}
        QLabel#MpuValue {{
            background-color: transparent;
            color: {t["text"]};
            font-family: {mono_stack};
            font-size: 20px;
            font-weight: 500;
        }}
        QLabel#ErrValue {{
            background-color: transparent;
            color: {t["text"]};
            font-family: {mono_stack};
            font-size: 24px;
            font-weight: 600;
        }}
        QLabel#MetricValue {{
            background-color: transparent;
            color: {t["text"]};
            font-family: {mono_stack};
            font-size: 18px;
            font-weight: 600;
        }}
        QLabel#CardTitle {{
            background-color: transparent;
            color: {t["text_muted"]};
            font-size: 12px;
            font-weight: 600;
        }}
        QLabel#CardSub {{
            background-color: transparent;
            color: {t["text_muted"]};
            font-size: 11px;
            font-weight: 400;
        }}
        QLabel#PinTag {{
            background-color: transparent;
            color: {t["text_muted"]};
            font-family: {mono_stack};
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel#PinPill {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
            border-radius: 6px;
            padding: 1px 6px;
            font-family: {mono_stack};
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel#BannerWarn {{
            background-color: {t["warning_bg"]};
            color: {warn_fg};
            border: 1px solid {t["warning"]};
            border-radius: 8px;
            padding: 6px 9px;
            font-size: 12px;
            font-weight: 600;
        }}
        QLabel#BannerInfo {{
            background-color: {t["local_bg"]};
            color: {info_fg};
            border: 1px solid {t["accent"]};
            border-radius: 8px;
            padding: 6px 9px;
            font-size: 12px;
            font-weight: 600;
        }}
        QComboBox {{
            background-color: {t["card"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
            border-radius: 8px;
            padding: 0px 10px;
            min-height: 32px;
            font-size: 13px;
            font-weight: 500;
        }}
        QSpinBox {{
            background-color: {t["card"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
            border-radius: 8px;
            padding: 2px 6px;
            min-height: 28px;
            font-family: {mono_stack};
            font-size: 13px;
            font-weight: 600;
        }}
        QComboBox:hover, QSpinBox:hover {{
            border-color: {t["accent"]};
        }}
        QComboBox:disabled, QSpinBox:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
        }}
        QComboBox QAbstractItemView {{
            background-color: {t["card"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
            selection-background-color: {accent_btn};
            selection-color: #FFFFFF;
        }}
        QCheckBox {{
            spacing: 7px;
            font-size: 13px;
            font-weight: 600;
            color: {t["text"]};
            background-color: transparent;
        }}
        QCheckBox:disabled {{
            color: {t["text_muted"]};
        }}
        QCheckBox::indicator {{
            width: 16px;
            height: 16px;
            border-radius: 4px;
            border: 1px solid {t["border"]};
            background-color: {t["card"]};
        }}
        QCheckBox::indicator:checked {{
            background-color: {accent_btn};
            border-color: {accent_btn};
        }}
        QPushButton {{
            border: 1px solid transparent;
            border-radius: 8px;
            padding: 0px 12px;
            font-size: 13px;
            font-weight: 600;
            color: #FFFFFF;
        }}
        QPushButton[compact="true"] {{
            padding: 0px 4px;
            font-size: 12px;
        }}
        QPushButton:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnOutline {{
            background-color: {t["card"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnOutline:hover {{
            background-color: {t["surface"]};
            border-color: {t["accent"]};
        }}
        QPushButton#BtnOutline:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnSoft {{
            background-color: {t["surface"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnSoft:hover {{
            border-color: {t["accent"]};
        }}
        QPushButton#BtnSoft:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnIconFloat {{
            background-color: {t["card"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
            border-radius: 7px;
            padding: 0px;
        }}
        QPushButton#BtnIconFloat:hover {{
            background-color: {t["surface"]};
            border-color: {t["accent"]};
        }}
        QPushButton#BtnPrimary {{
            background-color: {accent_btn};
            color: #FFFFFF;
            border: 1px solid {accent_btn};
        }}
        QPushButton#BtnPrimary:hover {{
            background-color: {t["accent_hover"]};
            border-color: {t["accent_hover"]};
        }}
        QPushButton#BtnPrimary:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnSuccess {{
            background-color: {success_btn};
            color: #FFFFFF;
            border: 1px solid {success_btn};
        }}
        QPushButton#BtnSuccess:hover {{
            background-color: #15803D;
            border-color: #15803D;
        }}
        QPushButton#BtnSuccess:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnDanger {{
            background-color: {danger_btn};
            color: #FFFFFF;
            border: 1px solid {danger_btn};
            font-size: 14px;
            font-weight: 700;
        }}
        QPushButton#BtnDanger:hover {{
            background-color: {t["danger_hover"]};
            border-color: {t["danger_hover"]};
        }}
        QPushButton#BtnDanger:disabled {{
            background-color: {t["surface"]};
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
        }}
        QPushButton#BtnChip {{
            background-color: {t["surface"]};
            color: {chip_fg};
            border: 1px solid {t["border"]};
            border-radius: 7px;
            padding: 0px 8px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPushButton#BtnChip:hover {{
            border-color: {t["accent"]};
            color: {t["text"]};
        }}
        QPushButton#BtnChipActive {{
            background-color: {accent_btn};
            color: #FFFFFF;
            border: 1px solid {accent_btn};
            border-radius: 7px;
            padding: 0px 8px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPushButton#BtnLegendChip {{
            background-color: {t["surface"]};
            color: {t["text"]};
            border: 1px solid {t["border"]};
            border-radius: 6px;
            padding: 0px 7px;
            min-height: 22px;
            max-height: 22px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPushButton#BtnLegendChip:hover {{
            border-color: {t["accent"]};
        }}
        QPushButton#BtnLegendChipOff {{
            background-color: transparent;
            color: {t["text_muted"]};
            border: 1px solid {t["border"]};
            border-radius: 6px;
            padding: 0px 7px;
            min-height: 22px;
            max-height: 22px;
            font-size: 11px;
            font-weight: 500;
        }}
        QPushButton#BtnLegendChipOff:hover {{
            border-color: {t["accent"]};
            color: {t["text"]};
        }}
        QPushButton#DrawerToggle {{
            background-color: transparent;
            color: {t["text"]};
            border: none;
            padding: 0px 4px;
            text-align: left;
            font-size: 13px;
            font-weight: 600;
        }}
        QPushButton#DrawerToggle:hover {{
            color: {t["accent"]};
        }}
        QSlider::groove:horizontal {{
            height: 6px;
            background: {t["card"]};
            border: 1px solid {t["border"]};
            border-radius: 3px;
        }}
        QSlider::sub-page:horizontal {{
            background: {accent_btn};
            border-radius: 3px;
        }}
        QSlider::handle:horizontal {{
            background: {accent_btn};
            border: 2px solid {t["card"]};
            width: 15px;
            height: 15px;
            margin: -6px 0;
            border-radius: 8px;
        }}
        QSlider::handle:horizontal:disabled {{
            background: {t["text_muted"]};
        }}
        QSlider#PanSlider::sub-page:horizontal {{
            background: {t["pan_color"]};
            border-radius: 3px;
        }}
        QSlider#PanSlider::handle:horizontal {{
            background: {t["pan_color"]};
            border: 2px solid {t["card"]};
            width: 15px;
            height: 15px;
            margin: -6px 0;
            border-radius: 8px;
        }}
        QSlider#PanSlider::sub-page:horizontal:disabled {{
            background: {t["text_muted"]};
        }}
        QSlider#PanSlider::handle:horizontal:disabled {{
            background: {t["text_muted"]};
        }}
        QSlider#TiltSlider::sub-page:horizontal {{
            background: {t["tilt_color"]};
            border-radius: 3px;
        }}
        QSlider#TiltSlider::handle:horizontal {{
            background: {t["tilt_color"]};
            border: 2px solid {t["card"]};
            width: 15px;
            height: 15px;
            margin: -6px 0;
            border-radius: 8px;
        }}
        QSlider#TiltSlider::sub-page:horizontal:disabled {{
            background: {t["text_muted"]};
        }}
        QSlider#TiltSlider::handle:horizontal:disabled {{
            background: {t["text_muted"]};
        }}
        QPlainTextEdit#SystemLog {{
            background-color: #0B111B;
            color: #E2E8F0;
            border: 1px solid {t["border"]};
            border-radius: 10px;
            font-family: {mono_stack};
            font-size: 12px;
            padding: 6px 8px;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 7px;
            margin: 2px 0;
        }}
        QScrollBar::handle:vertical {{
            background: {t["border"]};
            border-radius: 3px;
            min-height: 24px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        """
