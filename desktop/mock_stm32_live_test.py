#!/usr/bin/env python3
"""Sanal STM32F411 USB-CDC Simülatörü (PTY) ve Uçtan Uca Canlı Arayüz Testi (v6.0).

Kullanım:
  1) Otomatik Uçtan Uca Doğrulama (offscreen):
     QT_QPA_PLATFORM=offscreen python3 mock_stm32_live_test.py --automated
  2) Etkileşimli Canlı Demo (ekranda gerçek arayüz + hareketli sahte sensörler):
     python3 mock_stm32_live_test.py
"""

from __future__ import annotations

import math
import os
import select
import struct
import sys
import threading
import time
from typing import Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from solar_tracker_app.config import (
    CMD_GET_TELEMETRY,
    CMD_PING,
    CMD_RESUME,
    CMD_SET_ANGLE,
    CMD_SET_MODE,
    CMD_SET_THRESHOLD,
    CMD_STOP,
    FLAG_MPU_PRESENT,
    MODE_AUTO,
    MODE_LOCAL,
    MODE_REMOTE,
    MODE_STOP,
    RESP_FLAG,
    RESP_NACK,
    SERVO_MAX_DEG,
    SERVO_MIN_DEG,
    TELEM_FMT,
)
from solar_tracker_app.i18n import tr
from solar_tracker_app.protocol import StreamParser, build_frame

ARTIFACT_SCRATCH = os.getcwd() if getattr(sys, "frozen", False) else os.path.join(SCRIPT_DIR, "artifacts")


class SimulatedSTM32:
    """Paylaşılan sensör, servo ve ikili komut modeli."""

    def __init__(self, fast_motion: bool = False) -> None:
        self.fast_motion = fast_motion
        self._parser = StreamParser()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        # Simüle STM32 g_sys durumu
        self.mode: int = MODE_AUTO
        self.pan_target: float = 90.0
        self.tilt_target: float = 90.0
        self.start_pct: int = 7
        self.stop_pct: int = 4
        self._active_x: bool = False
        self._active_y: bool = False

        self.ldr_tl: int = 2200
        self.ldr_tr: int = 2200
        self.ldr_bl: int = 2200
        self.ldr_br: int = 2200
        self.joy_x: int = 2048
        self.joy_y: int = 2048
        self.err_x_raw: int = 0
        self.err_y_raw: int = 0
        self.mpu_pitch_raw: int = 0
        self.mpu_roll_raw: int = 0

        self._t0 = time.monotonic()
        self.rx_commands = 0

    def _step_physics(self, dt: float, elapsed: float) -> None:
        if self.fast_motion:
            speed = 2.6
            sun_pan = 90.0 + 48.0 * math.sin(elapsed * speed)
            sun_tilt = 90.0 + 42.0 * math.cos(elapsed * speed * 0.82)
        else:
            # Etkileşimli demoda yumuşak, sakin ve izlenebilir sanal ışık yörüngesi
            speed = 0.28
            sun_pan = 90.0 + 38.0 * math.sin(elapsed * speed)
            sun_tilt = 90.0 + 28.0 * math.sin(elapsed * speed * 0.65 + 0.8)

        with self._lock:
            diff_x = sun_pan - self.pan_target
            diff_y = sun_tilt - self.tilt_target

            err_x_pct = max(-95.0, min(95.0, diff_x * 1.4))
            err_y_pct = max(-95.0, min(95.0, diff_y * 1.4))

            if self.mode == MODE_LOCAL:
                jx = int(round(2048.0 + 1650.0 * math.sin(elapsed * (3.0 if self.fast_motion else 1.2))))
                jy = int(round(2048.0 + 1500.0 * math.cos(elapsed * (2.4 if self.fast_motion else 0.95))))
                self.joy_x = max(0, min(4095, jx))
                self.joy_y = max(0, min(4095, jy))
                nx = (self.joy_x - 2048.0) / 2048.0
                ny = (self.joy_y - 2048.0) / 2048.0
                self.pan_target = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, self.pan_target + nx * 90.0 * dt))
                self.tilt_target = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, self.tilt_target + ny * 90.0 * dt))
            else:
                self.joy_x = 2048
                self.joy_y = 2048

            if self.mode == MODE_AUTO:
                if abs(err_x_pct) >= self.start_pct:
                    self._active_x = True
                elif abs(err_x_pct) <= self.stop_pct:
                    self._active_x = False

                if abs(err_y_pct) >= self.start_pct:
                    self._active_y = True
                elif abs(err_y_pct) <= self.stop_pct:
                    self._active_y = False

                track_spd = 70.0 if self.fast_motion else 24.0
                if self._active_x:
                    step_p = math.copysign(min(abs(diff_x), track_spd * dt), diff_x)
                    self.pan_target = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, self.pan_target + step_p))
                if self._active_y:
                    step_t = math.copysign(min(abs(diff_y), track_spd * dt), diff_y)
                    self.tilt_target = max(SERVO_MIN_DEG, min(SERVO_MAX_DEG, self.tilt_target + step_t))

            # 4 LDR sensör değeri (sahte aydınlatma dağılımı)
            base = 2350.0 + 280.0 * math.sin(elapsed * 0.4)
            dx = (sun_pan - self.pan_target) * 14.0
            dy = (sun_tilt - self.tilt_target) * 14.0
            self.ldr_tl = int(max(120, min(4050, base - dx + dy)))
            self.ldr_tr = int(max(120, min(4050, base + dx + dy)))
            self.ldr_bl = int(max(120, min(4050, base - dx - dy)))
            self.ldr_br = int(max(120, min(4050, base + dx - dy)))

            self.err_x_raw = int(round(err_x_pct * 10.0))
            self.err_y_raw = int(round(err_y_pct * 10.0))
            self.mpu_pitch_raw = int(round((self.tilt_target - 90.0) * 0.72 * 10.0))
            self.mpu_roll_raw = int(round(4.2 * math.sin(elapsed * 0.9) * 10.0))

    def _handle_frame(self, cmd: int, seq: int, payload: bytes) -> bytes:
        self.rx_commands += 1
        resp_cmd = cmd | RESP_FLAG
        resp_data = b""

        with self._lock:
            if cmd == CMD_PING:
                pass
            elif cmd == CMD_GET_TELEMETRY:
                flags = FLAG_MPU_PRESENT
                resp_data = struct.pack(
                    TELEM_FMT,
                    self.mode,
                    flags,
                    self.ldr_tl,
                    self.ldr_tr,
                    self.ldr_bl,
                    self.ldr_br,
                    self.joy_x,
                    self.joy_y,
                    self.err_x_raw,
                    self.err_y_raw,
                    int(round(self.pan_target)),
                    int(round(self.tilt_target)),
                    self.mpu_pitch_raw,
                    self.mpu_roll_raw,
                )
            elif cmd == CMD_SET_MODE:
                if len(payload) == 1 and payload[0] <= 2 and self.mode != MODE_STOP:
                    self.mode = payload[0]
                else:
                    resp_cmd = RESP_NACK
            elif cmd == CMD_SET_ANGLE:
                if (
                    len(payload) == 2
                    and self.mode == MODE_REMOTE
                    and SERVO_MIN_DEG <= payload[0] <= SERVO_MAX_DEG
                    and SERVO_MIN_DEG <= payload[1] <= SERVO_MAX_DEG
                ):
                    self.pan_target = float(payload[0])
                    self.tilt_target = float(payload[1])
                else:
                    resp_cmd = RESP_NACK
            elif cmd == CMD_STOP:
                self.mode = MODE_STOP
            elif cmd == CMD_RESUME:
                self.mode = MODE_AUTO
            elif cmd == CMD_SET_THRESHOLD:
                if len(payload) == 2 and 2 <= payload[0] <= 30 and 1 <= payload[1] < payload[0]:
                    self.start_pct = payload[0]
                    self.stop_pct = payload[1]
                else:
                    resp_cmd = RESP_NACK
            else:
                resp_cmd = RESP_NACK

        return build_frame(resp_cmd, seq, resp_data)

class VirtualSTM32Slave(SimulatedSTM32):
    """POSIX sanal terminali üzerinden seri haberleşme testi."""

    def __init__(self, fast_motion: bool = False) -> None:
        import pty
        import termios
        import tty

        super().__init__(fast_motion)
        self.master_fd, self.slave_fd = pty.openpty()
        # İkili protokol baytlarının TTY tarafından değiştirilmemesi için raw mod
        tty.setraw(self.slave_fd, termios.TCSANOW)
        tty.setraw(self.master_fd, termios.TCSANOW)
        os.set_blocking(self.master_fd, False)
        self.slave_name: str = os.ttyname(self.slave_fd)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name="VirtualSTM32", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        for fd in (self.slave_fd, self.master_fd):
            try:
                os.close(fd)
            except OSError:
                pass

    def _run_loop(self) -> None:
        last_phys = time.monotonic()
        while self._running:
            now = time.monotonic()
            dt = now - last_phys
            if dt >= 0.02:
                last_phys = now
                self._step_physics(dt, now - self._t0)

            try:
                rlist, _, _ = select.select([self.master_fd], [], [], 0.01)
                if rlist:
                    chunk = os.read(self.master_fd, 512)
                    if chunk:
                        for fr in self._parser.feed(chunk):
                            reply = self._handle_frame(fr.cmd, fr.seq, fr.payload)
                            os.write(self.master_fd, reply)
            except OSError:
                break


class MemoryDemoPort:
    """Windows demosunda seri işçisinin gönderdiği çerçeveleri bellekte işler."""

    def __init__(self, slave):
        self.slave = slave
        self.parser = StreamParser()
        self.buffer = bytearray()
        self.is_open = True

    @property
    def in_waiting(self):
        return len(self.buffer)

    def read(self, size):
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    def write(self, data):
        for frame in self.parser.feed(data):
            self.buffer.extend(self.slave._handle_frame(frame.cmd, frame.seq, frame.payload))
        return len(data)

    def reset_input_buffer(self):
        self.buffer.clear()

    def reset_output_buffer(self):
        self.parser = StreamParser()

    def flush(self):
        pass

    def close(self):
        self.buffer.clear()
        self.is_open = False


class MemorySTM32Slave(SimulatedSTM32):
    slave_name = "STM32 Demo"

    def open_port(self, *, port, **settings):
        if port != self.slave_name:
            raise ValueError("Demo portu seçilmeli.")
        return MemoryDemoPort(self)

    def start(self):
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run_physics, daemon=True)
        self._thread.start()

    def _run_physics(self):
        previous = time.monotonic()
        while not self._stop_event.wait(.02):
            now = time.monotonic()
            self._step_physics(now - previous, now - self._t0)
            previous = now

    def stop(self):
        self._stop_event.set()
        self._thread.join()


def _demo_session(fast_motion=False):
    from solar_tracker_app.main_window import SolarTrackerMainWindow

    if os.name == "nt" or "--memory" in sys.argv:
        slave = MemorySTM32Slave(fast_motion)
        return slave, SolarTrackerMainWindow(serial_factory=slave.open_port)
    return VirtualSTM32Slave(fast_motion), SolarTrackerMainWindow()


def _inject_virtual_port(win, slave_name: str) -> None:
    win.port_combo.blockSignals(True)
    win.port_combo.clear()
    from PyQt5.QtCore import Qt

    win.port_combo.addItem("STM32 Demo", slave_name)
    win.port_combo.setItemData(0, slave_name, Qt.ToolTipRole)
    win.port_combo.setCurrentIndex(0)
    win.port_combo.setEnabled(True)
    win.port_combo.blockSignals(False)
    win._has_ports = True
    win.btn_connect.setEnabled(True)
    win._update_port_tooltip()


def run_automated() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.makedirs(ARTIFACT_SCRATCH, exist_ok=True)

    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([])
    if not getattr(sys, "frozen", False):
        import faulthandler
        faulthandler.dump_traceback_later(45, exit=True)

    def report_error(kind, value, tb):
        import traceback
        with open(os.path.join(ARTIFACT_SCRATCH, "error.txt"), "w", encoding="utf-8") as log:
            traceback.print_exception(kind, value, tb, file=log)
        if sys.stderr:
            traceback.print_exception(kind, value, tb)
        app.exit(1)

    sys.excepthook = report_error

    from solar_tracker_app.config import (
        CMD_SET_MODE,
        MODE_AUTO,
        MODE_LOCAL,
        MODE_REMOTE,
        MODE_STOP,
    )
    slave, win = _demo_session(fast_motion=True)
    slave.start()

    win.set_simulation_mode(True)
    win.resize(1440, 880)
    win.show()
    _inject_virtual_port(win, slave.slave_name)
    win._sig_connect.emit(slave.slave_name)

    state = {"phase": 0, "auto_angles": [], "local_joys": [], "failures": []}

    def fail(msg: str) -> None:
        state["failures"].append(msg)

    def advance() -> None:
        ph = state["phase"]

        if ph == 0:
            # Faz 1: AUTO modu — 2 sn sonra ışık takibi & telemetri kontrolü
            if not win.model.is_connected or win.model.rx_packets < 15:
                fail(f"AUTO fazında yetersiz paket: conn={win.model.is_connected}, rx={win.model.rx_packets}")
            if not win.model.simulation_mode or win.conn_text.text() != tr("conn_sim", win._lang):
                fail(f"Simülasyon modu bağlantı göstergesi hatalı: sim={win.model.simulation_mode}, text={win.conn_text.text()}")
            if win.model.crc_errors != 0 or win.model.timeouts != 0:
                fail(f"AUTO fazında CRC/Timeout hatası: crc={win.model.crc_errors}, to={win.model.timeouts}")
            if len(set(state["auto_angles"])) < 3:
                fail(f"AUTO modunda açılar ışıkla birlikte hareket etmedi: {state['auto_angles']}")

            win.platform_view.animator.pan = float(win.model.stm32_target_pan)
            win.platform_view.animator.tilt = float(win.model.stm32_target_tilt)
            app.processEvents()
            win.grab().save(f"{ARTIFACT_SCRATCH}/v60_mock_e2e_1_auto.png")
            print(
                f"[PASS] Phase 1 AUTO tracking: rx={win.model.rx_packets}, "
                f"hz={win.model.measured_telem_hz:.1f}, ping={win.model.last_ping_ms:.2f} ms, "
                f"angles={state['auto_angles'][:4]}..{state['auto_angles'][-1]}"
            )

            # Faz 2: LOCAL moduna geç + hareketli joystick'i izle
            win._on_mode_requested(MODE_LOCAL)
            state["phase"] = 1
            QTimer.singleShot(1600, advance)

        elif ph == 1:
            if win.model.current_mode != MODE_LOCAL:
                fail(f"LOCAL moduna geçilemedi: mode={win.model.current_mode}")
            if len(set(state["local_joys"])) < 4:
                fail(f"LOCAL modunda joystick hareket etmedi: {state['local_joys']}")

            win.platform_view.animator.pan = float(win.model.stm32_target_pan)
            win.platform_view.animator.tilt = float(win.model.stm32_target_tilt)
            app.processEvents()
            win.grab().save(f"{ARTIFACT_SCRATCH}/v60_mock_e2e_2_local_joy.png")
            print(
                f"[PASS] Phase 2 LOCAL + moving joystick: joys={state['local_joys'][:3]}..{state['local_joys'][-1]}"
            )

            # Faz 3: REMOTE moduna geç (Canlı Kontrol otomatik açık) -> slider'ı 145/50'ye çek
            win._on_mode_requested(MODE_REMOTE)
            state["phase"] = 2
            QTimer.singleShot(450, advance)

        elif ph == 2:
            if win.model.current_mode != MODE_REMOTE:
                fail(f"REMOTE moduna geçilemedi: mode={win.model.current_mode}")
            if not win.control_panel.chk_live.isChecked():
                fail("REMOTE modunda Canlı Kontrol varsayılan açık değil!")

            win.control_panel.sl_pan.setValue(145)
            win.control_panel.sl_tilt.setValue(50)
            win.control_panel.sl_pan.sliderReleased.emit()
            win.control_panel.sl_tilt.sliderReleased.emit()
            state["phase"] = 3
            QTimer.singleShot(450, advance)

        elif ph == 3:
            if win.model.stm32_target_pan != 145 or win.model.stm32_target_tilt != 50:
                fail(
                    f"REMOTE Canlı Kontrol hedefi STM32'ye ulaşmadı: "
                    f"{win.model.stm32_target_pan}/{win.model.stm32_target_tilt}"
                )
            if win.model.last_cmd_ack_ms is None or win.model.last_ack_to_anim_ms is None:
                fail("USB CMD->ACK veya ACK->Anim gecikmesi ölçülmedi!")

            # Grafik Canlı Takip / Zoom testi
            live_lbl = tr("plot_live", win._lang)
            resume_lbl = tr("plot_resume_live", win._lang)
            if not win.plot_mgr._live_follow or win.plot_mgr._btn_live.text() != live_lbl:
                fail(f"Grafik başlangıçta {live_lbl} durumunda değil: {win.plot_mgr._btn_live.text()}")
            win.plot_mgr._on_manual_zoom(win.plot_mgr.plot_ang)
            if win.plot_mgr._live_follow or win.plot_mgr._btn_live.text() != resume_lbl:
                fail(f"Manuel zoom sonrası {resume_lbl} durumuna geçmedi: {win.plot_mgr._btn_live.text()}")
            win.plot_mgr.resume_live_follow()
            if not win.plot_mgr._live_follow or win.plot_mgr._btn_live.text() != live_lbl:
                fail(f"{resume_lbl} sonrası canlı takibe dönmedi: {win.plot_mgr._btn_live.text()}")

            win.platform_view.animator.pan = 145.0
            win.platform_view.animator.tilt = 50.0
            app.processEvents()
            win.grab().save(f"{ARTIFACT_SCRATCH}/v60_mock_e2e_3_remote_live.png")
            print(
                f"[PASS] Phase 3 REMOTE Canlı Kontrol + Grafik Canlı Takip: "
                f"target=145°/50°, USB ACK={win.model.last_cmd_ack_ms:.2f} ms, "
                f"ACK->Anim={win.model.last_ack_to_anim_ms:.3f} ms"
            )

            # Faz 4: STOP -> MODE_REMOTE NACK -> RESUME -> AUTO
            win._on_stop_requested()
            state["phase"] = 4
            QTimer.singleShot(350, advance)

        elif ph == 4:
            if win.model.current_mode != MODE_STOP:
                fail(f"STOP moduna geçilemedi: mode={win.model.current_mode}")
            win._on_mode_requested(MODE_REMOTE)
            state["phase"] = 5
            QTimer.singleShot(350, advance)

        elif ph == 5:
            if win.model.current_mode != MODE_STOP:
                fail(f"STOP modundayken NACK reddedilmedi: mode={win.model.current_mode}")
            if win.control_panel.mode_stack.currentIndex() != 3:
                fail("STOP modunda kontrol merkezi STOP sayfasına geçmedi!")
            win._on_resume_requested()
            state["phase"] = 6
            QTimer.singleShot(350, advance)

        elif ph == 6:
            if win.model.current_mode != MODE_AUTO:
                fail(f"RESUME sonrası AUTO moduna dönmedi: mode={win.model.current_mode}")
            print(
                f"[PASS] Phase 4 STOP->NACK->RESUME: total_rx={win.model.rx_packets}, "
                f"crc={win.model.crc_errors}, timeouts={win.model.timeouts}"
            )
            win.close()
            slave.stop()
            app.quit()

    def sample_watcher(pkt) -> None:
        if pkt.mode == MODE_AUTO:
            state["auto_angles"].append((pkt.pan_target, pkt.tilt_target))
        elif pkt.mode == MODE_LOCAL:
            state["local_joys"].append((pkt.joy_x, pkt.joy_y))

    win.model.telemetry_updated.connect(sample_watcher)
    QTimer.singleShot(2100, advance)
    if app.exec_() != 0:
        win.close()
        slave.stop()
        return 1

    if state["failures"]:
        for err in state["failures"]:
            print(f"[FAIL] {err}")
        return 1

    if state["phase"] != 6 or not win.model.rx_packets:
        return 1
    with open(os.path.join(ARTIFACT_SCRATCH, "result.txt"), "w", encoding="utf-8") as report:
        report.write(f"AUTO, LOCAL, REMOTE, STOP and RESUME passed. RX={win.model.rx_packets}")
    print("Virtual STM32 integration tests passed")
    return 0


def run_interactive() -> int:
    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("STM32F411 Güneş Takip Kontrol İstasyonu (Sahte Veri Demo)")

    slave, win = _demo_session()
    slave.start()

    win.set_simulation_mode(True)
    win.setWindowTitle("SolarTracker v6.0 — Canlı Sahte Veri Simülatörü")
    win.show()

    _inject_virtual_port(win, slave.slave_name)
    win.log_panel.append_entry(
        "OK",
        f"Sanal STM32F411 USB-CDC simülatörü başlatıldı ({slave.slave_name}) — otomatik bağlanılıyor...",
    )
    QTimer.singleShot(150, lambda: win._sig_connect.emit(slave.slave_name))

    rc = app.exec_()
    slave.stop()
    return rc


if __name__ == "__main__":
    if "--automated" in sys.argv:
        sys.exit(run_automated())
    sys.exit(run_interactive())
