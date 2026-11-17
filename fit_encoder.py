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
SPORT_FITNESS_EQUIPMENT = 4
SPORT_WALKING = 11
SPORT_ROWING = 15
SUB_SPORT_TREADMILL = 1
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
    body.extend(
        _build_data_message(
            4,
            struct.pack(
                "<IIIIIIIIHHHHHHHHBBBBBBBBB",
                end_fit_ts,
                start_fit_ts,
                elapsed_ms,
                timer_ms,
                total_dist_cm,
                total_strides,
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
                9,  # lap event
                1,  # stop
                avg_hr,
                max_hr,
                avg_cad,
                max_cad,
                7,  # session_end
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
