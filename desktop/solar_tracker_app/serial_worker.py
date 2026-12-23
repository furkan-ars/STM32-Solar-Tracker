"""QThread üzerinde çalışan bloklamayan USB CDC Master işçisi.

Özellikler:
- Seri portun tek sahibi (SerialWorker, QThread'e taşınır).
- GUI thread'inde asla bloklama veya time.sleep() yok.
- Parçalı ve çoklu paketleri birleştiren StreamParser.
- SEQ eşleştirmeli istek/cevap takibi ve gerçek USB PING gecikme ölçümü (ms).
- Öncelikli komut mimarisi: CMD_STOP tüm bekleyen açı komutlarını anında temizler.
- Canlı kontrolde eski açı komutları birikmez (coalescing, <= 10 Hz + bırakmada garanti gönderim).
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Optional, Tuple

import serial
from PyQt5.QtCore import QMetaObject, QObject, QThread, QTimer, Qt, pyqtSignal, pyqtSlot

from .config import (
    CMD_GET_TELEMETRY,
    CMD_PING,
    CMD_RESUME,
    CMD_SET_ANGLE,
    CMD_SET_MODE,
    CMD_SET_THRESHOLD,
    CMD_STOP,
    CMD_TIMEOUT_S,
    ConnectionState,
    LIVE_ANGLE_MIN_INTERVAL_S,
    MAX_CONSECUTIVE_TIMEOUTS,
    MODE_NAMES,
    RESP_FLAG,
    RESP_NACK,
    SERIAL_BAUDRATE,
    TELEMETRY_PERIOD_S,
    WORKER_TICK_MS,
)
from .protocol import ParsedFrame, StreamParser, build_frame, unpack_telemetry


@dataclass
class _InFlightRequest:
    cmd: int
    seq: int
    payload: bytes
    sent_mono: float
    deadline_mono: float
    epoch: int = 0
    angle_id: int = 0


class CommandScheduler:
    """Öncelikli komut kuyruğu + canlı açı birleştirme (test edilebilir saf mantık)."""

    def __init__(self, min_angle_interval_s: float = LIVE_ANGLE_MIN_INTERVAL_S):
        self._min_angle_interval_s = min_angle_interval_s
        self._priority_q: Deque[Tuple[int, bytes]] = deque()
        self._control_q: Deque[Tuple[int, bytes]] = deque()
        self._pending_angle: Optional[Tuple[int, int, bool]] = None  # (pan, tilt, force)
        self._last_sent_angle: Optional[Tuple[int, int]] = None
        self._last_angle_tx_mono: float = 0.0

    def clear_all(self) -> None:
        self._priority_q.clear()
        self._control_q.clear()
        self._pending_angle = None
        self._last_sent_angle = None
        self._last_angle_tx_mono = 0.0

    def clear_pending_angles(self) -> None:
        self._pending_angle = None

    def enqueue_stop(self) -> None:
        """STOP komutu: bekleyen tüm açı ve kontrol komutlarını temizleyip en öne geçer."""
        self._pending_angle = None
        self._last_sent_angle = None
        self._last_angle_tx_mono = 0.0
        self._control_q.clear()
        self._priority_q.append((CMD_STOP, b""))

    def enqueue_control(self, cmd: int, payload: bytes = b"") -> None:
        if cmd == CMD_STOP:
            self.enqueue_stop()
            return
        if cmd == CMD_SET_ANGLE and len(payload) == 2:
            self.enqueue_angle(payload[0], payload[1], force=True)
            return
        self._control_q.append((cmd, payload))

    def enqueue_angle(self, pan: int, tilt: int, force: bool = False) -> None:
        """Son hedef açıyı tek slotta tutar; eski canlı açı komutları birikmez."""
        prev_force = self._pending_angle[2] if self._pending_angle is not None else False
        self._pending_angle = (pan, tilt, force or prev_force)

    def has_pending_angle(self) -> bool:
        return self._pending_angle is not None

    def pending_count(self) -> int:
        return len(self._priority_q) + len(self._control_q) + (1 if self._pending_angle is not None else 0)

    def pop_next(self, now_mono: float) -> Optional[Tuple[int, bytes]]:
        """Gönderilmeye hazır en yüksek öncelikli komutu döndürür."""
        if self._priority_q:
            return self._priority_q.popleft()

        if self._control_q:
            return self._control_q.popleft()

        if self._pending_angle is not None:
            pan, tilt, force = self._pending_angle
            # Gereksiz aynı açı tekrarını engelle (force değilse)
            if not force and self._last_sent_angle == (pan, tilt):
                self._pending_angle = None
                return None

            elapsed = now_mono - self._last_angle_tx_mono
            if elapsed >= self._min_angle_interval_s or self._last_angle_tx_mono == 0.0:
                self._pending_angle = None
                self._last_sent_angle = (pan, tilt)
                self._last_angle_tx_mono = now_mono
                return (CMD_SET_ANGLE, bytes([pan & 0xFF, tilt & 0xFF]))

        return None


class SerialWorker(QObject):
    """QThread içinde yaşayan, tek seri port sahibi bloklamayan haberleşme işçisi."""

    connection_sig = pyqtSignal(object, str, str)   # ConnectionState, msg, port
    telemetry_sig = pyqtSignal(object)              # TelemetryPacket
    stats_sig = pyqtSignal(int, int, int, int)      # rx_packets, crc_errors, timeouts, queue_len
    ping_sig = pyqtSignal(float)                    # latency_ms
    cmd_latency_sig = pyqtSignal(float)             # rtt_ms for valid command ACKs
    angle_sent_sig = pyqtSignal(int, int)           # pan, tilt
    angle_acked_sig = pyqtSignal(int, int, float, float)  # pan, tilt, cmd_ack_ms, ack_mono
    log_sig = pyqtSignal(str, str)                  # level, message

    def __init__(self, parent: Optional[QObject] = None, *, serial_factory=serial.Serial):
        super().__init__(parent)
        self._serial_factory = serial_factory
        self._ser: Optional[serial.Serial] = None
        self._port_name: str = ""
        self._parser = StreamParser()
        self._scheduler = CommandScheduler()
        self._inflight: Optional[_InFlightRequest] = None
        self._seq: int = 0
        self._cmd_epoch: int = 0
        self._angle_seq_id: int = 0
        self._last_acked_angle_id: int = 0
        self._rx_packets: int = 0
        self._timeouts: int = 0
        self._consecutive_timeouts: int = 0
        self._next_poll_mono: float = 0.0
        self._tick_timer: Optional[QTimer] = None
        self._lang: str = "tr"

    def _msg(self, tr_text: str, en_text: str) -> str:
        return en_text if self._lang == "en" else tr_text

    @pyqtSlot(str)
    def set_language(self, lang: str) -> None:
        self._lang = "en" if lang == "en" else "tr"

    @pyqtSlot()
    def initialize(self) -> None:
        """Worker thread başladıktan sonra çağrılır; zamanlayıcıyı bu thread'de oluşturur."""
        if self._tick_timer is None:
            self._tick_timer = QTimer(self)
            self._tick_timer.setInterval(WORKER_TICK_MS)
            self._tick_timer.timeout.connect(self._on_tick)

    @pyqtSlot(str)
    def connect_port(self, port: str) -> None:
        self._close_internal(emit_signal=False)
        self._cmd_epoch += 1
        self._last_acked_angle_id = self._angle_seq_id
        self._port_name = port
        self._parser.reset()
        self._scheduler.clear_all()
        self._inflight = None
        self._consecutive_timeouts = 0
        self.connection_sig.emit(
            ConnectionState.CONNECTING,
            self._msg("Bağlanıyor...", "Connecting..."),
            port,
        )
        self.log_sig.emit(
            "INFO",
            self._msg(f"USB CDC portu açılıyor: {port}", f"Opening USB CDC port: {port}"),
        )

        try:
            self._ser = self._serial_factory(
                port=port,
                baudrate=SERIAL_BAUDRATE,
                timeout=0,        # Tamamen bloklamayan okuma
                write_timeout=0.15,
            )
            self._ser.reset_input_buffer()
            self._ser.reset_output_buffer()
        except Exception as exc:
            self._ser = None
            self.connection_sig.emit(
                ConnectionState.ERROR,
                self._msg("Bağlantı hatası", "Connection error"),
                port,
            )
            self.log_sig.emit(
                "ERROR",
                self._msg(f"Seri port açılamadı ({port}): {exc}", f"Failed to open serial port ({port}): {exc}"),
            )
            return

        self._next_poll_mono = time.monotonic() + 0.05
        if self._tick_timer is not None and not self._tick_timer.isActive():
            self._tick_timer.start()

        self.connection_sig.emit(
            ConnectionState.CONNECTED,
            self._msg("Bağlı", "Connected"),
            port,
        )
        self.log_sig.emit(
            "OK",
            self._msg(f"USB CDC bağlandı: {port}", f"USB CDC connected: {port}"),
        )
        self.log_sig.emit(
            "INFO",
            self._msg(
                "Master–Slave 10 Hz telemetri sorgulaması başlatıldı (CRC-16/CCITT-FALSE). "
                "Açı onayı (ACK), STM32'nin hedefi kabul ettiğini gösterir.",
                "Master–Slave 10 Hz telemetry polling started (CRC-16/CCITT-FALSE). "
                "Angle ACK indicates STM32 accepted the target.",
            ),
        )
        # İlk bağlantı sağlığını ölçmek için başlangıç PING'i
        self._scheduler.enqueue_control(CMD_PING)

    @pyqtSlot()
    def disconnect_port(self) -> None:
        self._cmd_epoch += 1
        was_open = self._ser is not None
        self._close_internal(emit_signal=True)
        if was_open:
            self.log_sig.emit(
                "WARNING",
                self._msg(
                    "USB CDC bağlantısı kullanıcı tarafından kapatıldı.",
                    "USB CDC connection closed by user.",
                ),
            )

    @pyqtSlot()
    def shutdown(self) -> None:
        self._close_internal(emit_signal=False)

    @pyqtSlot(int, bytes)
    def send_command(self, cmd: int, payload: bytes) -> None:
        if self._ser is None or not self._ser.is_open:
            self.log_sig.emit(
                "WARNING",
                self._msg(
                    "Komut gönderilemedi: STM32 bağlantısı aktif değil.",
                    "Command not sent: STM32 connection is not active.",
                ),
            )
            return
        self._scheduler.enqueue_control(cmd, payload)

    @pyqtSlot()
    def send_stop(self) -> None:
        self._cmd_epoch += 1
        self._scheduler.clear_pending_angles()
        if self._ser is None or not self._ser.is_open:
            self._scheduler.clear_all()
            self.log_sig.emit(
                "WARNING",
                self._msg(
                    "STOP gönderilemedi: STM32 bağlantısı aktif değil.",
                    "STOP not sent: STM32 connection is not active.",
                ),
            )
            return
        self._scheduler.enqueue_stop()

    @pyqtSlot(int, int, bool)
    def send_angle(self, pan: int, tilt: int, force: bool) -> None:
        if self._ser is None or not self._ser.is_open:
            return
        self._scheduler.enqueue_angle(pan, tilt, force=force)

    @pyqtSlot()
    def clear_pending_angles(self) -> None:
        self._scheduler.clear_pending_angles()

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFF
        return self._seq

    def _close_internal(self, emit_signal: bool, error_msg: Optional[str] = None) -> None:
        if self._tick_timer is not None:
            if QThread.currentThread() == self._tick_timer.thread():
                if self._tick_timer.isActive():
                    self._tick_timer.stop()
            else:
                QMetaObject.invokeMethod(self._tick_timer, "stop", Qt.QueuedConnection)
        self._scheduler.clear_all()
        self._parser.reset()
        self._inflight = None
        if self._ser is not None:
            try:
                if self._ser.is_open:
                    self._ser.close()
            except Exception:
                pass
            self._ser = None
        if emit_signal:
            if error_msg:
                self.connection_sig.emit(ConnectionState.ERROR, error_msg, self._port_name)
            else:
                self.connection_sig.emit(
                    ConnectionState.DISCONNECTED,
                    self._msg("Bağlı değil", "Disconnected"),
                    self._port_name,
                )

    def _handle_io_error(self, exc: Exception) -> None:
        self._cmd_epoch += 1
        self.log_sig.emit(
            "ERROR",
            self._msg(
                f"USB haberleşme hatası / kablo kopması: {exc}",
                f"USB communication error / cable disconnected: {exc}",
            ),
        )
        self._close_internal(
            emit_signal=True,
            error_msg=self._msg("Haberleşme hatası", "Comm error"),
        )

    def _on_tick(self) -> None:
        if self._ser is None or not self._ser.is_open:
            return

        now = time.monotonic()

        # 1. Mevcut gelen tüm baytları bloklamadan oku ve ayrıştır
        try:
            waiting = self._ser.in_waiting
            if waiting > 0:
                chunk = self._ser.read(waiting)
                if chunk:
                    frames = self._parser.feed(chunk)
                    for fr in frames:
                        self._handle_frame(fr, now)
        except Exception as exc:
            self._handle_io_error(exc)
            return

        # 2. Bekleyen isteğin zaman aşımı kontrolü
        if self._inflight is not None and now >= self._inflight.deadline_mono:
            timed_cmd = self._inflight.cmd
            self._inflight = None
            self._timeouts += 1
            self._consecutive_timeouts += 1
            self.stats_sig.emit(
                self._rx_packets,
                self._parser.crc_errors,
                self._timeouts,
                self._scheduler.pending_count(),
            )
            if timed_cmd != CMD_GET_TELEMETRY:
                self.log_sig.emit(
                    "WARNING",
                    self._msg(
                        f"Komut zaman aşımı (CMD=0x{timed_cmd:02X}). STM32 onayı alınamadığı için komut uygulanmış sayılmadı.",
                        f"Command timeout (CMD=0x{timed_cmd:02X}). No STM32 ACK received; command was not applied.",
                    ),
                )
            if self._consecutive_timeouts >= MAX_CONSECUTIVE_TIMEOUTS:
                self.log_sig.emit(
                    "ERROR",
                    self._msg(
                        f"Art arda {self._consecutive_timeouts} zaman aşımı — USB bağlantısı kesiliyor.",
                        f"{self._consecutive_timeouts} consecutive timeouts — disconnecting USB.",
                    ),
                )
                self._close_internal(
                    emit_signal=True,
                    error_msg=self._msg("Haberleşme hatası", "Comm error"),
                )
                return

        # 3. Hat boşsa yeni komut veya 10 Hz telemetri sorgusu gönder
        if self._inflight is None:
            nxt = self._scheduler.pop_next(now)
            if nxt is not None:
                self._transmit(nxt[0], nxt[1], now)
            elif now >= self._next_poll_mono:
                self._next_poll_mono = now + TELEMETRY_PERIOD_S
                self._transmit(CMD_GET_TELEMETRY, b"", now)

    def _transmit(self, cmd: int, payload: bytes, now: float) -> None:
        if self._ser is None or not self._ser.is_open:
            return
        seq = self._next_seq()
        frame = build_frame(cmd, seq, payload)
        try:
            self._ser.write(frame)
            self._ser.flush()
        except Exception as exc:
            self._handle_io_error(exc)
            return

        angle_id = 0
        if cmd == CMD_SET_ANGLE:
            self._angle_seq_id += 1
            angle_id = self._angle_seq_id

        self._inflight = _InFlightRequest(
            cmd=cmd,
            seq=seq,
            payload=payload,
            sent_mono=now,
            deadline_mono=now + CMD_TIMEOUT_S,
            epoch=self._cmd_epoch,
            angle_id=angle_id,
        )
        if cmd == CMD_SET_ANGLE and len(payload) == 2:
            self.angle_sent_sig.emit(payload[0], payload[1])

    def _handle_frame(self, fr: ParsedFrame, now: float) -> None:
        if self._inflight is None:
            return
        if fr.seq != self._inflight.seq:
            # Eski / eşleşmeyen SEQ yok sayılır
            return

        req = self._inflight
        self._inflight = None
        self._rx_packets += 1
        self._consecutive_timeouts = 0
        rtt_ms = (now - req.sent_mono) * 1000.0

        if fr.cmd == RESP_NACK:
            if req.cmd == CMD_SET_MODE:
                self.log_sig.emit(
                    "WARNING",
                    self._msg(
                        "Mod değiştirme reddedildi (NACK) — STOP modundaysa önce Devam Et'e basın.",
                        "Mode change rejected (NACK) — if in STOP mode, press Resume first.",
                    ),
                )
            elif req.cmd == CMD_SET_ANGLE:
                self.log_sig.emit(
                    "WARNING",
                    self._msg(
                        "Açı komutu reddedildi (NACK) — STM32 yalnızca REMOTE modunda açı kabul eder.",
                        "Angle command rejected (NACK) — STM32 accepts angles only in REMOTE mode.",
                    ),
                )
            elif req.cmd == CMD_RESUME:
                self.log_sig.emit(
                    "WARNING",
                    self._msg(
                        "Devam Et reddedildi (NACK) — fiziksel STOP butonu (PB10) basılı olabilir.",
                        "Resume rejected (NACK) — physical STOP button (PB10) may be held.",
                    ),
                )
            else:
                self.log_sig.emit(
                    "WARNING",
                    self._msg(
                        f"Komut reddedildi (NACK, CMD=0x{req.cmd:02X}).",
                        f"Command rejected (NACK, CMD=0x{req.cmd:02X}).",
                    ),
                )
        elif req.cmd == CMD_GET_TELEMETRY and fr.cmd == (CMD_GET_TELEMETRY | RESP_FLAG):
            pkt = unpack_telemetry(fr.payload, now)
            if pkt is not None:
                self.telemetry_sig.emit(pkt)
        elif req.cmd == CMD_PING and fr.cmd == (CMD_PING | RESP_FLAG):
            self.cmd_latency_sig.emit(rtt_ms)
            self.ping_sig.emit(rtt_ms)
            self.log_sig.emit(
                "OK",
                self._msg(
                    f"PING → PONG ({rtt_ms:.1f} ms, CRC-16 doğrulandı)",
                    f"PING → PONG ({rtt_ms:.1f} ms, CRC-16 verified)",
                ),
            )
        elif req.cmd == CMD_STOP and fr.cmd == (CMD_STOP | RESP_FLAG):
            self.cmd_latency_sig.emit(rtt_ms)
            self.log_sig.emit(
                "WARNING",
                self._msg(
                    "STOP onaylandı — STM32 son hedef açıyı yazılımsal olarak tutuyor (donanımsal güç kesintisi değildir).",
                    "STOP acknowledged — STM32 holds the last target angle in software (not a hardware power cutoff).",
                ),
            )
        elif req.cmd == CMD_RESUME and fr.cmd == (CMD_RESUME | RESP_FLAG):
            self.cmd_latency_sig.emit(rtt_ms)
            self.log_sig.emit(
                "OK",
                self._msg(
                    "Devam Et onaylandı — sistem AUTO moduna döndü.",
                    "Resume acknowledged — system returned to AUTO mode.",
                ),
            )
        elif req.cmd == CMD_SET_MODE and fr.cmd == (CMD_SET_MODE | RESP_FLAG):
            self.cmd_latency_sig.emit(rtt_ms)
            m_name = MODE_NAMES.get(req.payload[0], "?") if req.payload else "?"
            self.log_sig.emit(
                "INFO",
                self._msg(
                    f"STM32 çalışma modu onaylandı: {m_name}",
                    f"STM32 operating mode acknowledged: {m_name}",
                ),
            )
        elif req.cmd == CMD_SET_ANGLE and fr.cmd == (CMD_SET_ANGLE | RESP_FLAG):
            self.cmd_latency_sig.emit(rtt_ms)
            # Yalnızca güncel epoch ve monoton artan angle_id için animasyonu/hedefi ilerlet;
            # ACK, STM32'nin hedef açıyı kabul ettiğini gösterir (fiziksel servo henüz ulaşmamış olabilir).
            if req.epoch == self._cmd_epoch and req.angle_id >= self._last_acked_angle_id:
                self._last_acked_angle_id = req.angle_id
                if len(req.payload) >= 2:
                    pan, tilt = int(req.payload[0]), int(req.payload[1])
                    self.angle_acked_sig.emit(pan, tilt, rtt_ms, now)
                elif len(fr.payload) >= 2:
                    pan, tilt = int(fr.payload[0]), int(fr.payload[1])
                    self.angle_acked_sig.emit(pan, tilt, rtt_ms, now)
        elif req.cmd == CMD_SET_THRESHOLD and fr.cmd == (CMD_SET_THRESHOLD | RESP_FLAG):
            self.cmd_latency_sig.emit(rtt_ms)
            if len(req.payload) == 2:
                self.log_sig.emit(
                    "OK",
                    self._msg(
                        f"Takip toleransı onaylandı → Başla: %{req.payload[0]}, Dur: %{req.payload[1]}",
                        f"Tracking hysteresis acknowledged → Start: {req.payload[0]}%, Stop: {req.payload[1]}%",
                    ),
                )

        self.stats_sig.emit(
            self._rx_packets,
            self._parser.crc_errors,
            self._timeouts,
            self._scheduler.pending_count(),
        )
