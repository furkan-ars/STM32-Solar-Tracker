"""NumPy hızlandırmalı, 3-nokta Blinn-Phong aydınlatmalı 3B güneş paneli görselleştirmesi (v6.0).

Özellikler:
- Hız sınırlamalı, salınımsız, kritik sönümlü 60 FPS bağımsız Pan/Tilt Servo interpolasyonu.
- 10 Hz telemetri adımları arasında 280 ms duruş yumuşatma penceresi; sonrasında 0 Hz tam bekleme.
- Döner kaide, çift kollu taşıyıcı ve yüzeye gömülü dört sensörlü fotovoltaik panel.
- Küresel Blinn-Phong derinlik sıralaması (painter's algorithm) + perspektif arka yüz ayıklama (sıfır dış çizgi artefaktı).
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Dict, List, Optional, Tuple

import numpy as np
from PyQt5.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QLinearGradient,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QTransform,
)
from PyQt5.QtWidgets import QPushButton, QSizePolicy, QWidget

from .config import (
    ADC_MAX,
    ANIM_DEFAULT_CAM_PITCH,
    ANIM_DEFAULT_CAM_YAW,
    ANIM_DEFAULT_ZOOM,
    ANIM_TIMER_MS,
    ANIM_ZOOM_MAX,
    ANIM_ZOOM_MIN,
    DEFAULT_SERVO_SPEED_DPS,
    LIGHT_THEME,
    LDR_CHANNELS,
    SERVO_CENTER_DEG,
    SERVO_MAX_DEG,
    SERVO_MIN_DEG,
)
from .i18n import tr
from .theme_manager import make_vector_icon


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _hex_rgb(hex_color: str) -> Tuple[float, float, float]:
    c = QColor(hex_color)
    return float(c.red()), float(c.green()), float(c.blue())


def _build_box_mesh(
    x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
    rgb: Tuple[float, float, float], spec: float = 0.25,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Dışa dönük CCW sargılı 6 yüzlü 3B kutu mesh'i."""
    verts = np.array(
        [
            [x0, y0, z0],  # 0
            [x1, y0, z0],  # 1
            [x1, y1, z0],  # 2
            [x0, y1, z0],  # 3
            [x0, y0, z1],  # 4
            [x1, y0, z1],  # 5
            [x1, y1, z1],  # 6
            [x0, y1, z1],  # 7
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            [4, 5, 6, 7],  # front (+Z)
            [1, 0, 3, 2],  # back (-Z)
            [7, 6, 2, 3],  # top (+Y)
            [0, 1, 5, 4],  # bottom (-Y)
            [5, 1, 2, 6],  # right (+X)
            [0, 4, 7, 3],  # left (-X)
        ],
        dtype=np.int32,
    )
    cols = np.tile(np.array(rgb, dtype=np.float64), (6, 1))
    specs = np.full(6, spec, dtype=np.float64)
    return verts, faces, cols, specs


def _build_frustum_y_mesh(
    cx: float, cz: float, y_bot: float, y_top: float, r_bot: float, r_top: float,
    segs: int, rgb_side: Tuple[float, float, float],
    rgb_top: Optional[Tuple[float, float, float]] = None,
    rgb_bot: Optional[Tuple[float, float, float]] = None,
    spec: float = 0.35,
    cap_top: bool = True,
    cap_bot: bool = True,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Y ekseni boyunca kesik koni/silindir (gerçek dışa dönük CCW normallerle)."""
    if rgb_top is None:
        rgb_top = rgb_side
    if rgb_bot is None:
        rgb_bot = rgb_side

    thetas = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    sin_t = np.sin(thetas)
    cos_t = np.cos(thetas)

    verts: List[List[float]] = []
    # 0..segs-1: bot ring, segs..2*segs-1: top ring
    for i in range(segs):
        verts.append([cx + r_bot * sin_t[i], y_bot, cz + r_bot * cos_t[i]])
    for i in range(segs):
        verts.append([cx + r_top * sin_t[i], y_top, cz + r_top * cos_t[i]])
    idx_top_c = len(verts)
    verts.append([cx, y_top, cz])
    idx_bot_c = len(verts)
    verts.append([cx, y_bot, cz])

    face_list: List[List[int]] = []
    col_list: List[Tuple[float, float, float]] = []
    spec_list: List[float] = []

    for i in range(segs):
        j = (i + 1) % segs
        face_list.append([i, j, segs + j, segs + i])
        col_list.append(rgb_side)
        spec_list.append(spec)

    if cap_top:
        for i in range(segs):
            j = (i + 1) % segs
            # normal (+Y): (top_c, top[i], top[j])
            face_list.append([idx_top_c, segs + i, segs + j, segs + j])
            col_list.append(rgb_top)
            spec_list.append(spec)

    if cap_bot:
        for i in range(segs):
            j = (i + 1) % segs
            # normal (-Y): (bot_c, bot[j], bot[i])
            face_list.append([idx_bot_c, j, i, i])
            col_list.append(rgb_bot)
            spec_list.append(spec)

    return (
        np.array(verts, dtype=np.float64),
        np.array(face_list, dtype=np.int32),
        np.array(col_list, dtype=np.float64),
        np.array(spec_list, dtype=np.float64),
    )


def _build_cylinder_x_mesh(
    x0: float, x1: float, cy: float, cz: float, radius: float, segs: int,
    rgb: Tuple[float, float, float], spec: float = 0.55,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """X ekseni boyunca silindirik mil/yatak."""
    thetas = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    cos_t = np.cos(thetas)
    sin_t = np.sin(thetas)

    verts: List[List[float]] = []
    for i in range(segs):
        verts.append([x0, cy + radius * cos_t[i], cz + radius * sin_t[i]])
    for i in range(segs):
        verts.append([x1, cy + radius * cos_t[i], cz + radius * sin_t[i]])
    idx_lc = len(verts)
    verts.append([x0, cy, cz])
    idx_rc = len(verts)
    verts.append([x1, cy, cz])

    face_list: List[List[int]] = []
    col_list: List[Tuple[float, float, float]] = []
    spec_list: List[float] = []

    for i in range(segs):
        j = (i + 1) % segs
        # Side normal radial: right[i], left[i], left[j], right[j]
        face_list.append([segs + i, i, j, segs + j])
        col_list.append(rgb)
        spec_list.append(spec)
        # Left cap (-X): left_c, left[j], left[i]
        face_list.append([idx_lc, j, i, i])
        col_list.append(rgb)
        spec_list.append(spec)
        # Right cap (+X): right_c, right[i], right[j]
        face_list.append([idx_rc, segs + i, segs + j, segs + j])
        col_list.append(rgb)
        spec_list.append(spec)

    return (
        np.array(verts, dtype=np.float64),
        np.array(face_list, dtype=np.int32),
        np.array(col_list, dtype=np.float64),
        np.array(spec_list, dtype=np.float64),
    )


def _merge_meshes(
    parts: List[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    v_all, f_all, c_all, s_all = [], [], [], []
    offset = 0
    for v, f, c, s in parts:
        v_all.append(v)
        f_all.append(f + offset)
        c_all.append(c)
        s_all.append(s)
        offset += v.shape[0]
    return (
        np.vstack(v_all),
        np.vstack(f_all),
        np.vstack(c_all),
        np.concatenate(s_all),
    )


class PlatformAnimator:
    """Kritik sönümlü, fiziksel hız sınırlamalı, salınımsız Pan & Tilt interpolasyon motoru."""

    _TAU_S: float = 0.085

    def __init__(self, max_speed_dps: float = DEFAULT_SERVO_SPEED_DPS):
        self.max_speed_dps: float = max_speed_dps
        self.pan: float = float(SERVO_CENTER_DEG)
        self.tilt: float = float(SERVO_CENTER_DEG)
        self.target_pan: float = float(SERVO_CENTER_DEG)
        self.target_tilt: float = float(SERVO_CENTER_DEG)

    def set_speed_dps(self, speed_dps: float) -> None:
        self.max_speed_dps = _clamp(float(speed_dps), 30.0, 360.0)

    def set_target(self, pan_deg: float, tilt_deg: float) -> None:
        self.target_pan = _clamp(float(pan_deg), SERVO_MIN_DEG, SERVO_MAX_DEG)
        self.target_tilt = _clamp(float(tilt_deg), SERVO_MIN_DEG, SERVO_MAX_DEG)

    @property
    def is_moving(self) -> bool:
        return abs(self.target_pan - self.pan) > 0.04 or abs(self.target_tilt - self.tilt) > 0.04

    def _step_axis(self, cur: float, tgt: float, dt: float) -> Tuple[float, bool]:
        diff = tgt - cur
        adiff = abs(diff)
        if adiff <= 0.03:
            return tgt, (adiff > 1e-4)

        max_delta = self.max_speed_dps * dt
        # Yumuşak üstel yaklaşım + son oturuşta takılmayı önleyen min sürünme hızı
        exp_step = adiff * (1.0 - math.exp(-dt / self._TAU_S))
        min_creep = min(adiff, 14.0 * dt)
        step = min(adiff, max_delta, max(exp_step, min_creep))
        nxt = _clamp(cur + math.copysign(step, diff), SERVO_MIN_DEG, SERVO_MAX_DEG)
        return nxt, True

    def step(self, dt_s: float) -> bool:
        dt = _clamp(dt_s, 0.0, 0.15)
        if dt <= 0.0:
            return False
        self.pan, moved_p = self._step_axis(self.pan, self.target_pan, dt)
        self.tilt, moved_t = self._step_axis(self.tilt, self.target_tilt, dt)
        return moved_p or moved_t


class PlatformViewWidget(QWidget):
    """NumPy + Blinn-Phong ışıklandırmalı 3B CAD Optik Sensör Tareti widget'ı."""

    fps_updated = pyqtSignal(float)
    perf_updated = pyqtSignal(float, float, bool)  # (avg_fps, avg_frame_ms, is_active)
    pose_updated = pyqtSignal(float, float, float, float)  # (est_pan, est_tilt, target_pan, target_tilt)
    expand_toggled = pyqtSignal(bool)

    _Y_BASE: float = -0.62
    _Y_HINGE: float = 0.20

    # Stüdyo 3-nokta ışık yönleri (kamera uzayında normalize)
    _L_KEY = np.array([-0.42, 0.74, 0.52], dtype=np.float64)
    _L_FILL = np.array([0.65, 0.22, 0.72], dtype=np.float64)
    _H_KEY = np.array([-0.24, 0.45, 0.86], dtype=np.float64)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumSize(260, 260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.OpenHandCursor)

        self._palette: Dict[str, str] = LIGHT_THEME
        self._lang: str = "tr"
        self.animator = PlatformAnimator(DEFAULT_SERVO_SPEED_DPS)

        self._cam_yaw: float = float(ANIM_DEFAULT_CAM_YAW)
        self._cam_pitch: float = float(ANIM_DEFAULT_CAM_PITCH)
        self._cam_zoom: float = float(ANIM_DEFAULT_ZOOM)
        self._drag_last_pos: Optional[QPoint] = None
        self._expanded: bool = False

        self._ghost_pan: float = float(SERVO_CENTER_DEG)
        self._ghost_tilt: float = float(SERVO_CENTER_DEG)
        self._show_ghost: bool = False

        self._connected: bool = False
        self._offline_preview: bool = False
        self._simulation_mode: bool = False
        self._minimized: bool = False
        self._target_ldrs = [0.0, 0.0, 0.0, 0.0]
        self._disp_ldrs = [0.0, 0.0, 0.0, 0.0]

        self._last_tick_mono = time.monotonic()
        self._idle_grace_until: float = 0.0
        self._frame_times: deque[float] = deque(maxlen=120)
        self._frame_durations_ms: deque[float] = deque(maxlen=60)
        self._last_fps_emit = time.monotonic()
        self._measured_fps: float = 0.0
        self._avg_frame_ms: float = 0.0
        self._is_active_anim: bool = False

        self._bg_cache_key: Optional[Tuple[int, int, str, float, float, float, float]] = None
        self._bg_cache_pixmap: Optional[QPixmap] = None

        self.btn_cam_reset = QPushButton(self)
        self.btn_cam_reset.setObjectName("BtnIconFloat")
        self.btn_cam_reset.setFixedSize(26, 26)
        self.btn_cam_reset.setIconSize(QSize(14, 14))
        self.btn_cam_reset.setCursor(Qt.PointingHandCursor)
        self.btn_cam_reset.clicked.connect(self.reset_camera)

        self.btn_expand = QPushButton(self)
        self.btn_expand.setObjectName("BtnIconFloat")
        self.btn_expand.setCheckable(True)
        self.btn_expand.setChecked(False)
        self.btn_expand.setFixedSize(26, 26)
        self.btn_expand.setIconSize(QSize(14, 14))
        self.btn_expand.setCursor(Qt.PointingHandCursor)
        self.btn_expand.toggled.connect(self._on_expand_toggled)

        self._init_static_geometry()
        self._rebuild_paint_styles()
        self._update_button_metadata()

        self._timer = QTimer(self)
        self._timer.setInterval(ANIM_TIMER_MS)
        self._timer.timeout.connect(self._on_frame_tick)

    def _init_static_geometry(self) -> None:
        yb = self._Y_BASE
        yh = self._Y_HINGE

        base, hub = (75, 87, 106), (96, 113, 133)
        arm, metal = (80, 97, 117), (192, 205, 219)
        w_parts = [
            _build_frustum_y_mesh(0, 0, yb - .30, yb - .23, .69, .71, 40, base, hub, cap_top=False),
            _build_frustum_y_mesh(0, 0, yb - .23, yb - .12, .71, .65, 40, hub, base, cap_bot=False),
        ]
        self._w_v, self._w_f, self._w_c, self._w_s = _merge_meshes(w_parts)
        p_parts = [
            _build_frustum_y_mesh(0, 0, yb - .12, yb + .04, .53, .49, 40, base, hub),
            _build_box_mesh(-.52, .52, yb + .04, yb + .12, -.085, .085, arm),
        ]
        for left, right in ((-.52, -.45), (.45, .52)):
            p_parts.append(_build_box_mesh(left, right, yb + .12, yh, -.085, .085, arm))
            p_parts.append(_build_cylinder_x_mesh(left - .012, right + .012, yh, 0, .086, 16, hub))

        self._base_face_ends = (len(w_parts[0][1]), len(self._w_f),
                                len(self._w_f) + len(p_parts[0][1]))
        self._p_v, self._p_f, self._p_c, self._p_s = _merge_meshes(p_parts)
        half_width, half_depth, top = .82, .48, .21
        t_parts = [
            _build_cylinder_x_mesh(-.45, .45, 0, 0, .042, 16, metal),
            _build_box_mesh(-.07, .07, 0, top - .035, -.07, .07, arm),
            _build_box_mesh(-half_width, half_width, top - .035, top,
                            -half_depth, half_depth, metal),
        ]
        self._t_v, self._t_f, self._t_c, self._t_s = _merge_meshes(t_parts)
        self._all_colors = np.vstack([self._w_c, self._p_c, self._t_c])
        self._all_specs = np.concatenate([self._w_s, self._p_s, self._t_s])
        # The final box has six faces; its top is index 2 in _build_box_mesh.
        self._plate_start = len(self._all_colors) - 6
        self._plate_front = self._plate_start + 2
        self._surface_rect = QPolygonF([QPointF(0, 96), QPointF(164, 96),
                                        QPointF(164, 0), QPointF(0, 0)])

        # Zemin referans yayı, dönüş oku ve hayalet önizleme halkası için hafif koordinatlar
        arc_pts = []
        for deg in range(SERVO_MIN_DEG, SERVO_MAX_DEG + 1, 10):
            r = math.radians(deg - 90.0)
            arc_pts.append((0.86 * math.sin(r), yb - 0.295, 0.86 * math.cos(r)))
        self._static_azimuth_arc = np.array(arc_pts, dtype=np.float64)

        ticks = []
        for deg in (20, 55, 90, 125, 160):
            r = math.radians(deg - 90.0)
            r_in = 0.78
            r_out = 0.94 if deg in (20, 90, 160) else 0.89
            ticks.append((
                (r_in * math.sin(r), yb - 0.295, r_in * math.cos(r)),
                (r_out * math.sin(r), yb - 0.295, r_out * math.cos(r)),
                deg == 90,
            ))
        self._static_azimuth_ticks = tuple(ticks)

        self._ghost_outline = np.array([
            [-half_width, top, -half_depth], [half_width, top, -half_depth],
            [half_width, top, half_depth], [-half_width, top, half_depth],
        ], dtype=np.float64)
        self._ghost_cross_verts = np.array(
            [[0.0, top, -0.44], [0.0, top, 0.44], [-0.44, top, 0.0], [0.44, top, 0.0]],
            dtype=np.float64,
        )

        self._tmp_quad = QPolygonF([QPointF(), QPointF(), QPointF(), QPointF()])
        self._tmp_ghost_poly = QPolygonF([QPointF() for _ in self._ghost_outline])

    def _rebuild_paint_styles(self) -> None:
        t = self._palette
        self._is_dark = t["name"] == "dark"
        gcol = QColor(t["ghost"])
        gfill = QColor(t["ghost"])
        gfill.setAlpha(26)
        self._pen_ghost_poly = QPen(gcol, 1.8, Qt.DashLine)
        self._brush_ghost_fill = QBrush(gfill)
        self._pen_ghost_cross = QPen(gcol, 1.3, Qt.DashLine)

        self.btn_cam_reset.setIcon(make_vector_icon("camera_reset", t["text"], 14))
        self.btn_expand.setIcon(make_vector_icon("collapse" if self._expanded else "expand", t["text"], 14))

    def _update_button_metadata(self) -> None:
        self.btn_cam_reset.setToolTip(tr("cam_reset_tip", self._lang))
        self.btn_expand.setToolTip(tr("cam_expand_tip", self._lang))
        if not self._connected and self._offline_preview:
            self.setToolTip(tr("offline_warn", self._lang))
        else:
            self.setToolTip("")

    def _position_overlay_buttons(self) -> None:
        w = self.width()
        self.btn_expand.move(max(8, w - 36), 8)
        self.btn_cam_reset.move(max(8, w - 68), 8)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_overlay_buttons()

    def _on_expand_toggled(self, checked: bool) -> None:
        self._expanded = bool(checked)
        self.btn_expand.setIcon(
            make_vector_icon("collapse" if self._expanded else "expand", self._palette["text"], 14)
        )
        self.expand_toggled.emit(self._expanded)

    def reset_camera(self) -> None:
        self._cam_yaw = float(ANIM_DEFAULT_CAM_YAW)
        self._cam_pitch = float(ANIM_DEFAULT_CAM_PITCH)
        self._cam_zoom = float(ANIM_DEFAULT_ZOOM)
        self.update()

    @property
    def measured_fps(self) -> float:
        return self._measured_fps

    def set_language(self, lang: str) -> None:
        norm = "en" if lang == "en" else "tr"
        if self._lang != norm:
            self._lang = norm
            self._update_button_metadata()

    def set_simulation_mode(self, enabled: bool) -> None:
        self._simulation_mode = bool(enabled)

    def set_palette_theme(self, palette: Dict[str, str]) -> None:
        self._palette = palette
        self._bg_cache_key = None
        self._rebuild_paint_styles()
        self.update()

    def set_servo_speed_dps(self, speed_dps: float) -> None:
        self.animator.set_speed_dps(speed_dps)

    def set_connected(self, connected: bool) -> None:
        conn = bool(connected)
        if self._connected != conn:
            self._connected = conn
            self._update_button_metadata()
            self.update()

    def set_offline_preview(self, enabled: bool) -> None:
        self._offline_preview = bool(enabled)
        if not self._offline_preview:
            self._show_ghost = False
        self._update_button_metadata()
        self.update()

    def set_preview_angles(self, pan: int, tilt: int) -> None:
        self.animator.set_target(pan, tilt)
        self._emit_pose()
        self._ensure_active_timer()
        self.update()

    def apply_stm32_ack_target(self, pan: int, tilt: int, ack_mono: float) -> float:
        self.animator.set_target(pan, tilt)
        self._emit_pose()
        self._ensure_active_timer()
        self.update()
        return max(0.0, (time.monotonic() - ack_mono) * 1000.0)

    def set_ghost_target(self, pan: int, tilt: int, visible: bool) -> None:
        self._ghost_pan = _clamp(float(pan), SERVO_MIN_DEG, SERVO_MAX_DEG)
        self._ghost_tilt = _clamp(float(tilt), SERVO_MIN_DEG, SERVO_MAX_DEG)
        self._show_ghost = visible
        if self.animator.is_moving:
            self._ensure_active_timer()
        self.update()

    def update_from_telemetry(
        self,
        pan_target: int,
        tilt_target: int,
        mpu_present: bool,
        ldrs: Tuple[int, int, int, int],
        joy_x: int = 2048,
        joy_y: int = 2048,
        error_x_pct: Optional[float] = None,
        error_y_pct: Optional[float] = None,
    ) -> None:
        del mpu_present, joy_x, joy_y, error_x_pct, error_y_pct
        self.animator.set_target(pan_target, tilt_target)
        for i in range(4):
            self._target_ldrs[i] = float(ldrs[i])

        self._emit_pose()

        if self.animator.is_moving:
            self._ensure_active_timer()
            return

        # Durağan iken zamanlayıcıyı çalıştırma; yalnız LDR parlaklığı anlamlı değişirse tek kare çiz
        max_ldr_delta = max(abs(self._target_ldrs[i] - self._disp_ldrs[i]) for i in range(4))
        if max_ldr_delta >= 35.0:
            for i in range(4):
                self._disp_ldrs[i] = self._target_ldrs[i]
            self.update()

    def _paint_panel_surface(self, p: QPainter, corners: QPolygonF) -> None:
        # Map one continuous surface, including its four flush sensor marks, to the plate.
        transform = QTransform()
        if not QTransform.quadToQuad(self._surface_rect, corners, transform):
            return
        p.save()
        p.setWorldTransform(transform, True)
        p.fillRect(QRectF(1, 1, 162, 94), QColor("#b0c3d0"))
        glass = QLinearGradient(1, 0, 120, 100)
        glass.setColorAt(0, QColor("#24486b"))
        glass.setColorAt(.5, QColor("#133658"))
        glass.setColorAt(1, QColor("#264e6b"))
        p.setBrush(glass)
        p.setPen(Qt.NoPen)
        for col in range(8):
            for row in range(4):
                p.drawRoundedRect(QRectF(2 + col * 20, 2 + row * 23, 19.65, 22.65), 1.15, 1.15)
        p.setPen(QPen(QColor(160, 191, 211, 96), .19))
        for col in range(8):
            for row in range(4):
                y = 2 + row * 23
                for wire in (1, 2, 3):
                    x = 2 + col * 20 + wire * 4.9
                    p.drawLine(QPointF(x, y + .9), QPointF(x, y + 21.8))
        corners = ((6, 6), (158, 6), (6, 90), (158, 90))
        for (x, y), channel, reading in zip(corners, LDR_CHANNELS, self._disp_ldrs):
            strength = _clamp(reading / ADC_MAX, 0, 1)
            p.setBrush(QColor(20 + int(15 * strength), 40 + int(15 * strength), 58))
            p.setPen(QPen(QColor(self._palette[channel[3]]), .9))
            p.drawEllipse(QPointF(x, y), 1.85, 1.85)
        p.restore()

    def _emit_pose(self) -> None:
        self.pose_updated.emit(
            self.animator.pan,
            self.animator.tilt,
            self.animator.target_pan,
            self.animator.target_tilt,
        )

    def _ensure_active_timer(self) -> None:
        self._idle_grace_until = time.monotonic() + 0.28
        if self._minimized or not self.isVisible():
            return
        if not self._timer.isActive():
            self._last_tick_mono = time.monotonic()
            self._timer.start()

    def set_window_minimized(self, minimized: bool) -> None:
        min_b = bool(minimized)
        if self._minimized == min_b:
            return
        self._minimized = min_b
        if self._minimized:
            self._timer.stop()
            if self._is_active_anim:
                self._is_active_anim = False
                self.perf_updated.emit(0.0, self._avg_frame_ms, False)
        else:
            if self.isVisible():
                if self.animator.is_moving:
                    self._ensure_active_timer()
                self.update()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        if not self._minimized and self.animator.is_moving:
            self._ensure_active_timer()
        super().showEvent(event)

    # ==================== ETKİLEŞİMLİ KAMERA YÖRÜNGESİ ====================
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_last_pos = event.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (event.buttons() & Qt.LeftButton) and self._drag_last_pos is not None:
            dx = event.x() - self._drag_last_pos.x()
            dy = event.y() - self._drag_last_pos.y()
            self._drag_last_pos = event.pos()
            self._cam_yaw = _clamp(self._cam_yaw + dx * 0.45, -65.0, 65.0)
            self._cam_pitch = _clamp(self._cam_pitch + dy * 0.35, -10.0, 48.0)
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_last_pos = None
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.reset_camera()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta != 0:
            steps = delta / 120.0
            new_zoom = _clamp(self._cam_zoom + steps * 0.08, ANIM_ZOOM_MIN, ANIM_ZOOM_MAX)
            if new_zoom != self._cam_zoom:
                self._cam_zoom = new_zoom
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    # ==================== ZAMANLAYICI & PERFORMANS ====================
    def _on_frame_tick(self) -> None:
        now = time.monotonic()
        dt = now - self._last_tick_mono
        self._last_tick_mono = now

        moved = self.animator.step(dt)
        still_moving = self.animator.is_moving
        if still_moving:
            self._idle_grace_until = now + 0.28

        alpha = min(1.0, dt * 16.0)
        for i in range(4):
            diff = self._target_ldrs[i] - self._disp_ldrs[i]
            if abs(diff) > 2.0:
                self._disp_ldrs[i] += diff * alpha
            else:
                self._disp_ldrs[i] = self._target_ldrs[i]
        self._emit_pose()

        if moved or still_moving or (now < self._idle_grace_until):
            self._is_active_anim = moved or still_moving
            if moved or still_moving:
                self.update()
            if (now - self._last_fps_emit) >= 0.35:
                self._last_fps_emit = now
                self._recompute_fps(now)
                self.fps_updated.emit(self._measured_fps)
                self.perf_updated.emit(self._measured_fps, self._avg_frame_ms, self._is_active_anim)
        else:
            # 280 ms durgunluk penceresi doldu -> zamanlayıcıyı kapat (0 Hz boşta!)
            for i in range(4):
                self._disp_ldrs[i] = self._target_ldrs[i]
            self._is_active_anim = False
            self._timer.stop()
            self.update()
            self._recompute_fps(now)
            self.fps_updated.emit(0.0)
            self.perf_updated.emit(0.0, self._avg_frame_ms, False)

    def _recompute_fps(self, now: float) -> None:
        while self._frame_times and (now - self._frame_times[0]) > 1.0:
            self._frame_times.popleft()
        self._measured_fps = float(len(self._frame_times))
        if self._frame_durations_ms:
            self._avg_frame_ms = sum(self._frame_durations_ms) / len(self._frame_durations_ms)
        else:
            self._avg_frame_ms = 0.0

    # ==================== NUMPY PROJEKSİYON & BLINN-PHONG RENDER ====================
    def _stage_metrics(self, w: float, h: float) -> Tuple[float, float, float]:
        cx = w * 0.50
        cy = h * 0.53
        base_scale = min((w - 20.0) / 2.25, (h - 24.0) / 1.95) * 0.94
        return cx, cy, base_scale * self._cam_zoom

    @staticmethod
    def _cam_matrix(cam_yaw_deg: float, cam_pitch_deg: float) -> np.ndarray:
        yr = math.radians(cam_yaw_deg)
        pr = math.radians(cam_pitch_deg)
        cy, sy = math.cos(yr), math.sin(yr)
        cp, sp = math.cos(pr), math.sin(pr)
        r_yaw = np.array([[cy, 0.0, -sy], [0.0, 1.0, 0.0], [sy, 0.0, cy]], dtype=np.float64)
        # row-vector transform: v @ M
        # x1 = x*cy + z*sy, z1 = -x*sy + z*cy
        r_yaw = np.array([[cy, 0.0, -sy], [0.0, 1.0, 0.0], [sy, 0.0, cy]], dtype=np.float64)
        # y2 = y*cp - z1*sp, z2 = y*sp + z1*cp
        r_pitch = np.array([[1.0, 0.0, 0.0], [0.0, cp, sp], [0.0, -sp, cp]], dtype=np.float64)
        return r_yaw @ r_pitch

    @staticmethod
    def _project_arr(cam_pts: np.ndarray, cx: float, cy: float, scale: float) -> np.ndarray:
        denom = np.maximum(1.8, 5.8 - cam_pts[:, 2] * 0.55)
        persp = 5.8 / denom
        sx = cx + cam_pts[:, 0] * scale * persp
        sy = cy - cam_pts[:, 1] * scale * persp
        return np.column_stack((sx, sy))

    def _ensure_bg_pixmap(self, w: int, h: int) -> QPixmap:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        t = self._palette
        key = (
            w,
            h,
            t["name"],
            round(self._cam_yaw, 1),
            round(self._cam_pitch, 1),
            round(self._cam_zoom, 3),
            round(dpr, 2),
        )
        if self._bg_cache_key == key and self._bg_cache_pixmap is not None:
            return self._bg_cache_pixmap

        pm = QPixmap(max(1, int(round(w * dpr))), max(1, int(round(h * dpr))))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)

        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)

        wf, hf = float(w), float(h)
        bg_grad = QRadialGradient(wf * 0.5, hf * 0.48, max(wf, hf) * 0.65)
        c_center = QColor(t["canvas_bg"]).lighter(104 if t["name"] == "light" else 118)
        c_edge = QColor(t["canvas_bg"])
        bg_grad.setColorAt(0.0, c_center)
        bg_grad.setColorAt(1.0, c_edge)

        p.setPen(QPen(QColor(t["border"]), 1.0))
        p.setBrush(QBrush(bg_grad))
        p.drawRoundedRect(QRectF(0.5, 0.5, wf - 1.0, hf - 1.0), 10.0, 10.0)

        cx, cy, scale = self._stage_metrics(wf, hf)
        cam_m = self._cam_matrix(self._cam_yaw, self._cam_pitch)

        p.save()
        p.setClipRect(QRectF(2.0, 2.0, max(10.0, wf - 4.0), max(10.0, hf - 4.0)))

        # Yumuşak eliptik stüdyo zemin gölgesi
        shadow_center = self._project_arr(
            (np.array([[0.0, self._Y_BASE - 0.30, 0.0]], dtype=np.float64) @ cam_m),
            cx, cy, scale,
        )[0]
        rx = scale * 0.88
        ry = scale * 0.36
        sh_grad = QRadialGradient(shadow_center[0], shadow_center[1], rx)
        sh_alpha = 52 if t["name"] == "light" else 90
        sh_grad.setColorAt(0.0, QColor(15, 23, 42, sh_alpha))
        sh_grad.setColorAt(0.65, QColor(15, 23, 42, sh_alpha // 3))
        sh_grad.setColorAt(1.0, QColor(15, 23, 42, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sh_grad))
        p.drawEllipse(QPointF(shadow_center[0], shadow_center[1]), rx, ry)

        # İnce CAD azimut referans yayı ve 20°..160° derece çizgileri
        arc_2d = self._project_arr(self._static_azimuth_arc @ cam_m, cx, cy, scale)
        arc_col = QColor(t["pan_color"])
        arc_col.setAlpha(140)
        p.setPen(QPen(arc_col, 1.4, Qt.DashLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in arc_2d]))

        for a, b, major in self._static_azimuth_ticks:
            pts_2d = self._project_arr(np.array([a, b], dtype=np.float64) @ cam_m, cx, cy, scale)
            p.setPen(QPen(QColor(t["pan_color"] if major else t["text_muted"]), 1.7 if major else 1.0))
            p.drawLine(QPointF(pts_2d[0, 0], pts_2d[0, 1]), QPointF(pts_2d[1, 0], pts_2d[1, 1]))

        p.restore()
        p.end()
        self._bg_cache_key = key
        self._bg_cache_pixmap = pm
        return pm

    def paintEvent(self, _event) -> None:
        t0 = time.perf_counter()
        if self._is_active_anim:
            self._frame_times.append(time.monotonic())

        wi = max(1, self.width())
        hi = max(1, self.height())
        w = float(wi)
        h = float(hi)

        bg_pm = self._ensure_bg_pixmap(wi, hi)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, bg_pm)

        p.save()
        p.setClipRect(QRectF(2.0, 2.0, max(10.0, w - 4.0), max(10.0, h - 4.0)))
        self._draw_3d_stage(p, w, h)
        p.restore()

        p.end()
        frame_ms = (time.perf_counter() - t0) * 1000.0
        self._frame_durations_ms.append(frame_ms)

    def _draw_3d_stage(self, p: QPainter, w: float, h: float) -> None:
        cx, cy, scale = self._stage_metrics(w, h)
        cam_m = self._cam_matrix(self._cam_yaw, self._cam_pitch)

        pan_r = math.radians(self.animator.pan - 90.0)
        tilt_r = math.radians((self.animator.tilt - 90.0) * 0.78)
        cp_a, sp_a = math.cos(pan_r), math.sin(pan_r)
        ct_a, st_a = math.cos(tilt_r), math.sin(tilt_r)

        r_pan = np.array([[cp_a, 0.0, -sp_a], [0.0, 1.0, 0.0], [sp_a, 0.0, cp_a]], dtype=np.float64)
        # Tilt X ekseni dönüşü: ty = y*ct - z*st, tz = y*st + z*ct
        r_tilt = np.array([[1.0, 0.0, 0.0], [0.0, ct_a, st_a], [0.0, -st_a, ct_a]], dtype=np.float64)

        pan_cam_m = r_pan @ cam_m
        tilt_cam_m = r_tilt @ r_pan @ cam_m

        # 1. Tüm 3 grubu kamera uzayına vektörel dönüştür
        w_cam = self._w_v @ cam_m
        p_cam = self._p_v @ pan_cam_m

        t_rot_pan = self._t_v @ r_tilt @ r_pan
        t_rot_pan[:, 1] += self._Y_HINGE
        t_cam = t_rot_pan @ cam_m

        # Tek köşe havuzu + küresel yüz indeksleri
        off_p = self._w_v.shape[0]
        off_t = off_p + self._p_v.shape[0]
        all_cam = np.vstack([w_cam, p_cam, t_cam])
        all_2d = self._project_arr(all_cam, cx, cy, scale)

        all_faces = np.vstack([self._w_f, self._p_f + off_p, self._t_f + off_t])
        v0 = all_cam[all_faces[:, 0]]
        v1 = all_cam[all_faces[:, 1]]
        v2 = all_cam[all_faces[:, 2]]
        v3 = all_cam[all_faces[:, 3]]

        centers = 0.25 * (v0 + v1 + v2 + v3)
        normals = np.cross(v1 - v0, v2 - v0)
        n_len = np.linalg.norm(normals, axis=1)
        valid_mask = n_len > 1e-8
        n_len_safe = np.where(valid_mask, n_len, 1.0)[:, None]
        normals = normals / n_len_safe

        # Perspektif kamera bakış vektörü (kamera konumu = (0, 0, +10.5))
        view_vecs = np.array([0.0, 0.0, 10.545], dtype=np.float64) - centers
        facing = np.einsum("ij,ij->i", normals, view_vecs)
        vis_idx = np.nonzero(valid_mask & (facing > 0.0))[0]

        if vis_idx.size > 0:
            # Görünür yüzleri derinliğe göre arkadan öne sırala (küresel painter's sort)
            z_depth = centers[vis_idx, 2]
            sorted_idx = vis_idx[np.argsort(z_depth, kind="mergesort")]

            plate = sorted_idx >= self._plate_start
            if facing[self._plate_front] > 0:
                sorted_idx = np.concatenate((sorted_idx[~plate], sorted_idx[plate]))
            elif facing[self._plate_start + 3] > 0:
                sorted_idx = np.concatenate((sorted_idx[plate], sorted_idx[~plate]))

            # The base tiers meet on horizontal planes. Sort the tiers from the
            # camera side of each plane so lower cap triangles cannot bleed through.
            camera_y = 10.545 * cam_m[1, 2]
            for end, height in reversed(tuple(zip(self._base_face_ends,
                    (self._Y_BASE - .23, self._Y_BASE - .12, self._Y_BASE + .04)))):
                lower = sorted_idx < end
                if camera_y >= height:
                    sorted_idx = np.concatenate((sorted_idx[lower], sorted_idx[~lower]))
                else:
                    sorted_idx = np.concatenate((sorted_idx[~lower], sorted_idx[lower]))

            vis_n = normals[sorted_idx]
            diff_key = np.maximum(0.0, vis_n @ self._L_KEY)
            diff_fill = np.maximum(0.0, vis_n @ self._L_FILL)
            spec_raw = np.maximum(0.0, vis_n @ self._H_KEY)
            s2 = spec_raw * spec_raw
            s4 = s2 * s2
            s8 = s4 * s4
            spec_pow = s8 * s8 * s2

            # Stüdyo 3-nokta aydınlatma katsayıları
            amb = 0.42 if self._is_dark else 0.46
            illum = amb + 0.48 * diff_key + 0.18 * diff_fill
            spec_add = (self._all_specs[sorted_idx] * 92.0) * spec_pow

            lit_rgb = np.clip(self._all_colors[sorted_idx] * illum[:, None] + spec_add[:, None], 0.0, 255.0).astype(np.int32)

            quad = self._tmp_quad
            col_obj = QColor()
            brush_obj = QBrush(Qt.SolidPattern)
            pen_obj = QPen()
            pen_obj.setWidthF(0.65)
            pen_obj.setJoinStyle(Qt.RoundJoin)

            f_verts = all_faces[sorted_idx]
            pts_list = all_2d.tolist()
            f_list = f_verts.tolist()
            rgb_list = lit_rgb.tolist()

            for k, face_index in enumerate(sorted_idx.tolist()):
                ia, ib, ic, id_ = f_list[k]
                pa, pb, pc, pd = pts_list[ia], pts_list[ib], pts_list[ic], pts_list[id_]
                quad[0].setX(pa[0]); quad[0].setY(pa[1])
                quad[1].setX(pb[0]); quad[1].setY(pb[1])
                quad[2].setX(pc[0]); quad[2].setY(pc[1])
                quad[3].setX(pd[0]); quad[3].setY(pd[1])

                r, g, b = rgb_list[k]
                col_obj.setRgb(r, g, b)
                brush_obj.setColor(col_obj)
                pen_obj.setColor(col_obj)
                p.setBrush(brush_obj)
                p.setPen(pen_obj)
                p.drawPolygon(quad)

                if face_index == self._plate_front:
                    self._paint_panel_surface(p, quad)

        # 4. REMOTE modunda kesikli dikdörtgen hayalet hedef önizlemesi
        if self._show_ghost and (
            abs(self._ghost_pan - self.animator.pan) > 0.8
            or abs(self._ghost_tilt - self.animator.tilt) > 0.8
        ):
            gp_r = math.radians(self._ghost_pan - 90.0)
            gt_r = math.radians((self._ghost_tilt - 90.0) * 0.78)
            cgp, sgp = math.cos(gp_r), math.sin(gp_r)
            cgt, sgt = math.cos(gt_r), math.sin(gt_r)
            r_gp = np.array([[cgp, 0.0, -sgp], [0.0, 1.0, 0.0], [sgp, 0.0, cgp]], dtype=np.float64)
            r_gt = np.array([[1.0, 0.0, 0.0], [0.0, cgt, sgt], [0.0, -sgt, cgt]], dtype=np.float64)

            gr_rot = self._ghost_outline @ r_gt @ r_gp
            gr_rot[:, 1] += self._Y_HINGE
            gr_2d = self._project_arr(gr_rot @ cam_m, cx, cy, scale)

            g_poly = self._tmp_ghost_poly
            for idx in range(len(self._ghost_outline)):
                g_poly[idx].setX(gr_2d[idx, 0])
                g_poly[idx].setY(gr_2d[idx, 1])
            p.setPen(self._pen_ghost_poly)
            p.setBrush(self._brush_ghost_fill)
            p.drawPolygon(g_poly)

            gc_rot = self._ghost_cross_verts @ r_gt @ r_gp
            gc_rot[:, 1] += self._Y_HINGE
            gc_2d = self._project_arr(gc_rot @ cam_m, cx, cy, scale)
            p.setPen(self._pen_ghost_cross)
            p.drawLine(QPointF(gc_2d[0, 0], gc_2d[0, 1]), QPointF(gc_2d[1, 0], gc_2d[1, 1]))
            p.drawLine(QPointF(gc_2d[2, 0], gc_2d[2, 1]), QPointF(gc_2d[3, 0], gc_2d[3, 1]))
