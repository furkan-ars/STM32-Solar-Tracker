"""SolarTracker v6.0 — Kapsamlı Birim, Entegrasyon, Benchmark ve Görsel Doğrulama Testleri."""

from __future__ import annotations

import os
import resource
import struct
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtGui import QPainter, QPixmap, QWheelEvent
from PyQt5.QtWidgets import QApplication

import solar_tracker_app.main_window as mw_mod
from mock_stm32_live_test import VirtualSTM32Slave, _inject_virtual_port
from solar_tracker_app.config import (
    ANIM_DEFAULT_ZOOM,
    ANIM_ZOOM_MAX,
    ANIM_ZOOM_MIN,
    CMD_GET_TELEMETRY,
    CMD_PING,
    CMD_SET_ANGLE,
    CMD_SET_MODE,
    CMD_STOP,
    ConnectionState,
    FLAG_MPU_PRESENT,
    MAX_LOG_LINES,
    MODE_AUTO,
    MODE_LOCAL,
    MODE_REMOTE,
    MODE_STOP,
    PLOT_MAX_POINTS,
    RESP_FLAG,
    SERVO_MAX_DEG,
    SERVO_MIN_DEG,
    TELEM_FMT,
)
from solar_tracker_app.i18n import tr
from solar_tracker_app.main_window import SolarTrackerMainWindow, _get_process_ram_mb
from solar_tracker_app.platform_view import PlatformAnimator, PlatformViewWidget
from solar_tracker_app.protocol import (
    StreamParser,
    build_frame,
    crc16_ccitt_false,
    unpack_telemetry,
)
from solar_tracker_app.serial_worker import CommandScheduler, SerialWorker
from solar_tracker_app.theme_manager import ThemeManager

SCRATCH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")


def _make_pkt(
    mode: int = MODE_AUTO,
    flags: int = 0,
    ldrs: tuple[int, int, int, int] = (1200, 1500, 1800, 2100),
    joy: tuple[int, int] = (2048, 2048),
    err: tuple[int, int] = (0, 0),
    pan: int = 90,
    tilt: int = 90,
    pitch_raw: int = 0,
    roll_raw: int = 0,
    ts_mono: float | None = None,
):
    payload = struct.pack(
        TELEM_FMT,
        mode,
        flags,
        ldrs[0],
        ldrs[1],
        ldrs[2],
        ldrs[3],
        joy[0],
        joy[1],
        err[0],
        err[1],
        pan,
        tilt,
        pitch_raw,
        roll_raw,
    )
    pkt = unpack_telemetry(payload, time.monotonic() if ts_mono is None else ts_mono)
    assert pkt is not None
    return pkt


def _rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return (ru / (1024.0 * 1024.0)) if sys.platform == "darwin" else (ru / 1024.0)


def test_protocol_and_crc() -> None:
    assert crc16_ccitt_false(b"123456789") == 0x29B1
    payload = struct.pack(
        TELEM_FMT,
        MODE_AUTO,
        0x00,  # MPU absent
        1200, 1500, 1800, 2100,
        2048, 2048,
        -125, 250,
        95, 85,
        123, -45,
    )
    assert len(payload) == 24
    frame = build_frame(CMD_GET_TELEMETRY | RESP_FLAG, 7, payload)
    assert len(frame) == 31

    pkt = unpack_telemetry(payload, time.monotonic())
    assert pkt is not None
    assert pkt.mpu_present is False
    assert pkt.mpu_pitch_deg is None
    assert pkt.mpu_roll_deg is None
    assert pkt.error_x_pct == -12.5
    assert pkt.error_y_pct == 25.0
    assert pkt.pan_target == 95 and pkt.tilt_target == 85
    print("[PASS] Protocol & CRC-16/CCITT-FALSE (0x29B1) & 24B/31B Telemetry")


def test_stream_parser() -> None:
    parser = StreamParser()
    f1 = build_frame(CMD_PING | RESP_FLAG, 1, b"")
    f2 = build_frame(CMD_SET_ANGLE | RESP_FLAG, 2, b"")
    bad = bytearray(build_frame(CMD_PING | RESP_FLAG, 3, b""))
    bad[-1] ^= 0xFF
    f3 = build_frame(CMD_STOP | RESP_FLAG, 4, b"")

    stream = b"\x00\xFF\xAA\x00" + f1
    got = []
    for b in stream:
        got.extend(parser.feed(bytes([b])))
    assert len(got) == 1 and got[0].seq == 1 and got[0].cmd == (CMD_PING | RESP_FLAG)

    multi = f2 + bytes(bad) + f3
    got2 = parser.feed(multi)
    assert len(got2) == 2 and got2[0].seq == 2 and got2[1].seq == 4
    assert parser.crc_errors == 1
    print("[PASS] StreamParser (fragmented, multi-frame, noise, CRC recovery)")


def test_command_scheduler() -> None:
    sched = CommandScheduler(min_angle_interval_s=0.10)
    t = 10.0
    assert sched.pending_count() == 0

    for a in range(30, 130):
        sched.enqueue_angle(a, 180 - a, force=False)
    assert sched.pending_count() == 1
    assert sched.pop_next(t) == (CMD_SET_ANGLE, bytes([129, 51]))
    assert sched.pending_count() == 0
    assert sched.pop_next(t + 0.02) is None

    sched.enqueue_angle(129, 51, force=False)
    assert sched.pop_next(t + 0.20) is None

    sched.enqueue_angle(100, 80, force=False)
    assert sched.pop_next(t + 0.05) is None
    assert sched.pop_next(t + 0.11) == (CMD_SET_ANGLE, bytes([100, 80]))

    sched.enqueue_control(CMD_SET_MODE, bytes([MODE_REMOTE]))
    sched.enqueue_angle(140, 40, force=True)
    sched.enqueue_stop()
    assert sched.pending_count() == 1
    assert sched.pop_next(t + 0.30) == (CMD_STOP, b"")
    print("[PASS] CommandScheduler (coalescing, <=10 Hz, dedup, STOP priority)")


class _MockSerial:
    def __init__(self) -> None:
        self.is_open = True
        self.rx_buf = bytearray()
        self.tx_frames: list[bytes] = []

    @property
    def in_waiting(self) -> int:
        return len(self.rx_buf)

    def read(self, n: int) -> bytes:
        out = bytes(self.rx_buf[:n])
        del self.rx_buf[:n]
        return out

    def write(self, data: bytes) -> int:
        self.tx_frames.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def reset_input_buffer(self) -> None:
        self.rx_buf.clear()

    def reset_output_buffer(self) -> None:
        pass

    def close(self) -> None:
        self.is_open = False


def test_stale_ack_after_stop_guard() -> None:
    worker = SerialWorker()
    mock_ser = _MockSerial()
    worker._ser = mock_ser
    worker._port_name = "/dev/cu.mock"
    worker._next_poll_mono = time.monotonic() + 100.0

    acked_events: list[tuple[int, int, float, float]] = []
    worker.angle_acked_sig.connect(lambda p, t, ms, mono: acked_events.append((p, t, ms, mono)))

    worker.send_angle(135, 55, True)
    worker._on_tick()
    sent_frames = StreamParser().feed(mock_ser.tx_frames[-1])
    angle_seq = sent_frames[0].seq

    worker.send_stop()
    mock_ser.rx_buf.extend(build_frame(CMD_SET_ANGLE | RESP_FLAG, angle_seq, b""))
    worker._on_tick()
    assert len(acked_events) == 0, f"Stale ACK after STOP must be ignored, got {acked_events}"

    stop_frames = StreamParser().feed(mock_ser.tx_frames[-1])
    mock_ser.rx_buf.extend(build_frame(CMD_STOP | RESP_FLAG, stop_frames[0].seq, b""))
    worker._on_tick()

    worker.send_angle(145, 65, True)
    worker._on_tick()
    fresh_frames = StreamParser().feed(mock_ser.tx_frames[-1])
    mock_ser.rx_buf.extend(build_frame(CMD_SET_ANGLE | RESP_FLAG, fresh_frames[0].seq, b""))
    worker._on_tick()
    assert len(acked_events) == 1 and acked_events[0][:2] == (145, 65)
    print("[PASS] SerialWorker stale 0x84 ACK after STOP guard")


def test_platform_animator() -> None:
    anim = PlatformAnimator(max_speed_dps=180.0)
    anim.set_target(160.0, 20.0)
    for _ in range(120):
        anim.step(0.016)
        assert SERVO_MIN_DEG <= anim.pan <= SERVO_MAX_DEG
        assert SERVO_MIN_DEG <= anim.tilt <= SERVO_MAX_DEG
        assert anim.pan <= 160.0 and anim.tilt >= 20.0  # Sıfır hedef aşımı
    assert abs(anim.pan - 160.0) < 0.05 and abs(anim.tilt - 20.0) < 0.05
    assert anim.is_moving is False

    anim.set_target(250.0, -30.0)
    assert anim.target_pan == SERVO_MAX_DEG
    assert anim.target_tilt == SERVO_MIN_DEG
    print("[PASS] PlatformAnimator (critically damped, 20/90/160 deg, zero overshoot)")


def test_process_ram_mb_without_resource() -> None:
    ram_normal = _get_process_ram_mb()
    assert ram_normal is None or ram_normal > 0.0
    orig_resource = mw_mod.resource
    try:
        mw_mod.resource = None
        res_none = _get_process_ram_mb()
        if sys.platform != "win32":
            assert res_none is None
    finally:
        mw_mod.resource = orig_resource
    print("[PASS] _get_process_ram_mb() safe when resource=None")


def _assert_rect_inside_window(win: SolarTrackerMainWindow, widget, name: str) -> None:
    assert widget.isVisible(), f"{name} is not visible"
    tl = widget.mapTo(win, QPoint(0, 0))
    rect = QRect(tl, widget.size())
    wrect = win.rect()
    assert rect.left() >= 0, f"{name} clips left: {rect} vs {wrect}"
    assert rect.top() >= 0, f"{name} clips top: {rect} vs {wrect}"
    assert rect.right() <= wrect.right(), f"{name} clips right: {rect} vs {wrect}"
    assert rect.bottom() <= wrect.bottom(), f"{name} clips bottom: {rect} vs {wrect}"


def test_gui_v60_features_visual_and_load() -> None:
    app = QApplication.instance() or QApplication([])
    os.makedirs(SCRATCH_DIR, exist_ok=True)

    win = SolarTrackerMainWindow()
    win.show()
    app.processEvents()

    # 1. CSV ve Gelişmiş Ayarlar tamamen kaldırılmış olmalı; tanılama günlüğü varsayılan kapalı olmalı
    assert not hasattr(win.control_panel, "btn_csv"), "CSV button must be removed in v6.0!"
    assert not hasattr(win.control_panel, "btn_advanced"), "Gelişmiş Ayarlar must be removed!"
    assert not hasattr(win.gauge_row.pan_card, "lbl_est"), "Twitching lbl_est must be removed!"
    assert "csv" not in win.status_left_lbl.text().lower()
    assert not hasattr(win, "status_right_lbl")
    assert win.log_panel.is_expanded is False
    assert win.log_panel.body.isHidden() is True
    assert win.platform_view._timer.isActive() is False, "Idle timer must be 0 Hz when stationary!"

    # 2. Çevrimdışı 3D önizleme: komut göndermez, MPU "—" gösterir
    assert win.model.is_connected is False
    assert win.conn_text.text() == tr("conn_offline", "tr")
    assert win.mpu_strip.lbl_pitch_v.text() == "—"
    assert win.mpu_strip.lbl_roll_v.text() == "—"
    cmd_spy: list[tuple[int, int, bool]] = []
    win.control_panel.angle_command_requested.connect(lambda p, t, f: cmd_spy.append((p, t, f)))

    win.control_panel.sl_pan.setValue(140)
    win.control_panel.sl_tilt.setValue(45)
    app.processEvents()
    assert win.platform_view.animator.target_pan == 140.0
    assert win.platform_view.animator.target_tilt == 45.0
    assert len(cmd_spy) == 0
    assert win.platform_view._timer.isActive() is True  # animasyon başlar

    # Animasyon ve 280 ms durgunluk penceresi bittikten sonra timer 0 Hz olarak durur!
    win.platform_view.animator.pan = 140.0
    win.platform_view.animator.tilt = 45.0
    win.platform_view._idle_grace_until = time.monotonic() - 0.1
    win.platform_view._on_frame_tick()
    assert win.platform_view._timer.isActive() is False

    # 3. Kamera zoom/genişletme servo hedeflerini bozmaz
    zoom_before = win.platform_view._cam_zoom
    pan_before = win.platform_view.animator.target_pan
    tilt_before = win.platform_view.animator.target_tilt
    wheel_evt = QWheelEvent(
        QPointF(150.0, 150.0),
        QPointF(150.0, 150.0),
        QPoint(0, 120),
        QPoint(0, 120),
        Qt.NoButton,
        Qt.NoModifier,
        Qt.ScrollUpdate,
        False,
    )
    win.platform_view.wheelEvent(wheel_evt)
    assert ANIM_ZOOM_MIN <= win.platform_view._cam_zoom <= ANIM_ZOOM_MAX
    assert win.platform_view._cam_zoom != zoom_before
    assert win.platform_view.animator.target_pan == pan_before
    assert win.platform_view.animator.target_tilt == tilt_before
    win.platform_view.reset_camera()
    assert win.platform_view._cam_zoom == ANIM_DEFAULT_ZOOM

    # 4. Küçültme/geri yükleme davranışı
    win.control_panel.sl_pan.setValue(60)
    assert win.platform_view._timer.isActive() is True
    win.setWindowState(win.windowState() | Qt.WindowMinimized)
    app.sendEvent(win, QEvent(QEvent.WindowStateChange))
    app.processEvents()
    assert win.platform_view._timer.isActive() is False
    win.setWindowState(win.windowState() & ~Qt.WindowMinimized)
    app.sendEvent(win, QEvent(QEvent.WindowStateChange))
    app.processEvents()
    assert win.platform_view._timer.isActive() is True
    win.platform_view.animator.pan = 60.0
    win.platform_view._on_frame_tick()

    # 5. Dinamik Kontrol Merkezi Mod Geçişleri + Screenshot'lar (AUTO / LOCAL / REMOTE / STOP)
    win.set_simulation_mode(True)
    win.model.set_connection_state(ConnectionState.CONNECTED, "Bağlı", "/dev/cu.mock")
    app.processEvents()
    assert win.conn_text.text() == tr("conn_sim", "tr")

    t_base = time.monotonic()
    for i in range(40):
        p = _make_pkt(
            mode=MODE_AUTO,
            flags=FLAG_MPU_PRESENT,
            ldrs=(1600 + i * 20, 2250 - i * 12, 1250 + i * 10, 2550 - i * 16),
            pan=72 + (i % 40),
            tilt=68 + (i % 30),
            err=(25 + (i % 20), -15),
            pitch_raw=145 + (i % 10),
            roll_raw=-24,
            ts_mono=t_base + i * 0.1,
        )
        win.model.update_telemetry(p)
    win.platform_view.animator.pan = float(win.model.stm32_target_pan)
    win.platform_view.animator.tilt = float(win.model.stm32_target_tilt)
    win.platform_view._on_frame_tick()
    app.processEvents()

    assert win.control_panel.mode_stack.currentIndex() == 0  # AUTO
    assert win.gauge_row.pan_card.lbl_val.text() == f"{win.model.stm32_target_pan}°"
    assert win.mpu_strip.lbl_pitch_v.text().endswith("°")
    right_w_auto = win.control_panel.width()
    win.resize(1440, 880)
    app.processEvents()
    win.grab().save(os.path.join(SCRATCH_DIR, "v60_mode_auto_light.png"))

    # LOCAL modu (2D joystick aktif, sağ panel genişliği sabit kalır)
    pkt_local = _make_pkt(
        mode=MODE_LOCAL,
        flags=FLAG_MPU_PRESENT,
        ldrs=(1900, 2100, 1850, 2050),
        joy=(3240, 1180),
        pan=115,
        tilt=82,
        pitch_raw=110,
        roll_raw=15,
        ts_mono=t_base + 4.1,
    )
    win.model.update_telemetry(pkt_local)
    win.platform_view.animator.pan = 115.0
    win.platform_view.animator.tilt = 82.0
    win.platform_view._on_frame_tick()
    app.processEvents()
    assert win.control_panel.mode_stack.currentIndex() == 1  # LOCAL
    assert abs(win.control_panel.width() - right_w_auto) <= 4
    win.grab().save(os.path.join(SCRATCH_DIR, "v60_mode_local_light.png"))

    # REMOTE modu (Live Control default ON)
    pkt_remote = _make_pkt(
        mode=MODE_REMOTE,
        flags=FLAG_MPU_PRESENT,
        ldrs=(2080, 2320, 1950, 2210),
        joy=(2048, 2048),
        err=(85, -35),
        pan=136,
        tilt=129,
        pitch_raw=282,
        roll_raw=-8,
        ts_mono=t_base + 4.2,
    )
    win.model.update_telemetry(pkt_remote)
    win.platform_view.animator.pan = 136.0
    win.platform_view.animator.tilt = 129.0
    win.platform_view._on_frame_tick()
    app.processEvents()
    assert win.control_panel.mode_stack.currentIndex() == 2  # REMOTE
    assert win.control_panel.chk_live.isChecked() is True
    assert win.control_panel.btn_send_angles.isEnabled() is False
    win.grab().save(os.path.join(SCRATCH_DIR, "v60_mode_remote_light.png"))

    # STOP modu
    pkt_stop = _make_pkt(
        mode=MODE_STOP,
        flags=0,  # MPU absent
        ldrs=(1800, 1820, 1790, 1810),
        pan=136,
        tilt=129,
        ts_mono=t_base + 4.3,
    )
    win.model.update_telemetry(pkt_stop)
    app.processEvents()
    assert win.control_panel.mode_stack.currentIndex() == 3  # STOP
    assert win.control_panel.chk_live.isChecked() is False
    assert win.mpu_strip.lbl_pitch_v.text() == "—"
    win.grab().save(os.path.join(SCRATCH_DIR, "v60_mode_stop_light.png"))

    # Mod olayları yakınken de grafik veri alanına yazı bindirmemeli.
    assert win.plot_mgr._event_markers
    for angle_line, light_line, _ in win.plot_mgr._event_markers:
        for line in (angle_line, light_line):
            assert getattr(line, "label", None) is None and line.toolTip()

    # Tanılama açılırken/kapanırken ana panel geometrileri aynı kalmalı.
    anchors = (win.platform_view, win.ldr_grid, win.control_panel, win.control_panel.btn_stop)
    QTest.qWait(100)
    graph_before = win.plot_mgr.parentWidget().height()
    before = [widget.geometry() for widget in anchors]
    win.log_panel.btn_toggle.click()
    QTest.qWait(100)
    assert win.log_panel.body.isVisible()
    assert [widget.geometry() for widget in anchors] == before
    _assert_rect_inside_window(win, win.control_panel.btn_stop, "btn_stop_diagnostics_open")
    win.log_panel.body.grab().save(os.path.join(SCRATCH_DIR, "v60_diagnostics.png"))
    assert not win.log_panel.body.isWindow()
    assert win.plot_mgr.parentWidget().height() < graph_before
    win.log_panel.btn_toggle.click()
    QTest.qWait(100)
    assert win.plot_mgr.parentWidget().height() == graph_before
    assert not win.log_panel.btn_toggle.isChecked()
    assert [widget.geometry() for widget in anchors] == before

    # İngilizce dil desteği + Dark tema doğrulaması
    pts_before = win.plot_mgr.sample_count
    win.btn_lang.click()
    win.theme_mgr.set_dark(True)
    win._apply_theme()
    app.processEvents()
    assert win._lang == "en"
    assert win.plot_mgr.sample_count == pts_before
    assert win.model.is_connected is True
    win.grab().save(os.path.join(SCRATCH_DIR, "v60_1440x880_dark_en.png"))
    win.btn_lang.click()  # geri TR

    # Tüm 4 hedef çözünürlük x 2 tema kontrolü (açılır günlük açık + kapalı)
    resolutions = ((1280, 720), (1280, 760), (1440, 880), (1920, 1080))
    for dark in (False, True):
        win.theme_mgr.set_dark(dark)
        win._apply_theme()
        tname = "dark" if dark else "light"
        for w, h in resolutions:
            win.resize(w, h)
            app.processEvents()
            _assert_rect_inside_window(win, win.control_panel.btn_stop, f"btn_stop@{w}x{h}_{tname}")
            _assert_rect_inside_window(win, win.control_panel.btn_resume, f"btn_resume@{w}x{h}_{tname}")
            for wname, ctrl in (
                ("port_combo", win.port_combo),
                ("btn_lang", win.btn_lang),
                ("conn_pill", win.conn_pill),
            ):
                tl = ctrl.mapTo(win, QPoint(0, 0))
                assert tl.x() >= 0 and (tl.x() + ctrl.width()) <= win.width(), (
                    f"{wname} clips at {w}x{h}_{tname}"
                )
            win.grab().save(os.path.join(SCRATCH_DIR, f"v60_{w}x{h}_{tname}.png"))

    # 1280x720'de tanılama günlüğü açıkken bile STOP kesilmez
    win.resize(1280, 720)
    win.log_panel.set_expanded(True)
    app.processEvents()
    _assert_rect_inside_window(win, win.control_panel.btn_stop, "btn_stop_1280x720_drawer_open")
    _assert_rect_inside_window(win, win.control_panel.btn_resume, "btn_resume_1280x720_drawer_open")
    win.log_panel.set_expanded(False)

    print("[PASS] v6.0 UI, dynamic modes, i18n TR<->EN, 0 Hz idle, no CSV, 4x2 resolutions verified")

    # 3D farklı açı pozları karşılaştırma şeridi: (20,20), (90,90), (160,160), (20,160)
    pv = PlatformViewWidget()
    pv.resize(360, 360)
    pv.set_connected(True)
    pv.show()
    grabs: list[QPixmap] = []
    for p_deg, t_deg in ((20, 20), (90, 90), (160, 160), (20, 160)):
        pv.animator.pan = float(p_deg)
        pv.animator.tilt = float(t_deg)
        pv.animator.target_pan = float(p_deg)
        pv.animator.target_tilt = float(t_deg)
        pv.update_from_telemetry(p_deg, t_deg, True, (2600, 1800, 2200, 1400))
        pv.update()
        app.processEvents()
        grabs.append(pv.grab())
    stitched = QPixmap(360 * 4, 360)
    painter = QPainter(stitched)
    for idx, pm in enumerate(grabs):
        painter.drawPixmap(idx * 360, 0, pm)
    painter.end()
    stitched.save(os.path.join(SCRATCH_DIR, "v60_angles_3d_poses.png"))
    pv.close()
    print("[PASS] 3D CAD poses (20/20, 90/90, 160/160, 20/160) -> v60_angles_3d_poses.png")

    # 30 dakikalık eşdeğer kararlılık yük testi (18,000 paket + 1,200 log satırı)
    ram_before = _rss_mb()
    t0_mono = time.monotonic()
    for i in range(18_000):
        pkt = _make_pkt(
            mode=MODE_AUTO,
            flags=FLAG_MPU_PRESENT,
            ldrs=(1500 + (i % 500), 2100 - (i % 400), 1200 + (i % 300), 2500 - (i % 350)),
            pan=30 + (i % 120),
            tilt=40 + (i % 100),
            pitch_raw=100 + (i % 50),
            roll_raw=-50 + (i % 40),
            ts_mono=t0_mono + i * 0.1,
        )
        win.model.update_telemetry(pkt)
        if i % 600 == 0:
            win.log_panel.append_entry("INFO", f"Yük testi: {i}/18000")
            app.processEvents()

    for j in range(1200):
        win.log_panel.append_entry("INFO", f"Log sınır testi #{j}")
    app.processEvents()

    assert win.plot_mgr.sample_count <= PLOT_MAX_POINTS
    assert win.log_panel.editor.blockCount() <= MAX_LOG_LINES
    ram_after = _rss_mb()
    print(
        f"[PASS] 30-min stability test (18,000 packets): "
        f"plot_pts={win.plot_mgr.sample_count}/{PLOT_MAX_POINTS}, "
        f"log_blocks={win.log_panel.editor.blockCount()}/{MAX_LOG_LINES}, "
        f"ram_delta={ram_after - ram_before:+.2f} MB (RSS={ram_after:.1f} MB)"
    )

    win.close()
    app.processEvents()


def test_live_pty_benchmarks() -> None:
    """Boşta (durağan 10 Hz) ve Hareketli (60 FPS + REMOTE) karşılaştırmalı PTY ölçümü."""
    app = QApplication.instance() or QApplication([])
    slave = VirtualSTM32Slave(fast_motion=False)
    slave.start()

    win = SolarTrackerMainWindow()
    win.set_simulation_mode(True)
    win.resize(1440, 880)
    win.show()
    _inject_virtual_port(win, slave.slave_name)
    win._sig_connect.emit(slave.slave_name)

    frame_times_ms: list[float] = []
    perf_samples: list[tuple[float, float, bool]] = []
    orig_paint = win.platform_view.paintEvent

    def timed_paint(event) -> None:
        t0 = time.perf_counter()
        orig_paint(event)
        frame_times_ms.append((time.perf_counter() - t0) * 1000.0)

    win.platform_view.paintEvent = timed_paint  # type: ignore[method-assign]
    win.platform_view.perf_updated.connect(lambda fps, ms, act: perf_samples.append((fps, ms, act)))

    try:
        t0 = time.monotonic()
        while not win.model.is_connected and (time.monotonic() - t0) < 2.0:
            app.processEvents()
            time.sleep(0.01)

        win._on_mode_requested(MODE_REMOTE)
        t0 = time.monotonic()
        while win.model.current_mode != MODE_REMOTE and (time.monotonic() - t0) < 1.5:
            app.processEvents()
            time.sleep(0.01)

        # Warmup: 20s grafik tamponu dolumu simülasyonu
        for _ in range(150):
            app.processEvents()
            time.sleep(0.002)

        # 1. Boşta (durağan servolar + 10 Hz telemetri)
        frame_times_ms.clear()
        w0, p0 = time.monotonic(), time.process_time()
        while (time.monotonic() - w0) < 3.0:
            app.processEvents()
            time.sleep(0.005)
        idle_wall = max(1e-6, time.monotonic() - w0)
        idle_cpu_1core = ((time.process_time() - p0) / idle_wall) * 100.0
        idle_repaints = len(frame_times_ms)

        # 2. Aktif 60 FPS hareket + canlı REMOTE slider komutları (3 sn)
        frame_times_ms.clear()
        perf_samples.clear()
        w1, p1 = time.monotonic(), time.process_time()
        nxt = w1
        step = 0
        while (time.monotonic() - w1) < 3.0:
            now = time.monotonic()
            if now >= nxt:
                win.control_panel.sl_pan.setValue(30 + ((step * 35) % 120))
                win.control_panel.sl_tilt.setValue(35 + ((step * 25) % 110))
                win.control_panel.sl_pan.sliderReleased.emit()
                step += 1
                nxt = now + 0.35
            app.processEvents()
            time.sleep(0.004)
        act_wall = max(1e-6, time.monotonic() - w1)
        act_cpu_1core = ((time.process_time() - p1) / act_wall) * 100.0

        sorted_ft = sorted(frame_times_ms) if frame_times_ms else [0.0]
        mean_frame = sum(sorted_ft) / len(sorted_ft)
        p95_frame = sorted_ft[min(len(sorted_ft) - 1, int(0.95 * (len(sorted_ft) - 1)))]
        active_fps_list = [fps for fps, _ms, act in perf_samples if act and fps > 0.0]
        avg_fps = (
            sum(active_fps_list) / len(active_fps_list)
            if active_fps_list
            else (len(frame_times_ms) / act_wall)
        )
        cores = os.cpu_count() or 1
        rss = _rss_mb()

        print(
            f"[V60 BENCHMARK] IDLE_CPU_1CORE={idle_cpu_1core:.1f}% (idle_3d_repaints/3s={idle_repaints}), "
            f"ACTIVE_CPU_1CORE={act_cpu_1core:.1f}% (sys={act_cpu_1core / cores:.1f}%), "
            f"avg_fps={avg_fps:.1f}, mean_frame={mean_frame:.2f} ms, p95_frame={p95_frame:.2f} ms, "
            f"RSS={rss:.1f} MB, USB_ACK={win.model.last_cmd_ack_ms:.2f} ms, "
            f"ACK_TO_ANIM={win.model.last_ack_to_anim_ms:.3f} ms, SLIDER={win.model.slider_latency_ms:.3f} ms, "
            f"CRC={win.model.crc_errors}, TO={win.model.timeouts}"
        )
        assert win.model.crc_errors == 0
    finally:
        win.close()
        app.processEvents()
        slave.stop()


if __name__ == "__main__":
    test_protocol_and_crc()
    test_stream_parser()
    test_command_scheduler()
    test_stale_ack_after_stop_guard()
    test_platform_animator()
    test_process_ram_mb_without_resource()
    test_gui_v60_features_visual_and_load()
    test_live_pty_benchmarks()
    print("\nALL v6.0 AUTOMATED TESTS PASSED!")
