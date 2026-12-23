"""v6.0 sensör kartları, yarı dairesel Pan/Tilt kadranları ve kompakt MPU6050 bilgi şeridi."""

from __future__ import annotations

import math
from typing import Dict, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .config import (
    ADC_MAX,
    LDR_CHANNELS,
    LIGHT_THEME,
    SERVO_CENTER_DEG,
    SERVO_MAX_DEG,
    SERVO_MIN_DEG,
)
from .i18n import tr
from .protocol import TelemetryPacket, adc_to_volts, angle_to_pwm_us
from .theme_manager import make_vector_icon, resolve_ui_font


def _set_if_changed(lbl: QLabel, text: str) -> None:
    """Yalnızca metin değiştiğinde Qt yeniden boyamasını tetikler."""
    if lbl.text() != text:
        lbl.setText(text)


class _ThinBarWidget(QWidget):
    """QProgressBar'ın macOS gizli animasyon zamanlayıcısı olmadan 6 px temiz doluluk çubuğu."""

    def __init__(self, color_hex: str, track_hex: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._ratio: float = 0.0
        self._fill_brush = QBrush(QColor(color_hex))
        self._track_brush = QBrush(QColor(track_hex))

    def set_colors(self, fill_hex: str, track_hex: str) -> None:
        self._fill_brush = QBrush(QColor(fill_hex))
        self._track_brush = QBrush(QColor(track_hex))
        self.update()

    def set_ratio(self, ratio: float) -> None:
        clamped = max(0.0, min(1.0, float(ratio)))
        if abs(clamped - self._ratio) >= 0.002:
            self._ratio = clamped
            self.update()

    def paintEvent(self, _event) -> None:
        w = float(self.width())
        h = float(self.height())
        if w <= 1.0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._track_brush)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), 3.0, 3.0)
        if self._ratio > 0.003:
            fw = max(h, w * self._ratio)
            p.setBrush(self._fill_brush)
            p.drawRoundedRect(QRectF(0.0, 0.0, min(w, fw), h), 3.0, 3.0)
        p.end()


class LdrCardGridWidget(QWidget):
    """Orta sütun üstünde sabit boyutlu, sade 2x2 LDR sensör kartları."""

    def __init__(self, parent: Optional[QWidget] = None, lang: str = "tr"):
        super().__init__(parent)
        self._lang: str = lang
        self._palette: Dict[str, str] = LIGHT_THEME
        self._last_vals: Dict[str, int] = {}
        self._cards: Dict[str, Tuple[QLabel, QLabel, QLabel, _ThinBarWidget, QLabel, QLabel, QLabel, str]] = {}

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        for idx, (key, _title, pin, color_key) in enumerate(LDR_CHANNELS):
            card = QFrame()
            card.setObjectName("SensorCard")
            card.setFixedHeight(92)
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

            lay = QVBoxLayout(card)
            lay.setContentsMargins(12, 8, 12, 8)
            lay.setSpacing(4)

            # Satır 1: Renk noktası + Sensör adı + Pin etiketi
            top_row = QHBoxLayout()
            top_row.setSpacing(6)

            dot = QLabel("●")
            dot.setFixedWidth(10)
            lbl_name = QLabel(tr(f"ldr_{key}", self._lang))
            lbl_name.setObjectName("SectionTitle")

            lbl_pin = QLabel(pin)
            lbl_pin.setObjectName("PinPill")
            lbl_pin.setAlignment(Qt.AlignCenter)

            top_row.addWidget(dot)
            top_row.addWidget(lbl_name)
            top_row.addStretch()
            top_row.addWidget(lbl_pin)
            lay.addLayout(top_row)

            # Satır 2: Büyük monospace ADC değeri + sağda ADC ölçeği yüzdesi
            val_row = QHBoxLayout()
            val_row.setSpacing(6)
            lbl_adc = QLabel("0")
            lbl_adc.setObjectName("LdrValue")
            lbl_adc.setFixedWidth(92)
            lbl_adc.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

            lbl_pct = QLabel("0.0%")
            lbl_pct.setObjectName("PinTag")
            lbl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lbl_pct.setFixedWidth(52)
            lbl_pct.setToolTip(tr("adc_pct_tip", self._lang))

            val_row.addWidget(lbl_adc)
            val_row.addStretch()
            val_row.addWidget(lbl_pct)
            lay.addLayout(val_row)

            # Satır 3: Özel hafif 6 px doluluk çubuğu
            bar = _ThinBarWidget(LIGHT_THEME[color_key], LIGHT_THEME["surface"])
            lay.addWidget(bar)

            # Satır 4: Gerilim + ölçek bilgisi
            bot_row = QHBoxLayout()
            bot_row.setSpacing(6)
            lbl_volt = QLabel("0.00 V")
            lbl_volt.setObjectName("PinTag")
            lbl_volt.setFixedWidth(56)

            lbl_unit = QLabel(tr("adc_range", self._lang))
            lbl_unit.setObjectName("CardSub")
            lbl_unit.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

            bot_row.addWidget(lbl_volt)
            bot_row.addStretch()
            bot_row.addWidget(lbl_unit)
            lay.addLayout(bot_row)

            grid.addWidget(card, idx // 2, idx % 2)
            self._cards[key] = (lbl_adc, lbl_volt, lbl_pct, bar, dot, lbl_name, lbl_unit, color_key)

        self.apply_theme(LIGHT_THEME)

    def set_language(self, lang: str) -> None:
        self._lang = lang
        tip = tr("adc_pct_tip", self._lang)
        rng_txt = tr("adc_range", self._lang)
        for key, (_lbl_adc, _lbl_volt, lbl_pct, _bar, _dot, lbl_name, lbl_unit, _ck) in self._cards.items():
            _set_if_changed(lbl_name, tr(f"ldr_{key}", self._lang))
            _set_if_changed(lbl_unit, rng_txt)
            lbl_pct.setToolTip(tip)

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        for _key, (_lbl_adc, _lbl_volt, _lbl_pct, bar, dot, _lbl_name, _lbl_unit, color_key) in self._cards.items():
            col = palette[color_key]
            dot.setStyleSheet(f"color: {col}; font-size: 11px; background: transparent;")
            bar.set_colors(col, palette["surface"])

    def update_values(self, tl: int, tr_v: int, bl: int, br: int) -> None:
        for key, val in (("tl", tl), ("tr", tr_v), ("bl", bl), ("br", br)):
            clamped = max(0, min(ADC_MAX, int(val)))
            if self._last_vals.get(key) == clamped:
                continue
            self._last_vals[key] = clamped
            lbl_adc, lbl_volt, lbl_pct, bar, _dot, _lbl_name, _lbl_unit, _ck = self._cards[key]
            _set_if_changed(lbl_adc, f"{clamped}")
            _set_if_changed(lbl_volt, f"{adc_to_volts(clamped):.2f} V")
            _set_if_changed(lbl_pct, f"{(clamped / ADC_MAX) * 100.0:.1f}%")
            bar.set_ratio(clamped / float(ADC_MAX))


class _SemiGaugeCanvas(QWidget):
    """20°–160° aralıklı, keskin yarı dairesel modern kadran göstergesi."""

    def __init__(self, accent_key: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._accent_key = accent_key
        self._est_deg: float = float(SERVO_CENTER_DEG)
        self._target_deg: float = float(SERVO_CENTER_DEG)
        self.setFixedSize(80, 52)
        self._font_lim = resolve_ui_font(8, QFont.Medium, monospace=True)
        self.apply_theme(LIGHT_THEME)

    def apply_theme(self, palette: Dict[str, str]) -> None:
        accent = QColor(palette[self._accent_key])
        track = QColor(palette["border"])
        muted = QColor(palette["text_muted"])

        self._pen_track = QPen(track, 6.0, Qt.SolidLine, Qt.RoundCap)
        self._pen_active = QPen(accent, 6.0, Qt.SolidLine, Qt.RoundCap)
        self._pen_needle = QPen(accent, 2.2, Qt.SolidLine, Qt.RoundCap)
        self._pen_target = QPen(muted, 1.4, Qt.DashLine, Qt.RoundCap)
        self._pen_tick = QPen(muted, 1.1)
        self._brush_hub = QBrush(accent)
        self._col_muted = muted
        self.update()

    def set_angles(self, est_deg: float, target_deg: float) -> None:
        cl_est = max(float(SERVO_MIN_DEG), min(float(SERVO_MAX_DEG), float(est_deg)))
        cl_tgt = max(float(SERVO_MIN_DEG), min(float(SERVO_MAX_DEG), float(target_deg)))
        if abs(cl_est - self._est_deg) >= 0.12 or abs(cl_tgt - self._target_deg) >= 0.12:
            self._est_deg = cl_est
            self._target_deg = cl_tgt
            self.update()

    @staticmethod
    def _norm(deg: float) -> float:
        return (deg - float(SERVO_MIN_DEG)) / float(SERVO_MAX_DEG - SERVO_MIN_DEG)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w = float(self.width())
        cx = w * 0.5
        cy = 38.0
        r = 27.0
        arc_rect = QRectF(cx - r, cy - r, r * 2.0, r * 2.0)

        # Qt drawArc: 0 deg = sağ (3 yönü), +CCW -> yarım daire sol (180°) -> sağ (0°)
        p.setPen(self._pen_track)
        p.setBrush(Qt.NoBrush)
        p.drawArc(arc_rect, 0, 180 * 16)

        norm_est = self._norm(self._est_deg)
        span_deg = max(2.0, norm_est * 180.0)
        p.setPen(self._pen_active)
        p.drawArc(arc_rect, 180 * 16, int(round(-span_deg * 16.0)))

        # Mekanik 20° / 90° / 160° referans işaretleri
        for mark_deg in (20.0, 90.0, 160.0):
            rad = math.radians(180.0 - self._norm(mark_deg) * 180.0)
            ca, sa = math.cos(rad), math.sin(rad)
            p.setPen(self._pen_tick)
            p.drawLine(
                QPointF(cx + (r - 7.5) * ca, cy - (r - 7.5) * sa),
                QPointF(cx + (r - 4.0) * ca, cy - (r - 4.0) * sa),
            )

        # Hedef açı animasyondan farklıysa kesikli hedef çizgisi göster
        if abs(self._target_deg - self._est_deg) >= 1.5:
            t_rad = math.radians(180.0 - self._norm(self._target_deg) * 180.0)
            p.setPen(self._pen_target)
            p.drawLine(
                QPointF(cx, cy),
                QPointF(cx + (r - 3.5) * math.cos(t_rad), cy - (r - 3.5) * math.sin(t_rad)),
            )

        # Ana tahmini konum ibresi + merkez göbek
        e_rad = math.radians(180.0 - norm_est * 180.0)
        p.setPen(self._pen_needle)
        p.drawLine(
            QPointF(cx, cy),
            QPointF(cx + (r - 5.0) * math.cos(e_rad), cy - (r - 5.0) * math.sin(e_rad)),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(self._brush_hub)
        p.drawEllipse(QPointF(cx, cy), 3.4, 3.4)

        # 20° ve 160° alt sınır metinleri
        p.setFont(self._font_lim)
        p.setPen(self._col_muted)
        p.drawText(QRectF(4.0, cy + 1.0, 26.0, 12.0), Qt.AlignLeft | Qt.AlignVCenter, "20°")
        p.drawText(QRectF(w - 30.0, cy + 1.0, 26.0, 12.0), Qt.AlignRight | Qt.AlignVCenter, "160°")
        p.end()


class AngleGaugeCard(QFrame):
    """Bir eksen (Pan veya Tilt) için birleşik açı, PWM ve yarı dairesel kadran kartı."""

    def __init__(
        self,
        title_key: str,
        val_obj_name: str,
        accent_key: str,
        parent: Optional[QWidget] = None,
        lang: str = "tr",
    ):
        super().__init__(parent)
        self.setObjectName("SurfaceCard")
        self.setFixedHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._title_key = title_key
        self._lang = lang
        self._target_deg: int = SERVO_CENTER_DEG
        self._est_deg: float = float(SERVO_CENTER_DEG)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 7, 8, 6)
        root.setSpacing(2)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(4)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)

        self.lbl_title = QLabel(tr(title_key, self._lang))
        self.lbl_title.setObjectName("CardTitle")

        self.lbl_val = QLabel(f"{SERVO_CENTER_DEG}°")
        self.lbl_val.setObjectName(val_obj_name)
        self.lbl_val.setFixedSize(74, 34)

        left.addWidget(self.lbl_title)
        left.addWidget(self.lbl_val)
        left.addStretch()

        self.gauge = _SemiGaugeCanvas(accent_key)

        top_row.addLayout(left, 1)
        top_row.addWidget(self.gauge, 0, Qt.AlignVCenter)
        root.addLayout(top_row, 1)

        self.lbl_pwm = QLabel(tr("gauge_pwm", self._lang, us=angle_to_pwm_us(SERVO_CENTER_DEG)))
        self.lbl_pwm.setObjectName("CardSub")
        self.lbl_pwm.setFixedHeight(15)
        root.addWidget(self.lbl_pwm)

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self.gauge.apply_theme(palette)

    def set_language(self, lang: str) -> None:
        self._lang = lang
        _set_if_changed(self.lbl_title, tr(self._title_key, lang))
        self._refresh_texts()

    def set_target_angle(self, target_deg: int) -> None:
        t_deg = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, int(target_deg)))
        if t_deg != self._target_deg:
            self._target_deg = t_deg
            self._refresh_texts()
            self.gauge.set_angles(self._est_deg, float(self._target_deg))

    def set_pose(self, est_deg: float, target_deg: float) -> None:
        t_deg = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, int(round(target_deg))))
        est_moved = abs(est_deg - self._est_deg) >= 0.12
        tgt_changed = t_deg != self._target_deg
        if not est_moved and not tgt_changed:
            return
        self._est_deg = float(est_deg)
        if tgt_changed:
            self._target_deg = t_deg
            self._refresh_texts()
        self.gauge.set_angles(self._est_deg, float(self._target_deg))

    def _refresh_texts(self) -> None:
        _set_if_changed(self.lbl_val, f"{self._target_deg}°")
        _set_if_changed(self.lbl_pwm, tr("gauge_pwm", self._lang, us=angle_to_pwm_us(self._target_deg)))


class PanTiltGaugeRow(QWidget):
    """Sol sütunda Pan (mavi) ve Tilt (turuncu) modern kadranlarını yan yana gösterir."""

    def __init__(self, parent: Optional[QWidget] = None, lang: str = "tr"):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self.pan_card = AngleGaugeCard("gauge_pan", "PanAngleValue", "pan_color", lang=lang)
        self.tilt_card = AngleGaugeCard("gauge_tilt", "TiltAngleValue", "tilt_color", lang=lang)
        row.addWidget(self.pan_card, 1)
        row.addWidget(self.tilt_card, 1)

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self.pan_card.apply_theme(palette)
        self.tilt_card.apply_theme(palette)

    def set_language(self, lang: str) -> None:
        self.pan_card.set_language(lang)
        self.tilt_card.set_language(lang)

    def update_from_telemetry(self, pan_target: int, tilt_target: int) -> None:
        self.pan_card.set_target_angle(pan_target)
        self.tilt_card.set_target_angle(tilt_target)

    def update_pose(self, est_pan: float, est_tilt: float, target_pan: float, target_tilt: float) -> None:
        self.pan_card.set_pose(est_pan, target_pan)
        self.tilt_card.set_pose(est_tilt, target_tilt)


class MpuCompactStrip(QFrame):
    """Kadranların altında kompakt tek satırlık MPU6050 Pitch / Roll bilgi şeridi."""

    def __init__(self, parent: Optional[QWidget] = None, lang: str = "tr"):
        super().__init__(parent)
        self.setObjectName("SurfaceCard")
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._lang = lang
        self._palette = LIGHT_THEME
        self._last_present: Optional[bool] = None
        self._last_pitch: Optional[float] = None
        self._last_roll: Optional[float] = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 4, 10, 4)
        lay.setSpacing(5)

        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(16, 16)
        self.lbl_name = QLabel(tr("mpu_label", self._lang))
        self.lbl_name.setObjectName("SectionTitle")

        self.dot_lbl = QLabel("●")
        self.dot_lbl.setFixedWidth(10)

        self.lbl_pitch_k = QLabel(tr("mpu_pitch_lbl", self._lang))
        self.lbl_pitch_k.setObjectName("CardTitle")
        self.lbl_pitch_v = QLabel("—")
        self.lbl_pitch_v.setObjectName("MpuValue")
        self.lbl_pitch_v.setFixedWidth(74)
        self.lbl_pitch_v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        div = QFrame()
        div.setObjectName("DividerV")
        div.setFixedHeight(18)

        self.lbl_roll_k = QLabel(tr("mpu_roll_lbl", self._lang))
        self.lbl_roll_k.setObjectName("CardTitle")
        self.lbl_roll_v = QLabel("—")
        self.lbl_roll_v.setObjectName("MpuValue")
        self.lbl_roll_v.setFixedWidth(74)
        self.lbl_roll_v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        lay.addWidget(self.icon_lbl)
        lay.addWidget(self.lbl_name)
        lay.addWidget(self.dot_lbl)
        lay.addStretch(1)
        lay.addWidget(self.lbl_pitch_k)
        lay.addWidget(self.lbl_pitch_v)
        lay.addWidget(div)
        lay.addWidget(self.lbl_roll_k)
        lay.addWidget(self.lbl_roll_v)

        self.apply_theme(LIGHT_THEME)
        self.set_offline()

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        self.icon_lbl.setPixmap(make_vector_icon("chip", palette["text_muted"], 15).pixmap(QSize(15, 15)))
        self._refresh_dot_style()

    def _refresh_dot_style(self) -> None:
        col = self._palette["success"] if self._last_present else self._palette["text_muted"]
        self.dot_lbl.setStyleSheet(f"color: {col}; font-size: 9px; background: transparent;")
        self.setToolTip(tr("mpu_active_tip" if self._last_present else "mpu_missing_tip", self._lang))

    def set_language(self, lang: str) -> None:
        self._lang = lang
        _set_if_changed(self.lbl_name, tr("mpu_label", lang))
        _set_if_changed(self.lbl_pitch_k, tr("mpu_pitch_lbl", lang))
        _set_if_changed(self.lbl_roll_k, tr("mpu_roll_lbl", lang))
        self._refresh_dot_style()

    def update_from_packet(self, pkt: TelemetryPacket) -> None:
        present = bool(pkt.mpu_present and pkt.mpu_pitch_deg is not None and pkt.mpu_roll_deg is not None)
        if present:
            p_str = f"{pkt.mpu_pitch_deg:+.1f}°"
            r_str = f"{pkt.mpu_roll_deg:+.1f}°"
            _set_if_changed(self.lbl_pitch_v, p_str)
            _set_if_changed(self.lbl_roll_v, r_str)
            self._last_pitch = pkt.mpu_pitch_deg
            self._last_roll = pkt.mpu_roll_deg
        else:
            _set_if_changed(self.lbl_pitch_v, "—")
            _set_if_changed(self.lbl_roll_v, "—")
            self._last_pitch = None
            self._last_roll = None

        if self._last_present != present:
            self._last_present = present
            self._refresh_dot_style()

    def set_offline(self) -> None:
        _set_if_changed(self.lbl_pitch_v, "—")
        _set_if_changed(self.lbl_roll_v, "—")
        self._last_pitch = None
        self._last_roll = None
        if self._last_present is not False:
            self._last_present = False
            self._refresh_dot_style()
