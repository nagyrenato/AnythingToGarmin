#!/usr/bin/env python3
"""
RowerBridge — Domyos Rower 900 Controller, BLE HR Hub & Garmin Indoor Rowing Sync
=================================================================================
Interactive Linux BlueZ D-Bus terminal application (modeled after DomyosBridge &
AnythingToGarmin) for the Decathlon Domyos Rower 900 (and any FTMS rower):

  1. Connects to the Domyos Rower 900 via BlueZ D-Bus supporting BOTH:
     - Standard Bluetooth SIG FTMS (0x1826): Rower Data (0x2AD1, all 13 bitfields),
       Indoor Bike Data fallback (0x2AD2), FTMS Control Point (0x2AD9),
       Supported Resistance Range (0x2AD6), Supported Power Range (0x2AD8),
       Training Status (0x2AD3), and Fitness Machine Status (0x2ADA).
     - Decathlon / Domyos Proprietary UART (49535343-... and 0xFFF0):
       10-frame init sequence, 250ms keep-alive + 1Hz display poll, 26-byte
       0xF0 0xBC telemetry frame reassembly, and 23-byte 0xF0 0xAD motorized
       resistance control (Levels 1..15).
  2. Adjusts physical Domyos Rower 900 motorized resistance (Levels 1..15)
     via Mouse Wheel UP/DOWN (in-terminal + global evdev mouse wheel) or
     Up/Down/+/- keys.
  3. Connects simultaneously to a selectable BLE Heart Rate Monitor (0x180D),
     defaulting to your Garmin Venu 4 - 45mm.
  4. Computes full Indoor Rowing analytics (/500m split, avg/best split, boat speed,
     projected 2000m/5000m time, stroke rate SPM, total strokes, distance/stroke,
     drive cycle time, power W, W/kg, work/stroke J, total work kJ, drag factor,
     and 188cm/85kg + live HR + mechanical work calories).
  5. Saves a standards-compliant Garmin .fit Indoor Rowing activity file
     (sport=15, sub_sport=14) attributed to your Venu 4 - 45mm and automatically
     uploads it to Garmin Connect upon completion.
"""

from __future__ import annotations

import argparse
import fcntl
import glob
import json
import math
import os
import re
import signal
import struct
import sys
import termios
import threading
import time
import tty
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import dbus
import dbus.exceptions
import dbus.mainloop.glib
from gi.repository import GLib

from fit_encoder import (
    SPORT_ROWING,
    SUB_SPORT_INDOOR_ROWING,
    WalkRecordSample,
    WalkSessionSummary,
    save_walk_fit_file,
)
from garmin_sync import DEFAULT_TOKEN_DIR, GarminSyncClient, interactive_cli_login

# ---------------------------------------------------------------------------
# D-Bus & BlueZ Constants
# ---------------------------------------------------------------------------
BLUEZ_SERVICE_NAME = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
GATT_SERVICE_IFACE = "org.bluez.GattService1"
GATT_CHRC_IFACE = "org.bluez.GattCharacteristic1"
DBUS_OM_IFACE = "org.freedesktop.DBus.ObjectManager"
DBUS_PROP_IFACE = "org.freedesktop.DBus.Properties"

# Standard Bluetooth SIG FTMS (0x1826) UUIDs
FTMS_SERVICE_UUID = "00001826-0000-1000-8000-00805f9b34fb"
FTMS_FEATURE_UUID = "00002acc-0000-1000-8000-00805f9b34fb"
ROWER_DATA_UUID = "00002ad1-0000-1000-8000-00805f9b34fb"
INDOOR_BIKE_DATA_UUID = "00002ad2-0000-1000-8000-00805f9b34fb"
TRAINING_STATUS_UUID = "00002ad3-0000-1000-8000-00805f9b34fb"
SUPPORTED_RES_RANGE_UUID = "00002ad6-0000-1000-8000-00805f9b34fb"
SUPPORTED_POWER_RANGE_UUID = "00002ad8-0000-1000-8000-00805f9b34fb"
FTMS_CONTROL_POINT_UUID = "00002ad9-0000-1000-8000-00805f9b34fb"
FTMS_STATUS_UUID = "00002ada-0000-1000-8000-00805f9b34fb"

# Decathlon / Domyos Proprietary Console UUIDs
DOMYOS_ISSC_SERVICE_UUID = "49535343-fe7d-4ae5-8fa9-9fafd205e455"
DOMYOS_ISSC_NOTIFY_UUID = "49535343-1e4d-4bd9-ba61-23c647249616"
DOMYOS_ISSC_WRITE_UUID = "49535343-8841-43f4-a8d4-ecbe34729bb3"

DOMYOS_FFF0_SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
DOMYOS_FFF1_NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
DOMYOS_FFF2_WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

# Standard Bluetooth SIG Heart Rate (0x180D) & Battery (0x180F) UUIDs
HRS_SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"
BODY_SENSOR_LOC_UUID = "00002a38-0000-1000-8000-00805f9b34fb"
BATTERY_SERVICE_UUID = "0000180f-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"

ROWER_NAME_HINTS = (
    "DOMYOS",
    "ROWER",
    "ROW",
    "WOODY",
    "DECATHLON",
    "900",
    "500",
    "FTMS",
    "FS-",
    "EW-",
    "CONCEPT2",
    "PM5",
    "MERACH",
    "JOROTO",
)

HR_NAME_HINTS = (
    "VENU",
    "GARMIN",
    "HRM",
    "HEART",
    "POLAR",
    "WAHOO",
    "TICKR",
    "COOSPO",
    "MAGENE",
    "COROS",
    "FORERUNNER",
    "FENIX",
    "INSTINCT",
    "VIVOACTIVE",
)

# Domyos proprietary UART initialization sequence (from QZ domyosrower / domyosbike)
DOMYOS_INIT_SEQUENCE = (
    bytes([0xF0, 0xC8, 0x01, 0xB9]),
    bytes([0xF0, 0xC9, 0xB9]),
    bytes([0xF0, 0xA3, 0x93]),
    bytes([0xF0, 0xA4, 0x94]),
    bytes([0xF0, 0xA5, 0x95]),
    bytes([0xF0, 0xAB, 0x9B]),
    bytes([0xF0, 0xC4, 0x03, 0xB7]),
    bytes([0xF0, 0xAD] + [0xFF] * 16 + [0x01, 0xFF] + [0xFF, 0xFF, 0x8B]),
    bytes(
        [0xF0, 0xCB, 0x02, 0x00, 0x08]
        + [0xFF] * 13
        + [0x01, 0x00, 0x00, 0x01, 0xFF, 0xFF, 0xFF, 0xFF, 0xB6]
    ),
    bytes(
        [
            0xF0, 0xAD, 0xFF, 0xFF, 0x00, 0x05, 0xFF, 0xFF, 0xFF, 0xFF,
            0xFF, 0xFF, 0xFF, 0x00, 0x00, 0xFF, 0xFF, 0xFF, 0x01, 0xFF,
            0xFF, 0xFF, 0x94,
        ]
    ),
)
DOMYOS_NOOP_FRAME = bytes([0xF0, 0xAC, 0x9C])
DOMYOS_ATT_CHUNK = 20
FTMS_MIN_WRITE_INTERVAL_S = 1.5

CONFIG_PATH = os.path.expanduser("~/.config/anything_to_garmin/rower_config.json")
DEFAULT_ACTIVITIES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "activities"
)

SGR_MOUSE_RE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
EVDEV_EVENT_STRUCT = struct.Struct("llHHi")
EV_REL = 0x02
REL_WHEEL = 0x08

BODY_LOCATIONS = {
    0: "Other",
    1: "Chest",
    2: "Wrist",
    3: "Finger",
    4: "Hand",
    5: "Ear Lobe",
    6: "Foot",
}

TRAINING_STATUS_STRINGS = {
    0x00: "Other",
    0x01: "Idle",
    0x02: "Warming Up",
    0x03: "Low Intensity Interval",
    0x04: "High Intensity Interval",
    0x05: "Recovery Interval",
    0x06: "Isometric",
    0x07: "Heart Rate Control",
    0x08: "Fitness Test",
    0x0B: "Cool Down",
    0x0C: "Watt Control",
    0x0D: "Manual Mode (Quick Start)",
    0x0E: "Pre-Workout (Countdown)",
    0x0F: "Post-Workout",
}


# ---------------------------------------------------------------------------
# Domyos UART Frame Builders & Rowing Physics / Calorie Models
# ---------------------------------------------------------------------------
def build_domyos_checksum_frame(prefix: bytes) -> bytes:
    checksum = sum(prefix) & 0xFF
    return prefix + bytes([checksum])


def build_domyos_display_frame(elapsed_s: int) -> bytes:
    frame = bytearray(
        [
            0xF0, 0xCB, 0x03, 0x00, 0x00, 0xFF, 0x01, 0x00, 0x00, 0x02,
            0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x01, 0x01, 0x00,
            0x00, 0x01, 0xFF, 0xFF, 0xFF, 0xFF, 0x00,
        ]
    )
    frame[3] = (elapsed_s // 60) & 0xFF
    frame[4] = (elapsed_s % 60) & 0xFF
    frame[26] = sum(frame[:26]) & 0xFF
    return bytes(frame)


def build_domyos_23byte_ad_frame(level_or_ff: int = 0xFF) -> bytes:
    prefix = bytearray(
        [
            0xF0, 0xAD,
            0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF,
            level_or_ff & 0xFF,
            0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF,
            0x00, 0x01,
            0xFF, 0xFF, 0xFF,
        ]
    )
    return build_domyos_checksum_frame(bytes(prefix))


def estimate_drag_factor(level: int, max_level: int = 15) -> int:
    """Estimates equivalent ergometer drag factor (85..185) for Domyos Rower 900 level 1..15."""
    clamped = max(1, min(max_level, int(level)))
    ratio = (clamped - 1) / max(1.0, float(max_level - 1))
    return int(round(85.0 + ratio * 100.0))


def estimate_rowing_power_watts(
    split_500m_s: Optional[float],
    stroke_rate_spm: float,
    level: int,
    max_level: int = 15,
) -> int:
    """
    Calculates mechanical rowing power (W):
      - If valid 500m split is reported by the Domyos Rower 900 (60..400 s/500m),
        uses the standard Concept2 ergometer physics law: P = 2.80 * (500 / split_s)^3,
        modulated slightly by magnetic resistance level when split is synthetic.
      - Otherwise estimates power from stroke rate (SPM) and magnetic brake resistance level (1..15).
    """
    if split_500m_s is not None and 50.0 <= split_500m_s <= 450.0:
        v_mps = 500.0 / split_500m_s
        watts = 2.80 * (v_mps ** 3)
        return max(0, min(1500, int(round(watts))))

    if stroke_rate_spm <= 2.0:
        return 0
    clamped_lvl = max(1, min(max_level, int(level)))
    # At 24 SPM, level 1 ~ 55W, level 8 ~ 125W, level 15 ~ 230W
    lvl_ratio = (clamped_lvl - 1) / max(1.0, float(max_level - 1))
    base_w_at_24spm = 55.0 + (lvl_ratio * 175.0)
    spm_ratio = stroke_rate_spm / 24.0
    watts = base_w_at_24spm * (0.65 * (spm_ratio ** 1.3) + 0.35 * (spm_ratio ** 2.2))
    return max(0, min(1500, int(round(watts))))


def split_from_power_watts(power_watts: int) -> Optional[float]:
    """Inverse Concept2 formula: split_500m_s = 500 / (P / 2.80)^(1/3)."""
    if power_watts <= 1:
        return None
    v_mps = (power_watts / 2.80) ** (1.0 / 3.0)
    if v_mps <= 0.1:
        return None
    return 500.0 / v_mps


def estimate_rowing_kcal_per_second(
    power_watts: int,
    stroke_rate_spm: float,
    weight_kg: float = 85.0,
    hr_bpm: Optional[int] = None,
    height_cm: float = 188.0,
) -> float:
    """
    Calculates gross energy expenditure (kcal/s) during Indoor Rowing combining:
      1. Mifflin-St Jeor resting metabolic baseline from weight_kg (85 kg) & height_cm (188 cm)
      2. Net mechanical rowing metabolic cost (~22% human rowing gross efficiency:
         1 Watt of mechanical flywheel work = ~0.00105 kcal/s net metabolic burn)
      3. Live BLE Heart Rate modulation from Garmin Venu 4 - 45mm (50..220 bpm)
    Never uses the rower's built-in calorie counter.
    """
    if power_watts <= 0 and stroke_rate_spm < 2.0:
        return 0.0

    # 1. Resting BMR baseline (Mifflin-St Jeor: kcal/day -> kcal/s)
    bmr_kcal_per_day = (10.0 * weight_kg) + (6.25 * height_cm) - 170.0
    resting_kcal_per_s = max(0.013, bmr_kcal_per_day / 86400.0)

    # 2. Net mechanical rowing metabolic burn (~22.5% human efficiency on ergometer)
    # 1 W = 1 J/s; 1 kcal = 4184 J; at 22.5% efficiency -> 1 W = 1 / (4184 * 0.225) = 0.001062 kcal/s
    net_mech_kcal_per_s = max(0.0, float(power_watts)) * 0.001062

    # 3. Modulate with live Heart Rate from Garmin Venu 4
    if hr_bpm is not None and 50 <= hr_bpm <= 220:
        expected_hr = 68.0 + (power_watts * 0.42)
        hr_ratio = max(0.75, min(1.45, hr_bpm / max(65.0, expected_hr)))
        net_kcal_per_s = net_mech_kcal_per_s * (0.70 + 0.30 * hr_ratio)
    else:
        net_kcal_per_s = net_mech_kcal_per_s

    return max(0.0, resting_kcal_per_s + net_kcal_per_s)


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total_s = int(round(seconds))
    hrs = total_s // 3600
    mins = (total_s % 3600) // 60
    secs = total_s % 60
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_split_500m(split_s: Optional[float]) -> str:
    if split_s is None or split_s <= 10.0 or split_s >= 600.0:
        return "-:--.- /500m"
    mins = int(split_s // 60)
    rem_s = split_s - (mins * 60)
    return f"{mins:d}:{rem_s:04.1f} /500m"


def get_hr_zone_label(hr_bpm: Optional[int], max_hr: int = 188) -> str:
    if hr_bpm is None or hr_bpm <= 30:
        return "-"
    pct = (hr_bpm / float(max_hr)) * 100.0
    if pct < 60:
        return f"Z1 Warmup ({pct:.0f}%)"
    if pct < 70:
        return f"Z2 Easy/FatBurn ({pct:.0f}%)"
    if pct < 80:
        return f"Z3 Aerobic ({pct:.0f}%)"
    if pct < 90:
        return f"Z4 Threshold ({pct:.0f}%)"
    return f"Z5 Anaerobic ({pct:.0f}%)"


# ---------------------------------------------------------------------------
# Decoded Rower Telemetry & Application State
# ---------------------------------------------------------------------------
@dataclass
class RowerTelemetry:
    """All fields decoded from FTMS Rower Data (0x2AD1) or Domyos 0xF0 0xBC UART."""

    flags_raw: int = 0
    present_fields: List[str] = field(default_factory=list)
    raw_hex: str = "-"
    protocol_used: str = "-"

    # Stroke metrics
    stroke_rate_spm: float = 0.0
    avg_stroke_rate_spm: Optional[float] = None
    native_stroke_count: Optional[int] = None

    # Pace & distance
    inst_pace_500m_s: Optional[float] = None
    avg_pace_500m_s: Optional[float] = None
    inst_speed_mps: float = 0.0
    native_distance_m: Optional[int] = None

    # Power & resistance
    inst_power_watts: Optional[int] = None
    avg_power_watts: Optional[int] = None
    native_resistance_level: Optional[int] = None

    # Energy, HR, MET & timers from console
    total_energy_kcal: Optional[int] = None
    energy_per_hr_kcal: Optional[int] = None
    energy_per_min_kcal: Optional[int] = None
    rower_hr_bpm: Optional[int] = None
    met: Optional[float] = None
    native_elapsed_s: Optional[int] = None
    remaining_time_s: Optional[int] = None

    # Capabilities & status
    min_res_level: int = 1
    max_res_level: int = 15
    training_status: str = "-"
    machine_status: str = "-"


@dataclass
class DiscoveredBleDevice:
    path: str
    address: str
    name: str
    rssi: Optional[int] = None
    uuids: List[str] = field(default_factory=list)
    paired: bool = False
    connected: bool = False

    @property
    def is_ftms_or_domyos(self) -> bool:
        return (
            FTMS_SERVICE_UUID in self.uuids
            or DOMYOS_ISSC_SERVICE_UUID in self.uuids
            or DOMYOS_FFF0_SERVICE_UUID in self.uuids
        )

    @property
    def is_rower_candidate(self) -> bool:
        if self.is_ftms_or_domyos:
            return True
        upper = self.name.upper()
        return any(h in upper for h in ROWER_NAME_HINTS)

    @property
    def is_hr_service(self) -> bool:
        return HRS_SERVICE_UUID in self.uuids

    @property
    def is_hr_candidate(self) -> bool:
        if self.is_hr_service:
            return True
        upper = self.name.upper()
        return any(h in upper for h in HR_NAME_HINTS)

    @property
    def is_venu4_match(self) -> bool:
        upper = self.name.upper()
        return "VENU 4" in upper or "VENU4" in upper or "VENU" in upper


@dataclass
class AppState:
    # Rower Connection
    rower_status: str = "Scanning for Domyos Rower 900..."
    rower_name: str = "Not Connected"
    rower_address: str = "-"
    rower_rssi: Optional[int] = None
    rower_protocol: str = "-"
    preferred_rower_query: str = ""
    protocol_mode: str = "auto"

    # Heart Rate Connection (Default preference: Garmin Venu 4 - 45mm)
    hr_status: str = "Scanning for Garmin Venu 4 / BLE HR..."
    hr_name: str = "Not Connected"
    hr_address: str = "-"
    hr_rssi: Optional[int] = None
    hr_bpm: Optional[int] = None
    hr_rr_ms: Optional[int] = None
    hr_sensor_location: str = "-"
    hr_battery_pct: Optional[int] = None
    use_rower_hr_only: bool = False
    preferred_hr_query: str = "VENU 4"

    # Rowing Session & Resistance State
    row_state: str = "IDLE"  # IDLE, ROWING, PAUSED, FINISHED
    user_weight_kg: float = 85.0
    user_height_cm: float = 188.0
    max_level: int = 15
    current_level: int = 8
    target_level: int = 8

    # Session Accumulated Metrics
    session_start_ts: float = 0.0
    session_elapsed_s: float = 0.0
    session_timer_s: float = 0.0
    session_distance_m: float = 0.0
    session_calories_kcal: float = 0.0
    session_strokes: float = 0.0
    session_work_joules: float = 0.0

    # Live Derived Rowing Analytics
    current_spm: int = 0
    max_spm: int = 0
    current_power_watts: int = 0
    max_power_watts: int = 0
    current_split_500m_s: Optional[float] = None
    best_split_500m_s: Optional[float] = None
    distance_per_stroke_m: float = 0.0
    work_per_stroke_j: float = 0.0
    stroke_cycle_s: float = 0.0
    recent_powers: List[int] = field(default_factory=list)
    samples: List[WalkRecordSample] = field(default_factory=list)

    # Native delta trackers
    _last_native_dist_m: Optional[int] = None
    _last_native_strokes: Optional[int] = None

    # FIT & Garmin Sync State
    last_fit_path: Optional[str] = None
    garmin_status: str = "Checking token..."
    sync_in_progress: bool = False

    # UI Modal Picker State (None, "rower", "hr")
    active_modal: Optional[str] = None
    modal_cursor: int = 0
    modal_items: List[Tuple[str, str, str]] = field(default_factory=list)

    # General UI & Sim
    simulation_mode: bool = False
    global_mouse_attached: bool = False
    last_event: str = (
        "Ready (Lvl 8/15) — Pull handle or press [Space]/[w] to Start, Scroll Wheel for Resistance"
    )
    telemetry: RowerTelemetry = field(default_factory=RowerTelemetry)


# ---------------------------------------------------------------------------
# FTMS Rower Data (0x2AD1) & BLE HR (0x2A37) Parsers
# ---------------------------------------------------------------------------
def parse_ftms_rower_data(raw: bytes, tel: RowerTelemetry) -> None:
    """
    Decodes a Bluetooth SIG FTMS Rower Data (0x2AD1) notification packet
    in-place into `tel`, handling all 13 standard bitfields.
    """
    tel.raw_hex = raw.hex(" ").upper()
    tel.protocol_used = "FTMS 0x2AD1 (Rower Data)"
    if len(raw) < 2:
        return

    (flags,) = struct.unpack_from("<H", raw, 0)
    tel.flags_raw = flags
    offset = 2
    present: List[str] = []

    # Bit 0: More Data (0 = Stroke Rate uint8 [0.5 spm] + Stroke Count uint16 present)
    if (flags & (1 << 0)) == 0 and len(raw) >= offset + 3:
        raw_sr = raw[offset]
        (raw_sc,) = struct.unpack_from("<H", raw, offset + 1)
        offset += 3
        if raw_sr != 0xFF:
            tel.stroke_rate_spm = round(raw_sr / 2.0, 1)
            present.append("StrokeRate")
        if raw_sc != 0xFFFF:
            tel.native_stroke_count = raw_sc
            present.append("StrokeCount")

    # Bit 1: Average Stroke Rate Present (uint8, 0.5 spm)
    if (flags & (1 << 1)) != 0 and len(raw) >= offset + 1:
        raw_avg_sr = raw[offset]
        offset += 1
        if raw_avg_sr != 0xFF:
            tel.avg_stroke_rate_spm = round(raw_avg_sr / 2.0, 1)
            present.append("AvgSR")

    # Bit 2: Total Distance Present (uint24, 1 m)
    if (flags & (1 << 2)) != 0 and len(raw) >= offset + 3:
        raw_dist = raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
        offset += 3
        if raw_dist != 0xFFFFFF:
            tel.native_distance_m = raw_dist
            present.append("Distance")

    # Bit 3: Instantaneous Pace Present (uint16, seconds per 500m)
    if (flags & (1 << 3)) != 0 and len(raw) >= offset + 2:
        (raw_pace,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_pace not in (0, 0xFFFF):
            pace_s = raw_pace / 10.0 if raw_pace > 600 else float(raw_pace)
            tel.inst_pace_500m_s = pace_s
            tel.inst_speed_mps = 500.0 / pace_s if pace_s > 0 else 0.0
            present.append("InstPace")

    # Bit 4: Average Pace Present (uint16, seconds per 500m)
    if (flags & (1 << 4)) != 0 and len(raw) >= offset + 2:
        (raw_avg_pace,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_avg_pace not in (0, 0xFFFF):
            tel.avg_pace_500m_s = (
                raw_avg_pace / 10.0 if raw_avg_pace > 600 else float(raw_avg_pace)
            )
            present.append("AvgPace")

    # Bit 5: Instantaneous Power Present (sint16, 1 W)
    if (flags & (1 << 5)) != 0 and len(raw) >= offset + 2:
        (raw_pwr,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_pwr != 0x7FFF and raw_pwr >= 0:
            tel.inst_power_watts = int(raw_pwr)
            present.append("Power")

    # Bit 6: Average Power Present (sint16, 1 W)
    if (flags & (1 << 6)) != 0 and len(raw) >= offset + 2:
        (raw_avg_pwr,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_avg_pwr != 0x7FFF and raw_avg_pwr >= 0:
            tel.avg_power_watts = int(raw_avg_pwr)
            present.append("AvgPower")

    # Bit 7: Resistance Level Present (sint16)
    if (flags & (1 << 7)) != 0 and len(raw) >= offset + 2:
        (raw_res,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_res != 0x7FFF and raw_res > 0:
            lvl = int(round(raw_res / 10.0)) if raw_res > 32 else int(raw_res)
            tel.native_resistance_level = max(1, lvl)
            present.append("Resistance")

    # Bit 8: Expended Energy Present (Total uint16, Per Hr uint16, Per Min uint8)
    if (flags & (1 << 8)) != 0 and len(raw) >= offset + 5:
        raw_tot_e, raw_hr_e, raw_min_e = struct.unpack_from("<HHB", raw, offset)
        offset += 5
        if raw_tot_e != 0xFFFF:
            tel.total_energy_kcal = raw_tot_e
            present.append("Energy")
        if raw_hr_e != 0xFFFF:
            tel.energy_per_hr_kcal = raw_hr_e
        if raw_min_e != 0xFF:
            tel.energy_per_min_kcal = raw_min_e

    # Bit 9: Heart Rate Present (uint8, bpm)
    if (flags & (1 << 9)) != 0 and len(raw) >= offset + 1:
        raw_hr = raw[offset]
        offset += 1
        if raw_hr not in (0, 0xFF):
            tel.rower_hr_bpm = raw_hr
            present.append("HR")

    # Bit 10: Metabolic Equivalent Present (uint8, 0.1 MET)
    if (flags & (1 << 10)) != 0 and len(raw) >= offset + 1:
        raw_met = raw[offset]
        offset += 1
        if raw_met != 0xFF:
            tel.met = round(raw_met / 10.0, 1)
            present.append("MET")

    # Bit 11: Elapsed Time Present (uint16, 1 s)
    if (flags & (1 << 11)) != 0 and len(raw) >= offset + 2:
        (raw_el,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_el != 0xFFFF:
            tel.native_elapsed_s = raw_el
            present.append("Elapsed")

    # Bit 12: Remaining Time Present (uint16, 1 s)
    if (flags & (1 << 12)) != 0 and len(raw) >= offset + 2:
        (raw_rem,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_rem != 0xFFFF:
            tel.remaining_time_s = raw_rem
            present.append("Remaining")

    tel.present_fields = present


def parse_hr_measurement(raw: bytes) -> Tuple[Optional[int], Optional[int]]:
    if len(raw) < 2:
        return None, None
    flags = raw[0]
    offset = 1
    if (flags & 0x01) != 0:
        if len(raw) < offset + 2:
            return None, None
        (hr_bpm,) = struct.unpack_from("<H", raw, offset)
        offset += 2
    else:
        hr_bpm = raw[offset]
        offset += 1
    if (flags & 0x08) != 0 and len(raw) >= offset + 2:
        offset += 2
    rr_ms: Optional[int] = None
    if (flags & 0x10) != 0 and len(raw) >= offset + 2:
        (raw_rr,) = struct.unpack_from("<H", raw, offset)
        rr_ms = int(round((raw_rr / 1024.0) * 1000.0))
    if hr_bpm <= 0 or hr_bpm >= 255:
        return None, rr_ms
    return hr_bpm, rr_ms


# ---------------------------------------------------------------------------
# Dual BLE Central Manager (Domyos Rower 900 + BLE Heart Rate Monitor)
# ---------------------------------------------------------------------------
class RowerBleCentralManager:
    """
    Manages BlueZ BLE discovery and simultaneous connections to:
      1. Domyos Rower 900 (FTMS 0x1826 + Domyos Proprietary UART 49535343-... / 0xFFF0)
      2. BLE Heart Rate Monitor (0x180D, e.g. Garmin Venu 4 - 45mm)
    """

    def __init__(
        self, bus: Optional[dbus.Bus], adapter_path: Optional[str], state: AppState
    ):
        self.bus = bus
        self.adapter_path = adapter_path
        self.state = state
        self.adapter = (
            dbus.Interface(
                bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), ADAPTER_IFACE
            )
            if (bus and adapter_path)
            else None
        )
        self.obj_manager = (
            dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, "/"), DBUS_OM_IFACE)
            if bus
            else None
        )

        self.devices: Dict[str, DiscoveredBleDevice] = {}

        # Active Rower connection state
        self.rower_path: Optional[str] = None
        self.rower_connecting: bool = False
        self.rower_gatt_ready: bool = False
        self.ftms_cp_path: Optional[str] = None
        self.prop_write_path: Optional[str] = None
        self._rx_partial: bytes = b""
        self._connect_time: float = 0.0
        self._poll_count: int = 0
        self.last_sent_level: int = -1
        self._pending_level: int = -1
        self._debounce_id: int = 0
        self._last_ftms_write: float = 0.0
        self._ftms_backoff_until: float = 0.0

        # Active HR connection state
        self.hr_path: Optional[str] = None
        self.hr_connecting: bool = False
        self.hr_gatt_ready: bool = False

        self._uuid_by_char_path: Dict[str, str] = {}

        if self.bus:
            self.bus.add_signal_receiver(
                self._on_interfaces_added,
                dbus_interface=DBUS_OM_IFACE,
                signal_name="InterfacesAdded",
            )
            self.bus.add_signal_receiver(
                self._on_properties_changed,
                dbus_interface=DBUS_PROP_IFACE,
                signal_name="PropertiesChanged",
                path_keyword="path",
            )

    def start_scanning(self):
        try:
            self.adapter.SetDiscoveryFilter(
                dbus.Dictionary({"Transport": "le"}, signature="sv")
            )
        except Exception:
            pass
        try:
            self.adapter.StartDiscovery()
        except Exception:
            pass
        self.refresh_device_registry()

    def stop(self):
        try:
            self.adapter.StopDiscovery()
        except Exception:
            pass
        for dev_path in (self.rower_path, self.hr_path):
            if dev_path:
                try:
                    dev = dbus.Interface(
                        self.bus.get_object(BLUEZ_SERVICE_NAME, dev_path),
                        DEVICE_IFACE,
                    )
                    dev.Disconnect()
                except Exception:
                    pass

    def refresh_device_registry(self):
        try:
            objects = self.obj_manager.GetManagedObjects()
            for path, ifaces in objects.items():
                if DEVICE_IFACE in ifaces:
                    self._update_device_entry(str(path), ifaces[DEVICE_IFACE])
        except Exception:
            pass

        if not self.state.simulation_mode:
            self._auto_connect_candidates()

    def _update_device_entry(self, path: str, props: dict):
        if not path.startswith(self.adapter_path):
            return
        addr = str(
            props.get("Address")
            or path.split("/")[-1].replace("dev_", "").replace("_", ":")
        )
        name = str(props.get("Name") or props.get("Alias") or "").strip()
        if not name or name.replace("-", ":") == addr:
            name = f"BLE ({addr})"
        uuids = [str(u).lower() for u in props.get("UUIDs", [])]
        rssi = int(props["RSSI"]) if "RSSI" in props else None
        paired = bool(props.get("Paired", False))
        connected = bool(props.get("Connected", False))

        existing = self.devices.get(path)
        if existing:
            if name and not name.startswith("BLE ("):
                existing.name = name
            if rssi is not None:
                existing.rssi = rssi
            if uuids:
                existing.uuids = list(set(existing.uuids + uuids))
            existing.paired = paired
            existing.connected = connected
        else:
            self.devices[path] = DiscoveredBleDevice(
                path=path,
                address=addr,
                name=name,
                rssi=rssi,
                uuids=uuids,
                paired=paired,
                connected=connected,
            )

    def _auto_connect_candidates(self):
        # 1. Auto-connect Domyos Rower 900 if not connected
        if not self.rower_path and not self.rower_connecting:
            pref_rw = self.state.preferred_rower_query.strip().upper()
            best_rw: Optional[DiscoveredBleDevice] = None
            for dev in self.devices.values():
                if dev.path == self.hr_path:
                    continue
                if pref_rw:
                    if pref_rw in dev.name.upper() or pref_rw == dev.address.upper():
                        best_rw = dev
                        break
                elif dev.is_rower_candidate and not dev.is_venu4_match:
                    best_rw = dev
                    if "DOMYOS" in dev.name.upper() or "ROW" in dev.name.upper() or dev.is_ftms_or_domyos:
                        break
            if best_rw:
                self.connect_rower(best_rw.path)

        # 2. Auto-connect Heart Rate Monitor (Garmin Venu 4 - 45mm)
        if (
            not self.state.use_rower_hr_only
            and not self.hr_path
            and not self.hr_connecting
        ):
            pref_hr = self.state.preferred_hr_query.strip().upper()
            best_hr: Optional[DiscoveredBleDevice] = None
            if pref_hr:
                for dev in self.devices.values():
                    if dev.path == self.rower_path:
                        continue
                    if pref_hr in dev.name.upper() or pref_hr == dev.address.upper():
                        best_hr = dev
                        break
            if not best_hr:
                for dev in self.devices.values():
                    if dev.path == self.rower_path:
                        continue
                    if dev.is_venu4_match or dev.is_hr_service:
                        best_hr = dev
                        break
            if best_hr:
                self.connect_hr(best_hr.path)

    # -----------------------------------------------------------------------
    # Rower Connection & GATT Setup (FTMS 0x1826 + Domyos UART)
    # -----------------------------------------------------------------------
    def connect_rower(self, device_path: str):
        if self.rower_path and self.rower_path != device_path:
            try:
                old_dev = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, self.rower_path),
                    DEVICE_IFACE,
                )
                old_dev.Disconnect()
            except Exception:
                pass
        self.rower_path = device_path
        self.rower_connecting = True
        self.rower_gatt_ready = False
        self.ftms_cp_path = None
        self.prop_write_path = None

        info = self.devices.get(device_path)
        self.state.rower_name = info.name if info else device_path.split("/")[-1]
        self.state.rower_address = info.address if info else "-"
        self.state.rower_rssi = info.rssi if info else None
        self.state.rower_status = f"Connecting to {self.state.rower_name}..."
        self.state.last_event = f"Connecting to Rower: {self.state.rower_name}"
        GLib.idle_add(self._do_connect_rower, device_path)

    def _do_connect_rower(self, path: str) -> bool:
        try:
            dev = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, path), DEVICE_IFACE
            )
            dev.Connect(
                reply_handler=self._on_rower_connected,
                error_handler=self._on_rower_connect_error,
            )
        except Exception as exc:
            self._on_rower_connect_error(exc)
        return False

    def _on_rower_connected(self):
        self.rower_connecting = False
        self.state.rower_status = f"Connected to {self.state.rower_name} (Resolving GATT...)"
        try:
            props = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.rower_path),
                DBUS_PROP_IFACE,
            )
            if bool(props.Get(DEVICE_IFACE, "ServicesResolved")):
                self._setup_rower_gatt()
        except Exception:
            pass

    def _on_rower_connect_error(self, err):
        self.rower_connecting = False
        self.state.rower_status = f"Retry scan ({err})"
        self.rower_path = None

    def _setup_rower_gatt(self):
        if not self.rower_path or self.rower_gatt_ready:
            return
        prefix = self.rower_path + "/"
        objects = self.obj_manager.GetManagedObjects()
        found_any = False

        for path, ifaces in objects.items():
            path_str = str(path)
            if not path_str.startswith(prefix) or GATT_CHRC_IFACE not in ifaces:
                continue
            found_any = True
            uuid = str(ifaces[GATT_CHRC_IFACE].get("UUID", "")).lower()
            self._uuid_by_char_path[path_str] = uuid
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, path_str), GATT_CHRC_IFACE
            )

            if uuid in (
                ROWER_DATA_UUID,
                INDOOR_BIKE_DATA_UUID,
                TRAINING_STATUS_UUID,
                FTMS_STATUS_UUID,
                DOMYOS_ISSC_NOTIFY_UUID,
                DOMYOS_FFF1_NOTIFY_UUID,
            ):
                try:
                    chrc.StartNotify(
                        reply_handler=lambda: None, error_handler=lambda _: None
                    )
                except Exception:
                    pass

            if uuid == SUPPORTED_RES_RANGE_UUID:
                self._read_char_async(chrc, self._on_supported_res_range)

            if uuid == FTMS_CONTROL_POINT_UUID and self.state.protocol_mode in (
                "auto",
                "ftms",
                "both",
            ):
                self.ftms_cp_path = path_str
                self.state.rower_protocol = (
                    "BOTH (FTMS + UART)"
                    if (self.prop_write_path and self.state.protocol_mode == "both")
                    else "FTMS 0x1826"
                )
                try:
                    chrc.StartNotify(
                        reply_handler=lambda: None, error_handler=lambda _: None
                    )
                    self._write_characteristic(path_str, bytes([0x00]))
                    self._write_characteristic(path_str, bytes([0x07]))
                except Exception:
                    pass

            elif uuid in (
                DOMYOS_ISSC_WRITE_UUID,
                DOMYOS_FFF2_WRITE_UUID,
            ) and self.state.protocol_mode in ("auto", "uart", "both"):
                self.prop_write_path = path_str
                if self.ftms_cp_path and self.state.protocol_mode == "both":
                    self.state.rower_protocol = "BOTH (FTMS + UART)"
                elif not self.ftms_cp_path:
                    self.state.rower_protocol = "Domyos UART"
                for idx, init_frame in enumerate(DOMYOS_INIT_SEQUENCE):
                    GLib.timeout_add(
                        350 * (idx + 1),
                        self._delayed_write,
                        path_str,
                        init_frame,
                    )

        if found_any:
            self.rower_gatt_ready = True
            self._connect_time = time.monotonic()
            self._rx_partial = b""
            self._poll_count = 0
            self.last_sent_level = -1
            self.state.rower_status = (
                f"Connected & Ready ({self.state.rower_name} • {self.state.rower_protocol})"
            )
            self.state.last_event = (
                f"Rower Ready: {self.state.rower_name} ({self.state.rower_protocol})"
            )
            GLib.timeout_add(
                350 * (len(DOMYOS_INIT_SEQUENCE) + 2), self._send_initial_level
            )

    def _read_char_async(self, chrc, callback):
        try:
            chrc.ReadValue(
                dbus.Dictionary({}, signature="sv"),
                reply_handler=lambda raw: callback(bytes(int(b) for b in raw)),
                error_handler=lambda _: None,
            )
        except Exception:
            pass

    def _on_supported_res_range(self, raw: bytes):
        if len(raw) >= 6:
            mn, mx, _stp = struct.unpack_from("<hhh", raw, 0)
            if mx > 0:
                max_lvl = int(round(mx / 10.0)) if mx > 32 else int(mx)
                if 5 <= max_lvl <= 32:
                    self.state.telemetry.max_res_level = max_lvl

    def _delayed_write(self, path_str: str, frame: bytes) -> bool:
        if path_str == self.prop_write_path:
            self._write_uart_frame(path_str, frame)
        return False

    def _write_uart_frame(self, path_str: str, frame: bytes):
        for i in range(0, len(frame), DOMYOS_ATT_CHUNK):
            self._write_characteristic(path_str, frame[i : i + DOMYOS_ATT_CHUNK])

    def _send_initial_level(self) -> bool:
        self.send_target_resistance(self.state.target_level, force=True)
        return False

    def send_target_resistance(self, level: int, force: bool = False):
        # Domyos Rower 900 resistance is a manual lever: BLE cannot change it.
        # The level is only a user-entered value used for power/drag estimates.
        clamped = max(1, min(self.state.max_level, int(level)))
        self.state.target_level = clamped
        self.state.current_level = clamped
        return

    def _flush_level(self) -> bool:
        self._debounce_id = 0
        clamped = self._pending_level
        if clamped < 1 or (not self.ftms_cp_path and not self.prop_write_path):
            return False

        use_ftms = bool(self.ftms_cp_path) and (
            self.state.protocol_mode in ("auto", "ftms", "both")
        )
        use_uart = bool(self.prop_write_path) and (
            self.state.protocol_mode in ("uart", "both")
            or (self.state.protocol_mode == "auto" and not self.ftms_cp_path)
        )

        if use_uart and self.prop_write_path:
            self.last_sent_level = clamped
            self.state.current_level = clamped
            self._write_uart_frame(
                self.prop_write_path, build_domyos_23byte_ad_frame(clamped)
            )

        if use_ftms and self.ftms_cp_path:
            now = time.monotonic()
            wait = max(
                self._last_ftms_write + FTMS_MIN_WRITE_INTERVAL_S - now,
                self._ftms_backoff_until - now,
            )
            if wait > 0:
                self._debounce_id = GLib.timeout_add(
                    int(wait * 1000) + 20, self._flush_level
                )
                return False
            self._last_ftms_write = now
            self.last_sent_level = clamped
            self.state.current_level = clamped
            self._write_characteristic(self.ftms_cp_path, bytes([0x04, clamped]))
        return False

    def poll_proprietary_console(self):
        use_uart = bool(self.prop_write_path) and (
            self.state.protocol_mode in ("uart", "both")
            or (self.state.protocol_mode == "auto" and not self.ftms_cp_path)
        )
        if not (use_uart and self.rower_gatt_ready and self.prop_write_path):
            return
        self._poll_count += 1
        if self._poll_count % 4 == 0:
            elapsed = int(time.monotonic() - self._connect_time)
            frame = build_domyos_display_frame(elapsed)
        else:
            frame = DOMYOS_NOOP_FRAME
        self._write_uart_frame(self.prop_write_path, frame)

    def _write_characteristic(
        self, char_path: str, payload: bytes, wtype: str = "request"
    ):
        try:
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, char_path, introspect=False),
                GATT_CHRC_IFACE,
            )
            chrc.WriteValue(
                dbus.Array([dbus.Byte(b) for b in payload], signature="y"),
                dbus.Dictionary({"type": wtype}, signature="sv"),
                reply_handler=lambda: None,
                error_handler=self._on_write_error,
            )
        except Exception:
            self.last_sent_level = -1

    def _on_write_error(self, _err):
        self.last_sent_level = -1

    def send_start_or_resume(self):
        if self.ftms_cp_path:
            self._write_characteristic(self.ftms_cp_path, bytes([0x00]))
            self._write_characteristic(self.ftms_cp_path, bytes([0x07]))

    def send_pause(self):
        if self.ftms_cp_path:
            self._write_characteristic(self.ftms_cp_path, bytes([0x08, 0x02]))

    def send_stop(self):
        if self.ftms_cp_path:
            self._write_characteristic(self.ftms_cp_path, bytes([0x08, 0x01]))

    # -----------------------------------------------------------------------
    # Heart Rate Connection & GATT Setup (Garmin Venu 4 - 45mm)
    # -----------------------------------------------------------------------
    def connect_hr(self, device_path: str):
        if self.hr_path and self.hr_path != device_path:
            try:
                old_dev = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, self.hr_path),
                    DEVICE_IFACE,
                )
                old_dev.Disconnect()
            except Exception:
                pass
        self.hr_path = device_path
        self.hr_connecting = True
        self.hr_gatt_ready = False

        info = self.devices.get(device_path)
        self.state.hr_name = info.name if info else device_path.split("/")[-1]
        self.state.hr_address = info.address if info else "-"
        self.state.hr_rssi = info.rssi if info else None
        self.state.hr_status = f"Connecting to {self.state.hr_name}..."
        self.state.last_event = f"Connecting to HR Monitor: {self.state.hr_name}"
        GLib.idle_add(self._do_connect_hr, device_path)

    def _do_connect_hr(self, path: str) -> bool:
        try:
            dev = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, path), DEVICE_IFACE
            )
            dev.Connect(
                reply_handler=self._on_hr_connected,
                error_handler=self._on_hr_connect_error,
            )
        except Exception as exc:
            self._on_hr_connect_error(exc)
        return False

    def _on_hr_connected(self):
        self.hr_connecting = False
        self.state.hr_status = f"Connected to {self.state.hr_name} (Resolving HR GATT...)"
        try:
            props = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.hr_path),
                DBUS_PROP_IFACE,
            )
            if bool(props.Get(DEVICE_IFACE, "ServicesResolved")):
                self._setup_hr_gatt()
        except Exception:
            pass

    def _on_hr_connect_error(self, err):
        self.hr_connecting = False
        self.state.hr_status = f"Scanning for HR ({err})"
        self.hr_path = None

    def _setup_hr_gatt(self):
        if not self.hr_path or self.hr_gatt_ready:
            return
        prefix = self.hr_path + "/"
        objects = self.obj_manager.GetManagedObjects()
        found_hr = False

        for path, ifaces in objects.items():
            path_str = str(path)
            if not path_str.startswith(prefix) or GATT_CHRC_IFACE not in ifaces:
                continue
            uuid = str(ifaces[GATT_CHRC_IFACE].get("UUID", "")).lower()
            self._uuid_by_char_path[path_str] = uuid
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, path_str), GATT_CHRC_IFACE
            )

            if uuid == HR_MEASUREMENT_UUID:
                found_hr = True
                try:
                    chrc.StartNotify(
                        reply_handler=lambda: None, error_handler=lambda _: None
                    )
                except Exception:
                    pass
            elif uuid == BODY_SENSOR_LOC_UUID:
                self._read_char_async(
                    chrc,
                    lambda raw: setattr(
                        self.state,
                        "hr_sensor_location",
                        BODY_LOCATIONS.get(raw[0], "Wrist") if raw else "-",
                    ),
                )
            elif uuid == BATTERY_LEVEL_UUID:
                self._read_char_async(
                    chrc,
                    lambda raw: setattr(
                        self.state, "hr_battery_pct", int(raw[0]) if raw else None
                    ),
                )

        if found_hr:
            self.hr_gatt_ready = True
            self.state.hr_status = f"Streaming HR ({self.state.hr_name})"
            self.state.last_event = f"Heart Rate Ready: {self.state.hr_name}"

    # -----------------------------------------------------------------------
    # D-Bus Signal Handlers
    # -----------------------------------------------------------------------
    def _on_interfaces_added(self, path, interfaces):
        if DEVICE_IFACE in interfaces:
            self._update_device_entry(str(path), interfaces[DEVICE_IFACE])
            if not self.state.simulation_mode:
                self._auto_connect_candidates()

    def _on_properties_changed(self, interface, changed, invalidated, path=None):
        if not path:
            return
        path_str = str(path)

        if interface == DEVICE_IFACE:
            try:
                prop_iface = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, path_str),
                    DBUS_PROP_IFACE,
                )
                all_props = prop_iface.GetAll(DEVICE_IFACE)
                self._update_device_entry(path_str, all_props)
            except Exception:
                pass

            if path_str == self.rower_path:
                if "RSSI" in changed:
                    self.state.rower_rssi = int(changed["RSSI"])
                if "ServicesResolved" in changed and bool(changed["ServicesResolved"]):
                    self._setup_rower_gatt()
                if "Connected" in changed and not bool(changed["Connected"]):
                    self.state.rower_status = "Disconnected — Re-scanning..."
                    self.rower_gatt_ready = False
                    self.rower_path = None
                    self.ftms_cp_path = None
                    self.prop_write_path = None
            elif path_str == self.hr_path:
                if "RSSI" in changed:
                    self.state.hr_rssi = int(changed["RSSI"])
                if "ServicesResolved" in changed and bool(changed["ServicesResolved"]):
                    self._setup_hr_gatt()
                if "Connected" in changed and not bool(changed["Connected"]):
                    self.state.hr_status = "Disconnected — Re-scanning..."
                    self.hr_gatt_ready = False
                    self.hr_path = None
                    self.state.hr_bpm = None
            else:
                if not self.state.simulation_mode:
                    self._auto_connect_candidates()

        elif interface == GATT_CHRC_IFACE and "Value" in changed:
            raw = bytes(int(b) for b in changed["Value"])
            uuid = self._uuid_by_char_path.get(path_str)
            if not uuid:
                return

            if uuid == ROWER_DATA_UUID:
                parse_ftms_rower_data(raw, self.state.telemetry)
                if self.state.telemetry.native_resistance_level:
                    lvl = max(
                        1,
                        min(
                            self.state.max_level,
                            self.state.telemetry.native_resistance_level,
                        ),
                    )
                    self.state.current_level = lvl
                    self.state.target_level = lvl
                if (
                    self.state.use_rower_hr_only
                    and self.state.telemetry.rower_hr_bpm
                ):
                    self.state.hr_bpm = self.state.telemetry.rower_hr_bpm
            elif uuid == INDOOR_BIKE_DATA_UUID:
                self._parse_ftms_bike_fallback(raw)
            elif uuid in (DOMYOS_ISSC_NOTIFY_UUID, DOMYOS_FFF1_NOTIFY_UUID):
                self._parse_domyos_proprietary(raw)
            elif uuid == FTMS_CONTROL_POINT_UUID and len(raw) >= 3:
                if raw[0] == 0x80 and raw[1] == 0x04:
                    if raw[2] == 0x05:
                        self._ftms_backoff_until = time.monotonic() + 3.0
                        self.last_sent_level = -1
                        if self.ftms_cp_path:
                            self._write_characteristic(self.ftms_cp_path, bytes([0x00]))
                            self._write_characteristic(self.ftms_cp_path, bytes([0x07]))
                    elif raw[2] == 0x01:
                        self._ftms_backoff_until = 0.0
            elif uuid == HR_MEASUREMENT_UUID:
                bpm, rr_ms = parse_hr_measurement(raw)
                if bpm is not None:
                    self.state.hr_bpm = bpm
                if rr_ms is not None:
                    self.state.hr_rr_ms = rr_ms
            elif uuid == TRAINING_STATUS_UUID and len(raw) >= 2:
                code = raw[1]
                self.state.telemetry.training_status = TRAINING_STATUS_STRINGS.get(
                    code, f"0x{code:02X}"
                )
            elif uuid == FTMS_STATUS_UUID and len(raw) >= 1:
                self.state.telemetry.machine_status = f"0x{raw[0]:02X} ({raw.hex()})"
            elif uuid == BATTERY_LEVEL_UUID and len(raw) >= 1:
                self.state.hr_battery_pct = int(raw[0])

    def _parse_ftms_bike_fallback(self, data: bytes):
        if len(data) < 2:
            return
        tel = self.state.telemetry
        tel.raw_hex = data.hex(" ").upper()
        tel.protocol_used = "FTMS 0x2AD2"
        (flags,) = struct.unpack_from("<H", data, 0)
        offset = 2
        if (flags & (1 << 0)) == 0 and len(data) >= offset + 2:
            (raw_spd,) = struct.unpack_from("<H", data, offset)
            offset += 2
            if raw_spd != 0xFFFF:
                spd_mps = (raw_spd / 100.0) / 3.6
                tel.inst_speed_mps = spd_mps
                tel.inst_pace_500m_s = 500.0 / spd_mps if spd_mps > 0.2 else None
        if (flags & (1 << 1)) != 0 and len(data) >= offset + 2:
            offset += 2
        if (flags & (1 << 2)) != 0 and len(data) >= offset + 2:
            (raw_cad,) = struct.unpack_from("<H", data, offset)
            offset += 2
            if raw_cad != 0xFFFF:
                tel.stroke_rate_spm = round(raw_cad / 2.0, 1)

    def _parse_domyos_proprietary(self, data: bytes):
        """
        Reassembles and parses the 26-byte 0xF0 0xBC status frame from Domyos Rower 900.
        """
        if (
            len(self._rx_partial) == 20
            and self._rx_partial[:2] == b"\xF0\xBC"
            and len(data) == 6
        ):
            data = self._rx_partial + data
        self._rx_partial = data if len(data) == 20 else b""

        if len(data) != 26 or data[0] != 0xF0 or data[1] != 0xBC:
            return

        tel = self.state.telemetry
        tel.raw_hex = data.hex(" ").upper()
        tel.protocol_used = "Domyos 0xF0 0xBC UART"

        # Bytes 6..7: 500m pace in seconds (or speed*10 if < 60)
        raw_6_7 = (data[6] << 8) | data[7]
        if raw_6_7 == 0 or raw_6_7 == 0xFFFF:
            tel.inst_pace_500m_s = None
            tel.inst_speed_mps = 0.0
        elif 60 <= raw_6_7 <= 500:
            tel.inst_pace_500m_s = float(raw_6_7)
            tel.inst_speed_mps = 500.0 / float(raw_6_7)
        else:
            # Speed in 0.1 km/h fallback
            spd_kmh = raw_6_7 / 10.0
            spd_mps = spd_kmh / 3.6
            tel.inst_speed_mps = spd_mps
            tel.inst_pace_500m_s = 500.0 / spd_mps if spd_mps > 0.2 else None

        # Byte 9: Stroke rate (SPM)
        tel.stroke_rate_spm = float(max(0, min(120, data[9])))
        # Bytes 10..11: Kcal, Bytes 12..13: Distance (m)
        tel.total_energy_kcal = (data[10] << 8) | data[11]
        raw_dist = (data[12] << 8) | data[13]
        if raw_dist < 0xFFFF:
            tel.native_distance_m = raw_dist

        # Byte 14: Resistance level (1..15)
        raw_res = data[14]
        if 1 <= raw_res <= self.state.max_level:
            tel.native_resistance_level = raw_res
            self.state.current_level = raw_res
            self.state.target_level = raw_res

        # Byte 18: Console Heart Rate
        if 30 <= data[18] <= 240:
            tel.rower_hr_bpm = data[18]
            if self.state.use_rower_hr_only:
                self.state.hr_bpm = data[18]

        tel.present_fields = ["Pace500m", "StrokeRate", "Distance", "Resistance", "Energy"]


# ---------------------------------------------------------------------------
# Main Interactive Terminal Controller (Domyos Rower 900)
# ---------------------------------------------------------------------------
class DomyosRowerApp:
    def __init__(
        self,
        simulate: bool = False,
        rower_query: str = "",
        hr_query: str = "VENU 4",
        weight_kg: float = 85.0,
        height_cm: float = 188.0,
        max_level: int = 15,
        protocol: str = "auto",
        activities_dir: str = DEFAULT_ACTIVITIES_DIR,
        token_dir: str = DEFAULT_TOKEN_DIR,
    ):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        try:
            self.bus = dbus.SystemBus()
            self.adapter_path = self._find_adapter_path()
        except Exception:
            if not simulate:
                raise
            self.bus = None
            self.adapter_path = None
        self.activities_dir = os.path.abspath(activities_dir)
        self.garmin_client = GarminSyncClient(token_dir=token_dir)

        saved_cfg = self._load_saved_config()
        effective_rw = rower_query or saved_cfg.get("preferred_rower_query", "")
        effective_hr = (
            hr_query
            if hr_query != "VENU 4"
            else saved_cfg.get("preferred_hr_query", "VENU 4")
        )
        base_lvl = 8 if max_level == 15 else 18

        self.state = AppState(
            simulation_mode=simulate,
            preferred_rower_query=effective_rw,
            preferred_hr_query=effective_hr,
            user_weight_kg=weight_kg,
            user_height_cm=height_cm,
            max_level=max_level,
            current_level=base_lvl,
            target_level=base_lvl,
            protocol_mode=protocol,
            garmin_status=self.garmin_client.get_status_label(),
        )
        if simulate:
            self._init_simulation_state()

        if self.garmin_client.is_authenticated:
            threading.Thread(
                target=self._resolve_garmin_device_bg, daemon=True
            ).start()

        if self.bus and self.adapter_path:
            self._ensure_adapter_powered()
        self.ble = RowerBleCentralManager(self.bus, self.adapter_path, self.state)
        self.mainloop = GLib.MainLoop()
        self._sim_phase = 0.0
        self._evdev_fds: List[int] = []
        self._rxbuf = ""
        self._tick_count = 0
        self._stdin_fd: Optional[int] = None
        self._old_term_settings = None
        self._old_term_flags: Optional[int] = None

    def _find_adapter_path(self) -> str:
        om = dbus.Interface(
            self.bus.get_object(BLUEZ_SERVICE_NAME, "/"), DBUS_OM_IFACE
        )
        for path, ifaces in om.GetManagedObjects().items():
            if ADAPTER_IFACE in ifaces:
                return str(path)
        raise RuntimeError(
            "No Bluetooth adapter found via BlueZ. Ensure Bluetooth is enabled."
        )

    def _ensure_adapter_powered(self):
        props = dbus.Interface(
            self.bus.get_object(BLUEZ_SERVICE_NAME, self.adapter_path),
            DBUS_PROP_IFACE,
        )
        try:
            props.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))
        except Exception:
            pass

    def _load_saved_config(self) -> Dict[str, str]:
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_config(self):
        try:
            os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "preferred_rower_query": self.state.preferred_rower_query,
                        "preferred_hr_query": self.state.preferred_hr_query,
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass

    def _init_simulation_state(self):
        s = self.state
        s.rower_status = "SIMULATION MODE (Virtual Domyos Rower 900)"
        s.rower_name = "Simulated Domyos Rower 900"
        s.rower_address = "AA:BB:CC:99:00:11"
        s.rower_rssi = -52
        s.rower_protocol = "Simulated FTMS 0x2AD1"
        s.hr_status = "SIMULATION MODE (Virtual Garmin Venu 4 - 45mm)"
        s.hr_name = "Garmin Venu 4 - 45mm (Sim)"
        s.hr_address = "DD:EE:FF:44:55:66"
        s.hr_rssi = -48
        s.hr_sensor_location = "Wrist"
        s.hr_battery_pct = 90

    def _resolve_garmin_device_bg(self):
        prof = self.garmin_client.resolve_garmin_watch_profile(
            self.state.preferred_hr_query
        )
        GLib.idle_add(self._on_device_profile_resolved, prof)

    def _on_device_profile_resolved(self, _prof) -> bool:
        self.state.garmin_status = self.garmin_client.get_status_label()
        return False

    # -----------------------------------------------------------------------
    # Rowing Session Lifecycle (Start, Pause, Stop + FIT Save + Garmin Upload)
    # -----------------------------------------------------------------------
    def start_or_resume_row(self):
        s = self.state
        now = time.time()
        if s.row_state in ("IDLE", "FINISHED"):
            s.row_state = "ROWING"
            s.session_start_ts = now
            s.session_elapsed_s = 0.0
            s.session_timer_s = 0.0
            s.session_distance_m = 0.0
            s.session_calories_kcal = 0.0
            s.session_strokes = 0.0
            s.session_work_joules = 0.0
            s.max_spm = 0
            s.max_power_watts = 0
            s.best_split_500m_s = None
            s.recent_powers.clear()
            s.samples.clear()
            s._last_native_dist_m = s.telemetry.native_distance_m
            s._last_native_strokes = s.telemetry.native_stroke_count
            self.ble.send_start_or_resume()
            self.ble.send_target_resistance(s.target_level, force=True)
            s.last_event = (
                f"ROWING STARTED (Resistance Lvl {s.target_level}/{s.max_level}) — Recording 1 Hz FIT telemetry"
            )
        elif s.row_state == "PAUSED":
            s.row_state = "ROWING"
            self.ble.send_start_or_resume()
            s.last_event = "ROWING RESUMED"

    def pause_row(self):
        s = self.state
        if s.row_state == "ROWING":
            s.row_state = "PAUSED"
            self.ble.send_pause()
            s.last_event = "ROWING PAUSED — Press [Space]/[w] to Resume or [x] to Finish & Sync"

    def stop_and_finish_row(self):
        s = self.state
        self.ble.send_stop()
        if s.row_state == "IDLE":
            s.last_event = "Sent FTMS STOP (0x08 0x01) to rower."
            return

        s.row_state = "FINISHED"
        if s.simulation_mode:
            s.telemetry.stroke_rate_spm = 0.0
            s.telemetry.inst_speed_mps = 0.0
            s.telemetry.inst_pace_500m_s = None

        end_ts = time.time()
        start_ts = (
            s.session_start_ts
            if s.session_start_ts > 0
            else (end_ts - max(1.0, s.session_timer_s))
        )

        prof = self.garmin_client.resolve_garmin_watch_profile(s.preferred_hr_query)
        summary = WalkSessionSummary(
            start_unix_ts=start_ts,
            end_unix_ts=end_ts,
            total_elapsed_s=max(1.0, end_ts - start_ts),
            total_timer_s=max(1.0, s.session_timer_s),
            total_distance_m=max(0.0, s.session_distance_m),
            total_calories_kcal=max(1, int(round(s.session_calories_kcal))),
            total_ascent_m=0.0,
            total_descent_m=0.0,
            total_steps=max(1, int(round(s.session_strokes))),
            total_work_joules=max(0, int(round(s.session_work_joules))),
            treadmill_name=s.rower_name,
            hr_device_name=prof.display_name or s.hr_name,
            activity_name="Indoor Rowing",
            sport=SPORT_ROWING,
            sub_sport=SUB_SPORT_INDOOR_ROWING,
            garmin_product_id=prof.product_id,
            garmin_serial_number=prof.serial_number,
            garmin_software_version=prof.software_version,
            samples=list(s.samples),
        )

        try:
            fit_path = save_walk_fit_file(summary, self.activities_dir)
            s.last_fit_path = fit_path
            s.last_event = (
                f"Rowing Finished! Saved FIT -> {os.path.basename(fit_path)}"
            )
            self.trigger_garmin_upload(fit_path, summary.start_unix_ts)
        except Exception as exc:
            s.last_event = f"Failed to save FIT file: {exc}"

    def trigger_garmin_upload(
        self,
        fit_path: Optional[str] = None,
        expected_start_ts: Optional[float] = None,
    ):
        s = self.state
        target_path = fit_path or s.last_fit_path
        if not target_path or not os.path.isfile(target_path):
            candidates = sorted(
                glob.glob(os.path.join(self.activities_dir, "indoor_rowing_*.fit")),
                key=os.path.getmtime,
            )
            if candidates:
                target_path = candidates[-1]
            else:
                s.last_event = "No .fit rowing file available to upload yet."
                return

        if s.sync_in_progress:
            return

        s.sync_in_progress = True
        s.garmin_status = f"Uploading {os.path.basename(target_path)}..."

        def _worker():
            res = self.garmin_client.upload_fit_file(
                target_path,
                activity_name="Indoor Rowing",
                expected_start_unix_ts=expected_start_ts,
            )
            GLib.idle_add(self._on_upload_complete, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_upload_complete(self, res) -> bool:
        self.state.sync_in_progress = False
        self.state.garmin_status = res.message
        self.state.last_event = res.message
        return False

    # -----------------------------------------------------------------------
    # Resistance Level Adjustment (Keyboard & Mouse Wheel)
    # -----------------------------------------------------------------------
    def adjust_resistance(self, delta: int, source: str = "Key"):
        # Resistance is set on the rower itself; the app only reads it.
        self.state.last_event = "Resistance is set on the rower — app reads it automatically"

    def set_resistance(self, level: int, source: str = "Preset"):
        self.adjust_resistance(0, source)

    # -----------------------------------------------------------------------
    # Interactive Device Picker Modal ([r]/[t] for Rower, [h] for HR Watch)
    # -----------------------------------------------------------------------
    def open_device_modal(self, kind: str):
        self.state.active_modal = kind
        self.state.modal_cursor = 0
        self.ble.refresh_device_registry()
        self._rebuild_modal_items()

    def _rebuild_modal_items(self):
        s = self.state
        items: List[Tuple[str, str, str]] = []
        devs = sorted(
            self.ble.devices.values(),
            key=lambda d: (
                0
                if (
                    d.is_venu4_match
                    if s.active_modal == "hr"
                    else d.is_rower_candidate
                )
                else 1,
                -(d.rssi or -999),
                d.name,
            ),
        )
        for d in devs:
            rssi_str = f"{d.rssi} dBm" if d.rssi is not None else "n/a"
            tags = []
            if d.is_ftms_or_domyos:
                tags.append("FTMS/Domyos")
            if d.is_hr_service:
                tags.append("HRS 0x180D")
            if d.is_venu4_match:
                tags.append("★ Garmin Venu")
            if d.connected:
                tags.append("Connected")
            tag_str = f" [{', '.join(tags)}]" if tags else ""
            label = f"{d.name:<28} ({d.address})  RSSI: {rssi_str:<8}{tag_str}"
            items.append((d.path, d.name, label))
        s.modal_items = items
        if s.modal_cursor >= len(items):
            s.modal_cursor = max(0, len(items) - 1)

    def confirm_modal_selection(self):
        s = self.state
        if not s.active_modal or not s.modal_items:
            s.active_modal = None
            return
        chosen_path, chosen_name, _ = s.modal_items[s.modal_cursor]
        if s.active_modal == "rower":
            s.preferred_rower_query = chosen_name
            self._save_config()
            self.ble.connect_rower(chosen_path)
        elif s.active_modal == "hr":
            s.preferred_hr_query = chosen_name
            s.use_rower_hr_only = False
            self._save_config()
            self.ble.connect_hr(chosen_path)
        s.active_modal = None

    # -----------------------------------------------------------------------
    # Periodic Timers (250ms UI/Poll + 1000ms Session & FIT Recorder)
    # -----------------------------------------------------------------------
    def _on_250ms_tick(self) -> bool:
        s = self.state
        tel = s.telemetry

        if not s.simulation_mode:
            self.ble.poll_proprietary_console()

        if s.simulation_mode:
            self._sim_phase += 0.25
            if s.row_state == "ROWING":
                s.current_level = s.target_level
                sim_spm = int(round(24 + 2.0 * math.sin(self._sim_phase * 0.3)))
                sim_pwr = estimate_rowing_power_watts(
                    None, sim_spm, s.current_level, s.max_level
                )
                sim_split = split_from_power_watts(sim_pwr) or 145.0
                sim_split_int = int(round(sim_split))
                sim_dist = int(round(s.session_distance_m))
                sim_strokes = int(round(s.session_strokes))
                sim_kcal = int(round(s.session_calories_kcal))
                sim_el = int(round(s.session_timer_s))
                s.hr_bpm = int(
                    round(
                        108
                        + (s.current_level * 2.2)
                        + 3.0 * math.sin(self._sim_phase * 0.4)
                    )
                )
                s.hr_rr_ms = int(round(60000.0 / max(50, s.hr_bpm)))
                # Build a simulated raw FTMS 0x2AD1 Rower Data packet
                flags = (
                    (1 << 2)
                    | (1 << 3)
                    | (1 << 5)
                    | (1 << 7)
                    | (1 << 8)
                    | (1 << 9)
                    | (1 << 11)
                )
                pkt = (
                    struct.pack("<HBH", flags, sim_spm * 2, min(65534, sim_strokes))
                    + bytes(
                        [
                            sim_dist & 0xFF,
                            (sim_dist >> 8) & 0xFF,
                            (sim_dist >> 16) & 0xFF,
                        ]
                    )
                    + struct.pack(
                        "<HhhHHBBH",
                        sim_split_int,
                        sim_pwr,
                        s.current_level,
                        min(65534, sim_kcal),
                        min(65534, sim_kcal * 4),
                        min(254, max(1, sim_kcal // 10)),
                        min(254, s.hr_bpm or 120),
                        min(65534, sim_el),
                    )
                )
                parse_ftms_rower_data(pkt, tel)
            else:
                tel.stroke_rate_spm = 0.0
                tel.inst_speed_mps = 0.0
                tel.inst_pace_500m_s = None
                s.hr_bpm = int(round(70 + 1.5 * math.sin(self._sim_phase * 0.3)))

        if s.active_modal:
            self._rebuild_modal_items()

        self._render_dashboard()
        return True

    def _on_1000ms_tick(self) -> bool:
        s = self.state
        tel = s.telemetry
        self._tick_count += 1

        if not s.simulation_mode and self._tick_count % 2 == 0:
            self.ble.refresh_device_registry()
        if not s.simulation_mode and self._tick_count % 4 == 0:
            self.ble.send_target_resistance(s.target_level)

        # Auto-start session if user starts pulling strokes while IDLE
        if (
            s.row_state == "IDLE"
            and not s.simulation_mode
            and (tel.stroke_rate_spm >= 4.0 or tel.inst_speed_mps >= 0.5)
        ):
            self.start_or_resume_row()

        if s.row_state == "ROWING":
            now = time.time()
            s.session_elapsed_s = max(0.0, now - s.session_start_ts)
            s.session_timer_s += 1.0

            # 1. Stroke Rate & Stroke Count
            s.current_spm = max(0, int(round(tel.stroke_rate_spm)))
            s.max_spm = max(s.max_spm, s.current_spm)
            s.stroke_cycle_s = (60.0 / s.current_spm) if s.current_spm > 0 else 0.0

            prev_strokes = s.session_strokes
            native_stroke_delta = 0.0
            if tel.native_stroke_count is not None and tel.native_stroke_count > 0:
                if (
                    s._last_native_strokes is not None
                    and tel.native_stroke_count > s._last_native_strokes
                ):
                    native_stroke_delta = float(
                        tel.native_stroke_count - s._last_native_strokes
                    )
                s._last_native_strokes = tel.native_stroke_count

            if native_stroke_delta > 0.0:
                s.session_strokes += native_stroke_delta
            elif s.current_spm > 0:
                s.session_strokes += s.current_spm / 60.0

            # 2. Power, Split (/500m) & Boat Speed
            if tel.inst_power_watts is not None and tel.inst_power_watts > 0:
                s.current_power_watts = tel.inst_power_watts
            else:
                s.current_power_watts = estimate_rowing_power_watts(
                    tel.inst_pace_500m_s,
                    tel.stroke_rate_spm,
                    s.current_level,
                    s.max_level,
                )
            s.max_power_watts = max(s.max_power_watts, s.current_power_watts)
            s.recent_powers.append(s.current_power_watts)
            if len(s.recent_powers) > 30:
                s.recent_powers.pop(0)

            if tel.inst_pace_500m_s is not None and 50.0 <= tel.inst_pace_500m_s <= 450.0:
                s.current_split_500m_s = tel.inst_pace_500m_s
                spd_mps = 500.0 / tel.inst_pace_500m_s
            else:
                s.current_split_500m_s = split_from_power_watts(s.current_power_watts)
                spd_mps = (
                    500.0 / s.current_split_500m_s
                    if s.current_split_500m_s
                    else 0.0
                )

            if s.current_split_500m_s and s.current_split_500m_s >= 50.0:
                if (
                    s.best_split_500m_s is None
                    or s.current_split_500m_s < s.best_split_500m_s
                ):
                    s.best_split_500m_s = s.current_split_500m_s

            # 3. Distance integration
            dist_delta_m = spd_mps * 1.0
            if tel.native_distance_m is not None:
                if (
                    s._last_native_dist_m is not None
                    and tel.native_distance_m >= s._last_native_dist_m
                ):
                    native_delta = float(tel.native_distance_m - s._last_native_dist_m)
                    if 0.0 < native_delta < 25.0:
                        dist_delta_m = native_delta
                s._last_native_dist_m = tel.native_distance_m
            s.session_distance_m += dist_delta_m

            # 4. Work (J), Distance Per Stroke (DPS) & Work Per Stroke
            s.session_work_joules += float(s.current_power_watts) * 1.0
            if s.current_spm > 0 and spd_mps > 0:
                s.distance_per_stroke_m = spd_mps * (60.0 / s.current_spm)
                s.work_per_stroke_j = float(s.current_power_watts) * (
                    60.0 / s.current_spm
                )
            elif s.session_strokes >= 1.0:
                s.distance_per_stroke_m = s.session_distance_m / s.session_strokes
                s.work_per_stroke_j = s.session_work_joules / s.session_strokes

            # 5. Heart Rate (Garmin Venu 4 - 45mm first, fallback to console HR)
            active_hr = s.hr_bpm if s.hr_bpm is not None else tel.rower_hr_bpm

            # 6. Calories (always use 188 cm / 85 kg + HR + mechanical work formula)
            s.session_calories_kcal += estimate_rowing_kcal_per_second(
                s.current_power_watts,
                tel.stroke_rate_spm,
                s.user_weight_kg,
                active_hr,
                s.user_height_cm,
            )

            # 7. Append 1 Hz FIT Record Sample
            s.samples.append(
                WalkRecordSample(
                    unix_timestamp=now,
                    elapsed_s=s.session_timer_s,
                    speed_kmh=round(spd_mps * 3.6, 3),
                    distance_m=s.session_distance_m,
                    incline_pct=0.0,
                    altitude_m=100.0,
                    heart_rate_bpm=active_hr,
                    cadence_spm=s.current_spm if s.current_spm > 0 else None,
                    power_watts=s.current_power_watts,
                    resistance_level=s.current_level,
                    calories_kcal=int(round(s.session_calories_kcal)),
                    steps_total=int(round(s.session_strokes)),
                )
            )

        return True

    # -----------------------------------------------------------------------
    # Terminal Input & Global Mouse Wheel (evdev)
    # -----------------------------------------------------------------------
    def _attach_global_mouse_wheel(self):
        for ev_path in sorted(glob.glob("/dev/input/event*")):
            try:
                fd = os.open(ev_path, os.O_RDONLY | os.O_NONBLOCK)
                name_buf = fcntl.ioctl(fd, 0x80FF4506, b"\x00" * 256)
                dev_name = name_buf.split(b"\x00", 1)[0].decode(
                    "utf-8", errors="ignore"
                )
                if any(
                    k in dev_name.lower()
                    for k in ("mouse", "logitech", "razer", "trackball", "touchpad", "pixart")
                ):
                    self._evdev_fds.append(fd)
                    GLib.io_add_watch(fd, GLib.IO_IN, self._on_evdev_event)
                    self.state.global_mouse_attached = True
                else:
                    os.close(fd)
            except Exception:
                pass

    def _on_evdev_event(self, fd: int, _condition) -> bool:
        try:
            while True:
                buf = os.read(fd, EVDEV_EVENT_STRUCT.size)
                if len(buf) < EVDEV_EVENT_STRUCT.size:
                    break
                _sec, _usec, ev_type, ev_code, ev_val = EVDEV_EVENT_STRUCT.unpack(buf)
                if ev_type == EV_REL and ev_code == REL_WHEEL and ev_val != 0:
                    if self.state.active_modal:
                        self.state.modal_cursor = max(
                            0,
                            min(
                                max(0, len(self.state.modal_items) - 1),
                                self.state.modal_cursor - (1 if ev_val > 0 else -1),
                            ),
                        )
                    else:
                        self.adjust_resistance(
                            1 if ev_val > 0 else -1, source="MouseWheel"
                        )
        except BlockingIOError:
            pass
        except Exception:
            return False
        return True

    def _on_stdin_ready(self, fd: int, _condition) -> bool:
        try:
            chunk = os.read(fd, 64).decode("utf-8", errors="ignore")
        except Exception:
            return True
        if not chunk:
            return True
        self._rxbuf += chunk

        while True:
            m = SGR_MOUSE_RE.search(self._rxbuf)
            if not m:
                break
            btn = int(m.group(1))
            self._rxbuf = self._rxbuf[: m.start()] + self._rxbuf[m.end() :]
            if btn == 64:
                self.adjust_resistance(1, source="TermWheel")
            elif btn == 65:
                self.adjust_resistance(-1, source="TermWheel")

        while self._rxbuf:
            if self._rxbuf.startswith("\x1b"):
                if len(self._rxbuf) == 1:
                    if self.state.active_modal:
                        self.state.active_modal = None
                    self._rxbuf = ""
                    break
                if self._rxbuf.startswith("\x1b[A"):
                    self._rxbuf = self._rxbuf[3:]
                    if self.state.active_modal:
                        self.state.modal_cursor = max(0, self.state.modal_cursor - 1)
                    else:
                        self.adjust_resistance(1, source="UpArrow")
                    continue
                if self._rxbuf.startswith("\x1b[B"):
                    self._rxbuf = self._rxbuf[3:]
                    if self.state.active_modal:
                        self.state.modal_cursor = min(
                            max(0, len(self.state.modal_items) - 1),
                            self.state.modal_cursor + 1,
                        )
                    else:
                        self.adjust_resistance(-1, source="DownArrow")
                    continue
                self._rxbuf = self._rxbuf[1:]
                continue

            ch = self._rxbuf[0]
            self._rxbuf = self._rxbuf[1:]

            if self.state.active_modal:
                if ch in ("\r", "\n", " "):
                    self.confirm_modal_selection()
                elif ch in ("q", "Q", "\x1b"):
                    self.state.active_modal = None
                elif ch.isdigit() and "1" <= ch <= "9":
                    idx = int(ch) - 1
                    if idx < len(self.state.modal_items):
                        self.state.modal_cursor = idx
                        self.confirm_modal_selection()
                continue

            if ch in ("q", "Q", "\x03"):
                self.mainloop.quit()
                return False
            elif ch in (" ", "w", "W"):
                if self.state.row_state == "ROWING":
                    self.pause_row()
                else:
                    self.start_or_resume_row()
            elif ch in ("p", "P"):
                self.pause_row()
            elif ch in ("x", "X", "f", "F"):
                self.stop_and_finish_row()
            elif ch in ("+", "=", "k", "K"):
                self.adjust_resistance(1, source="Key")
            elif ch in ("-", "_", "j", "J"):
                self.adjust_resistance(-1, source="Key")
            elif ch in ("1", "2", "3", "4", "5", "6", "7", "8", "9"):
                self.set_resistance(int(ch), source="Preset")
            elif ch == "0":
                self.set_resistance(10, source="Preset")
            elif ch in ("r", "R", "t", "T"):
                self.open_device_modal("rower")
            elif ch in ("h", "H"):
                self.open_device_modal("hr")
            elif ch in ("g", "G"):
                self.trigger_garmin_upload()
            elif ch in ("l", "L"):
                self._run_inline_garmin_login()
            elif ch in ("s", "S"):
                self.state.simulation_mode = not self.state.simulation_mode
                if self.state.simulation_mode:
                    self.state.rower_name = "DOMYOS-ROWER-900-SIM"
                    self.state.rower_status = "Simulation Mode (Domyos Rower 900)"
                    self.state.hr_name = "Venu 4 - 45mm (Sim)"
                    self.state.hr_status = "Simulated HR Broadcast (134 bpm)"
                    self.state.last_event = "Switched to Simulation Mode"
                else:
                    self.state.rower_status = "Scanning for Domyos Rower 900 / FTMS..."
                    self.state.hr_status = "Scanning for Garmin Venu 4 / BLE HR..."
                    self.ble.start_scanning()
                    self.state.last_event = "Switched to Live BLE Hardware Mode"

        return True

    def _run_inline_garmin_login(self):
        self._restore_terminal()
        try:
            interactive_cli_login(self.garmin_client.token_dir)
            self.garmin_client._load_tokens()
            self.garmin_client.resolve_garmin_watch_profile(
                self.state.preferred_hr_query
            )
            self.state.garmin_status = self.garmin_client.get_status_label()
        finally:
            self._setup_raw_terminal()

    # -----------------------------------------------------------------------
    # Terminal Dashboard Renderer (Strict <= 79-col x 23-row TUI)
    # -----------------------------------------------------------------------
    def _render_dashboard(self):
        s = self.state
        tel = s.telemetry
        sep_eq = "=" * 79
        sep_dash = "-" * 79

        if s.active_modal:
            title = (
                "SELECT DOMYOS / FTMS ROWER (Up/Down or 1-9, Enter, Esc/q)"
                if s.active_modal == "rower"
                else "SELECT HEART RATE MONITOR — GARMIN VENU 4 (Up/Down or 1-9, Enter, Esc/q)"
            )
            lines = [
                "\033[H\033[J" + sep_eq,
                f"  >>> {title} <<<"[:79],
                sep_eq,
            ]
            if not s.modal_items:
                lines.append("  (Scanning for BLE devices... make sure device is awake)")
            else:
                for idx, (_path, _name, label) in enumerate(s.modal_items[:15]):
                    prefix = "  -> " if idx == s.modal_cursor else "     "
                    lines.append(f"{prefix}[{idx + 1}] {label}"[:79])
            lines.append(sep_eq)
            sys.stdout.write("\n".join(lines))
            sys.stdout.flush()
            return

        avg_spd_mps = (
            s.session_distance_m / s.session_timer_s
            if s.session_timer_s > 0
            else 0.0
        )
        avg_split_500m = 500.0 / avg_spd_mps if avg_spd_mps > 0.2 else None
        avg_spm = (
            (s.session_strokes / (s.session_timer_s / 60.0))
            if s.session_timer_s > 0
            else 0.0
        )
        avg_pwr = (
            int(round(s.session_work_joules / s.session_timer_s))
            if s.session_timer_s > 0
            else 0
        )
        pwr_30s = (
            int(round(sum(s.recent_powers) / len(s.recent_powers)))
            if s.recent_powers
            else 0
        )
        w_per_kg = s.current_power_watts / max(40.0, s.user_weight_kg)
        kcal_per_hr = int(
            round(
                estimate_rowing_kcal_per_second(
                    s.current_power_watts,
                    tel.stroke_rate_spm,
                    s.user_weight_kg,
                    s.hr_bpm or tel.rower_hr_bpm,
                    s.user_height_cm,
                )
                * 3600.0
            )
        )
        proj_2k_s = (s.current_split_500m_s * 4.0) if s.current_split_500m_s else None
        proj_5k_s = (s.current_split_500m_s * 10.0) if s.current_split_500m_s else None

        filled = int(round((s.target_level / max(1, s.max_level)) * 15))
        res_bar = "[" + ("#" * filled) + ("-" * (15 - filled)) + "]"
        drag_f = estimate_drag_factor(s.target_level, s.max_level)

        rw_rssi = f"{s.rower_rssi} dBm" if s.rower_rssi is not None else "N/A"
        hr_rssi = f"{s.hr_rssi} dBm" if s.hr_rssi is not None else "N/A"
        hr_bat = f" | Bat: {s.hr_battery_pct}%" if s.hr_battery_pct is not None else ""
        active_hr = s.hr_bpm if s.hr_bpm is not None else tel.rower_hr_bpm
        hr_str = f"{active_hr:3d} bpm" if active_hr is not None else "--- bpm"
        rr_str = f" (RR: {s.hr_rr_ms} ms)" if s.hr_rr_ms is not None else ""
        nat_kcal_str = (
            f"{tel.total_energy_kcal} kcal"
            if tel.total_energy_kcal is not None
            else "N/A"
        )
        fields_str = (
            ", ".join(tel.present_fields)
            if tel.present_fields
            else "Waiting for 0x2AD1 / Domyos UART..."
        )
        fit_name = (
            os.path.basename(s.last_fit_path) if s.last_fit_path else "None yet"
        )

        lines = [
            "\033[H\033[J" + sep_eq,
            "  ANYTHING TO GARMIN • Domyos Rower 900 Recorder & FIT Sync [INDOOR ROWING]",
            sep_eq,
            f"  ROWER (0x1826/UART) : {s.rower_status} (RSSI: {rw_rssi})"[:79],
            f"  HEART RATE (0x180D) : {s.hr_status} (RSSI: {hr_rssi}{hr_bat})"[:79],
            f"  GARMIN CONNECT SYNC : {s.garmin_status}"[:79],
            sep_dash,
            f"  ROW SESSION STATE   : [{s.row_state:^8s}]  Timer: {format_duration(s.session_timer_s)}  (Elapsed: {format_duration(s.session_elapsed_s)} | {len(s.samples)} pts)"[:79],
            f"  RESISTANCE (device)  : Level {s.current_level:2d}/{s.max_level:2d} {res_bar} (~{drag_f} Drag)"[:79],
            f"  SPLIT & PACE (/500m): {format_split_500m(s.current_split_500m_s):<12s} | Avg: {format_split_500m(avg_split_500m):<12s} | Best: {format_split_500m(s.best_split_500m_s)}"[:79],
            f"  STROKE RATE & COUNT : {s.current_spm:3d} spm (Avg {avg_spm:4.1f} / Max {s.max_spm:2d}) | Total: {int(round(s.session_strokes)):5d} strokes"[:79],
            f"  STROKE DYNAMICS     : Dist/Stk: {s.distance_per_stroke_m:5.2f} m | Cycle: {s.stroke_cycle_s:4.2f} s | Work: {s.work_per_stroke_j:5.1f} J/stk"[:79],
            f"  DISTANCE & PROJ     : {s.session_distance_m:7.1f} m ({s.session_distance_m / 1000.0:.2f} km) | Est 2k: {format_duration(proj_2k_s)} | 5k: {format_duration(proj_5k_s)}"[:79],
            f"  POWER & TOTAL WORK  : {s.current_power_watts:4d} W ({w_per_kg:4.2f} W/kg) | 30s: {pwr_30s:3d}W | Avg: {avg_pwr:3d}W | {s.session_work_joules / 1000.0:5.1f} kJ"[:79],
            f"  HEART RATE (LIVE)   : {hr_str}{rr_str:<14s} | Zone: {get_hr_zone_label(active_hr)}"[:79],
            f"  CALORIES (188cm/85k): {int(round(s.session_calories_kcal)):5d} kcal   | Rate: {kcal_per_hr:4d} kcal/h | Rower Kcal: {nat_kcal_str}"[:79],
            sep_dash,
            f"  BLE Telemetry       : {tel.protocol_used} | {fields_str}"[:79],
            f"  Raw BLE Packet      : {tel.raw_hex[:53] if tel.raw_hex else 'Waiting for rower frames...'}"[:79],
            sep_dash,
            f"  Last Event          : {s.last_event}"[:79],
            sep_eq,
            "  ROW  : [Space/w] Start/Pause | [x] Finish & Sync FIT | [g] Upload | [q] Quit"[:79],
            "  CTRL : Resistance is read from the rower | [r] Rower | [h] HR Watch"[:79],
        ]
        sys.stdout.write("\n".join(lines))
        sys.stdout.flush()

    def _setup_raw_terminal(self):
        if not sys.stdin.isatty():
            return
        self._stdin_fd = sys.stdin.fileno()
        self._old_term_settings = termios.tcgetattr(self._stdin_fd)
        self._old_term_flags = fcntl.fcntl(self._stdin_fd, fcntl.F_GETFL)
        tty.setcbreak(self._stdin_fd)
        fcntl.fcntl(self._stdin_fd, fcntl.F_SETFL, self._old_term_flags | os.O_NONBLOCK)
        sys.stdout.write("\033[?25l\033[?1000h\033[?1006h\033[H\033[J")
        sys.stdout.flush()

    def _restore_terminal(self):
        if self._stdin_fd is not None and self._old_term_settings is not None:
            try:
                termios.tcsetattr(
                    self._stdin_fd, termios.TCSADRAIN, self._old_term_settings
                )
                if self._old_term_flags is not None:
                    fcntl.fcntl(self._stdin_fd, fcntl.F_SETFL, self._old_term_flags)
            except Exception:
                pass
        sys.stdout.write("\033[?1006l\033[?1000l\033[?25h\n")
        sys.stdout.flush()

    def run(self):
        self._attach_global_mouse_wheel()
        self._setup_raw_terminal()
        if self._stdin_fd is not None:
            GLib.io_add_watch(self._stdin_fd, GLib.IO_IN, self._on_stdin_ready)

        if not self.state.simulation_mode:
            self.ble.start_scanning()

        GLib.timeout_add(250, self._on_250ms_tick)
        GLib.timeout_add(1000, self._on_1000ms_tick)

        def _sig_handler(_sig, _frame):
            self.mainloop.quit()

        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)

        try:
            self.mainloop.run()
        finally:
            self._restore_terminal()
            if (
                self.state.row_state in ("ROWING", "PAUSED")
                and len(self.state.samples) >= 2
            ):
                self.stop_and_finish_row()
            self.ble.stop()
            for fd in self._evdev_fds:
                try:
                    os.close(fd)
                except Exception:
                    pass


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Domyos Rower 900 Controller, BLE HR Hub & Garmin Indoor Rowing FIT Sync"
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Run in simulation mode with synthetic Domyos Rower 900 + Garmin Venu 4 telemetry",
    )
    parser.add_argument(
        "--garmin-login",
        action="store_true",
        help="Authenticate with Garmin Connect and save OAuth tokens",
    )
    parser.add_argument(
        "--rower",
        default="",
        help="Preferred rower BLE name/address substring (default: auto-detect Domyos/FTMS rower)",
    )
    parser.add_argument(
        "--hr",
        default="VENU 4",
        help="Preferred BLE HR watch/strap substring (default: 'VENU 4')",
    )
    parser.add_argument(
        "--weight-kg",
        type=float,
        default=85.0,
        help="User weight in kg for calorie & W/kg calculation (default: 85.0)",
    )
    parser.add_argument(
        "--height-cm",
        type=float,
        default=188.0,
        help="User height in cm for BMR calorie calculation (default: 188.0)",
    )
    parser.add_argument(
        "--max-level",
        type=int,
        default=15,
        help="Maximum motorized resistance level on rower (default: 15 for Domyos Rower 900)",
    )
    parser.add_argument(
        "--protocol",
        choices=("auto", "ftms", "uart", "both"),
        default="auto",
        help="Domyos Rower protocol mode (default: auto)",
    )
    args = parser.parse_args()

    if args.garmin_login:
        return interactive_cli_login()

    app = DomyosRowerApp(
        simulate=args.simulate,
        rower_query=args.rower,
        hr_query=args.hr,
        weight_kg=args.weight_kg,
        height_cm=args.height_cm,
        max_level=args.max_level,
        protocol=args.protocol,
    )
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
