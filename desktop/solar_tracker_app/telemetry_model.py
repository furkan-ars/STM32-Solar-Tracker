"""Merkezi telemetri durum modeli — tüm paneller için tek tutarlı veri kaynağı."""

from __future__ import annotations

import time
from collections import deque
from typing import Optional

from PyQt5.QtCore import QObject, pyqtSignal

from .config import ConnectionState, MODE_AUTO, SERVO_CENTER_DEG
from .protocol import TelemetryPacket


class TelemetryModel(QObject):
    """Telemetri, bağlantı durumu, açı ayrımı ve istatistiklerin merkezi modeli."""

    telemetry_updated = pyqtSignal(object)          # TelemetryPacket
    connection_changed = pyqtSignal(object, str)    # ConnectionState, message
    stats_updated = pyqtSignal()
    mode_changed = pyqtSignal(int)
    user_target_changed = pyqtSignal(int, int)      # user_selected_pan, user_selected_tilt
    sent_target_changed = pyqtSignal(int, int)      # sent_pan, sent_tilt
    acked_target_changed = pyqtSignal(int, int)     # stm32_target_pan, stm32_target_tilt

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.connection_state: ConnectionState = ConnectionState.DISCONNECTED
        self.connection_message: str = "Bağlı değil"
        self.active_port: str = ""

        self.latest_packet: Optional[TelemetryPacket] = None
        self.current_mode: int = MODE_AUTO

        # Bölüm 9: Açı kavramlarının net ayrımı
        self.user_selected_pan: int = SERVO_CENTER_DEG
        self.user_selected_tilt: int = SERVO_CENTER_DEG
        self.sent_pan: Optional[int] = None
        self.sent_tilt: Optional[int] = None
        self.stm32_target_pan: int = SERVO_CENTER_DEG
        self.stm32_target_tilt: int = SERVO_CENTER_DEG

        # Haberleşme metrikleri
        self.rx_packets: int = 0
        self.crc_errors: int = 0
        self.timeouts: int = 0
        self.queue_len: int = 0
        self.last_ping_ms: Optional[float] = None
        self.last_cmd_ack_ms: Optional[float] = None
        self.last_ack_to_anim_ms: Optional[float] = None
        self.last_telem_interval_ms: Optional[float] = None
        self.last_packet_mono: Optional[float] = None
        self.offline_preview_active: bool = False
        self.simulation_mode: bool = False
        self.slider_latency_ms: Optional[float] = None
        self._rx_timestamps: deque[float] = deque(maxlen=30)

        # Zaman ekseni başlangıcı
        self._session_t0: Optional[float] = None

    @property
    def is_connected(self) -> bool:
        return self.connection_state == ConnectionState.CONNECTED

    @property
    def mpu_present(self) -> bool:
        return bool(self.latest_packet and self.latest_packet.mpu_present)

    @property
    def measured_telem_hz(self) -> float:
        if len(self._rx_timestamps) < 2:
            return 0.0
        dt = self._rx_timestamps[-1] - self._rx_timestamps[0]
        if dt <= 0.0:
            return 0.0
        return (len(self._rx_timestamps) - 1) / dt

    def packet_age_ms(self, now_mono: Optional[float] = None) -> Optional[float]:
        if self.last_packet_mono is None:
            return None
        now = time.monotonic() if now_mono is None else now_mono
        return max(0.0, (now - self.last_packet_mono) * 1000.0)

    def session_elapsed_s(self, ts_mono: float) -> float:
        if self._session_t0 is None:
            self._session_t0 = ts_mono
        return max(0.0, ts_mono - self._session_t0)

    def set_connection_state(self, state: ConnectionState, message: str, port: str = "") -> None:
        self.connection_state = state
        self.connection_message = message
        if port:
            self.active_port = port
        if state == ConnectionState.CONNECTED:
            self.offline_preview_active = False
            self.sent_pan = None
            self.sent_tilt = None
        elif state in (ConnectionState.DISCONNECTED, ConnectionState.ERROR):
            self._rx_timestamps.clear()
            self.last_telem_interval_ms = None
        self.connection_changed.emit(state, message)
        self.stats_updated.emit()

    def set_user_selected_angles(self, pan: int, tilt: int) -> None:
        if pan != self.user_selected_pan or tilt != self.user_selected_tilt:
            self.user_selected_pan = pan
            self.user_selected_tilt = tilt
            self.user_target_changed.emit(pan, tilt)

    def set_sent_angles(self, pan: int, tilt: int) -> None:
        self.sent_pan = pan
        self.sent_tilt = tilt
        self.sent_target_changed.emit(pan, tilt)

    def update_telemetry(self, pkt: TelemetryPacket) -> None:
        if self.last_packet_mono is not None:
            self.last_telem_interval_ms = (pkt.timestamp_mono - self.last_packet_mono) * 1000.0
        self.latest_packet = pkt
        self.last_packet_mono = pkt.timestamp_mono
        self._rx_timestamps.append(pkt.timestamp_mono)
        self.stm32_target_pan = pkt.pan_target
        self.stm32_target_tilt = pkt.tilt_target

        prev_mode = self.current_mode
        self.current_mode = pkt.mode
        if prev_mode != pkt.mode:
            self.mode_changed.emit(pkt.mode)

        self.telemetry_updated.emit(pkt)

    def update_stats(self, rx_packets: int, crc_errors: int, timeouts: int, queue_len: int = 0) -> None:
        self.rx_packets = rx_packets
        self.crc_errors = crc_errors
        self.timeouts = timeouts
        self.queue_len = queue_len
        self.stats_updated.emit()

    def update_ping_latency(self, latency_ms: float) -> None:
        self.last_ping_ms = latency_ms
        self.stats_updated.emit()

    def update_cmd_latency(self, ms: float) -> None:
        self.last_cmd_ack_ms = ms
        self.stats_updated.emit()

    def update_ack_to_anim_latency(self, ms: float) -> None:
        self.last_ack_to_anim_ms = ms
        self.stats_updated.emit()

    def set_simulation_mode(self, enabled: bool) -> None:
        self.simulation_mode = bool(enabled)
        self.stats_updated.emit()

    def update_slider_latency(self, ms: float) -> None:
        self.slider_latency_ms = ms
        self.stats_updated.emit()

    def apply_acked_target(self, pan: int, tilt: int) -> None:
        self.stm32_target_pan = pan
        self.stm32_target_tilt = tilt
        self.acked_target_changed.emit(pan, tilt)
