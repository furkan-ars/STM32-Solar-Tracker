"""Merkezi sabitler, protokol parametreleri, donanım sınırları ve v6.0 renk paletleri."""

from __future__ import annotations

import struct
from enum import Enum

# ==================== UYGULAMA KİMLİĞİ ====================
APP_VERSION = "v6.0"
APP_TITLE = "SolarTracker"
HARDWARE_SUBTITLE = "STM32F411CEU6 · USB CDC · 96 MHz"

# ==================== LOCKED BINARY PROTOKOL (STM32 UYUMLU) ====================
SOF1 = 0xAA
SOF2 = 0x55

CMD_PING = 0x01
CMD_GET_TELEMETRY = 0x02
CMD_SET_MODE = 0x03
CMD_SET_ANGLE = 0x04
CMD_STOP = 0x05
CMD_RESUME = 0x06
CMD_SET_THRESHOLD = 0x07

RESP_FLAG = 0x80
RESP_NACK = 0xFF

TELEM_FMT = "<BB6H2h2B2h"
TELEM_PAYLOAD_LEN = 24
MAX_PAYLOAD_LEN = 32
assert struct.calcsize(TELEM_FMT) == TELEM_PAYLOAD_LEN

# ==================== ÇALIŞMA MODLARI VE BAYRAKLAR ====================
MODE_AUTO = 0
MODE_LOCAL = 1
MODE_REMOTE = 2
MODE_STOP = 3

MODE_NAMES = {
    MODE_AUTO: "AUTO",
    MODE_LOCAL: "LOCAL",
    MODE_REMOTE: "REMOTE",
    MODE_STOP: "STOP",
}

FLAG_LOW_LIGHT = 0x01
FLAG_COMM_TIMEOUT = 0x02
FLAG_ESTOP_HELD = 0x04
FLAG_MPU_PRESENT = 0x08

# ==================== DONANIM SINIRLARI ====================
SERVO_MIN_DEG = 20
SERVO_MAX_DEG = 160
SERVO_CENTER_DEG = 90
PWM_MIN_US = 1000
PWM_SPAN_US = 1000

ADC_MAX = 4095
ADC_VREF = 3.3

THR_START_MIN = 2
THR_START_MAX = 30
THR_STOP_MIN = 1
THR_STOP_MAX = 25
DEFAULT_THR_START = 7
DEFAULT_THR_STOP = 4

# ==================== ZAMANLAMA VE PERFORMANS ====================
TELEMETRY_HZ = 10.0
TELEMETRY_PERIOD_S = 1.0 / TELEMETRY_HZ
LIVE_ANGLE_MAX_HZ = 10.0
LIVE_ANGLE_MIN_INTERVAL_S = 1.0 / LIVE_ANGLE_MAX_HZ

ANIM_TARGET_FPS = 60
ANIM_TIMER_MS = 16
ANIM_DEFAULT_CAM_YAW = -22.0
ANIM_DEFAULT_CAM_PITCH = 22.0
ANIM_ZOOM_MIN = 0.75
ANIM_ZOOM_MAX = 1.40
ANIM_DEFAULT_ZOOM = 1.0
DEFAULT_SERVO_SPEED_DPS = 180.0
SERVO_SPEED_MIN_DPS = 30.0
SERVO_SPEED_MAX_DPS = 360.0
STATUS_BAR_INTERVAL_MS = 1000

SERIAL_BAUDRATE = 115200
WORKER_TICK_MS = 10
CMD_TIMEOUT_S = 0.25
MASTER_TIMEOUT_MS = 1000
MAX_CONSECUTIVE_TIMEOUTS = 10

PLOT_MAX_POINTS = 600  # 60 saniye @ 10 Hz
PLOT_WINDOWS_S = (10, 30, 60)
DEFAULT_PLOT_WINDOW_S = 30
MAX_LOG_LINES = 1000


class ConnectionState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    ERROR = "error"


# ==================== RENK PALETLERİ (v6.0 BÖLÜM 5) ====================
LIGHT_THEME = {
    "name": "light",
    "bg": "#F1F4F8",
    "card": "#FFFFFF",
    "surface": "#F1F5F9",
    "border": "#E0E6EF",
    "text": "#172235",
    "text_muted": "#64748B",
    "accent": "#2563EB",
    "accent_btn": "#2563EB",
    "accent_hover": "#1D4ED8",
    "success": "#16A34A",
    "success_bg": "#DCFCE7",
    "warning": "#D97706",
    "warning_bg": "#FEF3C7",
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "danger_bg": "#FEE2E2",
    "remote": "#7C3AED",
    "remote_bg": "#EDE9FE",
    "local_bg": "#DBEAFE",
    "neutral_bg": "#E2E8F0",
    "neutral_fg": "#475569",
    "canvas_bg": "#F6F8FB",
    "grid": "#CBD5E1",
    "plate_fill": "#F1F5F9",
    "plate_stroke": "#475569",
    "yoke_fill": "#334155",
    "servo_body": "#1D4ED8",
    "horn_fill": "#F8FAFC",
    "barrier": "#1E293B",
    "ghost": "#2563EB",
    "pan_color": "#2563EB",
    "tilt_color": "#EA580C",
    "ldr_tl": "#D97706",  # Amber
    "ldr_tr": "#2563EB",  # Mavi
    "ldr_bl": "#16A34A",  # Yeşil
    "ldr_br": "#C026D3",  # Magenta
    "plot_pan": "#2563EB",
    "plot_tilt": "#EA580C",
    "plot_pitch": "#16A34A",
    "plot_roll": "#C026D3",
}

DARK_THEME = {
    "name": "dark",
    "bg": "#10151D",
    "card": "#1A222E",
    "surface": "#222D3A",
    "border": "#303E50",
    "text": "#E7EDF5",
    "text_muted": "#9AAABC",
    "accent": "#60A5FA",
    "accent_btn": "#2563EB",
    "accent_hover": "#3B82F6",
    "success": "#22C55E",
    "success_bg": "#14532D",
    "warning": "#FBBF24",
    "warning_bg": "#451A03",
    "danger": "#EF4444",
    "danger_hover": "#DC2626",
    "danger_bg": "#450A0A",
    "remote": "#A78BFA",
    "remote_bg": "#2E1065",
    "local_bg": "#1E3A8A",
    "neutral_bg": "#222D3A",
    "neutral_fg": "#9AAABC",
    "canvas_bg": "#141C26",
    "grid": "#2A3748",
    "plate_fill": "#CBD5E1",
    "plate_stroke": "#64748B",
    "yoke_fill": "#334155",
    "servo_body": "#2563EB",
    "horn_fill": "#F8FAFC",
    "barrier": "#0F172A",
    "ghost": "#60A5FA",
    "pan_color": "#60A5FA",
    "tilt_color": "#FB923C",
    "ldr_tl": "#F59E0B",  # Amber
    "ldr_tr": "#60A5FA",  # Mavi
    "ldr_bl": "#22C55E",  # Yeşil
    "ldr_br": "#E879F9",  # Magenta
    "plot_pan": "#60A5FA",
    "plot_tilt": "#FB923C",
    "plot_pitch": "#22C55E",
    "plot_roll": "#E879F9",
}

LDR_CHANNELS = (
    ("tl", "Sol Üst", "PA6", "ldr_tl"),
    ("tr", "Sağ Üst", "PA1", "ldr_tr"),
    ("bl", "Sol Alt", "PA2", "ldr_bl"),
    ("br", "Sağ Alt", "PA3", "ldr_br"),
)
