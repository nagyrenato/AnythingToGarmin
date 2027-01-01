#!/usr/bin/env python3
"""
Pure-Python Garmin FIT Activity File Encoder (Zero External Dependencies)
=========================================================================
Generates standards-compliant binary Garmin FIT v2.0 activity files (.fit)
for Treadmill Walking (sport=11, sub_sport=1) or Treadmill Running (sport=1, sub_sport=1).

Includes:
  - 14-byte FIT file header with header CRC-16
  - file_id (Global Mesg 0)
  - device_info (Global Mesg 23) — primary recorder + optional BLE HR sensor (e.g. Garmin Venu 4)
  - event (Global Mesg 21) — timer start & timer stop
  - record (Global Mesg 20) — 1 Hz telemetry stream (timestamp, distance, speed,
    enhanced_speed, altitude, enhanced_altitude, heart_rate, cadence, power, grade, calories)
  - lap (Global Mesg 19) — summary metrics
  - session (Global Mesg 18) — activity session summary for Garmin Connect
  - activity (Global Mesg 34) — top-level activity summary
  - 2-byte trailing file CRC-16
"""

from __future__ import annotations

import datetime
import os
import struct
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# FIT Epoch: 1989-12-31 00:00:00 UTC (631065600 seconds after Unix epoch)
FIT_EPOCH_OFFSET = 631065600

# Base Types (FIT Protocol v2.0)
FIT_ENUM = 0x00
FIT_SINT8 = 0x01
FIT_UINT8 = 0x02
FIT_SINT16 = 0x83
FIT_UINT16 = 0x84
FIT_SINT32 = 0x85
FIT_UINT32 = 0x86
FIT_STRING = 0x07
FIT_UINT32Z = 0x8C

# Invalid Sentinels
UINT8_INVALID = 0xFF
SINT16_INVALID = 0x7FFF
UINT16_INVALID = 0xFFFF
SINT32_INVALID = 0x7FFFFFFF
UINT32_INVALID = 0xFFFFFFFF
UINT32Z_INVALID = 0x00000000

# Global Message Numbers
MESG_FILE_ID = 0
MESG_SPORT = 12
MESG_SESSION = 18
MESG_LAP = 19
MESG_RECORD = 20
MESG_EVENT = 21
MESG_DEVICE_INFO = 23
MESG_ACTIVITY = 34

# Sport & SubSport Enums
SPORT_RUNNING = 1
SPORT_CYCLING = 2
SPORT_FITNESS_EQUIPMENT = 4
SPORT_WALKING = 11
SPORT_ROWING = 15
SUB_SPORT_GENERIC = 0
SUB_SPORT_TREADMILL = 1
SUB_SPORT_INDOOR_CYCLING = 6
SUB_SPORT_ROAD = 7
SUB_SPORT_INDOOR_ROWING = 14
SUB_SPORT_INDOOR_WALKING = 30
SUB_SPORT_VIRTUAL_ACTIVITY = 58

# Garmin Manufacturer & Device Constants
MANUFACTURER_GARMIN = 1
# Venu 4 - 45mm (partNumber 006-B4643-00 -> product_id 4643)
GARMIN_PRODUCT_VENU_4 = 4643
GARMIN_PRODUCT_TREADMILL_BRIDGE = 65534


@dataclass
class WalkRecordSample:
    """Single 1 Hz data point recorded during a treadmill walk/run."""

    unix_timestamp: float
    elapsed_s: float
    speed_kmh: float
    distance_m: float
    incline_pct: float = 0.0
    altitude_m: float = 100.0
    heart_rate_bpm: Optional[int] = None
    cadence_spm: Optional[int] = None  # Steps/min (walk/run) or Strokes/min (rowing)
    power_watts: Optional[int] = None
    resistance_level: Optional[int] = None
    calories_kcal: int = 0
    steps_total: int = 0


@dataclass
class WalkLapSummary:
    """Per-block lap summary for structured indoor rowing / treadmill workouts."""

    start_unix_ts: float
    end_unix_ts: float
    elapsed_s: float
    timer_s: float
    distance_m: float
    calories_kcal: int
    ascent_m: float = 0.0
    descent_m: float = 0.0
    total_strides: int = 0
    avg_speed_mps: float = 0.0
    max_speed_mps: float = 0.0
    avg_hr: Optional[int] = None
    max_hr: Optional[int] = None
    avg_cadence: Optional[int] = None
    max_cadence: Optional[int] = None
    avg_power: Optional[int] = None
    max_power: Optional[int] = None
    lap_trigger: int = 7


@dataclass
class WalkSessionSummary:
    """Complete recorded walk or indoor rowing session ready to encode into a .fit file."""

    start_unix_ts: float
    end_unix_ts: float
    total_elapsed_s: float
    total_timer_s: float
    total_distance_m: float
    total_calories_kcal: int
    total_ascent_m: float
    total_descent_m: float
    total_steps: int  # Total steps (walk/run) or Total strokes (rowing)
    total_work_joules: int = 0
    treadmill_name: str = "FTMS Treadmill"
    hr_device_name: str = "Garmin Venu 4 - 45mm"
    activity_name: str = "Virtual Walk"
    sport: int = SPORT_WALKING
    sub_sport: int = SUB_SPORT_VIRTUAL_ACTIVITY
    garmin_product_id: int = GARMIN_PRODUCT_VENU_4
    garmin_serial_number: int = 3443663310
    garmin_software_version: int = 1832
    samples: List[WalkRecordSample] = field(default_factory=list)
    laps: List[WalkLapSummary] = field(default_factory=list)


def fit_crc16(data: bytes, crc: int = 0) -> int:
    """Computes standard Garmin FIT CRC-16 over a byte buffer."""
    crc_table = (
        0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
    )
    for byte in data:
        tmp = crc_table[crc & 0x0F]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ crc_table[byte & 0x0F]
        tmp = crc_table[crc & 0x0F]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ crc_table[(byte >> 4) & 0x0F]
    return crc & 0xFFFF


def unix_to_fit_timestamp(unix_ts: float) -> int:
    """Converts Unix epoch seconds to FIT epoch seconds (since 1989-12-31 00:00:00 UTC)."""
    return max(0, int(round(unix_ts)) - FIT_EPOCH_OFFSET)


def _build_definition_message(
    local_mesg_num: int,
    global_mesg_num: int,
    fields: List[Tuple[int, int, int]],
) -> bytes:
    """
    Builds a FIT Definition Message (normal header with bit 6 = 1).
    fields: list of (field_def_num, size_bytes, base_type)
    """
    header = 0x40 | (local_mesg_num & 0x0F)
    out = bytearray(
        struct.pack("<BBBH B", header, 0, 0, global_mesg_num, len(fields))
    )
    for field_num, size, base_type in fields:
        out.extend(struct.pack("<BBB", field_num, size, base_type))
    return bytes(out)


def _build_data_message(local_mesg_num: int, payload: bytes) -> bytes:
    """Builds a FIT Data Message (normal header with bit 6 = 0)."""
    header = local_mesg_num & 0x0F
    return bytes([header]) + payload


def encode_walk_fit_bytes(session: WalkSessionSummary) -> bytes:
    """
    Encodes a WalkSessionSummary and its 1 Hz samples into a complete, valid
    binary Garmin .fit activity file.
    """
    body = bytearray()

    start_fit_ts = unix_to_fit_timestamp(session.start_unix_ts)
    end_fit_ts = max(start_fit_ts + 1, unix_to_fit_timestamp(session.end_unix_ts))

    # Local timezone offset for activity.local_timestamp
    local_offset_s = int(
        datetime.datetime.now(datetime.timezone.utc).astimezone().utcoffset().total_seconds()
    )
    local_end_fit_ts = end_fit_ts + local_offset_s

    # -----------------------------------------------------------------------
    # 1. file_id (Local 0, Global 0)
    # -----------------------------------------------------------------------
    file_id_fields = [
        (3, 4, FIT_UINT32Z),  # serial_number
        (4, 4, FIT_UINT32),   # time_created
        (1, 2, FIT_UINT16),   # manufacturer
        (2, 2, FIT_UINT16),   # product
        (5, 2, FIT_UINT16),   # number
        (0, 1, FIT_ENUM),     # type (4 = activity)
    ]
    body.extend(_build_definition_message(0, MESG_FILE_ID, file_id_fields))
    body.extend(
        _build_data_message(
            0,
            struct.pack(
                "<IIHHHB",
                session.garmin_serial_number & 0xFFFFFFFF,
                start_fit_ts,
                MANUFACTURER_GARMIN,
                session.garmin_product_id & 0xFFFF,
                0,
                4,  # Activity file type
            ),
        )
    )

    # -----------------------------------------------------------------------
    # 2. device_info (Local 1, Global 23)
    # -----------------------------------------------------------------------
    dev_info_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (3, 4, FIT_UINT32Z),   # serial_number
        (2, 2, FIT_UINT16),    # manufacturer
        (4, 2, FIT_UINT16),    # product
        (5, 2, FIT_UINT16),    # software_version
        (0, 1, FIT_UINT8),     # device_index (0 = creator)
        (25, 1, FIT_ENUM),     # source_type (5 = local)
    ]
    body.extend(_build_definition_message(1, MESG_DEVICE_INFO, dev_info_fields))
    body.extend(
        _build_data_message(
            1,
            struct.pack(
                "<IIHHHBB",
                start_fit_ts,
                session.garmin_serial_number & 0xFFFFFFFF,
                MANUFACTURER_GARMIN,
                session.garmin_product_id & 0xFFFF,
                session.garmin_software_version & 0xFFFF,
                0,   # creator
                5,   # source_type = local
            ),
        )
    )

    # -----------------------------------------------------------------------
    # 2b. sport (Local 7, Global 12) — Tags activity name & Virtual SubSport
    # -----------------------------------------------------------------------
    name_bytes = session.activity_name.encode("utf-8")[:23]
    name_padded = name_bytes + b"\x00" * (24 - len(name_bytes))
    sport_fields = [
        (0, 1, FIT_ENUM),     # sport
        (1, 1, FIT_ENUM),     # sub_sport (58 = virtual_activity)
        (3, 24, FIT_STRING),  # name ("Virtual Walk")
    ]
    body.extend(_build_definition_message(7, MESG_SPORT, sport_fields))
    body.extend(
        _build_data_message(
            7,
            struct.pack("<BB24s", session.sport, session.sub_sport, name_padded),
        )
    )

    # -----------------------------------------------------------------------
    # 3. event (Local 2, Global 21) — Timer Start
    # -----------------------------------------------------------------------
    event_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (0, 1, FIT_ENUM),      # event (0 = timer)
        (1, 1, FIT_ENUM),      # event_type (0 = start, 4 = stop_all)
        (4, 1, FIT_UINT8),     # event_group
    ]
    body.extend(_build_definition_message(2, MESG_EVENT, event_fields))
    body.extend(
        _build_data_message(
            2,
            struct.pack("<IBBB", start_fit_ts, 0, 0, 0),
        )
    )

    # -----------------------------------------------------------------------
    # 4. record (Local 3, Global 20) — 1 Hz Telemetry Stream
    # -----------------------------------------------------------------------
    # Fields:
    # 253: timestamp (uint32)
    # 5:   distance (uint32, scale 100 -> cm)
    # 73:  enhanced_speed (uint32, scale 1000 -> mm/s)
    # 78:  enhanced_altitude (uint32, scale 5, offset 500)
    # 6:   speed (uint16, scale 1000 -> mm/s)
    # 2:   altitude (uint16, scale 5, offset 500)
    # 7:   power (uint16, watts)
    # 9:   grade (sint16, scale 100 -> 0.01 %)
    # 33:  calories (uint16, kcal)
    # 3:   heart_rate (uint8, bpm)
    # 4:   cadence (uint8, strides/min for walk/run OR strokes/min for rowing)
    # 10:  resistance (uint8, 1..254 resistance level)
    record_fields = [
        (253, 4, FIT_UINT32),
        (5, 4, FIT_UINT32),
        (73, 4, FIT_UINT32),
        (78, 4, FIT_UINT32),
        (6, 2, FIT_UINT16),
        (2, 2, FIT_UINT16),
        (7, 2, FIT_UINT16),
        (9, 2, FIT_SINT16),
        (33, 2, FIT_UINT16),
        (3, 1, FIT_UINT8),
        (4, 1, FIT_UINT8),
        (10, 1, FIT_UINT8),
    ]
    body.extend(_build_definition_message(3, MESG_RECORD, record_fields))

    # Ensure at least 2 samples exist even for a very short test walk
    samples = list(session.samples)
    if not samples:
        samples = [
            WalkRecordSample(
                unix_timestamp=session.start_unix_ts,
                elapsed_s=0.0,
                speed_kmh=0.0,
                distance_m=0.0,
            ),
            WalkRecordSample(
                unix_timestamp=session.end_unix_ts,
                elapsed_s=max(1.0, session.total_timer_s),
                speed_kmh=0.0,
                distance_m=session.total_distance_m,
                calories_kcal=session.total_calories_kcal,
            ),
        ]

    max_speed_mms = 0
    hr_values: List[int] = []
    cad_values: List[int] = []
    pwr_values: List[int] = []
    last_fit_ts = start_fit_ts - 1

    for sample in samples:
        rec_ts = max(last_fit_ts + 1, unix_to_fit_timestamp(sample.unix_timestamp))
        last_fit_ts = rec_ts

        dist_cm = max(0, int(round(sample.distance_m * 100.0)))
        speed_mps = max(0.0, sample.speed_kmh / 3.6)
        speed_mms = max(0, min(65534, int(round(speed_mps * 1000.0))))
        max_speed_mms = max(max_speed_mms, speed_mms)

        alt_scaled = max(0, min(65534, int(round((sample.altitude_m + 500.0) * 5.0))))
        grade_scaled = max(-32767, min(32766, int(round(sample.incline_pct * 100.0))))
        kcal = max(0, min(65534, int(sample.calories_kcal)))

        if sample.heart_rate_bpm is not None and 25 <= sample.heart_rate_bpm <= 250:
            hr_byte = int(sample.heart_rate_bpm)
            hr_values.append(hr_byte)
        else:
            hr_byte = UINT8_INVALID

        if sample.cadence_spm is not None and sample.cadence_spm > 0:
            if session.sport == SPORT_ROWING:
                # FIT rowing cadence is direct strokes/min (1 unit = 1 stroke/min)
                cad_byte = max(1, min(254, int(round(sample.cadence_spm))))
            else:
                # FIT walking/running cadence is strides/min (half of steps/min)
                cad_byte = max(1, min(254, int(round(sample.cadence_spm / 2.0))))
            cad_values.append(cad_byte)
        else:
            cad_byte = UINT8_INVALID

        if sample.power_watts is not None and sample.power_watts >= 0:
            pwr_val = max(0, min(65534, int(sample.power_watts)))
            pwr_values.append(pwr_val)
        else:
            pwr_val = UINT16_INVALID

        if sample.resistance_level is not None and 1 <= sample.resistance_level <= 254:
            res_byte = int(sample.resistance_level)
        else:
            res_byte = UINT8_INVALID

        body.extend(
            _build_data_message(
                3,
                struct.pack(
                    "<IIIIHHHhHBBB",
                    rec_ts,
                    dist_cm,
                    speed_mms,
                    alt_scaled,
                    speed_mms,
                    alt_scaled,
                    pwr_val,
                    grade_scaled,
                    kcal,
                    hr_byte,
                    cad_byte,
                    res_byte,
                ),
            )
        )

    end_fit_ts = max(end_fit_ts, last_fit_ts)

    # -----------------------------------------------------------------------
    # 5. event (Local 2, Global 21) — Timer Stop
    # -----------------------------------------------------------------------
    body.extend(
        _build_data_message(
            2,
            struct.pack("<IBBB", end_fit_ts, 0, 4, 0),  # event=0 (timer), type=4 (stop_all)
        )
    )

    # Compute aggregates
    elapsed_ms = max(1000, int(round(session.total_elapsed_s * 1000.0)))
    timer_ms = max(1000, int(round(session.total_timer_s * 1000.0)))
    total_dist_cm = max(0, int(round(session.total_distance_m * 100.0)))
    avg_speed_mps = (
        session.total_distance_m / session.total_timer_s
        if session.total_timer_s > 0
        else 0.0
    )
    avg_speed_mms = max(0, min(65534, int(round(avg_speed_mps * 1000.0))))
    max_speed_mms = max(avg_speed_mms, max_speed_mms)

    avg_hr = int(round(sum(hr_values) / len(hr_values))) if hr_values else UINT8_INVALID
    max_hr = max(hr_values) if hr_values else UINT8_INVALID
    avg_cad = int(round(sum(cad_values) / len(cad_values))) if cad_values else UINT8_INVALID
    max_cad = max(cad_values) if cad_values else UINT8_INVALID
    avg_pwr = int(round(sum(pwr_values) / len(pwr_values))) if pwr_values else UINT16_INVALID
    max_pwr = max(pwr_values) if pwr_values else UINT16_INVALID

    total_kcal = max(0, min(65534, int(session.total_calories_kcal)))
    total_ascent = max(0, min(65534, int(round(session.total_ascent_m))))
    total_descent = max(0, min(65534, int(round(session.total_descent_m))))

    effective_steps = int(session.total_steps)
    if effective_steps <= 0 and cad_values:
        if session.sport == SPORT_ROWING:
            effective_steps = int(round(sum(c / 60.0 for c in cad_values)))
        else:
            # Fallback: compute total steps from recorded cadence (cad_values are strides/min = spm / 2)
            effective_steps = int(round(sum(c * 2.0 / 60.0 for c in cad_values)))

    if effective_steps > 0:
        if session.sport == SPORT_ROWING:
            # In SPORT_ROWING (15), field 10 (total_cycles / total_strokes) is 1 unit = 1 stroke
            total_strides = max(1, int(round(effective_steps)))
        else:
            # In SPORT_WALKING / SPORT_RUNNING, field 10 (total_strides) is steps / 2
            total_strides = max(1, int(round(effective_steps / 2.0)))
    else:
        total_strides = UINT32_INVALID

    total_work_j = (
        int(session.total_work_joules)
        if session.total_work_joules > 0
        else (int(round(sum(pwr_values))) if pwr_values else UINT32_INVALID)
    )

    # -----------------------------------------------------------------------
    # 6. lap (Local 4, Global 19)
    # -----------------------------------------------------------------------
    lap_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (2, 4, FIT_UINT32),    # start_time
        (7, 4, FIT_UINT32),    # total_elapsed_time (ms)
        (8, 4, FIT_UINT32),    # total_timer_time (ms)
        (9, 4, FIT_UINT32),    # total_distance (cm)
        (10, 4, FIT_UINT32),   # total_strides
        (110, 4, FIT_UINT32),  # enhanced_avg_speed (mm/s)
        (111, 4, FIT_UINT32),  # enhanced_max_speed (mm/s)
        (254, 2, FIT_UINT16),  # message_index
        (11, 2, FIT_UINT16),   # total_calories (kcal)
        (13, 2, FIT_UINT16),   # avg_speed (mm/s)
        (14, 2, FIT_UINT16),   # max_speed (mm/s)
        (19, 2, FIT_UINT16),   # avg_power (W)
        (20, 2, FIT_UINT16),   # max_power (W)
        (21, 2, FIT_UINT16),   # total_ascent (m)
        (22, 2, FIT_UINT16),   # total_descent (m)
        (0, 1, FIT_ENUM),      # event (9 = lap)
        (1, 1, FIT_ENUM),      # event_type (1 = stop)
        (15, 1, FIT_UINT8),    # avg_heart_rate
        (16, 1, FIT_UINT8),    # max_heart_rate
        (17, 1, FIT_UINT8),    # avg_cadence
        (18, 1, FIT_UINT8),    # max_cadence
        (24, 1, FIT_ENUM),     # lap_trigger (7 = session_end)
        (25, 1, FIT_ENUM),     # sport
        (39, 1, FIT_ENUM),     # sub_sport
    ]
    body.extend(_build_definition_message(4, MESG_LAP, lap_fields))
    laps_to_write = list(session.laps) if session.laps else [
        WalkLapSummary(
            start_unix_ts=session.start_unix_ts,
            end_unix_ts=session.end_unix_ts,
            elapsed_s=session.total_elapsed_s,
            timer_s=session.total_timer_s,
            distance_m=session.total_distance_m,
            calories_kcal=total_kcal,
            ascent_m=session.total_ascent_m,
            descent_m=session.total_descent_m,
            total_strides=0 if total_strides == UINT32_INVALID else int(total_strides),
            avg_speed_mps=avg_speed_mps,
            max_speed_mps=max_speed_mms / 1000.0,
            avg_hr=avg_hr if avg_hr != UINT8_INVALID else None,
            max_hr=max_hr if max_hr != UINT8_INVALID else None,
            avg_cadence=avg_cad if avg_cad != UINT8_INVALID else None,
            max_cadence=max_cad if max_cad != UINT8_INVALID else None,
            avg_power=avg_pwr if avg_pwr != UINT16_INVALID else None,
            max_power=max_pwr if max_pwr != UINT16_INVALID else None,
            lap_trigger=7,
        )
    ]
    for lap_idx, lap in enumerate(laps_to_write):
        l_start_ts = unix_to_fit_timestamp(lap.start_unix_ts)
        l_end_ts = max(l_start_ts + 1, unix_to_fit_timestamp(lap.end_unix_ts))
        l_elapsed_ms = max(1000, int(round(lap.elapsed_s * 1000.0)))
        l_timer_ms = max(1000, int(round(lap.timer_s * 1000.0)))
        l_dist_cm = max(0, int(round(lap.distance_m * 100.0)))
        l_strides = (
            int(lap.total_strides)
            if (session.laps or total_strides != UINT32_INVALID)
            else UINT32_INVALID
        )
        l_avg_spd = max(0, min(65534, int(round(lap.avg_speed_mps * 1000.0))))
        l_max_spd = max(l_avg_spd, max(0, min(65534, int(round(lap.max_speed_mps * 1000.0)))))
        body.extend(
            _build_data_message(
                4,
                struct.pack(
                    "<IIIIIIIIHHHHHHHHBBBBBBBBB",
                    l_end_ts,
                    l_start_ts,
                    l_elapsed_ms,
                    l_timer_ms,
                    l_dist_cm,
                    l_strides,
                    l_avg_spd,
                    l_max_spd,
                    lap_idx,
                    max(0, min(65534, int(lap.calories_kcal))),
                    l_avg_spd,
                    l_max_spd,
                    int(lap.avg_power) if lap.avg_power is not None else UINT16_INVALID,
                    int(lap.max_power) if lap.max_power is not None else UINT16_INVALID,
                    max(0, min(65534, int(round(lap.ascent_m)))),
                    max(0, min(65534, int(round(lap.descent_m)))),
                    9,  # lap event
                    1,  # stop
                    int(lap.avg_hr) if lap.avg_hr is not None else UINT8_INVALID,
                    int(lap.max_hr) if lap.max_hr is not None else UINT8_INVALID,
                    int(lap.avg_cadence) if lap.avg_cadence is not None else UINT8_INVALID,
                    int(lap.max_cadence) if lap.max_cadence is not None else UINT8_INVALID,
                    int(lap.lap_trigger) & 0xFF,
                    session.sport,
                    session.sub_sport,
                ),
            )
        )

    # -----------------------------------------------------------------------
    # 7. session (Local 5, Global 18)
    # -----------------------------------------------------------------------
    session_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (2, 4, FIT_UINT32),    # start_time
        (7, 4, FIT_UINT32),    # total_elapsed_time (ms)
        (8, 4, FIT_UINT32),    # total_timer_time (ms)
        (9, 4, FIT_UINT32),    # total_distance (cm)
        (10, 4, FIT_UINT32),   # total_strides / total_strokes
        (41, 4, FIT_UINT32),   # total_work (Joules)
        (124, 4, FIT_UINT32),  # enhanced_avg_speed (mm/s)
        (125, 4, FIT_UINT32),  # enhanced_max_speed (mm/s)
        (254, 2, FIT_UINT16),  # message_index
        (11, 2, FIT_UINT16),   # total_calories (kcal)
        (14, 2, FIT_UINT16),   # avg_speed (mm/s)
        (15, 2, FIT_UINT16),   # max_speed (mm/s)
        (20, 2, FIT_UINT16),   # avg_power (W)
        (21, 2, FIT_UINT16),   # max_power (W)
        (22, 2, FIT_UINT16),   # total_ascent (m)
        (23, 2, FIT_UINT16),   # total_descent (m)
        (25, 2, FIT_UINT16),   # first_lap_index
        (26, 2, FIT_UINT16),   # num_laps
        (0, 1, FIT_ENUM),      # event (8 = session)
        (1, 1, FIT_ENUM),      # event_type (1 = stop)
        (5, 1, FIT_ENUM),      # sport
        (6, 1, FIT_ENUM),      # sub_sport
        (16, 1, FIT_UINT8),    # avg_heart_rate
        (17, 1, FIT_UINT8),    # max_heart_rate
        (18, 1, FIT_UINT8),    # avg_cadence
        (19, 1, FIT_UINT8),    # max_cadence
        (28, 1, FIT_ENUM),     # trigger (0 = activity_end)
        (110, 24, FIT_STRING), # sport_profile_name
    ]
    body.extend(_build_definition_message(5, MESG_SESSION, session_fields))
    body.extend(
        _build_data_message(
            5,
            struct.pack(
                "<IIIIIIIIIHHHHHHHHHHBBBBBBBBB24s",
                end_fit_ts,
                start_fit_ts,
                elapsed_ms,
                timer_ms,
                total_dist_cm,
                total_strides,
                total_work_j,
                avg_speed_mms,
                max_speed_mms,
                0,  # message_index
                total_kcal,
                avg_speed_mms,
                max_speed_mms,
                avg_pwr,
                max_pwr,
                total_ascent,
                total_descent,
                0,  # first_lap_index
                1,  # num_laps
                8,  # session event
                1,  # stop
                session.sport,
                session.sub_sport,
                avg_hr,
                max_hr,
                avg_cad,
                max_cad,
                0,  # activity_end
                name_padded,
            ),
        )
    )

    # -----------------------------------------------------------------------
    # 8. activity (Local 6, Global 34)
    # -----------------------------------------------------------------------
    activity_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (0, 4, FIT_UINT32),    # total_timer_time (ms)
        (5, 4, FIT_UINT32),    # local_timestamp
        (1, 2, FIT_UINT16),    # num_sessions
        (2, 1, FIT_ENUM),      # type (0 = manual)
        (3, 1, FIT_ENUM),      # event (26 = activity)
        (4, 1, FIT_ENUM),      # event_type (1 = stop)
    ]
    body.extend(_build_definition_message(6, MESG_ACTIVITY, activity_fields))
    body.extend(
        _build_data_message(
            6,
            struct.pack(
                "<IIIHBBB",
                end_fit_ts,
                timer_ms,
                local_end_fit_ts,
                1,   # num_sessions
                0,   # manual
                26,  # activity
                1,   # stop
            ),
        )
    )

    # -----------------------------------------------------------------------
    # 9. Build 14-byte FIT Header + Body + 2-byte File CRC
    # -----------------------------------------------------------------------
    header_no_crc = struct.pack(
        "<BBHI4s",
        14,          # header_size
        0x20,        # protocol_version (2.0)
        2116,        # profile_version (21.16)
        len(body),   # data_size
        b".FIT",     # data_type
    )
    header_crc = fit_crc16(header_no_crc)
    header = header_no_crc + struct.pack("<H", header_crc)

    full_no_crc = header + bytes(body)
    file_crc = fit_crc16(full_no_crc)
    return full_no_crc + struct.pack("<H", file_crc)


def save_walk_fit_file(session: WalkSessionSummary, output_dir: str) -> str:
    """Writes the encoded .fit file to output_dir and returns its absolute path."""
    os.makedirs(output_dir, exist_ok=True)
    dt_str = datetime.datetime.fromtimestamp(session.start_unix_ts).strftime(
        "%Y%m%d_%H%M%S"
    )
    if session.sport == SPORT_ROWING:
        sport_prefix = "indoor_rowing"
    elif session.sport == SPORT_WALKING:
        sport_prefix = "virtual_walk"
    else:
        sport_prefix = "virtual_run"
    filename = f"{sport_prefix}_{dt_str}.fit"
    filepath = os.path.abspath(os.path.join(output_dir, filename))
    fit_bytes = encode_walk_fit_bytes(session)
    with open(filepath, "wb") as f:
        f.write(fit_bytes)
    return filepath


# ===========================================================================
# Full GPS + Cycling FIT Encoder (Virtual Cycling / Road Cycling)
# ===========================================================================

def deg_to_semicircles(deg: Optional[float]) -> int:
    """Converts WGS84 degrees to Garmin FIT sint32 semicircles (deg * 2^31 / 180)."""
    if deg is None:
        return SINT32_INVALID
    val = int(round(deg * (2147483648.0 / 180.0)))
    return max(-2147483647, min(2147483647, val))


def _alt_to_fit(alt_m: Optional[float]) -> int:
    """Encodes altitude in meters using FIT scale=5, offset=500."""
    if alt_m is None:
        return UINT16_INVALID
    return max(0, min(65534, int(round((alt_m + 500.0) * 5.0))))


def _grade_to_fit(grade_pct: Optional[float]) -> int:
    """Encodes road grade (%) using FIT sint16 scale=100 (0.01 %)."""
    if grade_pct is None:
        return SINT16_INVALID
    return max(-32767, min(32766, int(round(grade_pct * 100.0))))


def compute_normalized_power(power_1hz: List[int]) -> Optional[int]:
    """Computes standard Coggan 30-second rolling Normalized Power (NP) in Watts."""
    if not power_1hz:
        return None
    if len(power_1hz) < 30:
        avg = sum(power_1hz) / len(power_1hz)
        return int(round(avg)) if avg > 0 else None
    window_sum = sum(power_1hz[:30])
    fourth_powers = [(window_sum / 30.0) ** 4]
    for i in range(30, len(power_1hz)):
        window_sum += power_1hz[i] - power_1hz[i - 30]
        fourth_powers.append((window_sum / 30.0) ** 4)
    mean_4th = sum(fourth_powers) / len(fourth_powers)
    return max(1, int(round(mean_4th ** 0.25))) if mean_4th > 0 else None


@dataclass
class CyclingRecordSample:
    """Single 1 Hz cycling data point with full GPS coordinates and sensor telemetry."""

    unix_timestamp: float
    elapsed_s: float
    speed_kmh: float
    distance_m: float
    latitude_deg: Optional[float] = None
    longitude_deg: Optional[float] = None
    altitude_m: float = 0.0
    grade_pct: float = 0.0
    heart_rate_bpm: Optional[int] = None
    cadence_rpm: Optional[int] = None
    power_watts: Optional[int] = None
    resistance_level: Optional[int] = None
    calories_kcal: int = 0


@dataclass
class CyclingLapSummary:
    """Summary for a single cycling lap (manual, distance auto-lap, or full ride)."""

    start_unix_ts: float
    end_unix_ts: float
    elapsed_s: float
    timer_s: float
    distance_m: float
    calories_kcal: int = 0
    ascent_m: float = 0.0
    descent_m: float = 0.0
    start_lat_deg: Optional[float] = None
    start_lon_deg: Optional[float] = None
    end_lat_deg: Optional[float] = None
    end_lon_deg: Optional[float] = None
    avg_speed_mps: float = 0.0
    max_speed_mps: float = 0.0
    avg_hr: Optional[int] = None
    max_hr: Optional[int] = None
    avg_cadence: Optional[int] = None
    max_cadence: Optional[int] = None
    avg_power: Optional[int] = None
    max_power: Optional[int] = None
    normalized_power: Optional[int] = None
    total_work_joules: int = 0
    lap_trigger: int = 7  # 0=manual, 2=distance, 7=session_end


@dataclass
class CyclingSessionSummary:
    """Complete recorded virtual/road cycling session with GPS coordinates for FIT export."""

    start_unix_ts: float
    end_unix_ts: float
    total_elapsed_s: float
    total_timer_s: float
    total_distance_m: float
    total_calories_kcal: int
    total_ascent_m: float
    total_descent_m: float
    total_work_joules: int = 0
    ftp_watts: Optional[int] = None
    bike_name: str = "FTMS Indoor Bike"
    hr_device_name: str = "Garmin Venu 4 - 45mm"
    activity_name: str = "Virtual Ride"
    sport: int = SPORT_CYCLING
    sub_sport: int = SUB_SPORT_VIRTUAL_ACTIVITY
    garmin_product_id: int = GARMIN_PRODUCT_VENU_4
    garmin_serial_number: int = 3443663310
    garmin_software_version: int = 1832
    samples: List[CyclingRecordSample] = field(default_factory=list)
    laps: List[CyclingLapSummary] = field(default_factory=list)
    pause_events: List[Tuple[float, int]] = field(default_factory=list)


def encode_cycling_fit_bytes(session: CyclingSessionSummary) -> bytes:
    """
    Encodes a CyclingSessionSummary with full 1 Hz GPS coordinates, elevation,
    grade, power, cadence, HR, resistance, calories, laps, NP/IF/TSS, and
    Garmin Venu 4 device metadata into a valid binary Garmin FIT v2.0 file.
    """
    body = bytearray()

    start_fit_ts = unix_to_fit_timestamp(session.start_unix_ts)
    end_fit_ts = max(start_fit_ts + 1, unix_to_fit_timestamp(session.end_unix_ts))
    local_offset_s = int(
        datetime.datetime.now(datetime.timezone.utc).astimezone().utcoffset().total_seconds()
    )
    local_end_fit_ts = end_fit_ts + local_offset_s

    # 1. file_id (Local 0, Global 0)
    file_id_fields = [
        (3, 4, FIT_UINT32Z),  # serial_number
        (4, 4, FIT_UINT32),   # time_created
        (1, 2, FIT_UINT16),   # manufacturer
        (2, 2, FIT_UINT16),   # product
        (5, 2, FIT_UINT16),   # number
        (0, 1, FIT_ENUM),     # type (4 = activity)
    ]
    body.extend(_build_definition_message(0, MESG_FILE_ID, file_id_fields))
    body.extend(
        _build_data_message(
            0,
            struct.pack(
                "<IIHHHB",
                session.garmin_serial_number & 0xFFFFFFFF,
                start_fit_ts,
                MANUFACTURER_GARMIN,
                session.garmin_product_id & 0xFFFF,
                0,
                4,
            ),
        )
    )

    # 2. device_info (Local 1, Global 23)
    dev_info_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (3, 4, FIT_UINT32Z),   # serial_number
        (2, 2, FIT_UINT16),    # manufacturer
        (4, 2, FIT_UINT16),    # product
        (5, 2, FIT_UINT16),    # software_version
        (0, 1, FIT_UINT8),     # device_index (0 = creator)
        (25, 1, FIT_ENUM),     # source_type (5 = local)
    ]
    body.extend(_build_definition_message(1, MESG_DEVICE_INFO, dev_info_fields))
    body.extend(
        _build_data_message(
            1,
            struct.pack(
                "<IIHHHBB",
                start_fit_ts,
                session.garmin_serial_number & 0xFFFFFFFF,
                MANUFACTURER_GARMIN,
                session.garmin_product_id & 0xFFFF,
                session.garmin_software_version & 0xFFFF,
                0,
                5,
            ),
        )
    )

    # 2b. sport (Local 7, Global 12)
    name_bytes = session.activity_name.encode("utf-8")[:23]
    name_padded = name_bytes + b"\x00" * (24 - len(name_bytes))
    sport_fields = [
        (0, 1, FIT_ENUM),
        (1, 1, FIT_ENUM),
        (3, 24, FIT_STRING),
    ]
    body.extend(_build_definition_message(7, MESG_SPORT, sport_fields))
    body.extend(
        _build_data_message(
            7,
            struct.pack("<BB24s", session.sport, session.sub_sport, name_padded),
        )
    )

    # 3. event (Local 2, Global 21) — Timer Start
    event_fields = [
        (253, 4, FIT_UINT32),
        (0, 1, FIT_ENUM),
        (1, 1, FIT_ENUM),
        (4, 1, FIT_UINT8),
    ]
    body.extend(_build_definition_message(2, MESG_EVENT, event_fields))
    body.extend(
        _build_data_message(2, struct.pack("<IBBB", start_fit_ts, 0, 0, 0))
    )

    # 4. record (Local 3, Global 20) — 1 Hz GPS + Full Cycling Telemetry
    record_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (0, 4, FIT_SINT32),    # position_lat (semicircles)
        (1, 4, FIT_SINT32),    # position_long (semicircles)
        (5, 4, FIT_UINT32),    # distance (cm)
        (73, 4, FIT_UINT32),   # enhanced_speed (mm/s)
        (78, 4, FIT_UINT32),   # enhanced_altitude (scale 5, offset 500)
        (6, 2, FIT_UINT16),    # speed (mm/s)
        (2, 2, FIT_UINT16),    # altitude (scale 5, offset 500)
        (7, 2, FIT_UINT16),    # power (W)
        (9, 2, FIT_SINT16),    # grade (0.01 %)
        (33, 2, FIT_UINT16),   # calories (kcal)
        (3, 1, FIT_UINT8),     # heart_rate (bpm)
        (4, 1, FIT_UINT8),     # cadence (rpm)
        (10, 1, FIT_UINT8),    # resistance (0..254)
    ]
    body.extend(_build_definition_message(3, MESG_RECORD, record_fields))

    samples = list(session.samples)
    if not samples:
        samples = [
            CyclingRecordSample(
                unix_timestamp=session.start_unix_ts,
                elapsed_s=0.0,
                speed_kmh=0.0,
                distance_m=0.0,
            ),
            CyclingRecordSample(
                unix_timestamp=session.end_unix_ts,
                elapsed_s=max(1.0, session.total_timer_s),
                speed_kmh=0.0,
                distance_m=session.total_distance_m,
                calories_kcal=session.total_calories_kcal,
            ),
        ]

    # Interleave any pause/resume events chronologically
    pending_events = sorted(session.pause_events, key=lambda item: item[0])
    ev_idx = 0

    max_speed_mms = 0
    hr_values: List[int] = []
    cad_values: List[int] = []
    pwr_values: List[int] = []
    alt_values: List[float] = []
    grade_values: List[float] = []
    lat_values: List[float] = []
    lon_values: List[float] = []
    last_fit_ts = start_fit_ts - 1

    for sample in samples:
        while ev_idx < len(pending_events) and pending_events[ev_idx][0] <= sample.unix_timestamp:
            ev_ts = max(start_fit_ts, unix_to_fit_timestamp(pending_events[ev_idx][0]))
            ev_type = int(pending_events[ev_idx][1]) & 0xFF
            body.extend(_build_data_message(2, struct.pack("<IBBB", ev_ts, 0, ev_type, 0)))
            ev_idx += 1

        rec_ts = max(last_fit_ts + 1, unix_to_fit_timestamp(sample.unix_timestamp))
        last_fit_ts = rec_ts

        lat_sc = deg_to_semicircles(sample.latitude_deg)
        lon_sc = deg_to_semicircles(sample.longitude_deg)
        if sample.latitude_deg is not None and sample.longitude_deg is not None:
            lat_values.append(sample.latitude_deg)
            lon_values.append(sample.longitude_deg)

        dist_cm = max(0, int(round(sample.distance_m * 100.0)))
        speed_mps = max(0.0, sample.speed_kmh / 3.6)
        speed_mms = max(0, min(65534, int(round(speed_mps * 1000.0))))
        max_speed_mms = max(max_speed_mms, speed_mms)

        alt_values.append(sample.altitude_m)
        alt_scaled = _alt_to_fit(sample.altitude_m)
        grade_values.append(sample.grade_pct)
        grade_scaled = _grade_to_fit(sample.grade_pct)
        kcal = max(0, min(65534, int(sample.calories_kcal)))

        if sample.heart_rate_bpm is not None and 25 <= sample.heart_rate_bpm <= 250:
            hr_byte = int(sample.heart_rate_bpm)
            hr_values.append(hr_byte)
        else:
            hr_byte = UINT8_INVALID

        if sample.cadence_rpm is not None and 0 <= sample.cadence_rpm <= 254:
            cad_byte = int(round(sample.cadence_rpm))
            if cad_byte > 0:  # averages exclude coasting zeros; record keeps the 0
                cad_values.append(cad_byte)
        else:
            cad_byte = UINT8_INVALID

        if sample.power_watts is not None and sample.power_watts >= 0:
            pwr_val = max(0, min(65534, int(sample.power_watts)))
            pwr_values.append(pwr_val)
        else:
            pwr_val = UINT16_INVALID

        if sample.resistance_level is not None and 0 <= sample.resistance_level <= 254:
            res_byte = int(sample.resistance_level)
        else:
            res_byte = UINT8_INVALID

        body.extend(
            _build_data_message(
                3,
                struct.pack(
                    "<IiiIIIHHHhHBBB",
                    rec_ts,
                    lat_sc,
                    lon_sc,
                    dist_cm,
                    speed_mms,
                    alt_scaled,
                    speed_mms,
                    alt_scaled,
                    pwr_val,
                    grade_scaled,
                    kcal,
                    hr_byte,
                    cad_byte,
                    res_byte,
                ),
            )
        )

    end_fit_ts = max(end_fit_ts, last_fit_ts)

    # 5. event (Local 2, Global 21) — Timer Stop
    body.extend(
        _build_data_message(2, struct.pack("<IBBB", end_fit_ts, 0, 4, 0))
    )

    # Session aggregates
    elapsed_ms = max(1000, int(round(session.total_elapsed_s * 1000.0)))
    timer_ms = max(1000, int(round(session.total_timer_s * 1000.0)))
    total_dist_cm = max(0, int(round(session.total_distance_m * 100.0)))
    avg_speed_mps = (
        session.total_distance_m / session.total_timer_s
        if session.total_timer_s > 0
        else 0.0
    )
    avg_speed_mms = max(0, min(65534, int(round(avg_speed_mps * 1000.0))))
    max_speed_mms = max(avg_speed_mms, max_speed_mms)

    avg_hr = int(round(sum(hr_values) / len(hr_values))) if hr_values else UINT8_INVALID
    max_hr = max(hr_values) if hr_values else UINT8_INVALID
    avg_cad = int(round(sum(cad_values) / len(cad_values))) if cad_values else UINT8_INVALID
    max_cad = max(cad_values) if cad_values else UINT8_INVALID
    avg_pwr = int(round(sum(pwr_values) / len(pwr_values))) if pwr_values else UINT16_INVALID
    max_pwr = max(pwr_values) if pwr_values else UINT16_INVALID

    np_watts = compute_normalized_power(pwr_values)
    np_fit = np_watts if np_watts is not None else UINT16_INVALID
    if_fit = UINT16_INVALID
    tss_fit = UINT16_INVALID
    if np_watts and session.ftp_watts and session.ftp_watts > 0:
        intensity_factor = np_watts / float(session.ftp_watts)
        if_fit = max(0, min(65534, int(round(intensity_factor * 1000.0))))
        tss = (session.total_timer_s * np_watts * intensity_factor) / (session.ftp_watts * 36.0)
        tss_fit = max(0, min(65534, int(round(tss * 10.0))))

    total_kcal = max(0, min(65534, int(session.total_calories_kcal)))
    total_ascent = max(0, min(65534, int(round(session.total_ascent_m))))
    total_descent = max(0, min(65534, int(round(session.total_descent_m))))
    total_work_j = (
        int(session.total_work_joules)
        if session.total_work_joules > 0
        else (int(round(sum(pwr_values))) if pwr_values else UINT32_INVALID)
    )

    start_lat_sc = deg_to_semicircles(lat_values[0]) if lat_values else SINT32_INVALID
    start_lon_sc = deg_to_semicircles(lon_values[0]) if lon_values else SINT32_INVALID
    nec_lat_sc = deg_to_semicircles(max(lat_values)) if lat_values else SINT32_INVALID
    nec_lon_sc = deg_to_semicircles(max(lon_values)) if lon_values else SINT32_INVALID
    swc_lat_sc = deg_to_semicircles(min(lat_values)) if lat_values else SINT32_INVALID
    swc_lon_sc = deg_to_semicircles(min(lon_values)) if lon_values else SINT32_INVALID

    avg_alt_fit = _alt_to_fit(sum(alt_values) / len(alt_values)) if alt_values else UINT16_INVALID
    max_alt_fit = _alt_to_fit(max(alt_values)) if alt_values else UINT16_INVALID
    min_alt_fit = _alt_to_fit(min(alt_values)) if alt_values else UINT16_INVALID

    avg_grade_fit = _grade_to_fit(sum(grade_values) / len(grade_values)) if grade_values else SINT16_INVALID
    max_pos_grade_fit = _grade_to_fit(max(grade_values)) if grade_values else SINT16_INVALID
    max_neg_grade_fit = _grade_to_fit(min(grade_values)) if grade_values else SINT16_INVALID

    # 6. lap (Local 4, Global 19)
    laps_to_write = list(session.laps)
    if not laps_to_write:
        laps_to_write = [
            CyclingLapSummary(
                start_unix_ts=session.start_unix_ts,
                end_unix_ts=session.end_unix_ts,
                elapsed_s=session.total_elapsed_s,
                timer_s=session.total_timer_s,
                distance_m=session.total_distance_m,
                calories_kcal=total_kcal,
                ascent_m=session.total_ascent_m,
                descent_m=session.total_descent_m,
                start_lat_deg=lat_values[0] if lat_values else None,
                start_lon_deg=lon_values[0] if lon_values else None,
                end_lat_deg=lat_values[-1] if lat_values else None,
                end_lon_deg=lon_values[-1] if lon_values else None,
                avg_speed_mps=avg_speed_mps,
                max_speed_mps=max_speed_mms / 1000.0,
                avg_hr=avg_hr if avg_hr != UINT8_INVALID else None,
                max_hr=max_hr if max_hr != UINT8_INVALID else None,
                avg_cadence=avg_cad if avg_cad != UINT8_INVALID else None,
                max_cadence=max_cad if max_cad != UINT8_INVALID else None,
                avg_power=avg_pwr if avg_pwr != UINT16_INVALID else None,
                max_power=max_pwr if max_pwr != UINT16_INVALID else None,
                normalized_power=np_watts,
                total_work_joules=total_work_j if total_work_j != UINT32_INVALID else 0,
                lap_trigger=7,
            )
        ]

    lap_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (2, 4, FIT_UINT32),    # start_time
        (3, 4, FIT_SINT32),    # start_position_lat
        (4, 4, FIT_SINT32),    # start_position_long
        (5, 4, FIT_SINT32),    # end_position_lat
        (6, 4, FIT_SINT32),    # end_position_long
        (7, 4, FIT_UINT32),    # total_elapsed_time (ms)
        (8, 4, FIT_UINT32),    # total_timer_time (ms)
        (9, 4, FIT_UINT32),    # total_distance (cm)
        (41, 4, FIT_UINT32),   # total_work (J)
        (110, 4, FIT_UINT32),  # enhanced_avg_speed (mm/s)
        (111, 4, FIT_UINT32),  # enhanced_max_speed (mm/s)
        (254, 2, FIT_UINT16),  # message_index
        (11, 2, FIT_UINT16),   # total_calories (kcal)
        (13, 2, FIT_UINT16),   # avg_speed (mm/s)
        (14, 2, FIT_UINT16),   # max_speed (mm/s)
        (19, 2, FIT_UINT16),   # avg_power (W)
        (20, 2, FIT_UINT16),   # max_power (W)
        (21, 2, FIT_UINT16),   # total_ascent (m)
        (22, 2, FIT_UINT16),   # total_descent (m)
        (33, 2, FIT_UINT16),   # normalized_power (W)
        (0, 1, FIT_ENUM),      # event (9 = lap)
        (1, 1, FIT_ENUM),      # event_type (1 = stop)
        (15, 1, FIT_UINT8),    # avg_heart_rate
        (16, 1, FIT_UINT8),    # max_heart_rate
        (17, 1, FIT_UINT8),    # avg_cadence
        (18, 1, FIT_UINT8),    # max_cadence
        (24, 1, FIT_ENUM),     # lap_trigger
        (25, 1, FIT_ENUM),     # sport
        (39, 1, FIT_ENUM),     # sub_sport
    ]
    body.extend(_build_definition_message(4, MESG_LAP, lap_fields))
    for lap_idx, lap in enumerate(laps_to_write):
        l_start_ts = unix_to_fit_timestamp(lap.start_unix_ts)
        l_end_ts = max(l_start_ts + 1, unix_to_fit_timestamp(lap.end_unix_ts))
        l_elapsed_ms = max(1000, int(round(lap.elapsed_s * 1000.0)))
        l_timer_ms = max(1000, int(round(lap.timer_s * 1000.0)))
        l_dist_cm = max(0, int(round(lap.distance_m * 100.0)))
        l_work = int(lap.total_work_joules) if lap.total_work_joules > 0 else UINT32_INVALID
        l_avg_spd = max(0, min(65534, int(round(lap.avg_speed_mps * 1000.0))))
        l_max_spd = max(l_avg_spd, max(0, min(65534, int(round(lap.max_speed_mps * 1000.0)))))
        body.extend(
            _build_data_message(
                4,
                struct.pack(
                    "<IIiiiiIIIIIIHHHHHHHHHBBBBBBBBB",
                    l_end_ts,
                    l_start_ts,
                    deg_to_semicircles(lap.start_lat_deg),
                    deg_to_semicircles(lap.start_lon_deg),
                    deg_to_semicircles(lap.end_lat_deg),
                    deg_to_semicircles(lap.end_lon_deg),
                    l_elapsed_ms,
                    l_timer_ms,
                    l_dist_cm,
                    l_work,
                    l_avg_spd,
                    l_max_spd,
                    lap_idx,
                    max(0, min(65534, int(lap.calories_kcal))),
                    l_avg_spd,
                    l_max_spd,
                    int(lap.avg_power) if lap.avg_power is not None else UINT16_INVALID,
                    int(lap.max_power) if lap.max_power is not None else UINT16_INVALID,
                    max(0, min(65534, int(round(lap.ascent_m)))),
                    max(0, min(65534, int(round(lap.descent_m)))),
                    int(lap.normalized_power) if lap.normalized_power is not None else UINT16_INVALID,
                    9,  # lap event
                    1,  # stop
                    int(lap.avg_hr) if lap.avg_hr is not None else UINT8_INVALID,
                    int(lap.max_hr) if lap.max_hr is not None else UINT8_INVALID,
                    int(lap.avg_cadence) if lap.avg_cadence is not None else UINT8_INVALID,
                    int(lap.max_cadence) if lap.max_cadence is not None else UINT8_INVALID,
                    int(lap.lap_trigger) & 0xFF,
                    session.sport,
                    session.sub_sport,
                ),
            )
        )

    # 7. session (Local 5, Global 18)
    session_fields = [
        (253, 4, FIT_UINT32),  # timestamp
        (2, 4, FIT_UINT32),    # start_time
        (3, 4, FIT_SINT32),    # start_position_lat
        (4, 4, FIT_SINT32),    # start_position_long
        (7, 4, FIT_UINT32),    # total_elapsed_time (ms)
        (8, 4, FIT_UINT32),    # total_timer_time (ms)
        (9, 4, FIT_UINT32),    # total_distance (cm)
        (29, 4, FIT_SINT32),   # nec_lat
        (30, 4, FIT_SINT32),   # nec_long
        (31, 4, FIT_SINT32),   # swc_lat
        (32, 4, FIT_SINT32),   # swc_long
        (48, 4, FIT_UINT32),   # total_work (J)
        (124, 4, FIT_UINT32),  # enhanced_avg_speed (mm/s)
        (125, 4, FIT_UINT32),  # enhanced_max_speed (mm/s)
        (126, 4, FIT_UINT32),  # enhanced_avg_altitude
        (127, 4, FIT_UINT32),  # enhanced_min_altitude
        (128, 4, FIT_UINT32),  # enhanced_max_altitude
        (254, 2, FIT_UINT16),  # message_index
        (11, 2, FIT_UINT16),   # total_calories (kcal)
        (14, 2, FIT_UINT16),   # avg_speed (mm/s)
        (15, 2, FIT_UINT16),   # max_speed (mm/s)
        (20, 2, FIT_UINT16),   # avg_power (W)
        (21, 2, FIT_UINT16),   # max_power (W)
        (22, 2, FIT_UINT16),   # total_ascent (m)
        (23, 2, FIT_UINT16),   # total_descent (m)
        (25, 2, FIT_UINT16),   # first_lap_index
        (26, 2, FIT_UINT16),   # num_laps
        (34, 2, FIT_UINT16),   # normalized_power (W)
        (35, 2, FIT_UINT16),   # training_stress_score (scale 10)
        (36, 2, FIT_UINT16),   # intensity_factor (scale 1000)
        (49, 2, FIT_UINT16),   # avg_altitude
        (50, 2, FIT_UINT16),   # max_altitude
        (71, 2, FIT_UINT16),   # min_altitude
        (52, 2, FIT_SINT16),   # avg_grade (0.01 %)
        (55, 2, FIT_SINT16),   # max_pos_grade (0.01 %)
        (56, 2, FIT_SINT16),   # max_neg_grade (0.01 %)
        (0, 1, FIT_ENUM),      # event (8 = session)
        (1, 1, FIT_ENUM),      # event_type (1 = stop)
        (5, 1, FIT_ENUM),      # sport
        (6, 1, FIT_ENUM),      # sub_sport
        (16, 1, FIT_UINT8),    # avg_heart_rate
        (17, 1, FIT_UINT8),    # max_heart_rate
        (18, 1, FIT_UINT8),    # avg_cadence
        (19, 1, FIT_UINT8),    # max_cadence
        (28, 1, FIT_ENUM),     # trigger (0 = activity_end)
        (110, 24, FIT_STRING), # sport_profile_name
    ]
    body.extend(_build_definition_message(5, MESG_SESSION, session_fields))
    body.extend(
        _build_data_message(
            5,
            struct.pack(
                "<IIiiIIIiiiiIIIIIIHHHHHHHHHHHHHHHHhhhBBBBBBBBB24s",
                end_fit_ts,
                start_fit_ts,
                start_lat_sc,
                start_lon_sc,
                elapsed_ms,
                timer_ms,
                total_dist_cm,
                nec_lat_sc,
                nec_lon_sc,
                swc_lat_sc,
                swc_lon_sc,
                total_work_j,
                avg_speed_mms,
                max_speed_mms,
                avg_alt_fit if avg_alt_fit != UINT16_INVALID else UINT32_INVALID,
                min_alt_fit if min_alt_fit != UINT16_INVALID else UINT32_INVALID,
                max_alt_fit if max_alt_fit != UINT16_INVALID else UINT32_INVALID,
                0,  # message_index
                total_kcal,
                avg_speed_mms,
                max_speed_mms,
                avg_pwr,
                max_pwr,
                total_ascent,
                total_descent,
                0,  # first_lap_index
                len(laps_to_write),
                np_fit,
                tss_fit,
                if_fit,
                avg_alt_fit,
                max_alt_fit,
                min_alt_fit,
                avg_grade_fit,
                max_pos_grade_fit,
                max_neg_grade_fit,
                8,  # session event
                1,  # stop
                session.sport,
                session.sub_sport,
                avg_hr,
                max_hr,
                avg_cad,
                max_cad,
                0,  # activity_end
                name_padded,
            ),
        )
    )

    # 8. activity (Local 6, Global 34)
    activity_fields = [
        (253, 4, FIT_UINT32),
        (0, 4, FIT_UINT32),
        (5, 4, FIT_UINT32),
        (1, 2, FIT_UINT16),
        (2, 1, FIT_ENUM),
        (3, 1, FIT_ENUM),
        (4, 1, FIT_ENUM),
    ]
    body.extend(_build_definition_message(6, MESG_ACTIVITY, activity_fields))
    body.extend(
        _build_data_message(
            6,
            struct.pack(
                "<IIIHBBB",
                end_fit_ts,
                timer_ms,
                local_end_fit_ts,
                1,
                0,
                26,
                1,
            ),
        )
    )

    # 9. 14-byte FIT Header + Body + 2-byte File CRC
    header_no_crc = struct.pack(
        "<BBHI4s",
        14,
        0x20,
        2116,
        len(body),
        b".FIT",
    )
    header_crc = fit_crc16(header_no_crc)
    header = header_no_crc + struct.pack("<H", header_crc)
    full_no_crc = header + bytes(body)
    file_crc = fit_crc16(full_no_crc)
    return full_no_crc + struct.pack("<H", file_crc)


def save_cycling_fit_file(session: CyclingSessionSummary, output_dir: str) -> str:
    """Writes the encoded GPS cycling .fit file to output_dir and returns its absolute path."""
    os.makedirs(output_dir, exist_ok=True)
    dt_str = datetime.datetime.fromtimestamp(session.start_unix_ts).strftime(
        "%Y%m%d_%H%M%S"
    )
    if session.sub_sport == SUB_SPORT_INDOOR_CYCLING:
        prefix = "indoor_ride"
    elif session.sub_sport == SUB_SPORT_VIRTUAL_ACTIVITY:
        prefix = "virtual_ride"
    else:
        prefix = "cycling_ride"
    filename = f"{prefix}_{dt_str}.fit"
    filepath = os.path.abspath(os.path.join(output_dir, filename))
    fit_bytes = encode_cycling_fit_bytes(session)
    with open(filepath, "wb") as f:
        f.write(fit_bytes)
    return filepath


# ===========================================================================
# Lightweight Pure-Python FIT Session Summary Reader (for Activity History)
# ===========================================================================

_FIT_BASE_STRUCT = {
    0x00: ("B", 1, 0xFF),        # enum
    0x01: ("b", 1, 0x7F),        # sint8
    0x02: ("B", 1, 0xFF),        # uint8
    0x83: ("h", 2, 0x7FFF),      # sint16
    0x84: ("H", 2, 0xFFFF),      # uint16
    0x85: ("i", 4, 0x7FFFFFFF),  # sint32
    0x86: ("I", 4, 0xFFFFFFFF),  # uint32
    0x07: ("s", 1, None),        # string
    0x88: ("f", 4, None),        # float32
    0x89: ("d", 8, None),        # float64
    0x0A: ("B", 1, 0x00),        # uint8z
    0x8B: ("H", 2, 0x0000),      # uint16z
    0x8C: ("I", 4, 0x00000000),  # uint32z
    0x0D: ("B", 1, 0xFF),        # byte
    0x8E: ("q", 8, 0x7FFFFFFFFFFFFFFF),
    0x8F: ("Q", 8, 0xFFFFFFFFFFFFFFFF),
    0x90: ("Q", 8, 0x0000000000000000),
}

_SPORT_LABELS = {
    SPORT_RUNNING: ("run", "Run"),
    SPORT_CYCLING: ("bike", "Bike"),
    SPORT_WALKING: ("walk", "Walk"),
    SPORT_ROWING: ("row", "Row"),
    SPORT_FITNESS_EQUIPMENT: ("fitness", "Fitness"),
}


def _decode_fit_field_value(raw: bytes, base_type: int, endian: str):
    if base_type == FIT_STRING:
        return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
    info = _FIT_BASE_STRUCT.get(base_type)
    if not info:
        return None
    fmt_char, unit_size, invalid = info
    if len(raw) != unit_size:
        return None
    val = struct.unpack(endian + fmt_char, raw)[0]
    if invalid is not None and val == invalid:
        return None
    return val


def read_fit_summary(filepath: str) -> dict:
    """
    Lightweight zero-dependency FIT reader that extracts top-level activity
    metadata (sport, activity name, start time, duration, distance, calories,
    avg/max HR, avg/NP power, ascent) from any standard FIT v1/v2 file.
    """
    out = {
        "sport": None,
        "sub_sport": None,
        "mode": "other",
        "sport_label": "Activity",
        "activity_name": "",
        "start_unix_ts": None,
        "timer_s": 0.0,
        "elapsed_s": 0.0,
        "distance_m": 0.0,
        "calories_kcal": 0,
        "avg_hr": None,
        "max_hr": None,
        "avg_power": None,
        "np_watts": None,
        "ascent_m": 0.0,
    }
    try:
        with open(filepath, "rb") as f:
            data = f.read()
        if len(data) < 14:
            return out
        hdr_size = data[0]
        if hdr_size < 12 or hdr_size > len(data) or data[8:12] != b".FIT":
            return out
        data_size = struct.unpack_from("<I", data, 4)[0]
        end_pos = min(len(data), hdr_size + data_size)
        pos = hdr_size

        # local_mesg_num -> (global_num, endian, [(field_num, size, base_type)], dev_bytes)
        defs = {}
        sport_name = ""
        file_created_ts = None

        while pos < end_pos:
            header = data[pos]
            pos += 1
            if (header & 0x80) != 0:
                # Compressed timestamp data message
                local_num = (header >> 5) & 0x03
                is_def = False
                has_dev = False
            else:
                is_def = bool(header & 0x40)
                has_dev = bool(header & 0x20)
                local_num = header & 0x0F

            if is_def:
                if pos + 5 > end_pos:
                    break
                arch = data[pos + 1]
                endian = ">" if arch == 1 else "<"
                global_num = struct.unpack_from(endian + "H", data, pos + 2)[0]
                num_fields = data[pos + 4]
                pos += 5
                if pos + num_fields * 3 > end_pos:
                    break
                fields = []
                for _ in range(num_fields):
                    f_num = data[pos]
                    f_size = data[pos + 1]
                    f_type = data[pos + 2]
                    fields.append((f_num, f_size, f_type))
                    pos += 3
                dev_bytes = 0
                if has_dev:
                    if pos >= end_pos:
                        break
                    num_dev = data[pos]
                    pos += 1
                    if pos + num_dev * 3 > end_pos:
                        break
                    for _ in range(num_dev):
                        dev_bytes += data[pos + 1]
                        pos += 3
                defs[local_num] = (global_num, endian, fields, dev_bytes)
            else:
                d_info = defs.get(local_num)
                if not d_info:
                    break
                global_num, endian, fields, dev_bytes = d_info
                total_len = sum(sz for _, sz, _ in fields) + dev_bytes
                if pos + total_len > end_pos:
                    break
                if global_num in (MESG_FILE_ID, MESG_SPORT, MESG_SESSION):
                    cur = pos
                    vals = {}
                    for f_num, f_size, f_type in fields:
                        v = _decode_fit_field_value(data[cur : cur + f_size], f_type, endian)
                        if v is not None:
                            vals[f_num] = v
                        cur += f_size
                    if global_num == MESG_FILE_ID:
                        if 4 in vals and vals[4] > 0:
                            file_created_ts = float(vals[4] + FIT_EPOCH_OFFSET)
                    elif global_num == MESG_SPORT:
                        if 0 in vals and out["sport"] is None:
                            out["sport"] = int(vals[0])
                        if 1 in vals and out["sub_sport"] is None:
                            out["sub_sport"] = int(vals[1])
                        if 3 in vals and vals[3]:
                            sport_name = str(vals[3])
                    elif global_num == MESG_SESSION:
                        if 5 in vals:
                            out["sport"] = int(vals[5])
                        if 6 in vals:
                            out["sub_sport"] = int(vals[6])
                        if 2 in vals and vals[2] > 0:
                            out["start_unix_ts"] = float(vals[2] + FIT_EPOCH_OFFSET)
                        if 7 in vals:
                            out["elapsed_s"] = round(vals[7] / 1000.0, 1)
                        if 8 in vals:
                            out["timer_s"] = round(vals[8] / 1000.0, 1)
                        if 9 in vals:
                            out["distance_m"] = round(vals[9] / 100.0, 1)
                        if 11 in vals:
                            out["calories_kcal"] = int(vals[11])
                        if 16 in vals:
                            out["avg_hr"] = int(vals[16])
                        if 17 in vals:
                            out["max_hr"] = int(vals[17])
                        if 20 in vals:
                            out["avg_power"] = int(vals[20])
                        if 34 in vals:
                            out["np_watts"] = int(vals[34])
                        if 22 in vals:
                            out["ascent_m"] = float(vals[22])
                        if 110 in vals and vals[110]:
                            out["activity_name"] = str(vals[110])
                pos += total_len

        if out["start_unix_ts"] is None and file_created_ts is not None:
            out["start_unix_ts"] = file_created_ts
        if not out["activity_name"] and sport_name:
            out["activity_name"] = sport_name

        mode_key, label = _SPORT_LABELS.get(out["sport"], ("other", "Activity"))
        if mode_key == "run":
            mode_key = "walk"
        out["mode"] = mode_key
        out["sport_label"] = label
        if not out["activity_name"]:
            out["activity_name"] = label
    except Exception:
        pass
    return out


def read_fit_power_grade_bins(filepath: str) -> dict:
    """
    Extracts time-weighted flat vs. climbing power stats from 1 Hz record
    messages in a cycling FIT file to calibrate realistic route ETAs.
    """
    flat_sum = 0.0
    flat_n = 0
    climb_sum = 0.0
    climb_n = 0
    climb_grade_sum = 0.0
    all_sum = 0.0
    all_n = 0
    try:
        with open(filepath, "rb") as f:
            data = f.read()
        if len(data) < 14:
            return {}
        hdr_size = data[0]
        if hdr_size < 12 or hdr_size > len(data) or data[8:12] != b".FIT":
            return {}
        data_size = struct.unpack_from("<I", data, 4)[0]
        end_pos = min(len(data), hdr_size + data_size)
        pos = hdr_size
        defs = {}
        while pos < end_pos:
            header = data[pos]
            pos += 1
            if (header & 0x80) != 0:
                local_num = (header >> 5) & 0x03
                is_def = False
                has_dev = False
            else:
                is_def = bool(header & 0x40)
                has_dev = bool(header & 0x20)
                local_num = header & 0x0F

            if is_def:
                if pos + 5 > end_pos:
                    break
                endian = ">" if data[pos + 1] == 1 else "<"
                global_num = struct.unpack_from(endian + "H", data, pos + 2)[0]
                num_fields = data[pos + 4]
                pos += 5
                if pos + num_fields * 3 > end_pos:
                    break
                fields = [
                    (data[pos + 3 * i], data[pos + 3 * i + 1], data[pos + 3 * i + 2])
                    for i in range(num_fields)
                ]
                pos += num_fields * 3
                dev_bytes = 0
                if has_dev:
                    if pos >= end_pos:
                        break
                    num_dev = data[pos]
                    pos += 1
                    if pos + num_dev * 3 > end_pos:
                        break
                    for _ in range(num_dev):
                        dev_bytes += data[pos + 1]
                        pos += 3
                defs[local_num] = (global_num, endian, fields, dev_bytes)
            else:
                d_info = defs.get(local_num)
                if not d_info:
                    break
                global_num, endian, fields, dev_bytes = d_info
                total_len = sum(sz for _, sz, _ in fields) + dev_bytes
                if pos + total_len > end_pos:
                    break
                if global_num == MESG_RECORD:
                    cur = pos
                    pwr = None
                    grd = None
                    for f_num, f_size, f_type in fields:
                        if f_num == 7:
                            pwr = _decode_fit_field_value(data[cur : cur + f_size], f_type, endian)
                        elif f_num == 9:
                            grd = _decode_fit_field_value(data[cur : cur + f_size], f_type, endian)
                        cur += f_size
                    if pwr is not None and 20 <= pwr <= 1500:
                        all_sum += pwr
                        all_n += 1
                        if grd is not None:
                            gp = grd / 100.0
                            if -2.0 <= gp <= 2.0:
                                flat_sum += pwr
                                flat_n += 1
                            elif gp >= 3.0:
                                climb_sum += pwr
                                climb_n += 1
                                climb_grade_sum += gp
                pos += total_len
    except Exception:
        return {}
    return {
        "flat_sum": flat_sum,
        "flat_n": flat_n,
        "climb_sum": climb_sum,
        "climb_n": climb_n,
        "climb_grade_sum": climb_grade_sum,
        "all_sum": all_sum,
        "all_n": all_n,
    }
