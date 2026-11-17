#!/usr/bin/env python3
"""
MyWhoosh -> Garmin Connect Auto-Sync & FIT Fixer (Garmin Venu 4 - 45mm)
=======================================================================
Directly fetches your indoor cycling rides from MyWhoosh Cloud
(or local MyWhoosh .fit files), repairs MyWhoosh FIT quirks, stamps your
registered Garmin Venu 4 - 45mm device identity so Garmin Connect computes
full Training Effect, Training Load, Recovery Time, and Cycling VO2 Max,
and uploads to Garmin Connect.

What it fixes in every MyWhoosh .fit file:
  1. Device Identity (file_id [mesg 0] & device_info [mesg 23]):
     - Manufacturer: Garmin (1)
     - Product:      Garmin Venu 4 - 45mm (4643, part 006-B4643-00)
     - Serial:       3618122150 (auto-resolved from your Garmin account)
     - Software:     1832 (18.32)
     - Injects a primary device_info (device_index=0, source_type=5) if missing.
  2. Bogus Temperature Removal (record [mesg 20]):
     - Strips MyWhoosh's fake temperature field (field 13) from all 1 Hz records.
  3. Missing Session & Lap Aggregates (session [mesg 18] & lap [mesg 19]):
     - Computes and populates missing/zero Avg Power, Max Power, Normalized
       Power (NP), Total Work (J), Avg/Max Heart Rate, Avg/Max Cadence,
       Avg/Max Speed, and Calories directly from the 1 Hz record stream.
     - Ensures sport=2 (Cycling), sub_sport=58 (Virtual Activity).
"""

from __future__ import annotations

import argparse
import datetime
import fcntl
import getpass
import glob
import io
import json
import os
import re
import signal
import struct
import sys
import termios
import time
import tty
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import requests

from fit_encoder import (
    FIT_ENUM,
    FIT_EPOCH_OFFSET,
    FIT_UINT8,
    FIT_UINT16,
    FIT_UINT32,
    FIT_UINT32Z,
    GARMIN_PRODUCT_VENU_4,
    MANUFACTURER_GARMIN,
    MESG_ACTIVITY,
    MESG_DEVICE_INFO,
    MESG_EVENT,
    MESG_FILE_ID,
    MESG_LAP,
    MESG_RECORD,
    MESG_SESSION,
    SUB_SPORT_VIRTUAL_ACTIVITY,
    UINT8_INVALID,
    UINT16_INVALID,
    UINT32_INVALID,
    fit_crc16,
)
from garmin_sync import (
    DEFAULT_TOKEN_DIR,
    UPLOAD_DEVICE_SERIAL,
    GarminDeviceProfile,
    GarminSyncClient,
    interactive_cli_login,
)

# ---------------------------------------------------------------------------
# Constants & Paths
# ---------------------------------------------------------------------------
MYWHOOSH_LOGIN_URL = "https://services.mywhoosh.com/http-service/api/login"
MYWHOOSH_ACTIVITIES_BASE = "https://service14.mywhoosh.com/v2/"

CONFIG_DIR = os.path.expanduser("~/.config/anything_to_garmin")
MYWHOOSH_TOKEN_PATH = os.path.join(CONFIG_DIR, "mywhoosh_token.json")
MYWHOOSH_SYNCED_PATH = os.path.join(CONFIG_DIR, "mywhoosh_synced.json")
DEFAULT_ACTIVITIES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "activities"
)

SPORT_CYCLING = 2
SGR_MOUSE_RE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
EVDEV_EVENT_STRUCT = struct.Struct("llHHi")
EV_REL = 0x02
REL_WHEEL = 0x08

# Base type byte sizes for standard FIT numeric types when validating
BASE_TYPE_INFO: Dict[int, Tuple[int, str, int]] = {
    0x00: (1, "B", 0xFF),          # enum
    0x01: (1, "b", 0x7F),          # sint8
    0x02: (1, "B", 0xFF),          # uint8
    0x83: (2, "h", 0x7FFF),        # sint16
    0x84: (2, "H", 0xFFFF),        # uint16
    0x85: (4, "i", 0x7FFFFFFF),    # sint32
    0x86: (4, "I", 0xFFFFFFFF),    # uint32
    0x07: (1, "s", 0x00),          # string
    0x88: (4, "f", 0xFFFFFFFF),    # float32
    0x89: (8, "d", 0xFFFFFFFFFFFFFFFF),  # float64
    0x0A: (1, "B", 0x00),          # uint8z
    0x8B: (2, "H", 0x0000),        # uint16z
    0x8C: (4, "I", 0x00000000),    # uint32z
    0x0D: (1, "B", 0xFF),          # byte
    0x8E: (8, "q", 0x7FFFFFFFFFFFFFFF),  # sint64
    0x8F: (8, "Q", 0xFFFFFFFFFFFFFFFF),  # uint64
    0x90: (8, "Q", 0x0000000000000000),  # uint64z
}


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass
class MyWhooshActivity:
    """Single MyWhoosh ride returned by the MyWhoosh rider profile API."""

    id: str
    title: str
    date_unix: int
    activity_file_id: str
    distance_km: float = 0.0
    ride_duration: str = ""
    avg_power_w: float = 0.0
    avg_hr_bpm: float = 0.0
    elevation_m: float = 0.0
    watt_per_kg: float = 0.0
    route_name: str = ""
    sport_type: str = ""
    start_datetime: str = ""

    @property
    def display_title(self) -> str:
        t = (self.title or "").strip()
        if not t or t.lower() == "activity":
            if self.route_name:
                return f"MyWhoosh - {self.route_name}"
            return "MyWhoosh Virtual Ride"
        if "mywhoosh" not in t.lower():
            return f"MyWhoosh - {t}"
        return t

    @property
    def formatted_date(self) -> str:
        if self.start_datetime:
            try:
                dt_str = self.start_datetime.replace("Z", "+00:00")
                dt = datetime.datetime.fromisoformat(dt_str).astimezone()
                return dt.strftime("%Y-%m-%d %H:%M")
            except Exception:
                pass
        if self.date_unix > 0:
            return datetime.datetime.fromtimestamp(self.date_unix).strftime(
                "%Y-%m-%d %H:%M"
            )
        return "Unknown Date"

    @property
    def start_unix_ts(self) -> float:
        if self.start_datetime:
            try:
                dt_str = self.start_datetime.replace("Z", "+00:00")
                return datetime.datetime.fromisoformat(dt_str).timestamp()
            except Exception:
                pass
        return float(self.date_unix)

    @property
    def formatted_duration(self) -> str:
        if not self.ride_duration:
            return "--:--"
        core = self.ride_duration.split(".")[0]
        parts = core.split(":")
        if len(parts) == 3:
            h, m, s = parts
            if h == "00":
                return f"{m}:{s}"
            return f"{int(h)}:{m}:{s}"
        return core


@dataclass
class FitFixReport:
    """Summary of repairs and device spoofing applied to a MyWhoosh .fit file."""

    records_count: int = 0
    power_samples: int = 0
    hr_samples: int = 0
    cadence_samples: int = 0
    temps_stripped: int = 0
    avg_power_w: int = 0
    max_power_w: int = 0
    normalized_power_w: int = 0
    total_work_kj: float = 0.0
    avg_hr_bpm: int = 0
    max_hr_bpm: int = 0
    avg_cadence_rpm: int = 0
    max_cadence_rpm: int = 0
    total_distance_km: float = 0.0
    total_calories_kcal: int = 0
    start_unix_ts: Optional[float] = None
    spoofed_device: str = "Garmin Venu 4 - 45mm (4643)"
    output_fit_path: str = ""


@dataclass
class ParsedFitMessage:
    """Internal representation of a single decoded FIT data message."""

    global_mesg_num: int
    arch: int  # 0 = little-endian (<), 1 = big-endian (>)
    # List of [field_def_num, size, base_type, raw_bytes]
    fields: List[List[object]] = field(default_factory=list)
    # Developer fields: list of (dev_field_num, size, dev_data_index, raw_bytes)
    dev_fields: List[Tuple[int, int, int, bytes]] = field(default_factory=list)

    @property
    def endian(self) -> str:
        return "<" if self.arch == 0 else ">"

    def get_uint(self, field_num: int) -> Optional[int]:
        for f_num, f_size, _f_type, raw in self.fields:
            if f_num == field_num and isinstance(raw, (bytes, bytearray)):
                if f_size == 1:
                    return struct.unpack("B", raw)[0]
                if f_size == 2:
                    return struct.unpack(f"{self.endian}H", raw)[0]
                if f_size == 4:
                    return struct.unpack(f"{self.endian}I", raw)[0]
        return None

    def set_uint(self, field_num: int, size: int, base_type: int, value: int):
        if size == 1:
            raw = struct.pack("B", value & 0xFF)
        elif size == 2:
            raw = struct.pack(f"{self.endian}H", value & 0xFFFF)
        elif size == 4:
            raw = struct.pack(f"{self.endian}I", value & 0xFFFFFFFF)
        else:
            raise ValueError(f"Unsupported uint size: {size}")

        for item in self.fields:
            if item[0] == field_num:
                item[1] = size
                item[2] = base_type
                item[3] = raw
                return
        self.fields.append([field_num, size, base_type, raw])

    def remove_field(self, field_num: int) -> bool:
        before = len(self.fields)
        self.fields = [item for item in self.fields if item[0] != field_num]
        return len(self.fields) < before


# ---------------------------------------------------------------------------
# Binary FIT Parser, Fixer & Garmin Venu 4 - 45mm Spoofer
# ---------------------------------------------------------------------------
def compute_normalized_power(powers: List[int]) -> int:
    """Computes Cycling Normalized Power (NP) using a 30s rolling average."""
    if not powers:
        return 0
    if len(powers) < 30:
        return int(round(sum(powers) / len(powers)))
    rolling_4th: List[float] = []
    window_sum = sum(powers[:30])
    rolling_4th.append((window_sum / 30.0) ** 4)
    for i in range(30, len(powers)):
        window_sum += powers[i] - powers[i - 30]
        rolling_4th.append((window_sum / 30.0) ** 4)
    mean_4th = sum(rolling_4th) / len(rolling_4th)
    return int(round(mean_4th ** 0.25))


def parse_fit_messages(raw_fit: bytes) -> Tuple[int, int, List[ParsedFitMessage]]:
    """
    Parses a binary .fit file into (protocol_version, profile_version, messages).
    Supports 12/14-byte headers, normal & developer fields, and compressed timestamps.
    """
    if len(raw_fit) < 14:
        raise ValueError(f"FIT file too short ({len(raw_fit)} bytes)")

    header_size = raw_fit[0]
    proto_ver = raw_fit[1]
    profile_ver = struct.unpack_from("<H", raw_fit, 2)[0]
    data_size = struct.unpack_from("<I", raw_fit, 4)[0]
    magic = raw_fit[8:12]
    if magic != b".FIT":
        raise ValueError(f"Invalid FIT header magic: {magic!r}")

    end_offset = min(len(raw_fit), header_size + data_size)
    offset = header_size

    # Active definitions per local_mesg_num (0..15):
    # local_num -> (global_mesg_num, arch, [(f_num, f_size, f_type), ...], [(d_num, d_size, d_idx), ...])
    defs: Dict[
        int,
        Tuple[
            int,
            int,
            List[Tuple[int, int, int]],
            List[Tuple[int, int, int]],
        ],
    ] = {}
    messages: List[ParsedFitMessage] = []
    last_timestamp = 0

    while offset < end_offset:
        rec_hdr = raw_fit[offset]
        offset += 1

        # 1. Compressed Timestamp Header (bit 7 == 1)
        if (rec_hdr & 0x80) != 0:
            local_num = (rec_hdr >> 5) & 0x03
            time_offset = rec_hdr & 0x1F
            if local_num not in defs:
                raise ValueError(
                    f"Compressed timestamp message for undefined local mesg {local_num} at {offset}"
                )
            g_num, arch, f_defs, d_defs = defs[local_num]
            if last_timestamp != 0:
                prev_low5 = last_timestamp & 0x1F
                if time_offset >= prev_low5:
                    last_timestamp = (last_timestamp & ~0x1F) + time_offset
                else:
                    last_timestamp = (last_timestamp & ~0x1F) + time_offset + 0x20

            msg = ParsedFitMessage(global_mesg_num=g_num, arch=arch)
            for f_num, f_size, f_type in f_defs:
                f_bytes = raw_fit[offset : offset + f_size]
                offset += f_size
                msg.fields.append([f_num, f_size, f_type, f_bytes])
            for d_num, d_size, d_idx in d_defs:
                d_bytes = raw_fit[offset : offset + d_size]
                offset += d_size
                msg.dev_fields.append((d_num, d_size, d_idx, d_bytes))
            if last_timestamp > 0 and msg.get_uint(253) is None:
                msg.set_uint(253, 4, FIT_UINT32, last_timestamp)
            messages.append(msg)
            continue

        # 2. Definition Message (bit 6 == 1)
        if (rec_hdr & 0x40) != 0:
            has_dev = (rec_hdr & 0x20) != 0
            local_num = rec_hdr & 0x0F
            if offset + 5 > end_offset:
                break
            _reserved = raw_fit[offset]
            arch = raw_fit[offset + 1]
            endian = "<" if arch == 0 else ">"
            g_num = struct.unpack_from(f"{endian}H", raw_fit, offset + 2)[0]
            num_fields = raw_fit[offset + 4]
            offset += 5

            f_defs: List[Tuple[int, int, int]] = []
            for _ in range(num_fields):
                f_num = raw_fit[offset]
                f_size = raw_fit[offset + 1]
                f_type = raw_fit[offset + 2]
                offset += 3
                f_defs.append((f_num, f_size, f_type))

            d_defs: List[Tuple[int, int, int]] = []
            if has_dev:
                num_dev = raw_fit[offset]
                offset += 1
                for _ in range(num_dev):
                    d_num = raw_fit[offset]
                    d_size = raw_fit[offset + 1]
                    d_idx = raw_fit[offset + 2]
                    offset += 3
                    d_defs.append((d_num, d_size, d_idx))

            defs[local_num] = (g_num, arch, f_defs, d_defs)
            continue

        # 3. Normal Data Message (bits 7..6 == 00)
        local_num = rec_hdr & 0x0F
        if local_num not in defs:
            raise ValueError(
                f"Data message for undefined local mesg {local_num} at {offset}"
            )
        g_num, arch, f_defs, d_defs = defs[local_num]
        msg = ParsedFitMessage(global_mesg_num=g_num, arch=arch)
        for f_num, f_size, f_type in f_defs:
            f_bytes = raw_fit[offset : offset + f_size]
            offset += f_size
            msg.fields.append([f_num, f_size, f_type, f_bytes])
        for d_num, d_size, d_idx in d_defs:
            d_bytes = raw_fit[offset : offset + d_size]
            offset += d_size
            msg.dev_fields.append((d_num, d_size, d_idx, d_bytes))

        ts_val = msg.get_uint(253)
        if ts_val is not None and ts_val != UINT32_INVALID and ts_val > 0:
            last_timestamp = ts_val

        messages.append(msg)

    return proto_ver, profile_ver, messages


def encode_fit_messages(
    proto_ver: int, profile_ver: int, messages: List[ParsedFitMessage]
) -> bytes:
    """Re-encodes a list of ParsedFitMessage objects into a valid binary .fit file."""
    body = bytearray()
    last_schema = None

    for msg in messages:
        f_schema = tuple((int(f[0]), int(f[1]), int(f[2])) for f in msg.fields)
        d_schema = tuple((d[0], d[1], d[2]) for d in msg.dev_fields)
        schema = (msg.global_mesg_num, msg.arch, f_schema, d_schema)

        if schema != last_schema:
            has_dev = len(d_schema) > 0
            def_hdr = 0x60 if has_dev else 0x40  # local_mesg_num = 0
            endian = "<" if msg.arch == 0 else ">"
            body.extend(
                struct.pack(
                    f"{endian}BBBH",
                    def_hdr,
                    0,
                    msg.arch,
                    msg.global_mesg_num,
                )
            )
            body.append(len(f_schema) & 0xFF)
            for f_num, f_size, f_type in f_schema:
                body.extend(struct.pack("BBB", f_num & 0xFF, f_size & 0xFF, f_type & 0xFF))
            if has_dev:
                body.append(len(d_schema) & 0xFF)
                for d_num, d_size, d_idx in d_schema:
                    body.extend(struct.pack("BBB", d_num & 0xFF, d_size & 0xFF, d_idx & 0xFF))
            last_schema = schema

        # Emit data message on local_mesg_num = 0
        body.append(0x00)
        for _f_num, f_size, _f_type, raw in msg.fields:
            raw_b = bytes(raw)
            if len(raw_b) < int(f_size):
                raw_b = raw_b + b"\x00" * (int(f_size) - len(raw_b))
            body.extend(raw_b[: int(f_size)])
        for _d_num, d_size, _d_idx, d_raw in msg.dev_fields:
            body.extend(d_raw[:d_size])

    # Build 14-byte FIT v2.0 header + header CRC + data + file CRC
    eff_proto = max(0x20, proto_ver)
    eff_profile = max(2116, profile_ver)
    header_12 = struct.pack("<BBHI4s", 14, eff_proto, eff_profile, len(body), b".FIT")
    header_crc = struct.pack("<H", fit_crc16(header_12))
    full_header = header_12 + header_crc
    file_crc = struct.pack("<H", fit_crc16(full_header + body))
    return full_header + bytes(body) + file_crc


def fix_mywhoosh_fit_bytes(
    raw_bytes: bytes,
    device_profile: Optional[GarminDeviceProfile] = None,
) -> Tuple[bytes, FitFixReport]:
    """
    Repairs a MyWhoosh .fit payload (raw .fit or .zip containing a .fit):
      - Extracts from .zip if zipped
      - Strips bogus temperature from all Record messages
      - Computes missing/zero Avg/Max/NP Power, Total Work, Avg/Max HR,
        Avg/Max Cadence, Avg/Max Speed, and Calories from 1 Hz records
      - Spoofs file_id (mesg 0) and device_info (mesg 23) as Garmin Venu 4 - 45mm
    """
    # Automatically unwrap ZIP containers if MyWhoosh S3 returned a zipped FIT
    if len(raw_bytes) >= 4 and raw_bytes[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            fit_names = [n for n in zf.namelist() if n.lower().endswith(".fit")]
            if not fit_names:
                fit_names = zf.namelist()
            if not fit_names:
                raise ValueError("ZIP archive from MyWhoosh is empty")
            raw_bytes = zf.read(fit_names[0])

    if device_profile is None:
        device_profile = GarminDeviceProfile(
            display_name="Venu 4 - 45mm",
            product_id=GARMIN_PRODUCT_VENU_4,
            serial_number=UPLOAD_DEVICE_SERIAL,
            software_version=1832,
            part_number="006-B4643-00",
        )

    proto_ver, profile_ver, messages = parse_fit_messages(raw_bytes)

    report = FitFixReport(
        spoofed_device=(
            f"Garmin {device_profile.display_name} "
            f"(product={device_profile.product_id}, serial={device_profile.serial_number})"
        )
    )

    powers: List[int] = []
    heart_rates: List[int] = []
    cadences: List[int] = []
    speeds_mms: List[int] = []
    first_ts: Optional[int] = None
    last_ts: Optional[int] = None
    max_dist_cm: int = 0

    # 1. Inspect & clean Record messages (MESG_RECORD = 20)
    for msg in messages:
        if msg.global_mesg_num == MESG_RECORD:
            report.records_count += 1
            ts = msg.get_uint(253)
            if ts is not None and ts != UINT32_INVALID and ts > 0:
                if first_ts is None or ts < first_ts:
                    first_ts = ts
                if last_ts is None or ts > last_ts:
                    last_ts = ts

            # Strip bogus MyWhoosh temperature field (field 13)
            if msg.remove_field(13):
                report.temps_stripped += 1

            # Power (field 7, uint16)
            pwr = msg.get_uint(7)
            if pwr is not None and pwr != UINT16_INVALID and pwr < 4000:
                powers.append(pwr)

            # Heart rate (field 3, uint8)
            hr = msg.get_uint(3)
            if hr is not None and hr != UINT8_INVALID and 25 < hr < 245:
                heart_rates.append(hr)

            # Cadence (field 4, uint8)
            cad = msg.get_uint(4)
            if cad is not None and cad != UINT8_INVALID and cad < 250:
                cadences.append(cad)

            # Speed (field 6 uint16 or field 73 enhanced_speed uint32, 1000 * m/s)
            spd = msg.get_uint(6)
            if spd is None or spd == UINT16_INVALID:
                spd = msg.get_uint(73)
                if spd == UINT32_INVALID:
                    spd = None
            if spd is not None and 0 <= spd < 50000:
                speeds_mms.append(spd)

            # Distance (field 5, uint32, 100 * m)
            dist = msg.get_uint(5)
            if dist is not None and dist != UINT32_INVALID and dist > max_dist_cm:
                max_dist_cm = dist

    report.power_samples = len(powers)
    report.hr_samples = len(heart_rates)
    report.cadence_samples = len(cadences)

    avg_power = int(round(sum(powers) / len(powers))) if powers else 0
    max_power = max(powers) if powers else 0
    np_power = compute_normalized_power(powers) if powers else 0
    total_work_j = int(sum(powers)) if powers else 0

    avg_hr = int(round(sum(heart_rates) / len(heart_rates))) if heart_rates else 0
    max_hr = max(heart_rates) if heart_rates else 0

    # For average cadence, exclude 0 rpm coasting if non-zero pedaling exists, or use all
    non_zero_cad = [c for c in cadences if c > 0]
    avg_cad = (
        int(round(sum(non_zero_cad) / len(non_zero_cad)))
        if non_zero_cad
        else (int(round(sum(cadences) / len(cadences))) if cadences else 0)
    )
    max_cad = max(cadences) if cadences else 0

    avg_spd_mms = int(round(sum(speeds_mms) / len(speeds_mms))) if speeds_mms else 0
    max_spd_mms = max(speeds_mms) if speeds_mms else 0

    report.avg_power_w = avg_power
    report.max_power_w = max_power
    report.normalized_power_w = np_power
    report.total_work_kj = round(total_work_j / 1000.0, 1)
    report.avg_hr_bpm = avg_hr
    report.max_hr_bpm = max_hr
    report.avg_cadence_rpm = avg_cad
    report.max_cadence_rpm = max_cad
    report.total_distance_km = round(max_dist_cm / 100000.0, 2)

    # 2. Stamp file_id (MESG_FILE_ID = 0) & device_info (MESG_DEVICE_INFO = 23)
    has_file_id = False
    has_primary_device_info = False
    file_created_ts = first_ts or int(time.time()) - FIT_EPOCH_OFFSET

    for msg in messages:
        if msg.global_mesg_num == MESG_FILE_ID:
            has_file_id = True
            tc = msg.get_uint(4)
            if tc is not None and tc != UINT32_INVALID and tc > 0:
                file_created_ts = tc
            else:
                msg.set_uint(4, 4, FIT_UINT32, file_created_ts)
            msg.set_uint(0, 1, FIT_ENUM, 4)  # type = 4 (activity)
            msg.set_uint(1, 2, FIT_UINT16, MANUFACTURER_GARMIN)
            msg.set_uint(2, 2, FIT_UINT16, device_profile.product_id)
            msg.set_uint(3, 4, FIT_UINT32Z, device_profile.serial_number)

        elif msg.global_mesg_num == MESG_DEVICE_INFO:
            dev_idx = msg.get_uint(0)
            if dev_idx in (0, 255, None):
                has_primary_device_info = True
                if msg.get_uint(253) is None:
                    msg.set_uint(253, 4, FIT_UINT32, file_created_ts)
                msg.set_uint(0, 1, FIT_UINT8, 0)  # device_index = 0 (creator)
                msg.set_uint(2, 2, FIT_UINT16, MANUFACTURER_GARMIN)
                msg.set_uint(3, 4, FIT_UINT32Z, device_profile.serial_number)
                msg.set_uint(4, 2, FIT_UINT16, device_profile.product_id)
                msg.set_uint(5, 2, FIT_UINT16, device_profile.software_version)
                msg.set_uint(25, 1, FIT_ENUM, 5)  # source_type = 5 (local)

    if first_ts is not None and first_ts > 0:
        report.start_unix_ts = float(first_ts + FIT_EPOCH_OFFSET)
    elif file_created_ts > 0:
        report.start_unix_ts = float(file_created_ts + FIT_EPOCH_OFFSET)

    if not has_file_id:
        fid = ParsedFitMessage(global_mesg_num=MESG_FILE_ID, arch=0)
        fid.set_uint(3, 4, FIT_UINT32Z, device_profile.serial_number)
        fid.set_uint(4, 4, FIT_UINT32, file_created_ts)
        fid.set_uint(1, 2, FIT_UINT16, MANUFACTURER_GARMIN)
        fid.set_uint(2, 2, FIT_UINT16, device_profile.product_id)
        fid.set_uint(0, 1, FIT_ENUM, 4)
        messages.insert(0, fid)

    if not has_primary_device_info:
        di = ParsedFitMessage(global_mesg_num=MESG_DEVICE_INFO, arch=0)
        di.set_uint(253, 4, FIT_UINT32, file_created_ts)
        di.set_uint(3, 4, FIT_UINT32Z, device_profile.serial_number)
        di.set_uint(2, 2, FIT_UINT16, MANUFACTURER_GARMIN)
        di.set_uint(4, 2, FIT_UINT16, device_profile.product_id)
        di.set_uint(5, 2, FIT_UINT16, device_profile.software_version)
        di.set_uint(0, 1, FIT_UINT8, 0)
        di.set_uint(25, 1, FIT_ENUM, 5)
        insert_idx = 1 if messages and messages[0].global_mesg_num == MESG_FILE_ID else 0
        messages.insert(insert_idx, di)

    # 3. Repair Lap (MESG_LAP = 19) & Session (MESG_SESSION = 18)
    est_kcal = (
        max(1, int(round(total_work_j / 0.24 / 4184.0))) if total_work_j > 0 else 0
    )

    for msg in messages:
        if msg.global_mesg_num == MESG_LAP:
            if powers:
                cur_ap = msg.get_uint(19)
                if cur_ap is None or cur_ap == 0 or cur_ap == UINT16_INVALID:
                    msg.set_uint(19, 2, FIT_UINT16, avg_power)
                cur_mp = msg.get_uint(20)
                if cur_mp is None or cur_mp == 0 or cur_mp == UINT16_INVALID:
                    msg.set_uint(20, 2, FIT_UINT16, max_power)
                cur_np = msg.get_uint(33)
                if (cur_np is None or cur_np == 0 or cur_np == UINT16_INVALID) and np_power > 0:
                    msg.set_uint(33, 2, FIT_UINT16, np_power)
            if heart_rates:
                cur_ahr = msg.get_uint(15)
                if cur_ahr is None or cur_ahr == 0 or cur_ahr == UINT8_INVALID:
                    msg.set_uint(15, 1, FIT_UINT8, avg_hr)
                cur_mhr = msg.get_uint(16)
                if cur_mhr is None or cur_mhr == 0 or cur_mhr == UINT8_INVALID:
                    msg.set_uint(16, 1, FIT_UINT8, max_hr)
            if cadences:
                cur_acad = msg.get_uint(17)
                if cur_acad is None or cur_acad == 0 or cur_acad == UINT8_INVALID:
                    msg.set_uint(17, 1, FIT_UINT8, avg_cad)
                cur_mcad = msg.get_uint(18)
                if cur_mcad is None or cur_mcad == 0 or cur_mcad == UINT8_INVALID:
                    msg.set_uint(18, 1, FIT_UINT8, max_cad)
            if speeds_mms:
                cur_aspd = msg.get_uint(13)
                if cur_aspd is None or cur_aspd == 0 or cur_aspd == UINT16_INVALID:
                    msg.set_uint(13, 2, FIT_UINT16, min(65534, avg_spd_mms))
                cur_mspd = msg.get_uint(14)
                if cur_mspd is None or cur_mspd == 0 or cur_mspd == UINT16_INVALID:
                    msg.set_uint(14, 2, FIT_UINT16, min(65534, max_spd_mms))
            cur_kcal = msg.get_uint(11)
            if (cur_kcal is None or cur_kcal == 0 or cur_kcal == UINT16_INVALID) and est_kcal > 0:
                msg.set_uint(11, 2, FIT_UINT16, min(65534, est_kcal))

        elif msg.global_mesg_num == MESG_SESSION:
            # Ensure Virtual Cycling sport/sub_sport if unset
            cur_sport = msg.get_uint(5)
            if cur_sport is None or cur_sport == UINT8_INVALID:
                msg.set_uint(5, 1, FIT_ENUM, SPORT_CYCLING)
            cur_sub = msg.get_uint(6)
            if cur_sub is None or cur_sub == 0 or cur_sub == UINT8_INVALID:
                msg.set_uint(6, 1, FIT_ENUM, SUB_SPORT_VIRTUAL_ACTIVITY)

            if powers:
                cur_ap = msg.get_uint(20)
                if cur_ap is None or cur_ap == 0 or cur_ap == UINT16_INVALID:
                    msg.set_uint(20, 2, FIT_UINT16, avg_power)
                else:
                    report.avg_power_w = cur_ap
                cur_mp = msg.get_uint(21)
                if cur_mp is None or cur_mp == 0 or cur_mp == UINT16_INVALID:
                    msg.set_uint(21, 2, FIT_UINT16, max_power)
                cur_np = msg.get_uint(34)
                if (cur_np is None or cur_np == 0 or cur_np == UINT16_INVALID) and np_power > 0:
                    msg.set_uint(34, 2, FIT_UINT16, np_power)
                cur_work = msg.get_uint(41)
                if (cur_work is None or cur_work == 0 or cur_work == UINT32_INVALID) and total_work_j > 0:
                    msg.set_uint(41, 4, FIT_UINT32, total_work_j)
            if heart_rates:
                cur_ahr = msg.get_uint(16)
                if cur_ahr is None or cur_ahr == 0 or cur_ahr == UINT8_INVALID:
                    msg.set_uint(16, 1, FIT_UINT8, avg_hr)
                else:
                    report.avg_hr_bpm = cur_ahr
                cur_mhr = msg.get_uint(17)
                if cur_mhr is None or cur_mhr == 0 or cur_mhr == UINT8_INVALID:
                    msg.set_uint(17, 1, FIT_UINT8, max_hr)
            if cadences:
                cur_acad = msg.get_uint(18)
                if cur_acad is None or cur_acad == 0 or cur_acad == UINT8_INVALID:
                    msg.set_uint(18, 1, FIT_UINT8, avg_cad)
                else:
                    report.avg_cadence_rpm = cur_acad
                cur_mcad = msg.get_uint(19)
                if cur_mcad is None or cur_mcad == 0 or cur_mcad == UINT8_INVALID:
                    msg.set_uint(19, 1, FIT_UINT8, max_cad)
            if speeds_mms:
                cur_aspd = msg.get_uint(14)
                if cur_aspd is None or cur_aspd == 0 or cur_aspd == UINT16_INVALID:
                    msg.set_uint(14, 2, FIT_UINT16, min(65534, avg_spd_mms))
                cur_mspd = msg.get_uint(15)
                if cur_mspd is None or cur_mspd == 0 or cur_mspd == UINT16_INVALID:
                    msg.set_uint(15, 2, FIT_UINT16, min(65534, max_spd_mms))

            cur_kcal = msg.get_uint(11)
            if cur_kcal is None or cur_kcal == 0 or cur_kcal == UINT16_INVALID:
                if est_kcal > 0:
                    msg.set_uint(11, 2, FIT_UINT16, min(65534, est_kcal))
                    report.total_calories_kcal = est_kcal
            else:
                report.total_calories_kcal = cur_kcal

            cur_dist = msg.get_uint(9)
            if cur_dist is not None and cur_dist != UINT32_INVALID and cur_dist > 0:
                report.total_distance_km = round(cur_dist / 100000.0, 2)

    fixed_bytes = encode_fit_messages(proto_ver, profile_ver, messages)
    return fixed_bytes, report


def fix_mywhoosh_fit_file(
    input_path: str,
    output_path: str,
    device_profile: Optional[GarminDeviceProfile] = None,
) -> FitFixReport:
    """Reads a local MyWhoosh .fit file, fixes & stamps Venu 4 metadata, and writes output_path."""
    with open(input_path, "rb") as f:
        raw_bytes = f.read()
    fixed_bytes, report = fix_mywhoosh_fit_bytes(raw_bytes, device_profile=device_profile)
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "wb") as f:
        f.write(fixed_bytes)
    report.output_fit_path = output_path
    return report


def inspect_fit_file(path: str) -> str:
    """Returns a human-readable summary of file_id, device_info, session, and record stats."""
    with open(path, "rb") as f:
        raw = f.read()
    proto_ver, profile_ver, messages = parse_fit_messages(raw)
    lines = [
        f"FIT File: {path} ({len(raw)} bytes, proto=0x{proto_ver:02X}, profile={profile_ver})"
    ]
    rec_cnt = 0
    temp_cnt = 0
    for msg in messages:
        if msg.global_mesg_num == MESG_FILE_ID:
            lines.append(
                f"  [file_id]     manufacturer={msg.get_uint(1)}, "
                f"product={msg.get_uint(2)}, serial={msg.get_uint(3)}, type={msg.get_uint(0)}"
            )
        elif msg.global_mesg_num == MESG_DEVICE_INFO:
            lines.append(
                f"  [device_info] idx={msg.get_uint(0)}, manufacturer={msg.get_uint(2)}, "
                f"product={msg.get_uint(4)}, serial={msg.get_uint(3)}, sw={msg.get_uint(5)}, src={msg.get_uint(25)}"
            )
        elif msg.global_mesg_num == MESG_SESSION:
            lines.append(
                f"  [session]     sport={msg.get_uint(5)}, sub_sport={msg.get_uint(6)}, "
                f"avg_power={msg.get_uint(20)}W, max_power={msg.get_uint(21)}W, "
                f"np={msg.get_uint(34)}W, work={msg.get_uint(41)}J, "
                f"avg_hr={msg.get_uint(16)}bpm, avg_cad={msg.get_uint(18)}rpm, kcal={msg.get_uint(11)}"
            )
        elif msg.global_mesg_num == MESG_RECORD:
            rec_cnt += 1
            if msg.get_uint(13) is not None:
                temp_cnt += 1
    lines.append(f"  [records]     total={rec_cnt}, records_with_temperature={temp_cnt}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# MyWhoosh Cloud API Client
# ---------------------------------------------------------------------------
class MyWhooshClient:
    """Handles authentication, ride list fetching, and .fit downloads from MyWhoosh."""

    def __init__(self, token_path: str = MYWHOOSH_TOKEN_PATH):
        self.token_path = os.path.expanduser(token_path)
        self.access_token: str = ""
        self.refresh_token: str = ""
        self.whoosh_id: str = ""
        self.email: str = ""
        self.session = requests.Session()
        self._load_token()

    @property
    def is_authenticated(self) -> bool:
        return bool(self.access_token)

    def get_status_label(self) -> str:
        if not self.is_authenticated:
            return "Not Logged In ([m] or --login)"
        label = self.email or self.whoosh_id or "Saved Token"
        return f"Connected ({label})"

    def _load_token(self):
        # Also check ~/.mywhoosh2garmin/mywhoosh_token.json if present
        candidates = [
            self.token_path,
            os.path.expanduser("~/.mywhoosh2garmin/mywhoosh_token.json"),
        ]
        for path in candidates:
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    tok = str(data.get("access_token") or data.get("AccessToken") or "")
                    if tok:
                        self.access_token = tok
                        self.refresh_token = str(
                            data.get("refresh_token") or data.get("RefreshToken") or ""
                        )
                        self.whoosh_id = str(
                            data.get("whoosh_id") or data.get("WhooshId") or ""
                        )
                        self.email = str(data.get("email") or "")
                        return
                except Exception:
                    pass

    def _save_token(self):
        os.makedirs(os.path.dirname(self.token_path), exist_ok=True)
        payload = {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "whoosh_id": self.whoosh_id,
            "email": self.email,
            "saved_at": int(time.time()),
        }
        with open(self.token_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.chmod(self.token_path, 0o600)

    def set_token(self, token: str) -> Tuple[bool, str]:
        """Use a bearer token copied from the MyWhoosh web portal (localStorage 'webToken')."""
        token = token.strip().strip('"').replace("Bearer ", "")
        if len(token) < 20:
            return False, "That does not look like a token."
        old = self.access_token
        self.access_token = token
        try:
            self.fetch_activities(max_pages=1)
        except Exception as exc:
            self.access_token = old
            return False, f"Token rejected by MyWhoosh: {exc}"
        self._save_token()
        return True, "MyWhoosh token accepted and saved."

    def login(self, email: str, password: str) -> Tuple[bool, str]:
        last = (False, "MyWhoosh login failed")
        for platform in ("Android", "Windows", "iOS"):
            ok, msg = self._login_once(email, password, platform)
            if ok:
                return ok, msg
            last = (ok, msg)
            if "already" not in msg.lower():
                break
        if "already" in last[1].lower():
            last = (
                False,
                last[1]
                + "\n  MyWhoosh allows one game session per account and says it is still"
                " active. Close MyWhoosh on every device, wait ~2 min and retry, or use"
                " the web token option (--token).",
            )
        return last

    def _login_once(self, email: str, password: str, platform: str) -> Tuple[bool, str]:
        payload = {
            "Username": email.strip(),
            "Password": password,
            "Platform": platform,
            "Action": 1001,
            "CorrelationId": str(uuid.uuid4()),
            "DeviceId": str(uuid.uuid4()),
            "Authorization": "",
        }
        try:
            resp = self.session.post(
                MYWHOOSH_LOGIN_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=25,
            )
            if resp.status_code >= 400:
                return (
                    False,
                    f"MyWhoosh HTTP {resp.status_code}: {resp.text[:160]}",
                )
            data = resp.json()
            if not data.get("Success"):
                msg = data.get("Message") or "Invalid email or password"
                return False, f"MyWhoosh login failed: {msg}"
            tok = str(data.get("AccessToken") or "")
            if not tok:
                return False, "MyWhoosh login returned empty AccessToken"
            self.access_token = tok
            self.refresh_token = str(data.get("RefreshToken") or "")
            self.whoosh_id = str(data.get("WhooshId") or "")
            self.email = email.strip()
            self._save_token()
            return True, f"Logged in to MyWhoosh as {self.email} (WhooshId: {self.whoosh_id})"
        except Exception as exc:
            return False, f"MyWhoosh login error: {exc}"

    def fetch_activities(
        self, max_pages: int = 3, days: Optional[int] = None
    ) -> List[MyWhooshActivity]:
        if not self.is_authenticated:
            raise RuntimeError("Not authenticated with MyWhoosh — log in first.")

        url = MYWHOOSH_ACTIVITIES_BASE + "rider/profile/activities"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        cutoff_ts = (
            int(time.time() - days * 86400) if (days is not None and days > 0) else 0
        )

        activities: List[MyWhooshActivity] = []
        page = 1
        while page <= max_pages:
            resp = self.session.post(
                url,
                json={"sortDate": "DESC", "page": page},
                headers=headers,
                timeout=25,
            )
            if resp.status_code == 401:
                raise RuntimeError(
                    "MyWhoosh token expired (HTTP 401). Press [m] or run --login to re-authenticate."
                )
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"MyWhoosh activities HTTP {resp.status_code}: {resp.text[:160]}"
                )

            payload = resp.json()
            data_obj = payload.get("data") or {}
            results = data_obj.get("results") or []
            total_pages = int(data_obj.get("totalPages") or 1)

            stop_early = False
            for item in results:
                if not isinstance(item, dict):
                    continue
                act = MyWhooshActivity(
                    id=str(item.get("id") or ""),
                    title=str(item.get("title") or ""),
                    date_unix=int(float(item.get("date") or 0)),
                    activity_file_id=str(item.get("activityFileId") or ""),
                    distance_km=float(item.get("distance") or 0.0),
                    ride_duration=str(item.get("rideDuration") or ""),
                    avg_power_w=float(item.get("watt") or 0.0),
                    avg_hr_bpm=float(item.get("heartrate") or 0.0),
                    elevation_m=float(item.get("elevation") or 0.0),
                    watt_per_kg=float(item.get("wattPerKg") or 0.0),
                    route_name=str(item.get("routeName") or ""),
                    sport_type=str(item.get("sportType") or ""),
                    start_datetime=str(item.get("startDatetime") or ""),
                )
                if cutoff_ts > 0 and act.start_unix_ts < cutoff_ts:
                    stop_early = True
                    break
                activities.append(act)

            if stop_early or page >= total_pages or not results:
                break
            page += 1

        return activities

    def download_fit_bytes(self, activity_file_id: str) -> bytes:
        if not self.is_authenticated:
            raise RuntimeError("Not authenticated with MyWhoosh — log in first.")
        if not activity_file_id:
            raise ValueError("Activity has no activityFileId on MyWhoosh.")

        url = MYWHOOSH_ACTIVITIES_BASE + "rider/profile/download-activity-file"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        resp = self.session.post(
            url,
            json={"fileId": activity_file_id},
            headers=headers,
            timeout=25,
        )
        if resp.status_code >= 400:
            raise RuntimeError(
                f"MyWhoosh download-activity-file HTTP {resp.status_code}: {resp.text[:160]}"
            )
        payload = resp.json()
        s3_url = str(payload.get("data") or "")
        if not s3_url:
            raise RuntimeError("MyWhoosh returned no pre-signed S3 download URL.")

        s3_resp = self.session.get(s3_url, timeout=30)
        if s3_resp.status_code >= 400:
            raise RuntimeError(f"S3 FIT download HTTP {s3_resp.status_code}")
        return s3_resp.content


# ---------------------------------------------------------------------------
# Synced Rides Registry
# ---------------------------------------------------------------------------
class SyncedRegistry:
    """Tracks which MyWhoosh rides have already been uploaded to Garmin Connect."""

    def __init__(self, path: str = MYWHOOSH_SYNCED_PATH):
        self.path = os.path.expanduser(path)
        self.synced: Dict[str, Dict[str, object]] = {}
        self._load()

    def _load(self):
        if os.path.isfile(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.synced = data
            except Exception:
                pass

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.synced, f, indent=2)

    def is_synced(self, act: MyWhooshActivity) -> bool:
        return (act.id and act.id in self.synced) or (
            act.activity_file_id and act.activity_file_id in self.synced
        )

    def get_garmin_id(self, act: MyWhooshActivity) -> Optional[str]:
        entry = self.synced.get(act.id) or self.synced.get(act.activity_file_id)
        if isinstance(entry, dict) and entry.get("garmin_activity_id"):
            return str(entry["garmin_activity_id"])
        return None

    def mark_synced(
        self,
        act: MyWhooshActivity,
        garmin_activity_id: Optional[str],
        fit_path: str,
    ):
        record = {
            "mywhoosh_id": act.id,
            "activity_file_id": act.activity_file_id,
            "title": act.display_title,
            "date": act.formatted_date,
            "distance_km": act.distance_km,
            "garmin_activity_id": garmin_activity_id,
            "fit_path": fit_path,
            "synced_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        if act.id:
            self.synced[act.id] = record
        if act.activity_file_id:
            self.synced[act.activity_file_id] = record
        self.save()


# ---------------------------------------------------------------------------
# Interactive TUI & Orchestrator
# ---------------------------------------------------------------------------
class MyWhooshGarminApp:
    """Interactive 80-column TUI and CLI orchestrator for MyWhoosh -> Garmin Venu 4 sync."""

    def __init__(
        self,
        activities_dir: str = DEFAULT_ACTIVITIES_DIR,
        token_dir: str = DEFAULT_TOKEN_DIR,
        watch_mode: bool = False,
        watch_interval_s: int = 120,
    ):
        self.activities_dir = os.path.abspath(activities_dir)
        os.makedirs(self.activities_dir, exist_ok=True)

        self.mywhoosh = MyWhooshClient()
        self.garmin = GarminSyncClient(token_dir=token_dir)
        if self.garmin.is_authenticated:
            self.garmin.resolve_garmin_watch_profile("VENU 4")
        self.registry = SyncedRegistry()

        self.activities: List[MyWhooshActivity] = []
        self.cursor: int = 0
        self.watch_mode: bool = watch_mode
        self.watch_interval_s: int = max(30, watch_interval_s)
        self._last_watch_poll: float = 0.0
        self.last_report: Optional[FitFixReport] = None
        self.last_event: str = (
            "Ready — [a] Sync All | [Enter] Sync Selected | [r] Refresh"
        )

        self._stdin_fd: Optional[int] = None
        self._old_term_settings = None
        self._old_term_flags: Optional[int] = None
        self._evdev_fds: List[int] = []
        self._rxbuf: str = ""
        self._running: bool = True

    def refresh_activities(self, days: Optional[int] = None) -> bool:
        if not self.mywhoosh.is_authenticated:
            self.last_event = "Not logged in to MyWhoosh — press [m] to enter MyWhoosh credentials."
            return False
        try:
            self.last_event = "Fetching ride history from MyWhoosh Cloud..."
            self.activities = self.mywhoosh.fetch_activities(max_pages=3, days=days)
            self.cursor = max(0, min(self.cursor, max(0, len(self.activities) - 1)))
            unsynced = sum(1 for a in self.activities if not self.registry.is_synced(a))
            self.last_event = (
                f"Loaded {len(self.activities)} MyWhoosh rides ({unsynced} new/unsynced)."
            )
            return True
        except Exception as exc:
            self.last_event = f"Error fetching MyWhoosh rides: {exc}"
            return False

    def sync_single_activity(
        self, act: MyWhooshActivity, force: bool = False
    ) -> Tuple[bool, str]:
        if not force and self.registry.is_synced(act):
            gid = self.registry.get_garmin_id(act) or "already synced"
            msg = f"Skipped '{act.display_title}' ({act.formatted_date}) — already synced [{gid}]"
            self.last_event = msg
            return True, msg

        if not act.activity_file_id:
            msg = f"Cannot sync '{act.display_title}': no FIT file ID on MyWhoosh server"
            self.last_event = msg
            return False, msg

        try:
            raw_bytes = self.mywhoosh.download_fit_bytes(act.activity_file_id)
            fixed_bytes, report = fix_mywhoosh_fit_bytes(
                raw_bytes, device_profile=self.garmin.device_profile
            )

            ts_dt = datetime.datetime.fromtimestamp(
                report.start_unix_ts or act.start_unix_ts or time.time()
            )
            fit_filename = f"mywhoosh_{ts_dt.strftime('%Y%m%d_%H%M%S')}.fit"
            fit_path = os.path.join(self.activities_dir, fit_filename)
            with open(fit_path, "wb") as f:
                f.write(fixed_bytes)
            report.output_fit_path = fit_path
            self.last_report = report

            res = self.garmin.upload_fit_file(
                fit_path,
                activity_name=act.display_title,
                expected_start_unix_ts=report.start_unix_ts or act.start_unix_ts,
            )

            if res.success or "Duplicate 409" in res.message:
                self.registry.mark_synced(act, res.activity_id, fit_path)
                status = (
                    f"Synced '{act.display_title}' ({act.distance_km:.1f} km, "
                    f"{report.avg_power_w}W, {report.avg_hr_bpm}bpm) as Venu 4 - 45mm"
                )
                if res.activity_id:
                    status += f" [ID: {res.activity_id}]"
                self.last_event = status
                return True, status
            else:
                self.last_event = f"Saved {fit_filename}, Garmin upload failed: {res.message}"
                return False, self.last_event
        except Exception as exc:
            self.last_event = f"Failed syncing '{act.display_title}': {exc}"
            return False, self.last_event

    def sync_all_unsynced(self, days: Optional[int] = None) -> Tuple[int, int]:
        if not self.activities:
            self.refresh_activities(days=days)

        cutoff_ts = (
            time.time() - days * 86400 if (days is not None and days > 0) else 0.0
        )
        pending = [
            a
            for a in reversed(self.activities)
            if not self.registry.is_synced(a)
            and (cutoff_ts == 0.0 or a.start_unix_ts >= cutoff_ts)
            and a.activity_file_id
        ]
        if not pending:
            self.last_event = "All recent MyWhoosh rides are already synced to Garmin Connect!"
            return 0, 0

        ok_count = 0
        fail_count = 0
        for act in pending:
            ok, _msg = self.sync_single_activity(act, force=False)
            if ok:
                ok_count += 1
            else:
                fail_count += 1
        self.last_event = (
            f"Batch sync complete: {ok_count} synced as Garmin Venu 4 - 45mm, {fail_count} failed."
        )
        return ok_count, fail_count

    def sync_last_activity(self, force: bool = False) -> Tuple[bool, str]:
        """Fetches (if needed) and syncs ONLY the single most recent MyWhoosh ride."""
        if not self.activities:
            if not self.mywhoosh.is_authenticated:
                self.last_event = (
                    "Not logged in to MyWhoosh — press [m] or run --login first."
                )
                return False, self.last_event
            try:
                self.activities = self.mywhoosh.fetch_activities(max_pages=1)
            except Exception as exc:
                self.last_event = f"Error fetching latest MyWhoosh ride: {exc}"
                return False, self.last_event

        if not self.activities:
            self.last_event = "No MyWhoosh rides found on your account."
            return False, self.last_event

        self.cursor = 0
        latest = self.activities[0]
        return self.sync_single_activity(latest, force=force)

    # -----------------------------------------------------------------------
    # Terminal Setup & Input Handling
    # -----------------------------------------------------------------------
    def _setup_terminal(self):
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

    def _attach_mouse_wheel(self):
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
                else:
                    os.close(fd)
            except Exception:
                pass

    def _poll_inputs(self):
        # 1. Poll evdev mouse wheel
        for fd in self._evdev_fds:
            try:
                while True:
                    buf = os.read(fd, EVDEV_EVENT_STRUCT.size)
                    if len(buf) < EVDEV_EVENT_STRUCT.size:
                        break
                    _s, _us, ev_type, ev_code, ev_val = EVDEV_EVENT_STRUCT.unpack(buf)
                    if ev_type == EV_REL and ev_code == REL_WHEEL and ev_val != 0:
                        self._move_cursor(-1 if ev_val > 0 else 1)
            except Exception:
                pass

        # 2. Poll terminal stdin
        if self._stdin_fd is None:
            return
        try:
            chunk = os.read(self._stdin_fd, 64).decode("utf-8", errors="ignore")
        except Exception:
            chunk = ""
        if not chunk:
            return
        self._rxbuf += chunk

        while True:
            m = SGR_MOUSE_RE.search(self._rxbuf)
            if not m:
                break
            btn = int(m.group(1))
            self._rxbuf = self._rxbuf[: m.start()] + self._rxbuf[m.end() :]
            if btn == 64:
                self._move_cursor(-1)
            elif btn == 65:
                self._move_cursor(1)

        while self._rxbuf:
            if self._rxbuf.startswith("\x1b"):
                if len(self._rxbuf) == 1:
                    self._rxbuf = ""
                    break
                if self._rxbuf.startswith("\x1b[A"):
                    self._rxbuf = self._rxbuf[3:]
                    self._move_cursor(-1)
                    continue
                if self._rxbuf.startswith("\x1b[B"):
                    self._rxbuf = self._rxbuf[3:]
                    self._move_cursor(1)
                    continue
                self._rxbuf = self._rxbuf[1:]
                continue

            ch = self._rxbuf[0]
            self._rxbuf = self._rxbuf[1:]

            if ch in ("q", "Q", "\x03"):
                self._running = False
                return
            elif ch in ("j", "J"):
                self._move_cursor(1)
            elif ch in ("k", "K"):
                self._move_cursor(-1)
            elif ch.isdigit() and "1" <= ch <= "9":
                idx = int(ch) - 1
                if idx < len(self.activities):
                    self.cursor = idx
            elif ch in ("r", "R"):
                self.refresh_activities()
            elif ch in ("n", "N"):
                self.last_event = "Syncing latest MyWhoosh ride..."
                self._render_dashboard()
                self.sync_last_activity(force=False)
            elif ch in ("a", "A", "s", "S"):
                self._render_dashboard()
                self.sync_all_unsynced()
            elif ch in ("\r", "\n", " "):
                if 0 <= self.cursor < len(self.activities):
                    act = self.activities[self.cursor]
                    self.last_event = f"Syncing '{act.display_title}'..."
                    self._render_dashboard()
                    self.sync_single_activity(act, force=False)
            elif ch in ("f", "F"):
                if 0 <= self.cursor < len(self.activities):
                    act = self.activities[self.cursor]
                    self.last_event = f"Force re-syncing '{act.display_title}'..."
                    self._render_dashboard()
                    self.sync_single_activity(act, force=True)
            elif ch in ("w", "W"):
                self.watch_mode = not self.watch_mode
                state_str = "ENABLED" if self.watch_mode else "DISABLED"
                self.last_event = f"Auto-Watch Mode {state_str} (polls every {self.watch_interval_s}s)"
                self._last_watch_poll = 0.0
            elif ch in ("m", "M"):
                self._run_inline_mywhoosh_login()
            elif ch in ("l", "L"):
                self._run_inline_garmin_login()

    def _move_cursor(self, delta: int):
        if not self.activities:
            self.cursor = 0
            return
        self.cursor = max(0, min(len(self.activities) - 1, self.cursor + delta))

    def _run_inline_mywhoosh_login(self):
        self._restore_terminal()
        try:
            interactive_mywhoosh_login(self.mywhoosh)
            if self.mywhoosh.is_authenticated:
                self.refresh_activities()
        finally:
            self._setup_terminal()

    def _run_inline_garmin_login(self):
        self._restore_terminal()
        try:
            interactive_cli_login(self.garmin.token_dir)
            self.garmin._load_tokens()
            self.garmin.resolve_garmin_watch_profile("VENU 4")
        finally:
            self._setup_terminal()

    # -----------------------------------------------------------------------
    # Strict <= 79-col x 24-row TUI Dashboard
    # -----------------------------------------------------------------------
    def _render_dashboard(self):
        sep_eq = "=" * 79
        sep_dash = "-" * 79
        prof = self.garmin.device_profile
        watch_str = (
            f"ON ({self.watch_interval_s}s)" if self.watch_mode else "OFF ([w])"
        )

        lines = [
            "\033[H\033[J" + sep_eq,
            "  ANYTHING TO GARMIN • MyWhoosh Virtual Cycling -> Garmin Venu 4 - 45mm Sync",
            sep_eq,
            f"  MYWHOOSH CLOUD API  : {self.mywhoosh.get_status_label()} | Watch: {watch_str}"[:79],
            f"  GARMIN CONNECT SYNC : {self.garmin.get_status_label()}"[:79],
            f"  SPOOFED FIT DEVICE  : Garmin {prof.display_name} (ID: {prof.product_id} | SN: {prof.serial_number})"[:79],
            sep_dash,
            "   #  Date             Ride Title             Dist    Time    AvgW  HR  Status"[:79],
            sep_dash,
        ]

        max_rows = 7
        if not self.activities:
            lines.append(
                "      (No MyWhoosh rides loaded yet — press [m] to login or [r] to refresh)"[:79]
            )
            for _ in range(max_rows - 1):
                lines.append("")
        else:
            start_idx = max(
                0,
                min(
                    self.cursor - max_rows // 2,
                    max(0, len(self.activities) - max_rows),
                ),
            )
            visible = self.activities[start_idx : start_idx + max_rows]
            for idx_offset, act in enumerate(visible):
                real_idx = start_idx + idx_offset
                ptr = "->" if real_idx == self.cursor else "  "
                num = real_idx + 1
                date_col = act.formatted_date[:16].ljust(16)
                title_col = act.display_title[:21].ljust(21)
                dist_col = f"{act.distance_km:5.1f}k"
                dur_col = act.formatted_duration[:7].rjust(7)
                pwr_col = f"{int(round(act.avg_power_w)):3d}W"
                hr_col = f"{int(round(act.avg_hr_bpm)):3d}" if act.avg_hr_bpm > 0 else " --"
                if self.registry.is_synced(act):
                    st_col = "SYNCED"
                else:
                    st_col = " *NEW*"
                row_str = f"  {ptr}{num:<2d}{date_col} {title_col} {dist_col} {dur_col} {pwr_col} {hr_col} {st_col}"
                lines.append(row_str[:79])
            for _ in range(max_rows - len(visible)):
                lines.append("")

        lines.append(sep_dash)
        if self.last_report is not None:
            r = self.last_report
            lines.append(
                f"  LAST FIXED FIT : {os.path.basename(r.output_fit_path)} ({r.records_count}s | -{r.temps_stripped} fake temps)"[:79]
            )
            lines.append(
                f"  METRICS & VENU4: Avg {r.avg_power_w}W (NP {r.normalized_power_w}W / Max {r.max_power_w}W) | {r.total_work_kj:.1f}kJ | HR {r.avg_hr_bpm}bpm | {r.avg_cadence_rpm}rpm"[:79]
            )
        else:
            lines.append(
                "  FIT REPAIRS    : Strips fake temp + fixes Avg/Max/NP Power, Work, HR & Cad"[:79]
            )
            lines.append(
                "  VENU 4 STAMP   : Rewrites file_id & device_info -> Garmin Venu 4 - 45mm"[:79]
            )

        lines.extend(
            [
                sep_dash,
                f"  Last Event     : {self.last_event}"[:79],
                sep_eq,
                "  SYNC : [n] Sync Last | [a/s] Sync All Unsynced | [Enter] Selected | [f] Force"[:79],
                "  KEYS : [↑↓/jk/Wheel] Select | [r] Refresh | [w] Watch | [m] Login | [q] Quit"[:79],
            ]
        )
        sys.stdout.write("\n".join(lines))
        sys.stdout.flush()

    def run_tui(self):
        self._attach_mouse_wheel()
        self._setup_terminal()

        def _sig_handler(_sig, _frame):
            self._running = False

        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)

        try:
            if self.mywhoosh.is_authenticated:
                self._render_dashboard()
                self.refresh_activities()
                self._last_watch_poll = time.monotonic()

            while self._running:
                self._poll_inputs()
                now = time.monotonic()
                if (
                    self.watch_mode
                    and self.mywhoosh.is_authenticated
                    and (now - self._last_watch_poll) >= self.watch_interval_s
                ):
                    self._last_watch_poll = now
                    if self.refresh_activities(days=7):
                        self.sync_all_unsynced(days=7)

                self._render_dashboard()
                time.sleep(0.12)
        finally:
            self._restore_terminal()
            for fd in self._evdev_fds:
                try:
                    os.close(fd)
                except Exception:
                    pass


def interactive_mywhoosh_login(client: Optional[MyWhooshClient] = None) -> int:
    """Interactive terminal prompt for MyWhoosh email & password."""
    if client is None:
        client = MyWhooshClient()
    print("========================================================================")
    print("  MYWHOOSH ACCOUNT LOGIN (AnythingToGarmin)")
    print("========================================================================")
    print(f"  Token will be saved to: {client.token_path}")
    print("------------------------------------------------------------------------")
    email = input("  MyWhoosh Email   : ").strip()
    if not email:
        print("  Aborted (empty email).")
        return 1
    password = getpass.getpass("  MyWhoosh Password: ")
    if not password:
        print("  Aborted (empty password).")
        return 1
    print("  Authenticating with MyWhoosh Cloud...")
    ok, msg = client.login(email, password)
    print(f"  Result: {msg}")
    if not ok:
        ans = input("  Paste a web-portal token instead? [y/N]: ").strip().lower()
        if ans == "y":
            return interactive_token_login(client)
    return 0 if ok else 1


def interactive_token_login(client: Optional[MyWhooshClient] = None) -> int:
    """Log in with a token copied from the MyWhoosh website (no game-session lock)."""
    if client is None:
        client = MyWhooshClient()
    print("  1. Log in at https://event.mywhoosh.com/auth/login in your browser")
    print("  2. Press F12 > Application (Storage) > Local Storage > event.mywhoosh.com")
    print("  3. Copy the value of 'webToken'")
    tok = getpass.getpass("  webToken: ")
    ok, msg = client.set_token(tok)
    print(f"  Result: {msg}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sync MyWhoosh rides to Garmin Connect stamped as your Garmin Venu 4 - 45mm"
    )
    parser.add_argument(
        "--login",
        action="store_true",
        help="Log in to your MyWhoosh account and cache the session token",
    )
    parser.add_argument(
        "--token",
        action="store_true",
        help="Log in with a webToken copied from the MyWhoosh website instead of password",
    )
    parser.add_argument(
        "--garmin-login",
        action="store_true",
        help="Log in to Garmin Connect and cache OAuth tokens",
    )
    parser.add_argument(
        "--last",
        "--sync-last",
        dest="sync_last",
        action="store_true",
        help="Fetch, fix (as Venu 4 - 45mm), and sync ONLY the single most recent MyWhoosh ride",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-upload when used with --last even if already marked synced locally",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Non-interactively fetch, fix (as Venu 4 - 45mm), and sync all unsynced MyWhoosh rides",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of days of MyWhoosh history to check when running --sync (default: 30)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Start in auto-watch mode (polls MyWhoosh and auto-syncs new rides)",
    )
    parser.add_argument(
        "--fit-file",
        default="",
        help="Fix a local MyWhoosh .fit file, stamp with Venu 4 - 45mm, and upload to Garmin Connect",
    )
    parser.add_argument(
        "--title",
        default="MyWhoosh Virtual Ride",
        help="Activity title when uploading a local --fit-file (default: 'MyWhoosh Virtual Ride')",
    )
    parser.add_argument(
        "--inspect",
        default="",
        help="Inspect file_id, device_info, session, and record stats of a .fit file",
    )
    args = parser.parse_args()

    if args.inspect:
        print(inspect_fit_file(args.inspect))
        return 0

    if args.garmin_login:
        return interactive_cli_login()

    if args.token:
        return interactive_token_login()

    if args.login:
        return interactive_mywhoosh_login()

    if args.fit_file:
        if not os.path.isfile(args.fit_file):
            print(f"Error: FIT file not found: {args.fit_file}")
            return 1
        garmin = GarminSyncClient()
        if garmin.is_authenticated:
            garmin.resolve_garmin_watch_profile("VENU 4")
        base_name = os.path.splitext(os.path.basename(args.fit_file))[0]
        out_path = os.path.join(
            DEFAULT_ACTIVITIES_DIR, f"{base_name}_venu4_fixed.fit"
        )
        report = fix_mywhoosh_fit_file(
            args.fit_file, out_path, device_profile=garmin.device_profile
        )
        print(f"Fixed & stamped FIT saved to: {out_path}")
        print(
            f"  Device   : {report.spoofed_device}\n"
            f"  Records  : {report.records_count} ({report.temps_stripped} fake temperatures stripped)\n"
            f"  Power    : Avg {report.avg_power_w} W | Max {report.max_power_w} W | NP {report.normalized_power_w} W | Work {report.total_work_kj:.1f} kJ\n"
            f"  HR & Cad : Avg {report.avg_hr_bpm} bpm (Max {report.max_hr_bpm}) | Avg {report.avg_cadence_rpm} rpm (Max {report.max_cadence_rpm})"
        )
        res = garmin.upload_fit_file(
            out_path,
            activity_name=args.title,
            expected_start_unix_ts=report.start_unix_ts,
        )
        print(f"Garmin Upload: {res.message}")
        return 0 if res.success else 1

    app = MyWhooshGarminApp(watch_mode=args.watch)
    if args.sync_last:
        if not app.mywhoosh.is_authenticated:
            print("Not logged in to MyWhoosh yet.")
            if interactive_mywhoosh_login(app.mywhoosh) != 0:
                return 1
        ok, msg = app.sync_last_activity(force=args.force)
        print(msg)
        return 0 if ok else 1

    if args.sync:
        if not app.mywhoosh.is_authenticated:
            print("Not logged in to MyWhoosh yet.")
            if interactive_mywhoosh_login(app.mywhoosh) != 0:
                return 1
        if not app.refresh_activities(days=args.days):
            print(app.last_event)
            return 1
        ok_cnt, fail_cnt = app.sync_all_unsynced(days=args.days)
        print(app.last_event)
        return 0 if fail_cnt == 0 else 1

    app.run_tui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
