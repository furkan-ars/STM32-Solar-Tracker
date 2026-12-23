"""v6.0 Sağ sütun Dinamik Kontrol Merkezi — moda göre değişen kontrol yüzeyi ve sabit STOP altlığı (CSV'siz)."""

from __future__ import annotations

from typing import Dict, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .config import (
    DEFAULT_THR_START,
    DEFAULT_THR_STOP,
    LIGHT_THEME,
    MODE_AUTO,
    MODE_LOCAL,
    MODE_REMOTE,
    MODE_STOP,
    SERVO_CENTER_DEG,
    SERVO_MAX_DEG,
    SERVO_MIN_DEG,
    THR_START_MAX,
    THR_START_MIN,
    THR_STOP_MAX,
    THR_STOP_MIN,
)
from .i18n import tr
from .protocol import TelemetryPacket
from .theme_manager import make_vector_icon


def _set_if_changed(lbl: QLabel, text: str) -> None:
    if lbl.text() != text:
        lbl.setText(text)


def _make_angle_scale_row() -> QHBoxLayout:
    """Slider altında 20° / 90° / 160° referans ölçeği satırı."""
    row = QHBoxLayout()
    row.setContentsMargins(2, 0, 2, 0)
    row.setSpacing(0)
    lbl_min = QLabel(f"{SERVO_MIN_DEG}°")
    lbl_min.setObjectName("CardSub")
    lbl_mid = QLabel(f"{SERVO_CENTER_DEG}°")
    lbl_mid.setObjectName("CardSub")
    lbl_mid.setAlignment(Qt.AlignCenter)
    lbl_max = QLabel(f"{SERVO_MAX_DEG}°")
    lbl_max.setObjectName("CardSub")
    lbl_max.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    row.addWidget(lbl_min)
    row.addStretch()
    row.addWidget(lbl_mid)
    row.addStretch()
    row.addWidget(lbl_max)
    return row


class JoystickPad2DWidget(QWidget):
    """LOCAL modu için 2 boyutlu canlı analog joystick konum göstergesi."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(124, 124)
        self._joy_x: int = 2048
        self._joy_y: int = 2048
        self._palette: Dict[str, str] = LIGHT_THEME
        self.apply_theme(LIGHT_THEME)

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        self._pen_border = QPen(QColor(palette["border"]), 1.4)
        self._brush_bg = QBrush(QColor(palette["card"]))
        self._pen_cross = QPen(QColor(palette["grid"]), 1.1, Qt.DashLine)
        self._pen_dead = QPen(QColor(palette["text_muted"]), 1.0, Qt.DotLine)
        acc = QColor(palette["accent"])
        self._pen_vec = QPen(acc, 1.8, Qt.SolidLine, Qt.RoundCap)
        self._brush_puck = QBrush(acc)
        ring = QColor(acc)
        ring.setAlpha(45)
        self._brush_ring = QBrush(ring)
        self.update()

    def set_values(self, joy_x: int, joy_y: int) -> None:
        jx = max(0, min(4095, int(joy_x)))
        jy = max(0, min(4095, int(joy_y)))
        if abs(jx - self._joy_x) >= 6 or abs(jy - self._joy_y) >= 6:
            self._joy_x = jx
            self._joy_y = jy
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = float(self.width())
        h = float(self.height())
        cx, cy = w * 0.5, h * 0.5
        pad = 6.0

        p.setPen(self._pen_border)
        p.setBrush(self._brush_bg)
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 12.0, 12.0)

        p.setPen(self._pen_cross)
        p.drawLine(QPointF(pad, cy), QPointF(w - pad, cy))
        p.drawLine(QPointF(cx, pad), QPointF(cx, h - pad))

        span = w * 0.5 - 12.0
        dead_r = span * 0.16
        p.setPen(self._pen_dead)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), dead_r, dead_r)

        nx = max(-1.0, min(1.0, (self._joy_x - 2048.0) / 2048.0))
        ny = max(-1.0, min(1.0, (self._joy_y - 2048.0) / 2048.0))
        px = cx + nx * span
        py = cy - ny * span

        if (nx * nx + ny * ny) > 0.01:
            p.setPen(self._pen_vec)
            p.drawLine(QPointF(cx, cy), QPointF(px, py))

        p.setPen(Qt.NoPen)
        p.setBrush(self._brush_ring)
        p.drawEllipse(QPointF(px, py), 11.0, 11.0)
        p.setBrush(self._brush_puck)
        p.drawEllipse(QPointF(px, py), 5.5, 5.5)
        p.end()


class ControlPanelWidget(QFrame):
    """Moda göre dinamikleşen v6.0 Kontrol Merkezi ve sabit STOP / Devam Et altlığı."""

    mode_requested = pyqtSignal(int)                      # MODE_AUTO / LOCAL / REMOTE
    user_selection_changed = pyqtSignal(int, int)         # pan, tilt
    angle_command_requested = pyqtSignal(int, int, bool)  # pan, tilt, force
    offline_preview_angles = pyqtSignal(int, int)         # bağlı değilken 3D sahne önizleme
    live_mode_changed = pyqtSignal(bool)
    threshold_requested = pyqtSignal(int, int)            # start_pct, stop_pct
    stop_requested = pyqtSignal()
    resume_requested = pyqtSignal()

    _PAGE_AUTO = 0
    _PAGE_LOCAL = 1
    _PAGE_REMOTE = 2
    _PAGE_STOP = 3

    def __init__(self, parent: Optional[QWidget] = None, lang: str = "tr"):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._lang: str = lang
        self._palette: Dict[str, str] = LIGHT_THEME
        self._syncing: bool = False
        self._connected: bool = False
        self._current_mode: int = MODE_AUTO
        self._was_remote: bool = False
        self._auto_tracking_active: bool = False
        self._banner_key: Optional[str] = None
        self._last_pkt: Optional[TelemetryPacket] = None
        self._audit_state: Tuple[int, int, Optional[int], Optional[int], int, int] = (
            SERVO_CENTER_DEG,
            SERVO_CENTER_DEG,
            None,
            None,
            SERVO_CENTER_DEG,
            SERVO_CENTER_DEG,
        )

        self._build_ui()
        self.apply_theme(LIGHT_THEME)
        self.set_connection_and_mode(False, MODE_AUTO)

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        self._lbl_title = QLabel(tr("ctrl_title", self._lang))
        self._lbl_title.setObjectName("PanelTitle")
        lay.addWidget(self._lbl_title)

        # 2) Segmented Control (AUTO | LOCAL | REMOTE)
        seg_fr = QFrame()
        seg_fr.setObjectName("SegContainer")
        seg_lay = QHBoxLayout(seg_fr)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(3)
        self._mode_btns: Dict[int, QPushButton] = {}
        for txt, mid in (("AUTO", MODE_AUTO), ("LOCAL", MODE_LOCAL), ("REMOTE", MODE_REMOTE)):
            b = QPushButton(txt)
            b.setFixedHeight(30)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _c=False, m=mid: self.mode_requested.emit(m))
            seg_lay.addWidget(b)
            self._mode_btns[mid] = b
        lay.addWidget(seg_fr)

        # 3) Bağlamsal rehber / uyarı banner'ı (varsayılan gizli)
        self.banner_lbl = QLabel()
        self.banner_lbl.setObjectName("BannerInfo")
        self.banner_lbl.setWordWrap(True)
        self.banner_lbl.hide()
        lay.addWidget(self.banner_lbl)

        # 4) Dinamik Kontrol İçeriği (QScrollArea içinde QStackedWidget + Gelişmiş Ayarlar)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)

        scroll_body = QWidget()
        scroll_body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sb_lay = QVBoxLayout(scroll_body)
        sb_lay.setContentsMargins(0, 0, 2, 0)
        sb_lay.setSpacing(8)

        self.mode_stack = QStackedWidget()
        self.mode_stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.mode_stack.addWidget(self._build_auto_page())
        self.mode_stack.addWidget(self._build_local_page())
        self.mode_stack.addWidget(self._build_remote_page())
        self.mode_stack.addWidget(self._build_stop_page())
        sb_lay.addWidget(self.mode_stack)

        scroll.setWidget(scroll_body)
        lay.addWidget(scroll, 1)

        # 5) YAPIŞKAN ALT BÖLÜM (QScrollArea DIŞINDA — CSV'siz, STOP ve Devam Et sabit)
        footer = QVBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(5)

        self.btn_stop = QPushButton(tr("btn_stop", self._lang))
        self.btn_stop.setObjectName("BtnDanger")
        self.btn_stop.setFixedHeight(40)
        self.btn_stop.setMinimumWidth(0)
        self.btn_stop.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_stop.setToolTip(tr("btn_stop_tip", self._lang))
        footer.addWidget(self.btn_stop)

        self.btn_resume = QPushButton(tr("btn_resume", self._lang))
        self.btn_resume.setObjectName("BtnSuccess")
        self.btn_resume.setFixedHeight(32)
        self.btn_resume.setMinimumWidth(0)
        self.btn_resume.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        footer.addWidget(self.btn_resume)
        lay.addLayout(footer)

        # Sinyal bağlantıları
        self.sl_pan.valueChanged.connect(self._on_slider_changed)
        self.sl_tilt.valueChanged.connect(self._on_slider_changed)
        self.sl_pan.sliderReleased.connect(self._on_slider_released)
        self.sl_tilt.sliderReleased.connect(self._on_slider_released)

        self.sp_pan.valueChanged.connect(self._on_spin_changed)
        self.sp_tilt.valueChanged.connect(self._on_spin_changed)
        self.sp_pan.editingFinished.connect(self._on_spin_finished)
        self.sp_tilt.editingFinished.connect(self._on_spin_finished)

        self.sp_step.valueChanged.connect(self._update_step_labels)
        self.btn_up.clicked.connect(lambda: self._nudge(0, self.sp_step.value()))
        self.btn_dn.clicked.connect(lambda: self._nudge(0, -self.sp_step.value()))
        self.btn_lt.clicked.connect(lambda: self._nudge(-self.sp_step.value(), 0))
        self.btn_rt.clicked.connect(lambda: self._nudge(self.sp_step.value(), 0))
        self.btn_ctr.clicked.connect(self._center_angles)

        self.btn_send_angles.clicked.connect(self._emit_send_angles)
        self.btn_thr.clicked.connect(self._emit_threshold)

        self.btn_stop.clicked.connect(self.stop_requested.emit)
        self.btn_resume.clicked.connect(self.resume_requested.emit)

        self._preview_widgets = (
            self.sl_pan,
            self.sl_tilt,
            self.sp_pan,
            self.sp_tilt,
            self.sp_step,
            self.btn_up,
            self.btn_dn,
            self.btn_lt,
            self.btn_rt,
            self.btn_ctr,
        )

    # ==================== DİNAMİK MOD SAYFALARI ====================
    def _build_auto_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # Durum kartı
        st_card = QFrame()
        st_card.setObjectName("ModeStatusAuto")
        st_card.setMinimumHeight(58)
        sc_lay = QHBoxLayout(st_card)
        sc_lay.setContentsMargins(10, 8, 10, 8)
        sc_lay.setSpacing(8)
        self._auto_icon = QLabel()
        self._auto_icon.setFixedSize(22, 22)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._lbl_auto_title = QLabel(tr("auto_title", self._lang))
        self._lbl_auto_title.setObjectName("SectionTitle")
        self._lbl_auto_desc = QLabel(tr("auto_desc_wait", self._lang))
        self._lbl_auto_desc.setObjectName("CardSub")
        self._lbl_auto_desc.setWordWrap(True)
        self._lbl_auto_desc.setMinimumHeight(28)
        text_col.addWidget(self._lbl_auto_title)
        text_col.addWidget(self._lbl_auto_desc)
        sc_lay.addWidget(self._auto_icon, 0, Qt.AlignTop)
        sc_lay.addLayout(text_col, 1)
        lay.addWidget(st_card)

        # Yatay ve dikey ışık hatası kartları
        err_row = QHBoxLayout()
        err_row.setSpacing(6)

        ex_card = QFrame()
        ex_card.setObjectName("SurfaceCard")
        ex_lay = QVBoxLayout(ex_card)
        ex_lay.setContentsMargins(10, 8, 10, 8)
        ex_lay.setSpacing(2)
        self._lbl_ex_k = QLabel(tr("auto_ex_lbl", self._lang))
        self._lbl_ex_k.setObjectName("CardTitle")
        self._lbl_ex_v = QLabel("0.0%")
        self._lbl_ex_v.setObjectName("ErrValue")
        self._lbl_ex_v.setFixedHeight(30)
        ex_lay.addWidget(self._lbl_ex_k)
        ex_lay.addWidget(self._lbl_ex_v)

        ey_card = QFrame()
        ey_card.setObjectName("SurfaceCard")
        ey_lay = QVBoxLayout(ey_card)
        ey_lay.setContentsMargins(10, 8, 10, 8)
        ey_lay.setSpacing(2)
        self._lbl_ey_k = QLabel(tr("auto_ey_lbl", self._lang))
        self._lbl_ey_k.setObjectName("CardTitle")
        self._lbl_ey_v = QLabel("0.0%")
        self._lbl_ey_v.setObjectName("ErrValue")
        self._lbl_ey_v.setFixedHeight(30)
        ey_lay.addWidget(self._lbl_ey_k)
        ey_lay.addWidget(self._lbl_ey_v)

        err_row.addWidget(ex_card, 1)
        err_row.addWidget(ey_card, 1)
        lay.addLayout(err_row)

        # Takip toleransı (histerezis) kartı
        thr_card = QFrame()
        thr_card.setObjectName("SurfaceCard")
        tl = QVBoxLayout(thr_card)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(6)

        self._lbl_thr = QLabel(tr("thr_title", self._lang))
        self._lbl_thr.setObjectName("SectionTitle")
        tl.addWidget(self._lbl_thr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self._lbl_thr_start = QLabel(tr("thr_start", self._lang))
        self._lbl_thr_start.setObjectName("CardSub")
        self._lbl_thr_stop = QLabel(tr("thr_stop", self._lang))
        self._lbl_thr_stop.setObjectName("CardSub")

        self.sp_start = QSpinBox()
        self.sp_start.setRange(THR_START_MIN, THR_START_MAX)
        self.sp_start.setValue(DEFAULT_THR_START)
        self.sp_start.setSuffix("%")

        self.sp_stop = QSpinBox()
        self.sp_stop.setRange(THR_STOP_MIN, THR_STOP_MAX)
        self.sp_stop.setValue(DEFAULT_THR_STOP)
        self.sp_stop.setSuffix("%")

        grid.addWidget(self._lbl_thr_start, 0, 0)
        grid.addWidget(self._lbl_thr_stop, 0, 1)
        grid.addWidget(self.sp_start, 1, 0)
        grid.addWidget(self.sp_stop, 1, 1)
        tl.addLayout(grid)

        self.btn_thr = QPushButton(tr("btn_thr", self._lang))
        self.btn_thr.setObjectName("BtnOutline")
        self.btn_thr.setFixedHeight(30)
        self.btn_thr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        tl.addWidget(self.btn_thr)
        lay.addWidget(thr_card)

        lay.addStretch(1)
        return page

    def _build_local_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        st_card = QFrame()
        st_card.setObjectName("ModeStatusLocal")
        st_card.setMinimumHeight(58)
        sc_lay = QHBoxLayout(st_card)
        sc_lay.setContentsMargins(10, 8, 10, 8)
        sc_lay.setSpacing(8)
        self._local_icon = QLabel()
        self._local_icon.setFixedSize(22, 22)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._lbl_local_title = QLabel(tr("local_title", self._lang))
        self._lbl_local_title.setObjectName("SectionTitle")
        self._lbl_local_desc = QLabel(tr("local_desc", self._lang))
        self._lbl_local_desc.setObjectName("CardSub")
        self._lbl_local_desc.setWordWrap(True)
        self._lbl_local_desc.setMinimumHeight(28)
        text_col.addWidget(self._lbl_local_title)
        text_col.addWidget(self._lbl_local_desc)
        sc_lay.addWidget(self._local_icon, 0, Qt.AlignTop)
        sc_lay.addLayout(text_col, 1)
        lay.addWidget(st_card)

        # 2D canlı joystick görselleştirme kartı
        pad_card = QFrame()
        pad_card.setObjectName("SurfaceCard")
        pl = QVBoxLayout(pad_card)
        pl.setContentsMargins(10, 8, 10, 8)
        pl.setSpacing(6)
        self.joy_pad = JoystickPad2DWidget()
        self._lbl_joy_dir = QLabel(tr("local_dir_center", self._lang))
        self._lbl_joy_dir.setObjectName("PinTag")
        self._lbl_joy_dir.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.joy_pad, 0, Qt.AlignCenter)
        pl.addWidget(self._lbl_joy_dir)
        lay.addWidget(pad_card)

        # X / Y canlı ADC değerleri
        adc_row = QHBoxLayout()
        adc_row.setSpacing(6)

        jx_card = QFrame()
        jx_card.setObjectName("SurfaceCard")
        jxl = QVBoxLayout(jx_card)
        jxl.setContentsMargins(10, 7, 10, 7)
        jxl.setSpacing(1)
        self._lbl_jx_k = QLabel(tr("local_joy_x", self._lang))
        self._lbl_jx_k.setObjectName("CardSub")
        self._lbl_jx_v = QLabel("2048")
        self._lbl_jx_v.setObjectName("MetricValue")
        jxl.addWidget(self._lbl_jx_k)
        jxl.addWidget(self._lbl_jx_v)

        jy_card = QFrame()
        jy_card.setObjectName("SurfaceCard")
        jyl = QVBoxLayout(jy_card)
        jyl.setContentsMargins(10, 7, 10, 7)
        jyl.setSpacing(1)
        self._lbl_jy_k = QLabel(tr("local_joy_y", self._lang))
        self._lbl_jy_k.setObjectName("CardSub")
        self._lbl_jy_v = QLabel("2048")
        self._lbl_jy_v.setObjectName("MetricValue")
        jyl.addWidget(self._lbl_jy_k)
        jyl.addWidget(self._lbl_jy_v)

        adc_row.addWidget(jx_card, 1)
        adc_row.addWidget(jy_card, 1)
        lay.addLayout(adc_row)
        lay.addStretch(1)
        return page

    def _build_remote_page(self) -> QWidget:
        card = QFrame()
        card.setObjectName("SurfaceCard")
        ml = QVBoxLayout(card)
        ml.setContentsMargins(10, 8, 10, 8)
        ml.setSpacing(5)

        rem_hdr = QHBoxLayout()
        rem_hdr.setSpacing(4)
        self._lbl_rem = QLabel(tr("manual_title", self._lang))
        self._lbl_rem.setObjectName("SectionTitle")
        self._lbl_rem_state = QLabel(tr("manual_offline", self._lang))
        self._lbl_rem_state.setObjectName("CardSub")
        self._lbl_rem_state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        rem_hdr.addWidget(self._lbl_rem)
        rem_hdr.addStretch()
        rem_hdr.addWidget(self._lbl_rem_state)
        ml.addLayout(rem_hdr)

        self.chk_live = QCheckBox(tr("chk_live", self._lang))
        self.chk_live.setChecked(False)
        self.chk_live.toggled.connect(self._on_live_toggled)
        ml.addWidget(self.chk_live)

        self._lbl_live_hint = QLabel(tr("hint_offline", self._lang))
        self._lbl_live_hint.setObjectName("CardSub")
        self._lbl_live_hint.setWordWrap(True)
        ml.addWidget(self._lbl_live_hint)

        # Pan kontrolü (mavi)
        pan_row = QHBoxLayout()
        pan_row.setSpacing(6)
        self._lbl_pan = QLabel(tr("pan_angle", self._lang))
        self._lbl_pan.setObjectName("SectionTitle")
        self.sp_pan = QSpinBox()
        self.sp_pan.setRange(SERVO_MIN_DEG, SERVO_MAX_DEG)
        self.sp_pan.setValue(SERVO_CENTER_DEG)
        self.sp_pan.setSuffix("°")
        self.sp_pan.setFixedWidth(68)
        pan_row.addWidget(self._lbl_pan)
        pan_row.addStretch()
        pan_row.addWidget(self.sp_pan)
        ml.addLayout(pan_row)

        self.sl_pan = QSlider(Qt.Horizontal)
        self.sl_pan.setObjectName("PanSlider")
        self.sl_pan.setRange(SERVO_MIN_DEG, SERVO_MAX_DEG)
        self.sl_pan.setValue(SERVO_CENTER_DEG)
        ml.addWidget(self.sl_pan)
        ml.addLayout(_make_angle_scale_row())

        # Tilt kontrolü (turuncu)
        tilt_row = QHBoxLayout()
        tilt_row.setSpacing(6)
        self._lbl_tilt = QLabel(tr("tilt_angle", self._lang))
        self._lbl_tilt.setObjectName("SectionTitle")
        self.sp_tilt = QSpinBox()
        self.sp_tilt.setRange(SERVO_MIN_DEG, SERVO_MAX_DEG)
        self.sp_tilt.setValue(SERVO_CENTER_DEG)
        self.sp_tilt.setSuffix("°")
        self.sp_tilt.setFixedWidth(68)
        tilt_row.addWidget(self._lbl_tilt)
        tilt_row.addStretch()
        tilt_row.addWidget(self.sp_tilt)
        ml.addLayout(tilt_row)

        self.sl_tilt = QSlider(Qt.Horizontal)
        self.sl_tilt.setObjectName("TiltSlider")
        self.sl_tilt.setRange(SERVO_MIN_DEG, SERVO_MAX_DEG)
        self.sl_tilt.setValue(SERVO_CENTER_DEG)
        ml.addWidget(self.sl_tilt)
        ml.addLayout(_make_angle_scale_row())

        # Yön adımı + D-pad
        step_row = QHBoxLayout()
        step_row.setSpacing(6)
        self._lbl_step = QLabel(tr("step_size", self._lang))
        self._lbl_step.setObjectName("Muted")
        self.sp_step = QSpinBox()
        self.sp_step.setRange(1, 45)
        self.sp_step.setValue(5)
        self.sp_step.setSuffix("°")
        self.sp_step.setFixedWidth(64)
        step_row.addWidget(self._lbl_step)
        step_row.addStretch()
        step_row.addWidget(self.sp_step)
        ml.addLayout(step_row)

        dpad = QGridLayout()
        dpad.setSpacing(5)
        dpad.setColumnStretch(0, 1)
        dpad.setColumnStretch(1, 1)
        dpad.setColumnStretch(2, 1)
        self.btn_up = QPushButton(tr("btn_tilt_p", self._lang, step=5))
        self.btn_dn = QPushButton(tr("btn_tilt_m", self._lang, step=5))
        self.btn_lt = QPushButton(tr("btn_pan_m", self._lang, step=5))
        self.btn_rt = QPushButton(tr("btn_pan_p", self._lang, step=5))
        self.btn_ctr = QPushButton(tr("btn_center", self._lang))
        for b in (self.btn_up, self.btn_dn, self.btn_lt, self.btn_rt):
            b.setObjectName("BtnOutline")
            b.setProperty("compact", True)
            b.setFixedHeight(28)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_ctr.setObjectName("BtnSoft")
        self.btn_ctr.setProperty("compact", True)
        self.btn_ctr.setFixedHeight(28)
        self.btn_ctr.setMinimumWidth(0)
        self.btn_ctr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        dpad.addWidget(self.btn_up, 0, 1)
        dpad.addWidget(self.btn_lt, 1, 0)
        dpad.addWidget(self.btn_ctr, 1, 1)
        dpad.addWidget(self.btn_rt, 1, 2)
        dpad.addWidget(self.btn_dn, 2, 1)
        ml.addLayout(dpad)

        self.btn_send_angles = QPushButton(tr("btn_send_angles", self._lang))
        self.btn_send_angles.setObjectName("BtnPrimary")
        self.btn_send_angles.setFixedHeight(32)
        ml.addWidget(self.btn_send_angles)

        self._lbl_angle_audit = QLabel()
        self._lbl_angle_audit.setObjectName("CardSub")
        self._lbl_angle_audit.setWordWrap(True)
        ml.addWidget(self._lbl_angle_audit)
        self.update_angle_audit(*self._audit_state)
        return card

    def _build_stop_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        held_row = QHBoxLayout()
        held_row.setSpacing(6)

        hp_card = QFrame()
        hp_card.setObjectName("SurfaceCard")
        hpl = QVBoxLayout(hp_card)
        hpl.setContentsMargins(10, 8, 10, 8)
        hpl.setSpacing(1)
        self._lbl_hp_k = QLabel(tr("stop_held_pan", self._lang))
        self._lbl_hp_k.setObjectName("CardSub")
        self._lbl_hp_v = QLabel("90°")
        self._lbl_hp_v.setObjectName("PanAngleValue")
        hpl.addWidget(self._lbl_hp_k)
        hpl.addWidget(self._lbl_hp_v)

        ht_card = QFrame()
        ht_card.setObjectName("SurfaceCard")
        htl = QVBoxLayout(ht_card)
        htl.setContentsMargins(10, 8, 10, 8)
        htl.setSpacing(1)
        self._lbl_ht_k = QLabel(tr("stop_held_tilt", self._lang))
        self._lbl_ht_k.setObjectName("CardSub")
        self._lbl_ht_v = QLabel("90°")
        self._lbl_ht_v.setObjectName("TiltAngleValue")
        htl.addWidget(self._lbl_ht_k)
        htl.addWidget(self._lbl_ht_v)

        held_row.addWidget(hp_card, 1)
        held_row.addWidget(ht_card, 1)
        lay.addLayout(held_row)


        lay.addStretch(1)
        return page

    # ==================== DURUM VE TELEMETRİ GÜNCELLEMELERİ ====================
    @property
    def live_control_enabled(self) -> bool:
        return self.chk_live.isChecked() and self._connected and self._current_mode == MODE_REMOTE

    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "tr"
        self._lbl_title.setText(tr("ctrl_title", self._lang))

        # AUTO page
        self._lbl_auto_title.setText(tr("auto_title", self._lang))
        self._lbl_ex_k.setText(tr("auto_ex_lbl", self._lang))
        self._lbl_ey_k.setText(tr("auto_ey_lbl", self._lang))
        self._lbl_thr.setText(tr("thr_title", self._lang))
        self._lbl_thr_start.setText(tr("thr_start", self._lang))
        self._lbl_thr_stop.setText(tr("thr_stop", self._lang))
        self.btn_thr.setText(tr("btn_thr", self._lang))

        # LOCAL page
        self._lbl_local_title.setText(tr("local_title", self._lang))
        self._lbl_local_desc.setText(tr("local_desc", self._lang))
        self._lbl_jx_k.setText(tr("local_joy_x", self._lang))
        self._lbl_jy_k.setText(tr("local_joy_y", self._lang))

        # REMOTE page
        self._lbl_rem.setText(tr("manual_title", self._lang))
        self.chk_live.setText(tr("chk_live", self._lang))
        self._lbl_pan.setText(tr("pan_angle", self._lang))
        self._lbl_tilt.setText(tr("tilt_angle", self._lang))
        self._lbl_step.setText(tr("step_size", self._lang))
        self._update_step_labels(self.sp_step.value())
        self.btn_ctr.setText(tr("btn_center", self._lang))
        self.btn_send_angles.setText(tr("btn_send_angles", self._lang))
        self.update_angle_audit(*self._audit_state)

        # STOP page
        self._lbl_hp_k.setText(tr("stop_held_pan", self._lang))
        self._lbl_ht_k.setText(tr("stop_held_tilt", self._lang))

        self.btn_stop.setText(tr("btn_stop", self._lang))
        self.btn_stop.setToolTip(tr("btn_stop_tip", self._lang))
        self.btn_resume.setText(tr("btn_resume", self._lang))

        self._update_rem_state_label()
        self._update_send_button_state()
        if self._last_pkt is not None:
            self.update_telemetry_view(self._last_pkt)
        if self._banner_key is not None and not self.banner_lbl.isHidden():
            self.banner_lbl.setText(tr(self._banner_key, self._lang))

    def show_guidance(self, text: str, is_warning: bool = True) -> None:
        self._banner_key = None
        self.banner_lbl.setText(text)
        target_name = "BannerWarn" if is_warning else "BannerInfo"
        if self.banner_lbl.objectName() != target_name:
            self.banner_lbl.setObjectName(target_name)
            self.banner_lbl.style().unpolish(self.banner_lbl)
            self.banner_lbl.style().polish(self.banner_lbl)
        self.banner_lbl.show()

    def _show_guidance_key(self, key: str, is_warning: bool) -> None:
        self.show_guidance(tr(key, self._lang), is_warning=is_warning)
        self._banner_key = key

    def clear_guidance(self) -> None:
        self._banner_key = None
        self.banner_lbl.clear()
        self.banner_lbl.hide()

    def apply_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        self._update_mode_buttons()
        self.joy_pad.apply_theme(palette)
        self._auto_icon.setPixmap(make_vector_icon("sun", palette["success"], 20).pixmap(20, 20))
        self._local_icon.setPixmap(make_vector_icon("sliders", palette["accent"], 20).pixmap(20, 20))
        self.btn_stop.setIcon(make_vector_icon("stop", "#FFFFFF", 15))
        self.btn_resume.setIcon(make_vector_icon("play", "#FFFFFF", 14))
        if self._last_pkt is not None:
            self.update_telemetry_view(self._last_pkt)

    def set_connection_and_mode(self, connected: bool, mode: int) -> None:
        self._connected = connected
        self._current_mode = mode
        self._update_mode_buttons()

        if not connected:
            self._was_remote = False
            if self.chk_live.isChecked():
                self.chk_live.blockSignals(True)
                self.chk_live.setChecked(False)
                self.chk_live.blockSignals(False)
                self.live_mode_changed.emit(False)
            self.chk_live.setEnabled(False)
            for w in self._preview_widgets:
                w.setEnabled(True)
            self.btn_send_angles.setEnabled(False)
            self.btn_thr.setEnabled(False)
            self.btn_stop.setEnabled(False)
            self.btn_resume.setEnabled(False)
            self.mode_stack.setCurrentIndex(self._PAGE_REMOTE)
            self._update_rem_state_label()
            self._update_send_button_state()
            self._show_guidance_key("guide_offline", is_warning=False)
            return

        self.btn_thr.setEnabled(True)
        self.btn_stop.setEnabled(True)
        self.btn_resume.setEnabled(mode == MODE_STOP)

        if mode == MODE_REMOTE:
            entering_remote = not self._was_remote
            self._was_remote = True
            self.mode_stack.setCurrentIndex(self._PAGE_REMOTE)
            self.chk_live.setEnabled(True)
            for w in self._preview_widgets:
                w.setEnabled(True)
            self.clear_guidance()
            if entering_remote:
                if not self.chk_live.isChecked():
                    self.chk_live.setChecked(True)
                else:
                    self._update_send_button_state()
                    self.live_mode_changed.emit(True)
            else:
                self._update_send_button_state()
            self._update_rem_state_label()
        else:
            self._was_remote = False
            if self.chk_live.isChecked():
                self.chk_live.blockSignals(True)
                self.chk_live.setChecked(False)
                self.chk_live.blockSignals(False)
                self.live_mode_changed.emit(False)
            self.chk_live.setEnabled(False)
            for w in self._preview_widgets:
                w.setEnabled(False)
            self._update_send_button_state()
            self._update_rem_state_label()

            if mode == MODE_AUTO:
                self.mode_stack.setCurrentIndex(self._PAGE_AUTO)
                self.clear_guidance()
            elif mode == MODE_LOCAL:
                self.mode_stack.setCurrentIndex(self._PAGE_LOCAL)
                self.clear_guidance()
            else:
                self.mode_stack.setCurrentIndex(self._PAGE_STOP)
                self.clear_guidance()

    def update_telemetry_view(self, pkt: TelemetryPacket) -> None:
        """Aktif mod sayfasındaki dinamik telemetri alanlarını günceller."""
        self._last_pkt = pkt
        t = self._palette

        # AUTO sayfası verileri
        _set_if_changed(self._lbl_ex_v, f"{pkt.error_x_pct:+.1f}%")
        _set_if_changed(self._lbl_ey_v, f"{pkt.error_y_pct:+.1f}%")

        thr_start = float(self.sp_start.value())
        thr_stop = float(self.sp_stop.value())
        max_err = max(abs(pkt.error_x_pct), abs(pkt.error_y_pct))
        if not self._auto_tracking_active and max_err >= thr_start:
            self._auto_tracking_active = True
        elif self._auto_tracking_active and max_err <= thr_stop:
            self._auto_tracking_active = False

        if pkt.low_light:
            _set_if_changed(self._lbl_auto_desc, tr("auto_desc_lowlight", self._lang))
        elif self._auto_tracking_active:
            _set_if_changed(self._lbl_auto_desc, tr("auto_desc_tracking", self._lang))
        else:
            _set_if_changed(self._lbl_auto_desc, tr("auto_desc_balanced", self._lang))

        ex_col = t["warning"] if abs(pkt.error_x_pct) >= thr_start else t["success"]
        ey_col = t["warning"] if abs(pkt.error_y_pct) >= thr_start else t["success"]
        self._lbl_ex_v.setStyleSheet(f"color: {ex_col}; background: transparent;")
        self._lbl_ey_v.setStyleSheet(f"color: {ey_col}; background: transparent;")

        # LOCAL joystick sayfası verileri
        _set_if_changed(self._lbl_jx_v, f"{pkt.joy_x}")
        _set_if_changed(self._lbl_jy_v, f"{pkt.joy_y}")
        self.joy_pad.set_values(pkt.joy_x, pkt.joy_y)

        dirs = []
        if pkt.joy_x > 2500:
            dirs.append(tr("dir_right", self._lang))
        elif pkt.joy_x < 1500:
            dirs.append(tr("dir_left", self._lang))
        if pkt.joy_y > 2500:
            dirs.append(tr("dir_up", self._lang))
        elif pkt.joy_y < 1500:
            dirs.append(tr("dir_down", self._lang))
        dir_txt = (
            tr("local_dir_prefix", self._lang) + " · ".join(dirs)
            if dirs
            else tr("local_dir_center", self._lang)
        )
        _set_if_changed(self._lbl_joy_dir, dir_txt)

        # STOP sayfası korunan açılar ve sebep
        _set_if_changed(self._lbl_hp_v, f"{pkt.pan_target}°")
        _set_if_changed(self._lbl_ht_v, f"{pkt.tilt_target}°")

    def sync_selected_angles_silently(self, pan: int, tilt: int) -> None:
        self._syncing = True
        try:
            for w, val in (
                (self.sl_pan, pan),
                (self.sp_pan, pan),
                (self.sl_tilt, tilt),
                (self.sp_tilt, tilt),
            ):
                w.blockSignals(True)
                w.setValue(val)
                w.blockSignals(False)
        finally:
            self._syncing = False

    def update_angle_audit(
        self,
        sel_pan: int,
        sel_tilt: int,
        sent_pan: Optional[int],
        sent_tilt: Optional[int],
        stm_pan: int,
        stm_tilt: int,
    ) -> None:
        self._audit_state = (sel_pan, sel_tilt, sent_pan, sent_tilt, stm_pan, stm_tilt)
        sent_txt = f"{sent_pan}°/{sent_tilt}°" if sent_pan is not None and sent_tilt is not None else "—"
        _set_if_changed(
            self._lbl_angle_audit,
            tr(
                "audit_fmt",
                self._lang,
                sp=sel_pan,
                st=sel_tilt,
                sent=sent_txt,
                mp=stm_pan,
                mt=stm_tilt,
            ),
        )

    def _update_rem_state_label(self) -> None:
        if not self._connected:
            key = "manual_offline"
        else:
            key = "manual_remote_active"
        _set_if_changed(self._lbl_rem_state, tr(key, self._lang))

    def _update_mode_buttons(self) -> None:
        t = self._palette
        mode_colors = {
            MODE_AUTO: "#16A34A" if t["name"] == "dark" else t["success"],
            MODE_LOCAL: t.get("accent_btn", t["accent"]),
            MODE_REMOTE: t["remote"],
        }
        for mid, btn in self._mode_btns.items():
            btn.setEnabled(self._connected and self._current_mode != MODE_STOP)
            if self._connected and mid == self._current_mode:
                col = mode_colors[mid]
                btn.setStyleSheet(
                    f"background-color: {col}; color: #FFFFFF; border: 1px solid {col}; "
                    f"border-radius: 7px; font-weight: 700; padding: 0px 4px;"
                )
            else:
                btn.setStyleSheet(
                    f"background-color: transparent; color: {t['text_muted']}; border: none; "
                    f"border-radius: 7px; font-weight: 600; padding: 0px 4px;"
                )

    def _update_send_button_state(self) -> None:
        is_remote = self._connected and (self._current_mode == MODE_REMOTE)
        live = self.chk_live.isChecked()
        self.btn_send_angles.setEnabled(is_remote and not live)
        if not self._connected:
            _set_if_changed(self._lbl_live_hint, tr("hint_offline", self._lang))
        elif live and is_remote:
            _set_if_changed(self._lbl_live_hint, tr("hint_live_on", self._lang))
        else:
            _set_if_changed(self._lbl_live_hint, tr("hint_live_off", self._lang))

    def _on_live_toggled(self, checked: bool) -> None:
        self._update_send_button_state()
        self.live_mode_changed.emit(checked)

    def _on_slider_changed(self, _val: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            pan = self.sl_pan.value()
            tilt = self.sl_tilt.value()
            self.sp_pan.blockSignals(True)
            self.sp_pan.setValue(pan)
            self.sp_pan.blockSignals(False)
            self.sp_tilt.blockSignals(True)
            self.sp_tilt.setValue(tilt)
            self.sp_tilt.blockSignals(False)
        finally:
            self._syncing = False

        self.user_selection_changed.emit(pan, tilt)
        if not self._connected:
            self.offline_preview_angles.emit(pan, tilt)
        elif self.live_control_enabled:
            self.angle_command_requested.emit(pan, tilt, False)

    def _on_slider_released(self) -> None:
        if self.live_control_enabled:
            self.angle_command_requested.emit(self.sl_pan.value(), self.sl_tilt.value(), True)

    def _on_spin_changed(self, _val: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            pan = self.sp_pan.value()
            tilt = self.sp_tilt.value()
            self.sl_pan.blockSignals(True)
            self.sl_pan.setValue(pan)
            self.sl_pan.blockSignals(False)
            self.sl_tilt.blockSignals(True)
            self.sl_tilt.setValue(tilt)
            self.sl_tilt.blockSignals(False)
        finally:
            self._syncing = False

        self.user_selection_changed.emit(pan, tilt)
        if not self._connected:
            self.offline_preview_angles.emit(pan, tilt)
        elif self.live_control_enabled:
            self.angle_command_requested.emit(pan, tilt, False)

    def _on_spin_finished(self) -> None:
        if self.live_control_enabled:
            self.angle_command_requested.emit(self.sp_pan.value(), self.sp_tilt.value(), True)

    def _update_step_labels(self, step: int) -> None:
        self.btn_up.setText(tr("btn_tilt_p", self._lang, step=step))
        self.btn_dn.setText(tr("btn_tilt_m", self._lang, step=step))
        self.btn_lt.setText(tr("btn_pan_m", self._lang, step=step))
        self.btn_rt.setText(tr("btn_pan_p", self._lang, step=step))

    def _nudge(self, dp: int, dt: int) -> None:
        pan = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, self.sp_pan.value() + dp))
        tilt = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, self.sp_tilt.value() + dt))
        self.sync_selected_angles_silently(pan, tilt)
        self.user_selection_changed.emit(pan, tilt)
        if not self._connected:
            self.offline_preview_angles.emit(pan, tilt)
        elif self.live_control_enabled:
            self.angle_command_requested.emit(pan, tilt, True)

    def _center_angles(self) -> None:
        self.sync_selected_angles_silently(SERVO_CENTER_DEG, SERVO_CENTER_DEG)
        self.user_selection_changed.emit(SERVO_CENTER_DEG, SERVO_CENTER_DEG)
        if not self._connected:
            self.offline_preview_angles.emit(SERVO_CENTER_DEG, SERVO_CENTER_DEG)
        elif self.live_control_enabled:
            self.angle_command_requested.emit(SERVO_CENTER_DEG, SERVO_CENTER_DEG, True)

    def _emit_send_angles(self) -> None:
        if self._connected and self._current_mode == MODE_REMOTE:
            self.angle_command_requested.emit(self.sp_pan.value(), self.sp_tilt.value(), True)

    def _emit_threshold(self) -> None:
        start_pct = self.sp_start.value()
        stop_pct = self.sp_stop.value()
        if stop_pct >= start_pct:
            QMessageBox.warning(
                self,
                tr("dlg_bad_thr_title", self._lang),
                tr("dlg_bad_thr_msg", self._lang),
            )
            return
        self.threshold_requested.emit(start_pct, stop_pct)
