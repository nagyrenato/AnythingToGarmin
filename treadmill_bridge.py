#!/usr/bin/env python3
"""
AnythingToGarmin — FTMS Treadmill Controller, BLE HR Hub & Garmin FIT Sync
==========================================================================
Interactive Linux BlueZ D-Bus terminal application (modeled after DomyosBridge):
  1. Connects to any standard or noname FTMS (0x1826) Treadmill / Walking Pad:
     - Reads ALL FTMS Treadmill Data (0x2ACD) fields: Instant & Avg Speed,
       Pace, Total Distance, Inclination & Ramp Angle, Pos/Neg Elevation Gain,
       Total Energy (kcal), kcal/hr, kcal/min, Treadmill HR, METs, Elapsed &
       Remaining Time, Belt Force (N), Power Output (W), and Step Count.
     - Reads FTMS Features (0x2ACC), Supported Speed Range (0x2AD4),
       Supported Inclination Range (0x2AD5), Training Status (0x2AD3), and
       Fitness Machine Status (0x2ADA).
     - Controls the treadmill via FTMS Control Point (0x2AD9): Start/Resume
       Walk (0x07), Pause (0x08 0x02), Stop (0x08 0x01), Target Speed (0x02),
       and Target Inclination (0x03).
  2. Connects simultaneously to a selectable BLE Heart Rate Monitor (0x180D),
     prioritizing Garmin Venu 4 (or any user-selected BLE HR sensor / watch).
  3. Records 1 Hz walk telemetry, saves a binary Garmin .fit activity file
     locally, and automatically uploads it to Garmin Connect upon completion.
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
from typing import Callable, Dict, List, Optional, Tuple

import dbus
import dbus.exceptions
import dbus.mainloop.glib
from gi.repository import GLib

from fit_encoder import (
    SPORT_RUNNING,
    SPORT_WALKING,
    SUB_SPORT_VIRTUAL_ACTIVITY,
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
TREADMILL_DATA_UUID = "00002acd-0000-1000-8000-00805f9b34fb"
INDOOR_BIKE_DATA_UUID = "00002ad2-0000-1000-8000-00805f9b34fb"
TRAINING_STATUS_UUID = "00002ad3-0000-1000-8000-00805f9b34fb"
SUPPORTED_SPEED_RANGE_UUID = "00002ad4-0000-1000-8000-00805f9b34fb"
SUPPORTED_INCLINE_RANGE_UUID = "00002ad5-0000-1000-8000-00805f9b34fb"
FTMS_CONTROL_POINT_UUID = "00002ad9-0000-1000-8000-00805f9b34fb"
FTMS_STATUS_UUID = "00002ada-0000-1000-8000-00805f9b34fb"

# Running Speed and Cadence (0x1814) — optional secondary cadence/stride source
RSC_SERVICE_UUID = "00001814-0000-1000-8000-00805f9b34fb"
RSC_MEASUREMENT_UUID = "00002a53-0000-1000-8000-00805f9b34fb"

# Standard Bluetooth SIG Heart Rate (0x180D) & Battery (0x180F) UUIDs
HRS_SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"
BODY_SENSOR_LOC_UUID = "00002a38-0000-1000-8000-00805f9b34fb"
BATTERY_SERVICE_UUID = "0000180f-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"

TREADMILL_NAME_HINTS = (
    "FTMS",
    "TREADMILL",
    "WALK",
    "PAD",
    "KINGSMITH",
    "WALKINGPAD",
    "UREVO",
    "SPERAX",
    "FITSHOW",
    "FS-",
    "DOMYOS",
    "DECATHLON",
    "HORIZON",
    "SOLE",
    "SCHWINN",
    "BOWFLEX",
    "NOBLEPRO",
    "YPOO",
    "DEERRUN",
    "GOPLUS",
    "REDLIRO",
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
    "EPOC",
)

CONFIG_PATH = os.path.expanduser("~/.config/anything_to_garmin/config.json")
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
    0x09: "Speed Outside Control Region - Low",
    0x0A: "Speed Outside Control Region - High",
    0x0B: "Cool Down",
    0x0C: "Watt Control",
    0x0D: "Manual Mode (Quick Start)",
    0x0E: "Pre-Workout (Countdown)",
    0x0F: "Post-Workout",
}


# ---------------------------------------------------------------------------
# Decoded FTMS Treadmill Packet & Application State
# ---------------------------------------------------------------------------
@dataclass
class TreadmillTelemetry:
    """All fields decoded from FTMS Treadmill Data (0x2ACD) and companion characteristics."""

    flags_raw: int = 0
    present_fields: List[str] = field(default_factory=list)
    raw_hex: str = "-"

    # Core speed & pace
    inst_speed_kmh: float = 0.0
    avg_speed_kmh: Optional[float] = None
    inst_pace_min_per_km: Optional[float] = None
    avg_pace_min_per_km: Optional[float] = None

    # Distance & elevation
    native_distance_m: Optional[int] = None
    incline_pct: Optional[float] = None
    ramp_angle_deg: Optional[float] = None
    pos_elevation_gain_m: Optional[float] = None
    neg_elevation_gain_m: Optional[float] = None

    # Energy & metabolic
    total_energy_kcal: Optional[int] = None
    energy_per_hr_kcal: Optional[int] = None
    energy_per_min_kcal: Optional[int] = None
    treadmill_hr_bpm: Optional[int] = None
    met: Optional[float] = None

    # Timers & force/power
    native_elapsed_s: Optional[int] = None
    remaining_time_s: Optional[int] = None
    force_on_belt_n: Optional[int] = None
    native_power_watts: Optional[int] = None
    native_steps: Optional[int] = None
    rsc_cadence_spm: Optional[int] = None

    # Capabilities & status read from FTMS
    min_speed_kmh: float = 0.5
    max_speed_kmh: float = 16.0
    speed_step_kmh: float = 0.1
    min_incline_pct: float = 0.0
    max_incline_pct: float = 15.0
    incline_step_pct: float = 0.5
    machine_features: int = 0
    target_features: int = 0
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
    def is_ftms(self) -> bool:
        return FTMS_SERVICE_UUID in self.uuids

    @property
    def is_treadmill_candidate(self) -> bool:
        if self.is_ftms:
            return True
        upper = self.name.upper()
        return any(h in upper for h in TREADMILL_NAME_HINTS)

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
    # Treadmill Connection
    treadmill_status: str = "Scanning for FTMS Treadmill..."
    treadmill_name: str = "Not Connected"
    treadmill_address: str = "-"
    treadmill_rssi: Optional[int] = None
    preferred_treadmill_query: str = ""  # Empty = any FTMS treadmill

    # Heart Rate Connection (Default preference: Garmin Venu 4)
    hr_status: str = "Scanning for Garmin Venu 4 / BLE HR..."
    hr_name: str = "Not Connected"
    hr_address: str = "-"
    hr_rssi: Optional[int] = None
    hr_bpm: Optional[int] = None
    hr_rr_ms: Optional[int] = None
    hr_sensor_location: str = "-"
    hr_battery_pct: Optional[int] = None
    use_treadmill_hr_only: bool = False
    preferred_hr_query: str = "VENU 4"

    # Walk / Workout Session State
    walk_state: str = "IDLE"  # IDLE, WALKING, PAUSED, FINISHED
    sport_mode: str = "WALKING"  # WALKING (sport=11) or RUNNING (sport=1)
    user_weight_kg: float = 85.0
    user_height_cm: float = 188.0
    target_speed_kmh: float = 4.0
    target_incline_pct: float = 0.0

    # Session Accumulated Metrics
    session_start_ts: float = 0.0
    session_elapsed_s: float = 0.0
    session_timer_s: float = 0.0
    session_distance_m: float = 0.0
    session_calories_kcal: float = 0.0
    session_ascent_m: float = 0.0
    session_descent_m: float = 0.0
    session_altitude_m: float = 100.0
    session_steps: float = 0.0
    current_cadence_spm: int = 0
    current_power_watts: int = 0
    samples: List[WalkRecordSample] = field(default_factory=list)

    # Native treadmill delta trackers
    _last_native_dist_m: Optional[int] = None
    _last_native_steps: Optional[int] = None

    # FIT & Garmin Sync State
    last_fit_path: Optional[str] = None
    garmin_status: str = "Checking token..."
    sync_in_progress: bool = False

    # UI Modal Picker State (None, "treadmill", "hr")
    active_modal: Optional[str] = None
    modal_cursor: int = 0
    modal_items: List[Tuple[str, str, str]] = field(default_factory=list)

    # General UI & Sim
    simulation_mode: bool = False
    global_mouse_attached: bool = False
    last_event: str = "Ready — Press [Space]/[w] to Start Walk, [t] Select Treadmill, [h] Select HR Watch"
    telemetry: TreadmillTelemetry = field(default_factory=TreadmillTelemetry)


# ---------------------------------------------------------------------------
# FTMS Treadmill Data (0x2ACD) & BLE Heart Rate (0x2A37) Parsers
# ---------------------------------------------------------------------------
def parse_ftms_treadmill_data(raw: bytes, tel: TreadmillTelemetry) -> None:
    """
    Decodes a Bluetooth SIG FTMS Treadmill Data (0x2ACD) notification packet
    in-place into `tel`, handling all 13 standard bitfields plus optional
    noname FTMS step count extensions safely.
    """
    tel.raw_hex = raw.hex(" ").upper()
    if len(raw) < 2:
        return

    (flags,) = struct.unpack_from("<H", raw, 0)
    tel.flags_raw = flags
    offset = 2
    present: List[str] = []

    # Bit 0: More Data (0 = Instantaneous Speed present, 1 = omitted)
    if (flags & (1 << 0)) == 0 and len(raw) >= offset + 2:
        (raw_spd,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_spd != 0xFFFF:
            tel.inst_speed_kmh = round(raw_spd / 100.0, 2)
            present.append("InstSpeed")

    # Bit 1: Average Speed Present (uint16, 0.01 km/h)
    if (flags & (1 << 1)) != 0 and len(raw) >= offset + 2:
        (raw_avg,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_avg != 0xFFFF:
            tel.avg_speed_kmh = round(raw_avg / 100.0, 2)
            present.append("AvgSpeed")

    # Bit 2: Total Distance Present (uint24, 1 m)
    if (flags & (1 << 2)) != 0 and len(raw) >= offset + 3:
        raw_dist = raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
        offset += 3
        if raw_dist != 0xFFFFFF:
            tel.native_distance_m = raw_dist
            present.append("Distance")

    # Bit 3: Inclination (sint16, 0.1 %) and Ramp Angle Setting (sint16, 0.1 deg)
    if (flags & (1 << 3)) != 0 and len(raw) >= offset + 4:
        raw_inc, raw_ramp = struct.unpack_from("<hh", raw, offset)
        offset += 4
        if raw_inc != 0x7FFF:
            tel.incline_pct = round(raw_inc / 10.0, 1)
            present.append("Incline")
        if raw_ramp != 0x7FFF:
            tel.ramp_angle_deg = round(raw_ramp / 10.0, 1)
            present.append("RampAngle")

    # Bit 4: Positive & Negative Elevation Gain (uint16, 0.1 m each)
    if (flags & (1 << 4)) != 0 and len(raw) >= offset + 4:
        raw_pos, raw_neg = struct.unpack_from("<HH", raw, offset)
        offset += 4
        if raw_pos != 0xFFFF:
            tel.pos_elevation_gain_m = round(raw_pos / 10.0, 1)
            present.append("+Elev")
        if raw_neg != 0xFFFF:
            tel.neg_elevation_gain_m = round(raw_neg / 10.0, 1)
            present.append("-Elev")

    # Bit 5: Instantaneous Pace (uint8, 0.1 km/min)
    if (flags & (1 << 5)) != 0 and len(raw) >= offset + 1:
        raw_pace = raw[offset]
        offset += 1
        if raw_pace not in (0, 0xFF):
            # Convert 0.1 km/min to min/km
            km_per_min = raw_pace / 10.0
            tel.inst_pace_min_per_km = round(1.0 / km_per_min, 2) if km_per_min > 0 else None
            present.append("InstPace")

    # Bit 6: Average Pace (uint8, 0.1 km/min)
    if (flags & (1 << 6)) != 0 and len(raw) >= offset + 1:
        raw_avg_pace = raw[offset]
        offset += 1
        if raw_avg_pace not in (0, 0xFF):
            km_per_min = raw_avg_pace / 10.0
            tel.avg_pace_min_per_km = round(1.0 / km_per_min, 2) if km_per_min > 0 else None
            present.append("AvgPace")

    # Bit 7: Expended Energy (Total uint16, Per Hour uint16, Per Min uint8)
    if (flags & (1 << 7)) != 0 and len(raw) >= offset + 5:
        raw_tot_e, raw_hr_e, raw_min_e = struct.unpack_from("<HHB", raw, offset)
        offset += 5
        if raw_tot_e != 0xFFFF:
            tel.total_energy_kcal = raw_tot_e
            present.append("Energy")
        if raw_hr_e != 0xFFFF:
            tel.energy_per_hr_kcal = raw_hr_e
        if raw_min_e != 0xFF:
            tel.energy_per_min_kcal = raw_min_e

    # Bit 8: Heart Rate (uint8, bpm)
    if (flags & (1 << 8)) != 0 and len(raw) >= offset + 1:
        raw_hr = raw[offset]
        offset += 1
        if raw_hr not in (0, 0xFF):
            tel.treadmill_hr_bpm = raw_hr
            present.append("HR")

    # Bit 9: Metabolic Equivalent (uint8, 0.1 MET)
    if (flags & (1 << 9)) != 0 and len(raw) >= offset + 1:
        raw_met = raw[offset]
        offset += 1
        if raw_met != 0xFF:
            tel.met = round(raw_met / 10.0, 1)
            present.append("MET")

    # Bit 10: Elapsed Time (uint16, 1 s)
    if (flags & (1 << 10)) != 0 and len(raw) >= offset + 2:
        (raw_el,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_el != 0xFFFF:
            tel.native_elapsed_s = raw_el
            present.append("Elapsed")

    # Bit 11: Remaining Time (uint16, 1 s)
    if (flags & (1 << 11)) != 0 and len(raw) >= offset + 2:
        (raw_rem,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_rem != 0xFFFF:
            tel.remaining_time_s = raw_rem
            present.append("Remaining")

    # Bit 12: Force on Belt (sint16, 1 N) & Power Output (sint16, 1 W)
    if (flags & (1 << 12)) != 0 and len(raw) >= offset + 4:
        raw_force, raw_pwr = struct.unpack_from("<hh", raw, offset)
        offset += 4
        if raw_force != 0x7FFF:
            tel.force_on_belt_n = raw_force
            present.append("BeltForce")
        if raw_pwr != 0x7FFF:
            tel.native_power_watts = raw_pwr
            present.append("Power")

    # Noname FTMS Treadmill Step Count extension (Bit 13 or trailing uint16/uint24)
    remaining_bytes = len(raw) - offset
    if remaining_bytes >= 2 and (flags & (1 << 13)) != 0:
        if remaining_bytes == 3:
            raw_steps = raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
        else:
            (raw_steps,) = struct.unpack_from("<H", raw, offset)
        if 0 < raw_steps < 0xFFFF:
            tel.native_steps = raw_steps
            present.append("Steps")

    tel.present_fields = present


def parse_hr_measurement(raw: bytes) -> Tuple[Optional[int], Optional[int]]:
    """
    Parses BLE Heart Rate Measurement (0x2A37).
    Returns (heart_rate_bpm, latest_rr_interval_ms).
    """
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

    # Skip Energy Expended if Bit 3 set
    if (flags & 0x08) != 0 and len(raw) >= offset + 2:
        offset += 2

    rr_ms: Optional[int] = None
    if (flags & 0x10) != 0 and len(raw) >= offset + 2:
        (raw_rr,) = struct.unpack_from("<H", raw, offset)
        rr_ms = int(round((raw_rr / 1024.0) * 1000.0))

    if hr_bpm <= 0 or hr_bpm >= 255:
        return None, rr_ms
    return hr_bpm, rr_ms


def estimate_step_length_m(speed_kmh: float, height_cm: float = 188.0) -> float:
    """
    Estimates biomechanical step length (meters/step) from height_cm and speed_kmh,
    calibrated to match Garmin Venu 4 walking step length (~0.814m at 4.2 km/h,
    ~0.873m at 6.2 km/h for 188 cm height).
    """
    h_m = max(1.40, min(2.20, height_cm / 100.0))
    clamped_spd = max(1.5, min(9.0, speed_kmh))
    return h_m * (0.37 + 0.015 * clamped_spd)


def estimate_walking_cadence_spm(
    speed_kmh: float, height_cm: float = 188.0
) -> int:
    """Estimates realistic walking/jogging cadence (steps/min) from speed & height."""
    if speed_kmh < 0.5:
        return 0
    step_len_m = estimate_step_length_m(speed_kmh, height_cm)
    meters_per_min = (speed_kmh * 1000.0) / 60.0
    spm = meters_per_min / step_len_m
    return max(20, min(220, int(round(spm))))


def estimate_treadmill_watts(
    speed_kmh: float, incline_pct: float, weight_kg: float = 75.0
) -> int:
    """Estimates mechanical + metabolic walking power on a treadmill."""
    if speed_kmh < 0.3:
        return 0
    v_mps = speed_kmh / 3.6
    grade = max(-0.10, incline_pct / 100.0)
    # Horizontal + vertical work rate
    horiz_watts = weight_kg * v_mps * 0.85
    vert_watts = weight_kg * 9.81 * v_mps * max(0.0, grade)
    return max(0, min(1500, int(round(horiz_watts + vert_watts))))


def estimate_kcal_per_second(
    speed_kmh: float,
    incline_pct: float,
    weight_kg: float = 85.0,
    hr_bpm: Optional[int] = None,
    height_cm: float = 188.0,
) -> float:
    """
    Calculates gross energy expenditure (kcal/s) combining:
      1. Mifflin-St Jeor resting metabolic baseline from weight_kg & height_cm
      2. ACSM net walking/running oxygen uptake (speed + incline + weight)
      3. Heart-rate intensity modulation from the selected BLE HR watch (e.g. Venu 4)
    Never uses the treadmill's built-in calorie counter.
    """
    if speed_kmh < 0.3:
        return 0.0

    # 1. Resting BMR baseline (Mifflin-St Jeor: kcal/day -> kcal/min)
    bmr_kcal_per_day = (10.0 * weight_kg) + (6.25 * height_cm) - 170.0
    resting_kcal_per_min = max(0.8, bmr_kcal_per_day / 1440.0)

    # 2. ACSM Net Walking / Running VO2 above rest (mL/kg/min -> kcal/min)
    v_m_per_min = (speed_kmh * 1000.0) / 60.0
    grade = max(0.0, incline_pct / 100.0)
    if speed_kmh <= 6.5:
        net_vo2 = (0.1 * v_m_per_min) + (1.8 * v_m_per_min * grade)
    else:
        net_vo2 = (0.2 * v_m_per_min) + (0.9 * v_m_per_min * grade)
    net_acsm_kcal_per_min = (net_vo2 * weight_kg) / 200.0

    # 3. Heart-rate modulation across all valid heart rates (50..220 bpm)
    if hr_bpm is not None and 50 <= hr_bpm <= 220:
        # Expected steady-state HR for this speed/grade (~88 bpm at 4.2 km/h flat)
        expected_hr = 62.0 + (speed_kmh * 6.2) + (grade * 100.0 * 2.5)
        hr_ratio = max(0.75, min(1.45, hr_bpm / max(60.0, expected_hr)))
        # Blend 70% mechanical ACSM net work + 30% HR-scaled effort
        net_kcal_per_min = net_acsm_kcal_per_min * (0.70 + 0.30 * hr_ratio)
    else:
        net_kcal_per_min = net_acsm_kcal_per_min

    total_kcal_per_min = resting_kcal_per_min + net_kcal_per_min
    return max(0.0, total_kcal_per_min / 60.0)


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


def format_pace(speed_kmh: float, native_pace: Optional[float] = None) -> str:
    if native_pace is not None and 1.0 <= native_pace <= 60.0:
        mins = int(native_pace)
        secs = int(round((native_pace - mins) * 60))
        return f"{mins:d}:{secs:02d} /km"
    if speed_kmh < 0.3:
        return "--:-- /km"
    pace_min = 60.0 / speed_kmh
    mins = int(pace_min)
    secs = int(round((pace_min - mins) * 60))
    if secs == 60:
        mins += 1
        secs = 0
    return f"{mins:d}:{secs:02d} /km"


# ---------------------------------------------------------------------------
# Dual BLE Central Manager (FTMS Treadmill + BLE Heart Rate Monitor)
# ---------------------------------------------------------------------------
class DualBleCentralManager:
    """
    Manages BlueZ BLE discovery and simultaneous connections to:
      1. FTMS Treadmill (0x1826)
      2. BLE Heart Rate Monitor (0x180D, e.g. Garmin Venu 4)
    """

    def __init__(self, bus: dbus.Bus, adapter_path: str, state: AppState):
        self.bus = bus
        self.adapter_path = adapter_path
        self.state = state
        self.adapter = dbus.Interface(
            bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), ADAPTER_IFACE
        )
        self.obj_manager = dbus.Interface(
            bus.get_object(BLUEZ_SERVICE_NAME, "/"), DBUS_OM_IFACE
        )

        # Registry of all discovered BLE devices by D-Bus path
        self.devices: Dict[str, DiscoveredBleDevice] = {}

        # Active Treadmill connection state
        self.treadmill_path: Optional[str] = None
        self.treadmill_connecting: bool = False
        self.treadmill_gatt_ready: bool = False
        self.ftms_cp_path: Optional[str] = None
        self._cp_tx_queue: List[bytes] = []
        self._cp_tx_busy: bool = False
        self._control_granted: bool = False

        # Active HR connection state
        self.hr_path: Optional[str] = None
        self.hr_connecting: bool = False
        self.hr_gatt_ready: bool = False

        # Characteristic path -> UUID lookup
        self._uuid_by_char_path: Dict[str, str] = {}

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
        for dev_path in (self.treadmill_path, self.hr_path):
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
        """Scans BlueZ ObjectManager for all known/discovered BLE devices."""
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
        addr = str(props.get("Address") or path.split("/")[-1].replace("dev_", "").replace("_", ":"))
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
        # 1. Auto-connect Treadmill if not connected
        if not self.treadmill_path and not self.treadmill_connecting:
            pref_tm = self.state.preferred_treadmill_query.strip().upper()
            best_tm: Optional[DiscoveredBleDevice] = None
            for dev in self.devices.values():
                if dev.path == self.hr_path:
                    continue
                if pref_tm:
                    if pref_tm in dev.name.upper() or pref_tm == dev.address.upper():
                        best_tm = dev
                        break
                elif dev.is_ftms or dev.is_treadmill_candidate:
                    best_tm = dev
                    if dev.is_ftms:
                        break
            if best_tm:
                self.connect_treadmill(best_tm.path)

        # 2. Auto-connect Heart Rate Monitor (Garmin Venu 4 or HRS 0x180D)
        if (
            not self.state.use_treadmill_hr_only
            and not self.hr_path
            and not self.hr_connecting
        ):
            pref_hr = self.state.preferred_hr_query.strip().upper()
            best_hr: Optional[DiscoveredBleDevice] = None
            # Pass 1: exact match on preferred query (e.g. "VENU 4")
            if pref_hr:
                for dev in self.devices.values():
                    if dev.path == self.treadmill_path:
                        continue
                    if pref_hr in dev.name.upper() or pref_hr == dev.address.upper():
                        best_hr = dev
                        break
            # Pass 2: any Venu / Garmin HR device or standard 0x180D Heart Rate Service
            if not best_hr:
                for dev in self.devices.values():
                    if dev.path == self.treadmill_path:
                        continue
                    if dev.is_venu4_match or dev.is_hr_service:
                        best_hr = dev
                        break
            if best_hr:
                self.connect_hr(best_hr.path)

    # -----------------------------------------------------------------------
    # Explicit Device Selection & Connection
    # -----------------------------------------------------------------------
    def connect_treadmill(self, device_path: str):
        if self.treadmill_path and self.treadmill_path != device_path:
            try:
                old_dev = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, self.treadmill_path),
                    DEVICE_IFACE,
                )
                old_dev.Disconnect()
            except Exception:
                pass
        self.treadmill_path = device_path
        self.treadmill_connecting = True
        self.treadmill_gatt_ready = False
        self.ftms_cp_path = None
        self._control_granted = False

        info = self.devices.get(device_path)
        self.state.treadmill_name = info.name if info else device_path.split("/")[-1]
        self.state.treadmill_address = info.address if info else "-"
        self.state.treadmill_rssi = info.rssi if info else None
        self.state.treadmill_status = f"Connecting to {self.state.treadmill_name}..."
        self.state.last_event = f"Connecting to Treadmill: {self.state.treadmill_name}"
        GLib.idle_add(self._do_connect_treadmill, device_path)

    def _do_connect_treadmill(self, path: str) -> bool:
        try:
            dev = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, path), DEVICE_IFACE
            )
            dev.Connect(
                reply_handler=self._on_treadmill_connected,
                error_handler=self._on_treadmill_connect_error,
            )
        except Exception as exc:
            self._on_treadmill_connect_error(exc)
        return False

    def _on_treadmill_connected(self):
        self.treadmill_connecting = False
        self.state.treadmill_status = "Connected (Resolving FTMS GATT...)"
        try:
            props = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.treadmill_path, introspect=False),
                DBUS_PROP_IFACE,
            )
            if bool(props.Get(DEVICE_IFACE, "ServicesResolved")):
                self._setup_treadmill_gatt()
        except Exception:
            pass

    def _on_treadmill_connect_error(self, error):
        self.treadmill_connecting = False
        err_str = str(error)
        self.state.treadmill_status = f"Retry scan ({err_str[:36]})"
        self.treadmill_path = None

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
        self.state.use_treadmill_hr_only = False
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
        self.state.hr_status = "Connected (Resolving HR 0x180D...)"
        try:
            props = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.hr_path, introspect=False),
                DBUS_PROP_IFACE,
            )
            if bool(props.Get(DEVICE_IFACE, "ServicesResolved")):
                self._setup_hr_gatt()
        except Exception:
            pass

    def _on_hr_connect_error(self, error):
        self.hr_connecting = False
        err_str = str(error)
        self.state.hr_status = f"Waiting for HR broadcast ({err_str[:30]})"
        self.hr_path = None

    # -----------------------------------------------------------------------
    # GATT Characteristic Discovery & Subscription
    # -----------------------------------------------------------------------
    def _setup_treadmill_gatt(self):
        if not self.treadmill_path or self.treadmill_gatt_ready:
            return
        prefix = self.treadmill_path + "/"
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
                TREADMILL_DATA_UUID,
                INDOOR_BIKE_DATA_UUID,
                FTMS_STATUS_UUID,
                TRAINING_STATUS_UUID,
                RSC_MEASUREMENT_UUID,
            ):
                try:
                    chrc.StartNotify(
                        reply_handler=lambda: None,
                        error_handler=lambda _: None,
                    )
                except Exception:
                    pass

            if uuid in (
                FTMS_FEATURE_UUID,
                SUPPORTED_SPEED_RANGE_UUID,
                SUPPORTED_INCLINE_RANGE_UUID,
                TRAINING_STATUS_UUID,
            ):
                self._read_characteristic(path_str, uuid)

            if uuid == FTMS_CONTROL_POINT_UUID:
                self.ftms_cp_path = path_str
                try:
                    chrc.StartNotify(
                        reply_handler=lambda: None,
                        error_handler=lambda _: None,
                    )
                except Exception:
                    pass
                # Request FTMS Control (0x00) once GATT is ready
                self.queue_cp_command(bytes([0x00]))

        if found_any:
            self.treadmill_gatt_ready = True
            self.state.treadmill_status = "Connected & Ready (FTMS 0x1826)"
            self.state.last_event = f"Treadmill {self.state.treadmill_name} Ready!"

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
                        reply_handler=lambda: None,
                        error_handler=lambda _: None,
                    )
                except Exception:
                    pass
            elif uuid in (BODY_SENSOR_LOC_UUID, BATTERY_LEVEL_UUID):
                self._read_characteristic(path_str, uuid)
                if uuid == BATTERY_LEVEL_UUID:
                    try:
                        chrc.StartNotify(
                            reply_handler=lambda: None,
                            error_handler=lambda _: None,
                        )
                    except Exception:
                        pass

        if found_hr:
            self.hr_gatt_ready = True
            self.state.hr_status = "Connected & Receiving HR (0x180D)"
            self.state.last_event = f"Heart Rate Monitor {self.state.hr_name} Connected!"
        else:
            self.state.hr_status = "Connected (Waiting for Broadcast HR on Watch...)"

    def _read_characteristic(self, char_path: str, uuid: str):
        try:
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, char_path, introspect=False),
                GATT_CHRC_IFACE,
            )
            chrc.ReadValue(
                dbus.Dictionary({}, signature="sv"),
                reply_handler=lambda val: self._on_char_read(uuid, bytes(int(b) for b in val)),
                error_handler=lambda _: None,
            )
        except Exception:
            pass

    def _on_char_read(self, uuid: str, raw: bytes):
        tel = self.state.telemetry
        if uuid == SUPPORTED_SPEED_RANGE_UUID and len(raw) >= 6:
            min_s, max_s, inc_s = struct.unpack_from("<HHH", raw, 0)
            if max_s > 0:
                tel.min_speed_kmh = round(min_s / 100.0, 2)
                tel.max_speed_kmh = round(max_s / 100.0, 2)
                tel.speed_step_kmh = max(0.1, round(inc_s / 100.0, 2))
        elif uuid == SUPPORTED_INCLINE_RANGE_UUID and len(raw) >= 6:
            min_i, max_i, inc_i = struct.unpack_from("<hhH", raw, 0)
            if max_i > min_i:
                tel.min_incline_pct = round(min_i / 10.0, 1)
                tel.max_incline_pct = round(max_i / 10.0, 1)
                tel.incline_step_pct = max(0.5, round(inc_i / 10.0, 1))
        elif uuid == FTMS_FEATURE_UUID and len(raw) >= 8:
            m_feat, t_feat = struct.unpack_from("<II", raw, 0)
            tel.machine_features = m_feat
            tel.target_features = t_feat
        elif uuid == TRAINING_STATUS_UUID and len(raw) >= 2:
            status_code = raw[1]
            tel.training_status = TRAINING_STATUS_STRINGS.get(
                status_code, f"0x{status_code:02X}"
            )
        elif uuid == BODY_SENSOR_LOC_UUID and len(raw) >= 1:
            self.state.hr_sensor_location = BODY_LOCATIONS.get(raw[0], f"Loc {raw[0]}")
        elif uuid == BATTERY_LEVEL_UUID and len(raw) >= 1:
            self.state.hr_battery_pct = int(raw[0])

    # -----------------------------------------------------------------------
    # FTMS Control Point (0x2AD9) Command Queue (Start, Stop, Speed, Incline)
    # -----------------------------------------------------------------------
    def queue_cp_command(self, payload: bytes):
        if self.state.simulation_mode or not self.ftms_cp_path:
            return
        self._cp_tx_queue.append(payload)
        if not self._cp_tx_busy:
            self._cp_tx_busy = True
            GLib.timeout_add(60, self._drain_cp_queue)

    def _drain_cp_queue(self) -> bool:
        if not self._cp_tx_queue or not self.ftms_cp_path:
            self._cp_tx_busy = False
            return False
        payload = self._cp_tx_queue.pop(0)
        try:
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.ftms_cp_path, introspect=False),
                GATT_CHRC_IFACE,
            )
            chrc.WriteValue(
                dbus.Array([dbus.Byte(b) for b in payload], signature="y"),
                dbus.Dictionary({"type": "request"}, signature="sv"),
                reply_handler=lambda: None,
                error_handler=lambda _: None,
            )
        except Exception:
            pass
        if self._cp_tx_queue:
            GLib.timeout_add(280, self._drain_cp_queue)
            return False
        self._cp_tx_busy = False
        return False

    def send_start_or_resume_walk(self):
        """Sends FTMS Request Control (0x00) + Start/Resume (0x07)."""
        self.queue_cp_command(bytes([0x00]))
        self.queue_cp_command(bytes([0x07]))

    def send_pause_walk(self):
        """Sends FTMS Request Control (0x00) + Pause (0x08, 0x02)."""
        self.queue_cp_command(bytes([0x00]))
        self.queue_cp_command(bytes([0x08, 0x02]))

    def send_stop_walk(self):
        """Sends FTMS Request Control (0x00) + Stop (0x08, 0x01)."""
        self.queue_cp_command(bytes([0x00]))
        self.queue_cp_command(bytes([0x08, 0x01]))

    def send_target_speed(self, speed_kmh: float):
        """Sends FTMS Set Target Speed (0x02, uint16 in 0.01 km/h)."""
        tel = self.state.telemetry
        clamped = max(tel.min_speed_kmh, min(tel.max_speed_kmh, speed_kmh))
        self.state.target_speed_kmh = round(clamped, 1)
        raw_spd = max(0, min(65534, int(round(self.state.target_speed_kmh * 100.0))))
        if not self._control_granted:
            self.queue_cp_command(bytes([0x00]))
        self.queue_cp_command(struct.pack("<BH", 0x02, raw_spd))

    def send_target_incline(self, incline_pct: float):
        """Sends FTMS Set Target Inclination (0x03, sint16 in 0.1 %)."""
        tel = self.state.telemetry
        clamped = max(tel.min_incline_pct, min(tel.max_incline_pct, incline_pct))
        self.state.target_incline_pct = round(clamped, 1)
        raw_inc = max(-32767, min(32766, int(round(self.state.target_incline_pct * 10.0))))
        if not self._control_granted:
            self.queue_cp_command(bytes([0x00]))
        self.queue_cp_command(struct.pack("<Bh", 0x03, raw_inc))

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
                self._update_device_entry(path_str, changed)

            # Check Treadmill connection state changes
            if path_str == self.treadmill_path:
                if "RSSI" in changed:
                    self.state.treadmill_rssi = int(changed["RSSI"])
                if "ServicesResolved" in changed and bool(changed["ServicesResolved"]):
                    self._setup_treadmill_gatt()
                if "Connected" in changed and not bool(changed["Connected"]):
                    self.state.treadmill_status = "Disconnected — Re-scanning..."
                    self.treadmill_gatt_ready = False
                    self.treadmill_path = None
                    self.ftms_cp_path = None
                    self._control_granted = False

            # Check HR connection state changes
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

            if uuid == TREADMILL_DATA_UUID:
                parse_ftms_treadmill_data(raw, self.state.telemetry)
                if self.state.use_treadmill_hr_only and self.state.telemetry.treadmill_hr_bpm:
                    self.state.hr_bpm = self.state.telemetry.treadmill_hr_bpm
            elif uuid == INDOOR_BIKE_DATA_UUID and len(raw) >= 4:
                # Fallback if a noname walking pad uses an Indoor Bike FTMS chip (0x2AD2)
                (flags,) = struct.unpack_from("<H", raw, 0)
                if (flags & 0x01) == 0:
                    (raw_spd,) = struct.unpack_from("<H", raw, 2)
                    if raw_spd != 0xFFFF:
                        self.state.telemetry.inst_speed_kmh = round(raw_spd / 100.0, 2)
                        self.state.telemetry.raw_hex = raw.hex(" ").upper()
            elif uuid == HR_MEASUREMENT_UUID:
                bpm, rr_ms = parse_hr_measurement(raw)
                if bpm is not None:
                    self.state.hr_bpm = bpm
                if rr_ms is not None:
                    self.state.hr_rr_ms = rr_ms
            elif uuid == RSC_MEASUREMENT_UUID and len(raw) >= 4:
                # RSC Measurement: byte 0 flags, byte 1..2 speed, byte 3 cadence (spm)
                self.state.telemetry.rsc_cadence_spm = int(raw[3])
            elif uuid == TRAINING_STATUS_UUID and len(raw) >= 2:
                code = raw[1]
                self.state.telemetry.training_status = TRAINING_STATUS_STRINGS.get(
                    code, f"0x{code:02X}"
                )
            elif uuid == FTMS_STATUS_UUID and len(raw) >= 1:
                self._handle_ftms_status(raw)
            elif uuid == FTMS_CONTROL_POINT_UUID and len(raw) >= 3:
                if raw[0] == 0x80:
                    req_op, res_code = raw[1], raw[2]
                    if req_op == 0x00 and res_code == 0x01:
                        self._control_granted = True
                    elif res_code == 0x05:  # Control Not Permitted
                        self._control_granted = False
                        self.queue_cp_command(bytes([0x00]))
            elif uuid == BATTERY_LEVEL_UUID and len(raw) >= 1:
                self.state.hr_battery_pct = int(raw[0])

    def _handle_ftms_status(self, raw: bytes):
        tel = self.state.telemetry
        op = raw[0]
        if op == 0x01:
            tel.machine_status = "Reset"
        elif op == 0x02 and len(raw) >= 2:
            tel.machine_status = "Stopped by User" if raw[1] == 0x01 else "Paused by User"
        elif op == 0x03:
            tel.machine_status = "Stopped by Safety Key!"
        elif op == 0x04:
            tel.machine_status = "Started / Resumed by User"
        elif op == 0x05 and len(raw) >= 3:
            (spd,) = struct.unpack_from("<H", raw, 1)
            tel.machine_status = f"Target Speed -> {spd / 100.0:.1f} km/h"
        elif op == 0x06 and len(raw) >= 3:
            (inc,) = struct.unpack_from("<h", raw, 1)
            tel.machine_status = f"Target Incline -> {inc / 10.0:.1f}%"
        else:
            tel.machine_status = f"Status 0x{op:02X} ({raw.hex()})"


# ---------------------------------------------------------------------------
# Main Interactive Terminal Controller
# ---------------------------------------------------------------------------
class AnythingToGarminApp:
    def __init__(
        self,
        simulate: bool = False,
        treadmill_query: str = "",
        hr_query: str = "VENU 4",
        weight_kg: float = 85.0,
        height_cm: float = 188.0,
        sport_mode: str = "walking",
        activities_dir: str = DEFAULT_ACTIVITIES_DIR,
        token_dir: str = DEFAULT_TOKEN_DIR,
    ):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SystemBus()
        self.adapter_path = self._find_adapter_path()
        self.activities_dir = os.path.abspath(activities_dir)
        self.garmin_client = GarminSyncClient(token_dir=token_dir)

        saved_cfg = self._load_saved_config()
        effective_tm = treadmill_query or saved_cfg.get("preferred_treadmill_query", "")
        effective_hr = hr_query if hr_query != "VENU 4" else saved_cfg.get("preferred_hr_query", "VENU 4")

        self.state = AppState(
            simulation_mode=simulate,
            preferred_treadmill_query=effective_tm,
            preferred_hr_query=effective_hr,
            user_weight_kg=weight_kg,
            user_height_cm=height_cm,
            sport_mode=sport_mode.upper(),
            garmin_status=self.garmin_client.get_status_label(),
        )
        if simulate:
            self._init_simulation_state()

        if self.garmin_client.is_authenticated:
            threading.Thread(
                target=self._resolve_garmin_device_bg, daemon=True
            ).start()

        self._ensure_adapter_powered()
        self.ble = DualBleCentralManager(self.bus, self.adapter_path, self.state)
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
                        "preferred_treadmill_query": self.state.preferred_treadmill_query,
                        "preferred_hr_query": self.state.preferred_hr_query,
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass

    def _init_simulation_state(self):
        s = self.state
        s.treadmill_status = "SIMULATION MODE (Virtual FTMS Treadmill)"
        s.treadmill_name = "Simulated Noname FTMS Treadmill"
        s.treadmill_address = "AA:BB:CC:11:22:33"
        s.treadmill_rssi = -54
        s.hr_status = "SIMULATION MODE (Virtual Garmin Venu 4 - 45mm)"
        s.hr_name = "Garmin Venu 4 - 45mm (Sim)"
        s.hr_address = "DD:EE:FF:44:55:66"
        s.hr_rssi = -48
        s.hr_sensor_location = "Wrist"
        s.hr_battery_pct = 88

    def _resolve_garmin_device_bg(self):
        prof = self.garmin_client.resolve_garmin_watch_profile(
            self.state.preferred_hr_query
        )
        GLib.idle_add(self._on_device_profile_resolved, prof)

    def _on_device_profile_resolved(self, prof) -> bool:
        self.state.garmin_status = self.garmin_client.get_status_label()
        return False

    # -----------------------------------------------------------------------
    # Walk Session Lifecycle (Start, Pause, Stop + FIT Save + Garmin Upload)
    # -----------------------------------------------------------------------
    def start_or_resume_walk(self):
        s = self.state
        now = time.time()
        if s.walk_state in ("IDLE", "FINISHED"):
            s.walk_state = "WALKING"
            s.session_start_ts = now
            s.session_elapsed_s = 0.0
            s.session_timer_s = 0.0
            s.session_distance_m = 0.0
            s.session_calories_kcal = 0.0
            s.session_ascent_m = 0.0
            s.session_descent_m = 0.0
            s.session_altitude_m = 100.0
            s.session_steps = 0.0
            s.samples.clear()
            s._last_native_dist_m = s.telemetry.native_distance_m
            s._last_native_steps = s.telemetry.native_steps
            if s.target_speed_kmh < 1.0:
                s.target_speed_kmh = 4.0
            self.ble.send_start_or_resume_walk()
            self.ble.send_target_speed(s.target_speed_kmh)
            s.last_event = (
                f"WALK STARTED (Target {s.target_speed_kmh:.1f} km/h) — Recording 1 Hz FIT telemetry"
            )
        elif s.walk_state == "PAUSED":
            s.walk_state = "WALKING"
            self.ble.send_start_or_resume_walk()
            s.last_event = "WALK RESUMED"

    def pause_walk(self):
        s = self.state
        if s.walk_state == "WALKING":
            s.walk_state = "PAUSED"
            self.ble.send_pause_walk()
            s.last_event = "WALK PAUSED — Press [Space]/[w] to Resume or [x] to Finish & Sync"

    def stop_and_finish_walk(self):
        s = self.state
        self.ble.send_stop_walk()
        if s.walk_state == "IDLE":
            s.last_event = "Sent FTMS STOP (0x08 0x01) to treadmill."
            return

        s.walk_state = "FINISHED"
        if s.simulation_mode:
            s.telemetry.inst_speed_kmh = 0.0

        end_ts = time.time()
        start_ts = s.session_start_ts if s.session_start_ts > 0 else (end_ts - max(1.0, s.session_timer_s))

        sport_id = SPORT_WALKING if s.sport_mode == "WALKING" else SPORT_RUNNING
        act_name = "Virtual Walk" if s.sport_mode == "WALKING" else "Virtual Run"
        prof = self.garmin_client.resolve_garmin_watch_profile(s.preferred_hr_query)
        summary = WalkSessionSummary(
            start_unix_ts=start_ts,
            end_unix_ts=end_ts,
            total_elapsed_s=max(1.0, end_ts - start_ts),
            total_timer_s=max(1.0, s.session_timer_s),
            total_distance_m=max(0.0, s.session_distance_m),
            total_calories_kcal=max(1, int(round(s.session_calories_kcal))),
            total_ascent_m=s.session_ascent_m,
            total_descent_m=s.session_descent_m,
            total_steps=int(round(s.session_steps)),
            treadmill_name=s.treadmill_name,
            hr_device_name=prof.display_name or s.hr_name,
            activity_name=act_name,
            sport=sport_id,
            sub_sport=SUB_SPORT_VIRTUAL_ACTIVITY,
            garmin_product_id=prof.product_id,
            garmin_serial_number=prof.serial_number,
            garmin_software_version=prof.software_version,
            samples=list(s.samples),
        )

        try:
            fit_path = save_walk_fit_file(summary, self.activities_dir)
            s.last_fit_path = fit_path
            s.last_event = f"Walk Finished! Saved FIT -> {os.path.basename(fit_path)}"
            self.trigger_garmin_upload(fit_path)
        except Exception as exc:
            s.last_event = f"Failed to save FIT file: {exc}"

    def trigger_garmin_upload(self, fit_path: Optional[str] = None):
        s = self.state
        target_path = fit_path or s.last_fit_path
        if not target_path or not os.path.isfile(target_path):
            # Look for most recent .fit in activities_dir (sorted by mtime)
            candidates = sorted(
                glob.glob(os.path.join(self.activities_dir, "*.fit")),
                key=os.path.getmtime,
            )
            if candidates:
                target_path = candidates[-1]
                s.last_fit_path = target_path
            else:
                s.last_event = "No .fit file found to upload yet — complete a walk first!"
                return

        if s.sync_in_progress:
            return

        s.sync_in_progress = True
        s.garmin_status = f"Uploading {os.path.basename(target_path)}..."

        act_name = "Virtual Walk" if s.sport_mode == "WALKING" else "Virtual Run"

        def _worker():
            res = self.garmin_client.upload_fit_file(target_path, activity_name=act_name)
            GLib.idle_add(self._on_upload_complete, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_upload_complete(self, res) -> bool:
        self.state.sync_in_progress = False
        self.state.garmin_status = res.message
        self.state.last_event = res.message
        return False

    # -----------------------------------------------------------------------
    # Speed & Incline Adjustments
    # -----------------------------------------------------------------------
    def adjust_target_speed(self, delta_kmh: float, source_label: str = "Speed"):
        s = self.state
        tel = s.telemetry
        new_spd = max(
            tel.min_speed_kmh,
            min(tel.max_speed_kmh, round(s.target_speed_kmh + delta_kmh, 1)),
        )
        s.target_speed_kmh = new_spd
        self.ble.send_target_speed(new_spd)
        arrow = "▲" if delta_kmh > 0 else "▼"
        s.last_event = f"{source_label} {arrow}: Target Speed -> {new_spd:.1f} km/h ({format_pace(new_spd)})"

    def adjust_target_incline(self, delta_pct: float, source_label: str = "Incline"):
        s = self.state
        tel = s.telemetry
        new_inc = max(
            tel.min_incline_pct,
            min(tel.max_incline_pct, round(s.target_incline_pct + delta_pct, 1)),
        )
        s.target_incline_pct = new_inc
        self.ble.send_target_incline(new_inc)
        arrow = "▲" if delta_pct > 0 else "▼"
        s.last_event = f"{source_label} {arrow}: Target Incline -> {new_inc:+.1f}%"

    # -----------------------------------------------------------------------
    # Device Picker Modals ([t] Treadmill Selector & [h] HR Watch Selector)
    # -----------------------------------------------------------------------
    def open_device_modal(self, kind: str):
        self.ble.refresh_device_registry()
        self.state.active_modal = kind
        self.state.modal_cursor = 0
        self._rebuild_modal_items()

    def _rebuild_modal_items(self):
        s = self.state
        items: List[Tuple[str, str, str]] = []
        all_devs = list(self.ble.devices.values())

        if s.active_modal == "treadmill":
            # Sort FTMS / Treadmill candidates first, then by RSSI
            all_devs.sort(
                key=lambda d: (
                    0 if d.is_ftms else (1 if d.is_treadmill_candidate else 2),
                    -(d.rssi if d.rssi is not None else -999),
                    d.name,
                )
            )
            items.append(("AUTO", "", "Auto-Detect Any FTMS Treadmill (0x1826)"))
            for d in all_devs:
                tag = "FTMS 0x1826" if d.is_ftms else ("Candidate" if d.is_treadmill_candidate else "BLE")
                rssi_s = f"{d.rssi} dBm" if d.rssi is not None else "Paired/Idle"
                items.append((d.path, d.name, f"{d.name} [{d.address}] ({tag} | {rssi_s})"))
        elif s.active_modal == "hr":
            # Sort Venu 4 / HR 0x180D candidates first, then by RSSI
            all_devs.sort(
                key=lambda d: (
                    0 if d.is_venu4_match else (1 if d.is_hr_service else (2 if d.is_hr_candidate else 3)),
                    -(d.rssi if d.rssi is not None else -999),
                    d.name,
                )
            )
            items.append(("VENU4_AUTO", "VENU 4", "Auto-Select Garmin Venu 4 / BLE Heart Rate (0x180D)"))
            items.append(("TREADMILL_HR", "Treadmill HR", "Use Treadmill Native HR Field (from FTMS 0x2ACD)"))
            for d in all_devs:
                if d.is_venu4_match:
                    tag = "★ Garmin Venu"
                elif d.is_hr_service:
                    tag = "HRS 0x180D"
                elif d.is_hr_candidate:
                    tag = "HR Watch/Strap"
                else:
                    tag = "BLE"
                rssi_s = f"{d.rssi} dBm" if d.rssi is not None else "Paired/Idle"
                items.append((d.path, d.name, f"{d.name} [{d.address}] ({tag} | {rssi_s})"))

        s.modal_items = items[:12]
        if s.modal_cursor >= len(s.modal_items):
            s.modal_cursor = max(0, len(s.modal_items) - 1)

    def _confirm_modal_selection(self):
        s = self.state
        if not s.modal_items:
            s.active_modal = None
            return
        path_or_key, dev_name, label = s.modal_items[s.modal_cursor]
        kind = s.active_modal
        s.active_modal = None

        if kind == "treadmill":
            if path_or_key == "AUTO":
                s.preferred_treadmill_query = ""
                self._save_config()
                s.last_event = "Treadmill selection set to Auto-Detect FTMS (0x1826)"
                self.ble.refresh_device_registry()
            else:
                s.preferred_treadmill_query = dev_name
                self._save_config()
                self.ble.connect_treadmill(path_or_key)
        elif kind == "hr":
            if path_or_key == "VENU4_AUTO":
                s.use_treadmill_hr_only = False
                s.preferred_hr_query = "VENU 4"
                self._save_config()
                s.last_event = "HR source set to Auto-Select Garmin Venu 4 / BLE HR (0x180D)"
                self.ble.refresh_device_registry()
            elif path_or_key == "TREADMILL_HR":
                s.use_treadmill_hr_only = True
                s.hr_status = "Using Treadmill Native HR (FTMS 0x2ACD)"
                s.hr_name = "Treadmill Hand Grip / Receiver"
                s.last_event = "Switched Heart Rate source to Treadmill Native HR"
            else:
                s.use_treadmill_hr_only = False
                s.preferred_hr_query = dev_name
                self._save_config()
                self.ble.connect_hr(path_or_key)

    # -----------------------------------------------------------------------
    # Periodic Timers (250ms UI + Sim Tick, 1000ms Walk Recorder & BLE Sweep)
    # -----------------------------------------------------------------------
    def _on_250ms_tick(self) -> bool:
        s = self.state
        tel = s.telemetry

        if s.simulation_mode:
            self._sim_phase += 0.25
            if s.walk_state == "WALKING":
                # Smoothly ramp simulated speed toward target_speed_kmh
                diff = s.target_speed_kmh - tel.inst_speed_kmh
                tel.inst_speed_kmh = round(tel.inst_speed_kmh + diff * 0.35, 2)
                tel.incline_pct = s.target_incline_pct
                tel.ramp_angle_deg = round(math.degrees(math.atan(tel.incline_pct / 100.0)), 1)
                s.hr_bpm = int(
                    round(
                        92
                        + (tel.inst_speed_kmh * 5.2)
                        + (max(0.0, tel.incline_pct) * 2.4)
                        + 2.0 * math.sin(self._sim_phase * 0.4)
                    )
                )
                s.hr_rr_ms = int(round(60000.0 / max(50, s.hr_bpm)))
                tel.met = round(1.8 + tel.inst_speed_kmh * 0.65 + max(0.0, tel.incline_pct) * 0.25, 1)
                tel.training_status = "Manual Mode (Quick Start)"
                tel.machine_status = "Walking (Simulation)"
                # Build a simulated raw FTMS 0x2ACD frame to exercise the parser
                sim_spd = int(round(tel.inst_speed_kmh * 100))
                sim_dist = int(round(s.session_distance_m))
                sim_inc = int(round((tel.incline_pct or 0.0) * 10))
                sim_ramp = int(round((tel.ramp_angle_deg or 0.0) * 10))
                sim_kcal = int(round(s.session_calories_kcal))
                sim_el = int(round(s.session_timer_s))
                sim_pwr = estimate_treadmill_watts(tel.inst_speed_kmh, tel.incline_pct or 0.0, s.user_weight_kg)
                sim_flags = (1 << 2) | (1 << 3) | (1 << 7) | (1 << 8) | (1 << 9) | (1 << 10) | (1 << 12)
                sim_pkt = (
                    struct.pack("<HH", sim_flags, sim_spd)
                    + bytes([sim_dist & 0xFF, (sim_dist >> 8) & 0xFF, (sim_dist >> 16) & 0xFF])
                    + struct.pack(
                        "<hhHHBBBHhh",
                        sim_inc,
                        sim_ramp,
                        min(65534, sim_kcal),
                        min(65534, int(sim_kcal * 4)),
                        min(254, max(1, int(sim_kcal // 10))),
                        min(254, s.hr_bpm or 110),
                        min(254, int((tel.met or 3.5) * 10)),
                        min(65534, sim_el),
                        45,
                        sim_pwr,
                    )
                )
                parse_ftms_treadmill_data(sim_pkt, tel)
            else:
                tel.inst_speed_kmh = 0.0
                s.hr_bpm = int(round(72 + 1.5 * math.sin(self._sim_phase * 0.3)))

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

        # Auto-start session if treadmill belt starts moving on its own (> 0.8 km/h) while IDLE
        if s.walk_state == "IDLE" and not s.simulation_mode and tel.inst_speed_kmh >= 0.8:
            self.start_or_resume_walk()

        if s.walk_state == "WALKING":
            now = time.time()
            s.session_elapsed_s = max(0.0, now - s.session_start_ts)
            s.session_timer_s += 1.0

            spd_kmh = max(0.0, tel.inst_speed_kmh)
            spd_mps = spd_kmh / 3.6
            inc_pct = tel.incline_pct if tel.incline_pct is not None else s.target_incline_pct

            # Distance integration (prefer positive native treadmill delta if available, else integrate speed)
            dist_delta_m = spd_mps * 1.0
            if tel.native_distance_m is not None:
                if s._last_native_dist_m is not None and tel.native_distance_m >= s._last_native_dist_m:
                    native_delta = float(tel.native_distance_m - s._last_native_dist_m)
                    if 0.0 < native_delta < 20.0:
                        dist_delta_m = native_delta
                s._last_native_dist_m = tel.native_distance_m
            s.session_distance_m += dist_delta_m

            # Elevation integration
            elev_delta = dist_delta_m * (inc_pct / 100.0)
            if elev_delta > 0:
                s.session_ascent_m += elev_delta
            elif elev_delta < 0:
                s.session_descent_m += abs(elev_delta)
            s.session_altitude_m += elev_delta

            # Cadence & Steps (calibrated to user_height_cm & actual distance delta)
            if tel.rsc_cadence_spm and tel.rsc_cadence_spm > 0:
                s.current_cadence_spm = tel.rsc_cadence_spm
            else:
                s.current_cadence_spm = estimate_walking_cadence_spm(
                    spd_kmh, s.user_height_cm
                )

            native_step_delta = 0.0
            if tel.native_steps is not None and tel.native_steps > 0:
                if (
                    s._last_native_steps is not None
                    and tel.native_steps > s._last_native_steps
                ):
                    native_step_delta = float(tel.native_steps - s._last_native_steps)
                s._last_native_steps = tel.native_steps

            if native_step_delta > 0.0:
                s.session_steps += native_step_delta
            elif dist_delta_m > 0.0 and spd_kmh >= 0.5:
                step_len_m = estimate_step_length_m(spd_kmh, s.user_height_cm)
                s.session_steps += dist_delta_m / step_len_m

            # Power
            if tel.native_power_watts is not None and tel.native_power_watts > 0:
                s.current_power_watts = tel.native_power_watts
            else:
                s.current_power_watts = estimate_treadmill_watts(
                    spd_kmh, inc_pct, s.user_weight_kg
                )

            # Heart rate (Selected BLE HR watch first, fallback to treadmill HR)
            active_hr = s.hr_bpm if s.hr_bpm is not None else tel.treadmill_hr_bpm

            # Calories (always use our own HR + ACSM + BMR calculation; ignore treadmill's counter)
            s.session_calories_kcal += estimate_kcal_per_second(
                spd_kmh,
                inc_pct,
                s.user_weight_kg,
                active_hr,
                s.user_height_cm,
            )

            # Append 1 Hz FIT Record Sample
            s.samples.append(
                WalkRecordSample(
                    unix_timestamp=now,
                    elapsed_s=s.session_timer_s,
                    speed_kmh=spd_kmh,
                    distance_m=s.session_distance_m,
                    incline_pct=inc_pct,
                    altitude_m=s.session_altitude_m,
                    heart_rate_bpm=active_hr,
                    cadence_spm=s.current_cadence_spm,
                    power_watts=s.current_power_watts,
                    calories_kcal=int(round(s.session_calories_kcal)),
                    steps_total=int(round(s.session_steps)),
                )
            )

        return True

    # -----------------------------------------------------------------------
    # Input Handling (Keyboard + Mouse Wheel Speed Control + Modal Navigation)
    # -----------------------------------------------------------------------
    def _setup_global_evdev_mouse(self):
        candidates = sorted(
            set(
                glob.glob("/dev/input/by-id/*-event-mouse")
                + glob.glob("/dev/input/by-path/*-event-mouse")
            )
        )
        for dev_path in candidates:
            if not os.access(dev_path, os.R_OK):
                continue
            try:
                fd = os.open(dev_path, os.O_RDONLY | os.O_NONBLOCK)
                self._evdev_fds.append(fd)
                GLib.io_add_watch(fd, GLib.IO_IN, self._handle_evdev_mouse)
                self.state.global_mouse_attached = True
            except Exception:
                pass

    def _handle_evdev_mouse(self, fd: int, condition: int) -> bool:
        try:
            data = os.read(fd, EVDEV_EVENT_STRUCT.size * 16)
        except BlockingIOError:
            return True
        except Exception:
            try:
                self._evdev_fds.remove(fd)
                os.close(fd)
            except Exception:
                pass
            self.state.global_mouse_attached = bool(self._evdev_fds)
            return False

        offset = 0
        while offset + EVDEV_EVENT_STRUCT.size <= len(data):
            _, _, ev_type, ev_code, ev_val = EVDEV_EVENT_STRUCT.unpack_from(data, offset)
            offset += EVDEV_EVENT_STRUCT.size
            if ev_type == EV_REL and ev_code == REL_WHEEL and ev_val != 0:
                if self.state.active_modal:
                    self._move_modal_cursor(-1 if ev_val > 0 else 1)
                else:
                    step = self.state.telemetry.speed_step_kmh
                    self.adjust_target_speed(
                        step if ev_val > 0 else -step, "Mouse Wheel"
                    )
        return True

    def _move_modal_cursor(self, delta: int):
        s = self.state
        if not s.modal_items:
            return
        s.modal_cursor = (s.modal_cursor + delta) % len(s.modal_items)

    def _handle_stdin_input(self, fd: int, condition: int) -> bool:
        try:
            raw = os.read(fd, 64)
        except BlockingIOError:
            return True
        if not raw:
            return True

        self._rxbuf = (self._rxbuf + raw.decode("latin-1", errors="ignore"))[-256:]
        text = self._rxbuf
        if len(raw) == 64 and (
            text.endswith(("\x1b", "\x1b[", "\x1b[<"))
            or re.search(r"\x1b\[<[\d;]*$", text)
        ):
            return True
        self._rxbuf = ""

        # Check plain Esc key to close modal
        if text == "\x1b" and self.state.active_modal:
            self.state.active_modal = None
            return True

        text = re.sub(r"\x1b(?!\[)", "", text)
        if not text:
            return True

        # 1. SGR mouse events
        sgr_matches = list(SGR_MOUSE_RE.finditer(text))
        if sgr_matches:
            for match in sgr_matches:
                btn = int(match.group(1)) & ~(4 | 8 | 16)
                if btn == 64 and not self.state.global_mouse_attached:
                    if self.state.active_modal:
                        self._move_modal_cursor(-1)
                    else:
                        self.adjust_target_speed(+0.1, "Mouse Wheel")
                elif btn == 65 and not self.state.global_mouse_attached:
                    if self.state.active_modal:
                        self._move_modal_cursor(+1)
                    else:
                        self.adjust_target_speed(-0.1, "Mouse Wheel")
            return True

        # 2. Modal navigation mode
        if self.state.active_modal:
            if "\x1b[A" in text:
                self._move_modal_cursor(-1)
                return True
            if "\x1b[B" in text:
                self._move_modal_cursor(+1)
                return True
            ch = text[0]
            if ch in ("\r", "\n"):
                self._confirm_modal_selection()
            elif ch in ("q", "Q", "\x1b"):
                self.state.active_modal = None
            elif ch.isdigit() and "1" <= ch <= "9":
                idx = int(ch) - 1
                if idx < len(self.state.modal_items):
                    self.state.modal_cursor = idx
                    self._confirm_modal_selection()
            return True

        # 3. Arrow keys in main dashboard
        if "\x1b[A" in text:
            self.adjust_target_speed(+0.1, "Arrow Up")
            return True
        if "\x1b[B" in text:
            self.adjust_target_speed(-0.1, "Arrow Down")
            return True
        if "\x1b[C" in text:
            self.adjust_target_incline(+0.5, "Arrow Right")
            return True
        if "\x1b[D" in text:
            self.adjust_target_incline(-0.5, "Arrow Left")
            return True

        # 4. Single-character hotkeys
        ch = text[0]
        if ch in ("q", "Q", "\x03"):
            self.shutdown()
            return False
        elif ch in (" ", "w", "W"):
            self.start_or_resume_walk()
        elif ch in ("p", "P"):
            self.pause_walk()
        elif ch in ("x", "X", "f", "F"):
            self.stop_and_finish_walk()
        elif ch in ("k", "K"):
            self.adjust_target_speed(+0.1, "Keyboard")
        elif ch in ("j", "J"):
            self.adjust_target_speed(-0.1, "Keyboard")
        elif ch == "]":
            self.adjust_target_speed(+0.5, "Fast Step")
        elif ch == "[":
            self.adjust_target_speed(-0.5, "Fast Step")
        elif ch in ("=", "+"):
            self.adjust_target_incline(+0.5, "Keyboard")
        elif ch in ("-", "_"):
            self.adjust_target_incline(-0.5, "Keyboard")
        elif ch in ("t", "T"):
            self.open_device_modal("treadmill")
        elif ch in ("h", "H"):
            self.open_device_modal("hr")
        elif ch in ("g", "G"):
            self.trigger_garmin_upload()
        elif ch in ("l", "L"):
            self._run_inline_garmin_login()
        elif ch in ("m", "M"):
            self.state.sport_mode = (
                "RUNNING" if self.state.sport_mode == "WALKING" else "WALKING"
            )
            self.state.last_event = f"Switched FIT Activity Sport -> {self.state.sport_mode}"
        elif ch in ("s", "S"):
            self.state.simulation_mode = not self.state.simulation_mode
            if self.state.simulation_mode:
                self._init_simulation_state()
                self.state.last_event = "Switched to Simulation Mode (Virtual Treadmill + Venu 4)"
            else:
                self.state.treadmill_status = "Scanning for FTMS Treadmill..."
                self.state.hr_status = "Scanning for Garmin Venu 4 / BLE HR..."
                self.ble.start_scanning()
                self.state.last_event = "Switched to Live BLE Hardware Mode"
        return True

    # -----------------------------------------------------------------------
    # Terminal Dashboard Renderer
    # -----------------------------------------------------------------------
    def _render_dashboard(self):
        s = self.state
        tel = s.telemetry

        tm_rssi = f"{s.treadmill_rssi} dBm" if s.treadmill_rssi is not None else "N/A"
        hr_rssi = f"{s.hr_rssi} dBm" if s.hr_rssi is not None else "N/A"
        hr_bat = f" | Bat: {s.hr_battery_pct}%" if s.hr_battery_pct is not None else ""

        active_hr = s.hr_bpm if s.hr_bpm is not None else tel.treadmill_hr_bpm
        hr_str = f"{active_hr:3d} bpm" if active_hr is not None else "--- bpm"
        rr_str = f" (RR: {s.hr_rr_ms} ms)" if s.hr_rr_ms is not None else ""
        tm_hr_str = f"{tel.treadmill_hr_bpm} bpm" if tel.treadmill_hr_bpm is not None else "N/A"

        avg_spd_str = (
            f"{tel.avg_speed_kmh:4.1f} km/h"
            if tel.avg_speed_kmh is not None
            else (
                f"{(s.session_distance_m / s.session_timer_s) * 3.6:4.1f} km/h (calc)"
                if s.session_timer_s > 0
                else "N/A"
            )
        )
        inc_val = tel.incline_pct if tel.incline_pct is not None else s.target_incline_pct
        ramp_str = f"{tel.ramp_angle_deg:.1f}°" if tel.ramp_angle_deg is not None else "N/A"
        pos_el_str = (
            f"{tel.pos_elevation_gain_m:.1f} m"
            if tel.pos_elevation_gain_m is not None
            else f"{s.session_ascent_m:.1f} m"
        )
        neg_el_str = (
            f"{tel.neg_elevation_gain_m:.1f} m"
            if tel.neg_elevation_gain_m is not None
            else f"{s.session_descent_m:.1f} m"
        )
        native_dist_str = (
            f"{tel.native_distance_m} m" if tel.native_distance_m is not None else "N/A"
        )
        e_hr_str = f"{tel.energy_per_hr_kcal} kcal/h" if tel.energy_per_hr_kcal is not None else "N/A"
        e_min_str = f"{tel.energy_per_min_kcal} kcal/m" if tel.energy_per_min_kcal is not None else "N/A"
        met_str = f"{tel.met:.1f} MET" if tel.met is not None else "N/A"
        force_str = f"{tel.force_on_belt_n} N" if tel.force_on_belt_n is not None else "N/A"
        rem_str = format_duration(tel.remaining_time_s)
        nat_el_str = format_duration(tel.native_elapsed_s)
        fields_str = ", ".join(tel.present_fields) if tel.present_fields else "Waiting for 0x2ACD..."

        fit_name = os.path.basename(s.last_fit_path) if s.last_fit_path else "None yet"

        lines = [
            "\033[H\033[J",
            "================================================================================",
            f"  ANYTHING TO GARMIN • FTMS Treadmill Recorder & FIT Sync [VIRTUAL {s.sport_mode}]",
            "================================================================================",
            f"  TREADMILL (0x1826)  : {s.treadmill_status}",
            f"  Treadmill Device    : {s.treadmill_name} [{s.treadmill_address}] | RSSI: {tm_rssi} | Pref: {s.preferred_treadmill_query or 'AUTO'}",
            f"  HEART RATE (0x180D) : {s.hr_status}",
            f"  HR Watch / Sensor   : {s.hr_name} [{s.hr_address}] | RSSI: {hr_rssi}{hr_bat} | Pref: {s.preferred_hr_query}",
            f"  GARMIN CONNECT SYNC : {s.garmin_status}  (Last FIT: {fit_name})",
            "--------------------------------------------------------------------------------",
            f"  WALK SESSION STATE  : [{s.walk_state:^10s}]   Timer: {format_duration(s.session_timer_s)}   (Samples: {len(s.samples)})",
            f"  SPEED & PACE        : {tel.inst_speed_kmh:5.2f} km/h   | Pace: {format_pace(tel.inst_speed_kmh, tel.inst_pace_min_per_km)}   | Target: {s.target_speed_kmh:4.1f} km/h",
            f"  INCLINE & RAMP      : {inc_val:+5.1f} %      | Ramp: {ramp_str:<8s}   | Target: {s.target_incline_pct:+4.1f} %",
            f"  HEART RATE (LIVE)   : {hr_str}{rr_str:<16s} | Treadmill Native HR: {tm_hr_str}",
            f"  SESSION DISTANCE    : {s.session_distance_m:7.1f} m ({s.session_distance_m / 1000.0:.2f} km) | Treadmill Native Dist: {native_dist_str}",
            f"  STEPS & CADENCE     : {int(round(s.session_steps)):5d} steps  | Cadence: {s.current_cadence_spm:3d} spm ({s.current_cadence_spm // 2} strides/min)",
            f"  CALORIES & METS     : {int(round(s.session_calories_kcal)):5d} kcal   | Rate: {e_hr_str} ({e_min_str}) | {met_str}",
            f"  POWER & BELT FORCE  : {s.current_power_watts:5d} W      | Belt Force: {force_str} | Elev Gain: +{pos_el_str} / -{neg_el_str}",
            "--------------------------------------------------------------------------------",
            "  ALL FTMS TREADMILL TELEMETRY & CAPABILITIES (0x2ACD / 0x2AD4 / 0x2AD5 / 0x2ADA)",
            f"  Avg Speed / Timers  : Avg: {avg_spd_str} | Console Elapsed: {nat_el_str} | Remaining: {rem_str}",
            f"  Supported Ranges    : Speed: {tel.min_speed_kmh:.1f}-{tel.max_speed_kmh:.1f} km/h (step {tel.speed_step_kmh:.1f}) | Incline: {tel.min_incline_pct:.1f}-{tel.max_incline_pct:.1f}%",
            f"  Machine / Training  : Status: {tel.machine_status} | Training: {tel.training_status}",
            f"  FTMS 0x2ACD Fields  : [0x{tel.flags_raw:04X}] {fields_str}",
            f"  Raw 0x2ACD Packet   : {tel.raw_hex[:68]}",
            "--------------------------------------------------------------------------------",
        ]

        if s.active_modal:
            title = (
                "SELECT FTMS TREADMILL (Up/Down or 1-9, Enter to Connect, Esc to Cancel)"
                if s.active_modal == "treadmill"
                else "SELECT HEART RATE MONITOR — GARMIN VENU 4 (Up/Down or 1-9, Enter, Esc)"
            )
            lines.append(f"  >>> {title} <<<")
            for idx, (_, _, label) in enumerate(s.modal_items):
                prefix = "  -> " if idx == s.modal_cursor else "     "
                num = idx + 1
                lines.append(f"{prefix}[{num}] {label}")
            lines.append("--------------------------------------------------------------------------------")

        lines.extend(
            [
                f"  Last Event          : {s.last_event}",
                "================================================================================",
                "  WALK CTRL : [Space/w] Start/Resume | [p] Pause | [x/f] Stop, Save .FIT & Sync",
                "  SPEED/INC : [Wheel / ↑↓ / j k] Speed ±0.1 | [[ ]] Speed ±0.5 | [←→ / - +] Incline",
                "  DEVICES   : [t] Treadmill | [h] HR (Venu 4) | [l] Garmin Login | [g] Sync | [s] Sim | [q] Quit",
            ]
        )

        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()

    def _run_inline_garmin_login(self):
        fd = self._stdin_fd
        if fd is None or self._old_term_settings is None or self._old_term_flags is None:
            return
        try:
            sys.stdout.write("\033[?1006l\033[?1000l\033[H\033[J")
            sys.stdout.flush()
            fcntl.fcntl(fd, fcntl.F_SETFL, self._old_term_flags)
            termios.tcsetattr(fd, termios.TCSADRAIN, self._old_term_settings)
            interactive_cli_login(self.garmin_client.token_dir)
            self.garmin_client._load_tokens()
            self.state.garmin_status = self.garmin_client.get_status_label()
            self.state.last_event = f"Garmin Login Status: {self.state.garmin_status}"
        finally:
            tty.setcbreak(fd)
            fcntl.fcntl(fd, fcntl.F_SETFL, self._old_term_flags | os.O_NONBLOCK)
            sys.stdout.write("\033[?1000h\033[?1006h")
            sys.stdout.flush()

    def _on_signal(self) -> bool:
        self.mainloop.quit()
        return False

    def run(self):
        if not self.state.simulation_mode:
            self.ble.start_scanning()

        self._setup_global_evdev_mouse()
        GLib.timeout_add(250, self._on_250ms_tick)
        GLib.timeout_add(1000, self._on_1000ms_tick)

        fd = sys.stdin.fileno()
        old_settings = None
        old_flags = None
        if os.isatty(fd):
            old_settings = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            old_flags = fcntl.fcntl(fd, fcntl.F_GETFL)
            fcntl.fcntl(fd, fcntl.F_SETFL, old_flags | os.O_NONBLOCK)
            self._stdin_fd = fd
            self._old_term_settings = old_settings
            self._old_term_flags = old_flags
            sys.stdout.write("\033[?1000h\033[?1006h")
            sys.stdout.flush()
            GLib.io_add_watch(fd, GLib.IO_IN, self._handle_stdin_input)

        try:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, self._on_signal)
            self.mainloop.run()
        except KeyboardInterrupt:
            pass
        finally:
            if os.isatty(fd):
                sys.stdout.write("\033[?1006l\033[?1000l\n")
                sys.stdout.flush()
            if old_flags is not None:
                fcntl.fcntl(fd, fcntl.F_SETFL, old_flags)
            if old_settings is not None:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            for ev_fd in self._evdev_fds:
                try:
                    os.close(ev_fd)
                except Exception:
                    pass
            self.shutdown()

    def shutdown(self):
        if self.state.walk_state in ("WALKING", "PAUSED") and len(self.state.samples) >= 2:
            self.stop_and_finish_walk()
        self.ble.stop()
        if self.mainloop.is_running():
            self.mainloop.quit()


def main():
    parser = argparse.ArgumentParser(
        description="AnythingToGarmin — FTMS Treadmill Controller, Garmin Venu 4 HR & FIT Sync"
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Run with simulated FTMS Treadmill and simulated Garmin Venu 4 HR",
    )
    parser.add_argument(
        "--treadmill",
        default="",
        help="Preferred FTMS treadmill name or MAC substring (default: auto-detect FTMS 0x1826; press [t] in UI to select)",
    )
    parser.add_argument(
        "--hr",
        default="VENU 4",
        help="Preferred BLE Heart Rate monitor name or MAC substring (default: 'VENU 4'; press [h] in UI to select)",
    )
    parser.add_argument(
        "--weight",
        type=float,
        default=85.0,
        help="User weight in kg for power & calorie calculation (default: 85.0)",
    )
    parser.add_argument(
        "--height",
        type=float,
        default=188.0,
        help="User height in cm for resting metabolic baseline (default: 188.0)",
    )
    parser.add_argument(
        "--sport",
        choices=("walking", "running"),
        default="walking",
        help="Garmin FIT activity sport type (default: walking)",
    )
    parser.add_argument(
        "--garmin-login",
        action="store_true",
        help="Log in to Garmin Connect interactively and save OAuth tokens for automatic FIT upload",
    )
    parser.add_argument(
        "--upload-fit",
        metavar="FIT_FILE",
        help="Upload an existing .fit file to Garmin Connect and exit",
    )
    args = parser.parse_args()

    if args.garmin_login:
        sys.exit(interactive_cli_login())

    if args.upload_fit:
        client = GarminSyncClient()
        res = client.upload_fit_file(args.upload_fit)
        print(res.message)
        sys.exit(0 if res.success else 1)

    app = AnythingToGarminApp(
        simulate=args.simulate,
        treadmill_query=args.treadmill,
        hr_query=args.hr,
        weight_kg=args.weight,
        height_cm=args.height,
        sport_mode=args.sport,
    )
    app.run()


if __name__ == "__main__":
    main()
