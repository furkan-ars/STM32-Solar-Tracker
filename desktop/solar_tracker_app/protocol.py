"""STM32F411 Master–Slave binary protokolü, CRC-16/CCITT-FALSE ve akış ayrıştırıcı."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import List, Optional

from .config import (
    ADC_MAX,
    ADC_VREF,
    FLAG_COMM_TIMEOUT,
    FLAG_ESTOP_HELD,
    FLAG_LOW_LIGHT,
    FLAG_MPU_PRESENT,
    MAX_PAYLOAD_LEN,
    PWM_MIN_US,
    PWM_SPAN_US,
    SOF1,
    SOF2,
    TELEM_FMT,
    TELEM_PAYLOAD_LEN,
)


def crc16_ccitt_false(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (Poly=0x1021, Init=0xFFFF, RefIn=False, RefOut=False, XorOut=0x0000)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


# STM32 firmware CRC test vektörü doğrulaması
assert crc16_ccitt_false(b"123456789") == 0x29B1


def build_frame(cmd: int, seq: int, payload: bytes = b"") -> bytes:
    """Protokol çerçevesi oluşturur: [0xAA, 0x55, CMD, SEQ, LEN, DATA..., CRC_L, CRC_H]."""
    if len(payload) > MAX_PAYLOAD_LEN:
        raise ValueError(f"Payload too large: {len(payload)} > {MAX_PAYLOAD_LEN}")
    header_and_data = bytes([cmd & 0xFF, seq & 0xFF, len(payload) & 0xFF]) + payload
    crc = crc16_ccitt_false(header_and_data)
    return bytes([SOF1, SOF2]) + header_and_data + struct.pack("<H", crc)


def angle_to_pwm_us(angle_deg: float) -> int:
    """Servo hedef açısını (derece) TIM4 PWM darbe genişliğine (µs) çevirir."""
    return int(round(PWM_MIN_US + (angle_deg * PWM_SPAN_US) / 180.0))


def adc_to_volts(adc_val: int) -> float:
    """12-bit ADC ham değerini referans gerilimine (3.3 V) göre volta çevirir."""
    return (max(0, min(ADC_MAX, int(adc_val))) * ADC_VREF) / float(ADC_MAX)


@dataclass(frozen=True)
class ParsedFrame:
    cmd: int
    seq: int
    payload: bytes


@dataclass(frozen=True)
class TelemetryPacket:
    timestamp_mono: float
    mode: int
    flags: int
    ldr_tl: int
    ldr_tr: int
    ldr_bl: int
    ldr_br: int
    joy_x: int
    joy_y: int
    error_x_raw: int
    error_y_raw: int
    pan_target: int
    tilt_target: int
    mpu_pitch_raw: int
    mpu_roll_raw: int

    @property
    def low_light(self) -> bool:
        return bool(self.flags & FLAG_LOW_LIGHT)

    @property
    def comm_timeout(self) -> bool:
        return bool(self.flags & FLAG_COMM_TIMEOUT)

    @property
    def estop_held(self) -> bool:
        return bool(self.flags & FLAG_ESTOP_HELD)

    @property
    def mpu_present(self) -> bool:
        return bool(self.flags & FLAG_MPU_PRESENT)

    @property
    def error_x_pct(self) -> float:
        return self.error_x_raw / 10.0

    @property
    def error_y_pct(self) -> float:
        return self.error_y_raw / 10.0

    @property
    def mpu_pitch_deg(self) -> Optional[float]:
        return (self.mpu_pitch_raw / 10.0) if self.mpu_present else None

    @property
    def mpu_roll_deg(self) -> Optional[float]:
        return (self.mpu_roll_raw / 10.0) if self.mpu_present else None

    @property
    def pan_us(self) -> int:
        return angle_to_pwm_us(self.pan_target)

    @property
    def tilt_us(self) -> int:
        return angle_to_pwm_us(self.tilt_target)

    @property
    def ldrs(self) -> tuple[int, int, int, int]:
        return (self.ldr_tl, self.ldr_tr, self.ldr_bl, self.ldr_br)


def unpack_telemetry(payload: bytes, timestamp_mono: float) -> Optional[TelemetryPacket]:
    """24 byte telemetri yükünü TelemetryPacket nesnesine dönüştürür."""
    if len(payload) != TELEM_PAYLOAD_LEN:
        return None
    vals = struct.unpack(TELEM_FMT, payload)
    return TelemetryPacket(
        timestamp_mono=timestamp_mono,
        mode=vals[0],
        flags=vals[1],
        ldr_tl=vals[2],
        ldr_tr=vals[3],
        ldr_bl=vals[4],
        ldr_br=vals[5],
        joy_x=vals[6],
        joy_y=vals[7],
        error_x_raw=vals[8],
        error_y_raw=vals[9],
        pan_target=vals[10],
        tilt_target=vals[11],
        mpu_pitch_raw=vals[12],
        mpu_roll_raw=vals[13],
    )


class StreamParser:
    """Parçalı ve çoklu USB CDC paketlerini bloklamadan ayrıştıran tamponlu durum makinesi."""

    def __init__(self, max_buffer_bytes: int = 2048):
        self._buf = bytearray()
        self._max_buf = max_buffer_bytes
        self.crc_errors = 0
        self.framing_errors = 0

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes) -> List[ParsedFrame]:
        """Gelen bayt parçasını tampona ekler ve tam doğrulanmış çerçeveleri döndürür."""
        if not chunk:
            return []
        self._buf.extend(chunk)
        if len(self._buf) > self._max_buf:
            # Aşırı bozuk akışta tamponu son SOF adayına kırp
            del self._buf[:-self._max_buf]

        frames: List[ParsedFrame] = []
        while True:
            # 1. SOF1 (0xAA) ara
            sof_idx = self._buf.find(SOF1)
            if sof_idx == -1:
                self._buf.clear()
                break
            if sof_idx > 0:
                del self._buf[:sof_idx]

            # 2. En az SOF1 + SOF2 + CMD + SEQ + LEN (5 bayt) bekle
            if len(self._buf) < 5:
                break

            if self._buf[1] != SOF2:
                # 0xAA ardından 0x55 gelmediyse ilk baytı atıp yeniden ara
                del self._buf[:1]
                continue

            cmd = self._buf[2]
            seq = self._buf[3]
            length = self._buf[4]
            if length > MAX_PAYLOAD_LEN:
                self.framing_errors += 1
                self.crc_errors += 1
                del self._buf[:2]
                continue

            total_len = 5 + length + 2
            if len(self._buf) < total_len:
                # Parçalı paket: kalan baytları bekle
                break

            body = bytes(self._buf[2 : 5 + length])
            rx_crc = struct.unpack("<H", self._buf[5 + length : total_len])[0]
            calc_crc = crc16_ccitt_false(body)
            if rx_crc != calc_crc:
                self.crc_errors += 1
                # Yanlış hizalanmış SOF olasılığına karşı sadece 2 bayt ilerle
                del self._buf[:2]
                continue

            payload = bytes(self._buf[5 : 5 + length])
            del self._buf[:total_len]
            frames.append(ParsedFrame(cmd=cmd, seq=seq, payload=payload))

        return frames
