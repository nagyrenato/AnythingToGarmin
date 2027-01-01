#!/usr/bin/env python3
"""
RouteRide — 3D Auto-Resistance Virtual Cycling App (AnythingToGarmin)
=====================================================================
Zero-extra-dependency local Linux application:
  1. Connects directly via BlueZ D-Bus to:
     - Indoor Bike / Smart Trainer: FTMS (0x1826 / 0x2AD2 / 0x2AD9) +
       Decathlon Domyos proprietary UART (49535343-... / 0xFFF0)
     - Garmin Watch Heart Rate Broadcast (0x180D / 0x2A37, e.g. Venu 4 - 45mm)
  2. Creates real-world cycling routes with elevation profiles:
     - Point-to-Point (A -> B, with optional waypoints & round-trip)
     - By Target Distance (Loop or Out-and-Back from any start point)
  3. Automatically adjusts physical bike/trainer resistance to match real-time
     route climbs and descents (FTMS Simulation 0x11 or discrete level mapping).
  4. Serves a minimal 3D follow-the-route web UI (MapLibre GL JS) over localhost
     with live 5 Hz SSE telemetry and 1 Hz GPS + cycling recording.
  5. Saves a full GPS + cycling Garmin .fit file and uploads directly to
     Garmin Connect without a phone.
"""

from __future__ import annotations

import argparse
import bisect
from collections import deque
import datetime
import json
import math
import os
import queue
import random
import signal
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

import requests

# Import shared AnythingToGarmin modules from parent directory
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(SCRIPT_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)

from fit_encoder import (
    SPORT_CYCLING,
    SPORT_ROWING,
    SPORT_RUNNING,
    SPORT_WALKING,
    SUB_SPORT_INDOOR_CYCLING,
    SUB_SPORT_INDOOR_ROWING,
    SUB_SPORT_ROAD,
    SUB_SPORT_VIRTUAL_ACTIVITY,
    CyclingLapSummary,
    CyclingRecordSample,
    CyclingSessionSummary,
    WalkLapSummary,
    WalkRecordSample,
    WalkSessionSummary,
    compute_normalized_power,
    encode_cycling_fit_bytes,
    encode_walk_fit_bytes,
    read_fit_power_grade_bins,
    read_fit_summary,
    save_cycling_fit_file,
    save_walk_fit_file,
)
from garmin_sync import DEFAULT_TOKEN_DIR, GarminSyncClient, interactive_cli_login

# Optional BlueZ D-Bus (available on Linux desktop)
try:
    import dbus
    import dbus.exceptions
    import dbus.mainloop.glib
    from gi.repository import GLib

    HAS_BLUEZ = True
except Exception:
    HAS_BLUEZ = False

# ---------------------------------------------------------------------------
# Constants & BLE UUIDs
# ---------------------------------------------------------------------------
BLUEZ_SERVICE_NAME = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
GATT_CHRC_IFACE = "org.bluez.GattCharacteristic1"
DBUS_OM_IFACE = "org.freedesktop.DBus.ObjectManager"
DBUS_PROP_IFACE = "org.freedesktop.DBus.Properties"

# Standard Bluetooth SIG FTMS (0x1826)
FTMS_SERVICE_UUID = "00001826-0000-1000-8000-00805f9b34fb"
FTMS_FEATURE_UUID = "00002acc-0000-1000-8000-00805f9b34fb"
TREADMILL_DATA_UUID = "00002acd-0000-1000-8000-00805f9b34fb"
ROWER_DATA_UUID = "00002ad1-0000-1000-8000-00805f9b34fb"
INDOOR_BIKE_DATA_UUID = "00002ad2-0000-1000-8000-00805f9b34fb"
SUPPORTED_SPEED_RANGE_UUID = "00002ad4-0000-1000-8000-00805f9b34fb"
SUPPORTED_INCLINE_RANGE_UUID = "00002ad5-0000-1000-8000-00805f9b34fb"
SUPPORTED_RES_RANGE_UUID = "00002ad6-0000-1000-8000-00805f9b34fb"
SUPPORTED_POWER_RANGE_UUID = "00002ad8-0000-1000-8000-00805f9b34fb"
FTMS_CONTROL_POINT_UUID = "00002ad9-0000-1000-8000-00805f9b34fb"
FTMS_STATUS_UUID = "00002ada-0000-1000-8000-00805f9b34fb"

# Cycling Power (0x1818) optional secondary telemetry
CPS_SERVICE_UUID = "00001818-0000-1000-8000-00805f9b34fb"
CPS_MEASUREMENT_UUID = "00002a63-0000-1000-8000-00805f9b34fb"

# Decathlon / Domyos Proprietary UART UUIDs
DOMYOS_ISSC_SERVICE_UUID = "49535343-fe7d-4ae5-8fa9-9fafd205e455"
DOMYOS_ISSC_NOTIFY_UUID = "49535343-1e4d-4bd9-ba61-23c647249616"
DOMYOS_ISSC_WRITE_UUID = "49535343-8841-43f4-a8d4-ecbe34729bb3"
DOMYOS_FFF0_SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
DOMYOS_FFF1_NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
DOMYOS_FFF2_WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

# Heart Rate (0x180D) & Battery (0x180F)
HRS_SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"

BIKE_NAME_HINTS = (
    "DOMYOS",
    "BIKE",
    "EB900",
    "EB500",
    "CHALLENGE",
    "KICKR",
    "TACX",
    "ELITE",
    "DIRETO",
    "SUITO",
    "SARIS",
    "ZWIFT",
    "WAHOO",
    "MAGENE",
    "THINKRIDER",
    "CYCPLUS",
    "JETBLACK",
    "STAGES",
    "SCHWINN",
    "BOWFLEX",
    "RENPHO",
    "YESOUL",
    "MERACH",
    "FTMS",
    "TRAINER",
)

TREADMILL_NAME_HINTS = (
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
    "HORIZON",
    "SOLE",
    "YPOO",
    "DEERRUN",
    "FTMS",
)

ROWER_NAME_HINTS = (
    "ROWER",
    "ROW",
    "DOMYOS",
    "WOODY",
    "DECATHLON",
    "900",
    "500",
    "CONCEPT2",
    "PM5",
    "MERACH",
    "FTMS",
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

CONFIG_PATH = os.path.expanduser("~/.config/anything_to_garmin/route_ride_config.json")
ACTIVITIES_DIR = os.path.join(PARENT_DIR, "activities")
SYNC_MANIFEST_PATH = os.path.join(ACTIVITIES_DIR, ".sync_manifest.json")
CHECKPOINT_FIT_PATH = os.path.join(ACTIVITIES_DIR, ".autosave_route_ride.fit")
CHECKPOINT_INTERVAL_S = 60.0
ROUTES_DIR = os.path.join(SCRIPT_DIR, "routes")
UI_HTML_PATH = os.path.join(SCRIPT_DIR, "route_ride_ui.html")

USER_AGENT_HTTP = "AnythingToGarmin-RouteRide/1.0 (https://github.com/AnythingToGarmin)"


# ---------------------------------------------------------------------------
# Geometry, Route & Elevation Engine
# ---------------------------------------------------------------------------
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def offset_latlon(lat: float, lon: float, dist_m: float, bearing_deg: float) -> Tuple[float, float]:
    """Destination point given start lat/lon, distance (m), and bearing (deg)."""
    r = 6371000.0
    ang = dist_m / r
    brg = math.radians(bearing_deg)
    p1 = math.radians(lat)
    l1 = math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(ang) + math.cos(p1) * math.sin(ang) * math.cos(brg))
    l2 = l1 + math.atan2(
        math.sin(brg) * math.sin(ang) * math.cos(p1),
        math.cos(ang) - math.sin(p1) * math.sin(p2),
    )
    return math.degrees(p2), math.degrees(l2)


@dataclass
class RoutePoint:
    dist_m: float
    lat: float
    lon: float
    elev_m: float
    bearing_deg: float = 0.0
    grade_pct: float = 0.0


@dataclass
class RouteModel:
    name: str
    points: List[RoutePoint]
    total_distance_m: float
    total_ascent_m: float
    total_descent_m: float
    min_elev_m: float
    max_elev_m: float
    mode: str = "p2p"
    _dists: List[float] = field(default_factory=list, repr=False)

    def __post_init__(self):
        self._dists = [p.dist_m for p in self.points]

    def sample_at_distance(self, dist_m: float) -> Tuple[float, float, float, float, float]:
        """Returns interpolated (lat, lon, elev_m, bearing_deg, grade_pct) at dist_m."""
        if not self.points:
            return 0.0, 0.0, 0.0, 0.0, 0.0
        if dist_m <= 0.0 or len(self.points) == 1:
            p = self.points[0]
            return p.lat, p.lon, p.elev_m, p.bearing_deg, p.grade_pct
        if dist_m >= self.total_distance_m:
            p = self.points[-1]
            return p.lat, p.lon, p.elev_m, p.bearing_deg, p.grade_pct

        idx = bisect.bisect_right(self._dists, dist_m) - 1
        idx = max(0, min(len(self.points) - 2, idx))
        p0 = self.points[idx]
        p1 = self.points[idx + 1]
        seg = p1.dist_m - p0.dist_m
        t = (dist_m - p0.dist_m) / seg if seg > 1e-6 else 0.0
        lat = p0.lat + (p1.lat - p0.lat) * t
        lon = p0.lon + (p1.lon - p0.lon) * t
        elev = p0.elev_m + (p1.elev_m - p0.elev_m) * t
        grade = p0.grade_pct + (p1.grade_pct - p0.grade_pct) * t
        # Shortest angular interpolation for bearing
        diff = ((p1.bearing_deg - p0.bearing_deg + 540.0) % 360.0) - 180.0
        bearing = (p0.bearing_deg + diff * t + 360.0) % 360.0
        return lat, lon, elev, bearing, grade

    def to_client_dict(self) -> Dict[str, Any]:
        # Downsample elevation profile for lightweight chart rendering if very long
        step = max(1, len(self.points) // 600)
        profile = [
            {
                "d": round(p.dist_m, 1),
                "e": round(p.elev_m, 1),
                "g": round(p.grade_pct, 2),
            }
            for p in self.points[::step]
        ]
        if self.points and (len(self.points) - 1) % step != 0:
            last = self.points[-1]
            profile.append({"d": round(last.dist_m, 1), "e": round(last.elev_m, 1), "g": round(last.grade_pct, 2)})

        coords = [[round(p.lon, 6), round(p.lat, 6), round(p.elev_m, 1)] for p in self.points]
        grades = [round(p.grade_pct, 2) for p in self.points]
        return {
            "name": self.name,
            "mode": self.mode,
            "total_distance_m": round(self.total_distance_m, 1),
            "total_ascent_m": round(self.total_ascent_m, 1),
            "total_descent_m": round(self.total_descent_m, 1),
            "min_elev_m": round(self.min_elev_m, 1),
            "max_elev_m": round(self.max_elev_m, 1),
            "coordinates": coords,
            "grades": grades,
            "profile": profile,
        }


def build_route_model(
    raw_coords: List[Tuple[float, float, float]], name: str, mode: str = "p2p"
) -> RouteModel:
    """
    Converts raw [(lat, lon, elev_m), ...] into a smooth distance-indexed RouteModel
    with smoothed elevation grades (35 m moving window) to prevent motor chatter.
    """
    if len(raw_coords) < 2:
        raise ValueError("Route needs at least 2 points")

    # 1. Deduplicate near-identical consecutive points & compute cumulative distance
    clean: List[Tuple[float, float, float, float]] = []  # (dist_m, lat, lon, elev)
    cum_d = 0.0
    prev_lat, prev_lon, prev_elev = raw_coords[0]
    clean.append((0.0, prev_lat, prev_lon, prev_elev))
    for lat, lon, elev in raw_coords[1:]:
        d = haversine_m(prev_lat, prev_lon, lat, lon)
        if d < 0.5:
            continue
        cum_d += d
        clean.append((cum_d, lat, lon, elev))
        prev_lat, prev_lon, prev_elev = lat, lon, elev

    if len(clean) < 2:
        raise ValueError("Route has zero length")

    # 2. Smooth elevation over a ~80m window (±40m) to filter out SRTM/DEM stair-stepping & bridge spikes
    dists = [c[0] for c in clean]
    raw_elevs = [c[3] for c in clean]
    smooth_elevs: List[float] = []
    half_win_m = 40.0
    for i, d_i in enumerate(dists):
        lo = bisect.bisect_left(dists, d_i - half_win_m)
        hi = bisect.bisect_right(dists, d_i + half_win_m)
        seg = raw_elevs[lo:hi]
        smooth_elevs.append(sum(seg) / len(seg) if seg else raw_elevs[i])

    # 3. Compute forward bearings & smoothed grade (%) over ±45m window
    points: List[RoutePoint] = []
    total_ascent = 0.0
    total_descent = 0.0
    grade_span_m = 45.0
    for i, (d_i, lat, lon, _) in enumerate(clean):
        elev_i = smooth_elevs[i]
        if i > 0:
            de = elev_i - smooth_elevs[i - 1]
            if de > 0:
                total_ascent += de
            else:
                total_descent += -de

        if i < len(clean) - 1:
            brg = initial_bearing_deg(lat, lon, clean[i + 1][1], clean[i + 1][2])
        else:
            brg = points[-1].bearing_deg if points else 0.0

        # Grade over [d_i - 25m, d_i + 25m]
        i_back = max(0, bisect.bisect_left(dists, d_i - grade_span_m))
        i_fwd = min(len(clean) - 1, bisect.bisect_right(dists, d_i + grade_span_m) - 1)
        if i_fwd <= i_back:
            i_back = max(0, i - 1)
            i_fwd = min(len(clean) - 1, i + 1)
        dd = dists[i_fwd] - dists[i_back]
        if dd > 1.0:
            g = ((smooth_elevs[i_fwd] - smooth_elevs[i_back]) / dd) * 100.0
            g = max(-18.0, min(22.0, g))
        else:
            g = 0.0

        points.append(
            RoutePoint(
                dist_m=d_i,
                lat=lat,
                lon=lon,
                elev_m=elev_i,
                bearing_deg=brg,
                grade_pct=g,
            )
        )

    return RouteModel(
        name=name,
        points=points,
        total_distance_m=dists[-1],
        total_ascent_m=total_ascent,
        total_descent_m=total_descent,
        min_elev_m=min(smooth_elevs),
        max_elev_m=max(smooth_elevs),
        mode=mode,
    )


def fetch_elevations_open_meteo(latlons: List[Tuple[float, float]]) -> List[float]:
    """Fetches elevation in meters for a list of (lat, lon) via Open-Meteo (chunked by 100)."""
    elevs: List[float] = []
    chunk_size = 90
    for i in range(0, len(latlons), chunk_size):
        chunk = latlons[i : i + chunk_size]
        lats = ",".join(f"{p[0]:.5f}" for p in chunk)
        lons = ",".join(f"{p[1]:.5f}" for p in chunk)
        r = requests.get(
            "https://api.open-meteo.com/v1/elevation",
            params={"latitude": lats, "longitude": lons},
            headers={"User-Agent": USER_AGENT_HTTP},
            timeout=12,
        )
        r.raise_for_status()
        vals = r.json().get("elevation", [])
        if len(vals) != len(chunk):
            raise RuntimeError("Elevation API returned mismatched count")
        elevs.extend(float(v) for v in vals)
    return elevs


def route_via_brouter(
    waypoints: List[Tuple[float, float]], profile: str = "fastbike"
) -> List[Tuple[float, float, float]]:
    """
    Routes along real cycling roads via public BRouter server and returns
    [(lat, lon, elev_m), ...] directly with built-in DEM elevation.
    """
    lonlats = "|".join(f"{lon:.6f},{lat:.6f}" for lat, lon in waypoints)
    url = "https://brouter.de/brouter"
    params = {
        "lonlats": lonlats,
        "profile": profile,
        "alternativeidx": 0,
        "format": "geojson",
    }
    r = requests.get(url, params=params, headers={"User-Agent": USER_AGENT_HTTP}, timeout=20)
    r.raise_for_status()
    data = r.json()
    features = data.get("features") or []
    if not features:
        raise RuntimeError("BRouter returned no route features")
    geom = features[0].get("geometry", {})
    coords = geom.get("coordinates") or []
    if len(coords) < 2:
        raise RuntimeError("BRouter returned empty geometry")
    out: List[Tuple[float, float, float]] = []
    for c in coords:
        lon = float(c[0])
        lat = float(c[1])
        elev = float(c[2]) if len(c) >= 3 and c[2] is not None else 0.0
        out.append((lat, lon, elev))
    return out


def route_via_osrm(waypoints: List[Tuple[float, float]]) -> List[Tuple[float, float, float]]:
    """Fallback cycling router via public OSRM + Open-Meteo elevation lookup."""
    coords_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in waypoints)
    url = f"https://router.project-osrm.org/route/v1/cycling/{coords_str}"
    r = requests.get(
        url,
        params={"overview": "full", "geometries": "geojson"},
        headers={"User-Agent": USER_AGENT_HTTP},
        timeout=18,
    )
    r.raise_for_status()
    data = r.json()
    routes = data.get("routes") or []
    if not routes:
        raise RuntimeError("OSRM returned no route")
    raw_coords = routes[0]["geometry"]["coordinates"]
    latlons = [(float(c[1]), float(c[0])) for c in raw_coords]
    # Sample elevation on up to ~250 evenly spaced points and interpolate if route is dense
    if len(latlons) <= 250:
        elevs = fetch_elevations_open_meteo(latlons)
        return [(latlons[i][0], latlons[i][1], elevs[i]) for i in range(len(latlons))]
    step = len(latlons) / 220.0
    sample_indices = sorted(set([int(round(i * step)) for i in range(220)] + [len(latlons) - 1]))
    sample_pts = [latlons[idx] for idx in sample_indices]
    sample_elevs = fetch_elevations_open_meteo(sample_pts)
    out: List[Tuple[float, float, float]] = []
    ptr = 0
    for i, (lat, lon) in enumerate(latlons):
        while ptr + 1 < len(sample_indices) and sample_indices[ptr + 1] < i:
            ptr += 1
        i0 = sample_indices[ptr]
        i1 = sample_indices[min(ptr + 1, len(sample_indices) - 1)]
        if i1 == i0:
            e = sample_elevs[ptr]
        else:
            t = (i - i0) / float(i1 - i0)
            e = sample_elevs[ptr] + (sample_elevs[min(ptr + 1, len(sample_elevs) - 1)] - sample_elevs[ptr]) * t
        out.append((lat, lon, e))
    return out


def fetch_cycling_route(
    waypoints: List[Tuple[float, float]], profile: str = "fastbike"
) -> List[Tuple[float, float, float]]:
    """Tries BRouter first (native 3D elevation), falls back to OSRM + Open-Meteo."""
    errors = []
    try:
        return route_via_brouter(waypoints, profile=profile)
    except Exception as exc:
        errors.append(f"BRouter: {exc}")
    try:
        return route_via_osrm(waypoints)
    except Exception as exc:
        errors.append(f"OSRM: {exc}")
    raise RuntimeError("Routing failed (" + "; ".join(errors) + ")")


def generate_route_by_distance(
    start_lat: float,
    start_lon: float,
    target_km: float,
    style: str = "loop",
    seed: Optional[int] = None,
    profile: str = "fastbike",
) -> RouteModel:
    """
    Generates a real-road cycling loop or out-and-back route starting at
    (start_lat, start_lon) whose total distance closely matches target_km.
    """
    target_km = max(1.0, min(200.0, float(target_km)))
    target_m = target_km * 1000.0
    rng = random.Random(seed if seed is not None else int(time.time() * 1000))
    base_bearing = rng.uniform(0.0, 360.0)
    clockwise = rng.choice([1.0, -1.0])

    def build_waypoints(radius_m: float) -> List[Tuple[float, float]]:
        if style == "out_and_back":
            mid = offset_latlon(start_lat, start_lon, radius_m, base_bearing)
            return [(start_lat, start_lon), mid, (start_lat, start_lon)]
        # 3-waypoint triangle/loop around a displaced center so start is on the perimeter
        center_lat, center_lon = offset_latlon(start_lat, start_lon, radius_m, base_bearing)
        back_brg = (base_bearing + 180.0) % 360.0
        w1 = offset_latlon(center_lat, center_lon, radius_m, (back_brg + clockwise * 95.0) % 360.0)
        w2 = offset_latlon(center_lat, center_lon, radius_m, (back_brg + clockwise * 180.0) % 360.0)
        w3 = offset_latlon(center_lat, center_lon, radius_m, (back_brg + clockwise * 265.0) % 360.0)
        return [(start_lat, start_lon), w1, w2, w3, (start_lat, start_lon)]

    # Initial radius estimate accounting for road sinuosity (~1.28x)
    if style == "out_and_back":
        radius_m = (target_m / 2.0) / 1.28
    else:
        radius_m = target_m / (2.0 * math.pi * 1.28)

    best_model: Optional[RouteModel] = None
    best_err = float("inf")

    for attempt in range(2):
        wps = build_waypoints(radius_m)
        raw = fetch_cycling_route(wps, profile=profile)
        label = f"{target_km:.1f} km {'Out & Back' if style == 'out_and_back' else 'Loop'}"
        model = build_route_model(raw, name=label, mode="distance")
        err = abs(model.total_distance_m - target_m) / target_m
        if err < best_err:
            best_err = err
            best_model = model
        if err <= 0.12 or attempt == 1:
            break
        # Refine radius proportionally
        ratio = max(0.45, min(2.0, target_m / max(100.0, model.total_distance_m)))
        radius_m *= ratio

    assert best_model is not None
    actual_km = best_model.total_distance_m / 1000.0
    best_model.name = f"{actual_km:.1f} km {'Out & Back' if style == 'out_and_back' else 'Loop'}"
    return best_model


def generate_offline_demo_route(
    center_lat: float = 46.2530,
    center_lon: float = 20.1414,
    target_km: float = 8.0,
) -> RouteModel:
    """
    Creates an offline synthetic rolling loop centered on Szeged, Hungary
    so --simulate works seamlessly even with zero internet connection.
    """
    num_pts = 240
    radius_m = (target_km * 1000.0) / (2.0 * math.pi)
    raw: List[Tuple[float, float, float]] = []
    for i in range(num_pts + 1):
        frac = i / float(num_pts)
        theta = frac * 2.0 * math.pi
        # Organic kidney-shaped loop
        r_mod = radius_m * (1.0 + 0.18 * math.sin(2.0 * theta) + 0.08 * math.cos(3.0 * theta))
        lat, lon = offset_latlon(center_lat, center_lon, r_mod, math.degrees(theta))
        # Rolling profile starting near Szeged (~80m) with simulated hills for resistance testing
        elev = (
            80.0
            + 55.0 * (0.5 - 0.5 * math.cos(theta))
            + 24.0 * math.sin(2.0 * theta)
            + 12.0 * math.sin(5.0 * theta)
        )
        raw.append((lat, lon, elev))
    return build_route_model(raw, name=f"Szeged Demo Loop ({target_km:.1f} km)", mode="demo")


def geocode_nominatim(query: str) -> List[Dict[str, Any]]:
    r = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 5},
        headers={"User-Agent": USER_AGENT_HTTP},
        timeout=10,
    )
    r.raise_for_status()
    out = []
    for item in r.json():
        out.append(
            {
                "name": item.get("display_name", query),
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
            }
        )
    return out


def parse_gpx_to_route(gpx_text: str, fallback_name: str = "Imported GPX") -> RouteModel:
    """
    Parses a standard GPX 1.0/1.1 file (<trkpt> or <rtept>) into a RouteModel.
    If elevation tags (<ele>) are missing, attempts Open-Meteo DEM enrichment.
    """
    root = ET.fromstring(gpx_text.strip())

    def local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()

    # Extract route/track name if available
    route_name = fallback_name
    for elem in root.iter():
        if local_tag(elem.tag) == "name" and elem.text and elem.text.strip():
            route_name = elem.text.strip()
            break

    raw_pts: List[Tuple[float, float, Optional[float]]] = []
    for target in ("trkpt", "rtept"):
        pts = [el for el in root.iter() if local_tag(el.tag) == target]
        if len(pts) >= 2:
            for el in pts:
                lat_s = el.attrib.get("lat")
                lon_s = el.attrib.get("lon")
                if lat_s is None or lon_s is None:
                    continue
                ele_val: Optional[float] = None
                for child in el:
                    if local_tag(child.tag) == "ele" and child.text:
                        try:
                            val = float(child.text.strip())
                            if math.isfinite(val):
                                ele_val = val
                        except ValueError:
                            pass
                        break
                raw_pts.append((float(lat_s), float(lon_s), ele_val))
            break

    if len(raw_pts) < 2:
        raise ValueError("GPX file contains fewer than 2 track/route points")

    has_elev = any(p[2] is not None for p in raw_pts)
    coords_3d: List[Tuple[float, float, float]] = []
    if has_elev:
        last_e = next(p[2] for p in raw_pts if p[2] is not None)
        assert last_e is not None
        for lat, lon, ele in raw_pts:
            e = ele if ele is not None else last_e
            last_e = e
            coords_3d.append((lat, lon, e))
    else:
        # Enrich missing elevations via Open-Meteo (graceful 0.0m fallback if offline)
        latlons = [(p[0], p[1]) for p in raw_pts]
        try:
            if len(latlons) <= 250:
                elevs = fetch_elevations_open_meteo(latlons)
                coords_3d = [(latlons[i][0], latlons[i][1], elevs[i]) for i in range(len(latlons))]
            else:
                step = len(latlons) / 220.0
                sample_idx = sorted(set([int(round(i * step)) for i in range(220)] + [len(latlons) - 1]))
                sample_elevs = fetch_elevations_open_meteo([latlons[i] for i in sample_idx])
                ptr = 0
                for i, (lat, lon) in enumerate(latlons):
                    while ptr + 1 < len(sample_idx) and sample_idx[ptr + 1] < i:
                        ptr += 1
                    i0 = sample_idx[ptr]
                    i1 = sample_idx[min(ptr + 1, len(sample_idx) - 1)]
                    if i1 == i0:
                        e = sample_elevs[ptr]
                    else:
                        t = (i - i0) / float(i1 - i0)
                        e = sample_elevs[ptr] + (sample_elevs[min(ptr + 1, len(sample_elevs) - 1)] - sample_elevs[ptr]) * t
                    coords_3d.append((lat, lon, e))
        except Exception:
            coords_3d = [(p[0], p[1], 0.0) for p in raw_pts]

    return build_route_model(coords_3d, name=route_name, mode="gpx")


# ---------------------------------------------------------------------------
# Cycling Physics & Physiological Models
# ---------------------------------------------------------------------------
def effective_cycling_grade_pct(grade_pct: float) -> float:
    """
    Applies realistic piecewise downhill damping: true 1.0x gravity on all climbs
    and gentle false flats (down to -3%), tapering to 0.50x beyond -3% to reflect
    upright cornering/braking on steeper winding descents.
    """
    if grade_pct >= -3.0:
        return grade_pct
    return -3.0 + (grade_pct + 3.0) * 0.50


def solve_cycling_speed_mps(
    power_watts: float,
    grade_pct: float,
    total_mass_kg: float = 93.5,
    crr: float = 0.005,
    cda: float = 0.43,
    rho: float = 1.225,
) -> float:
    """
    Solves outdoor cycling steady-state speed (m/s) from power (W) and grade (%)
    calibrated to Martin et al. (1998) for a 188cm/85kg casual rider on the hoods.
    """
    eff_power = max(0.0, power_watts) * 0.97  # ~3% drivetrain loss
    eff_grade = max(-20.0, min(25.0, effective_cycling_grade_pct(grade_pct)))
    theta = math.atan(eff_grade / 100.0)
    g = 9.80665
    f_roll_grav = total_mass_kg * g * (math.sin(theta) + crr * math.cos(theta))
    k_aero = 0.5 * rho * cda

    if eff_power <= 1.0:
        # Coasting downhill whenever gravity overcomes rolling resistance (eff_grade < -0.5%)
        if f_roll_grav < 0.0:
            return min(16.0, math.sqrt(-f_roll_grav / k_aero))  # max ~57.6 km/h coasting
        return 0.0

    # Globally convergent bisection on the strictly increasing branch past any local minimum
    lo = 0.0
    if f_roll_grav < 0.0:
        lo = math.sqrt(-f_roll_grav / (3.0 * k_aero))
    hi = max(lo + 1.0, 25.0)
    while (k_aero * (hi ** 3) + f_roll_grav * hi - eff_power) < 0.0 and hi < 40.0:
        hi *= 1.5

    for _ in range(32):
        mid = 0.5 * (lo + hi)
        if (k_aero * (mid ** 3) + f_roll_grav * mid - eff_power) < 0.0:
            lo = mid
        else:
            hi = mid
    return max(0.4, min(18.0, 0.5 * (lo + hi)))  # max ~64.8 km/h on extreme mountain descents


def step_cycling_speed_mps(
    cur_v_mps: float,
    power_watts: float,
    grade_pct: float,
    dt: float,
    total_mass_kg: float = 93.5,
    crr: float = 0.005,
    cda: float = 0.43,
    rho: float = 1.225,
) -> float:
    """
    Advances cycling speed (m/s) over dt via Newtonian force integration:
      m_eff * dv/dt = F_drive - F_grav - F_roll - F_aero
    Converges to the exact same steady-state speeds as solve_cycling_speed_mps()
    while conserving kinetic/potential energy during starts, rollers, and coasting.
    """
    eff_power = max(0.0, power_watts) * 0.97  # ~3% drivetrain loss
    eff_grade = max(-20.0, min(25.0, effective_cycling_grade_pct(grade_pct)))
    theta = math.atan(eff_grade / 100.0)
    g = 9.80665
    f_grav = total_mass_kg * g * math.sin(theta)
    f_roll_mag = total_mass_kg * g * crr * math.cos(theta)
    k_aero = 0.5 * rho * cda
    m_eff = total_mass_kg + 1.45  # +1.45 kg wheel rotational inertia (Martin et al. 1998)
    v_cap = 18.0 if eff_power > 1.0 else 16.0

    v = max(0.0, cur_v_mps)
    substeps = 4
    sub_dt = dt / substeps
    for _ in range(substeps):
        f_drive = min(240.0, eff_power / max(v, 0.25)) if eff_power > 1.0 else 0.0
        if v <= 0.01 and (f_drive - f_grav) <= f_roll_mag:
            v = 0.0
            continue
        f_net = f_drive - f_grav - f_roll_mag - k_aero * (v * v)
        v_next = max(0.0, v + (f_net / m_eff) * sub_dt)
        if v_next > v_cap:
            # Smooth soft braking if transitioning from pedaling cap (18 m/s) to coasting cap (16 m/s)
            v_next = max(v_cap, v - 2.0 * sub_dt) if v > v_cap else v_cap
        v = v_next

    if eff_power <= 1.0 and v < 0.15 and (f_grav + f_roll_mag) >= 0.0:
        return 0.0
    return v


def _mifflin_bmr_per_s(
    weight_kg: float = 85.0,
    height_cm: float = 188.0,
    age: int = 32,
    sex: str = "male",
) -> float:
    """Mifflin-St Jeor resting metabolic rate in kcal/s."""
    sex_offset = -161.0 if str(sex).lower() == "female" else 5.0
    bmr_day = 10.0 * weight_kg + 6.25 * height_cm - 5.0 * age + sex_offset
    return max(0.011, bmr_day / 86400.0)


def compute_cycling_kcal_per_s(
    power_watts: float,
    hr_bpm: Optional[int],
    weight_kg: float = 85.0,
    height_cm: float = 188.0,
    age: int = 32,
    sex: str = "male",
) -> float:
    """Physiological cycling calorie burn (kcal/s) blending mechanical work & Keytel HR."""
    bmr_per_s = _mifflin_bmr_per_s(weight_kg, height_cm, age, sex)
    mech_kcal_s = (max(0.0, power_watts) / 0.24) / 4184.0
    if hr_bpm is not None and hr_bpm >= 75:
        if str(sex).lower() == "female":
            keytel_min = (
                -20.4022 + 0.4472 * hr_bpm - 0.1263 * weight_kg + 0.0740 * age
            ) / 4.184
        else:
            keytel_min = (
                -55.0969 + 0.6309 * hr_bpm + 0.1988 * weight_kg + 0.2017 * age
            ) / 4.184
        hr_kcal_s = max(bmr_per_s, keytel_min / 60.0)
        if power_watts > 15:
            return 0.65 * (mech_kcal_s + bmr_per_s) + 0.35 * hr_kcal_s
        return hr_kcal_s
    return max(bmr_per_s, mech_kcal_s + bmr_per_s)


# ---------------------------------------------------------------------------
# Structured Cycling Workout Generator (Time + Intensity + Target Calories)
# ---------------------------------------------------------------------------
@dataclass
class WorkoutStep:
    name: str
    kind: str  # "warmup" | "steady" | "work" | "recovery" | "cooldown"
    duration_s: int
    target_pct_ftp: float
    target_watts: int
    target_cadence_rpm: int
    target_level: int
    est_kcal: float = 0.0
    target_split_500m_s: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "duration_s": int(self.duration_s),
            "target_pct_ftp": round(self.target_pct_ftp, 3),
            "target_watts": int(self.target_watts),
            "target_cadence_rpm": int(self.target_cadence_rpm),
            "target_level": int(self.target_level),
            "est_kcal": round(self.est_kcal, 1),
        }
        if self.target_split_500m_s is not None:
            d["target_split_500m_s"] = round(self.target_split_500m_s, 1)
        return d


@dataclass
class StructuredWorkout:
    name: str
    intensity: str  # "easy" | "moderate" | "hard" | "intervals"
    duration_s: int
    target_kcal: int
    est_kcal: int
    avg_target_watts: int
    est_if: float
    est_tss: float
    note: str
    steps: List[WorkoutStep] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "intensity": self.intensity,
            "duration_s": int(self.duration_s),
            "target_kcal": int(self.target_kcal),
            "est_kcal": int(self.est_kcal),
            "avg_target_watts": int(self.avg_target_watts),
            "est_if": round(self.est_if, 2),
            "est_tss": round(self.est_tss, 1),
            "note": self.note,
            "steps": [s.to_dict() for s in self.steps],
        }

    def step_at(self, elapsed_s: float) -> Tuple[int, WorkoutStep, float, float]:
        """Returns (step_idx, step, step_elapsed_s, step_remaining_s)."""
        if not self.steps:
            fallback = WorkoutStep("Free Ride", "steady", 60, 0.70, 160, 85, 18, 0.0)
            return 0, fallback, 0.0, 60.0
        acc = 0.0
        for i, st in enumerate(self.steps):
            end = acc + st.duration_s
            if elapsed_s < end or i == len(self.steps) - 1:
                step_el = max(0.0, min(float(st.duration_s), elapsed_s - acc))
                step_rem = max(0.0, float(st.duration_s) - step_el)
                return i, st, step_el, step_rem
            acc = end
        last = self.steps[-1]
        return len(self.steps) - 1, last, float(last.duration_s), 0.0


def _pct_ftp_to_level(
    target_pct_ftp: float,
    base_level: int = 18,
    min_level: int = 1,
    max_level: int = 32,
) -> int:
    # Anchored to the rider's calibrated flat cruising level (base_level ≈ 80% FTP)
    raw = float(base_level) + (target_pct_ftp - 0.80) * 14.0
    return max(int(min_level), min(int(max_level), int(round(raw))))


def _intensity_profile_bike(intens: str) -> Tuple[float, float, float, float]:
    """Returns (base, mid, high, peak) % FTP anchors for playful bike workout profiles."""
    if intens == "easy":
        return (0.55, 0.62, 0.68, 0.75)
    if intens == "hard":
        return (0.58, 0.78, 0.92, 1.04)
    if intens == "intervals":
        return (0.54, 0.76, 0.98, 1.15)
    return (0.56, 0.70, 0.82, 0.92)


def _intensity_profile_row(intens: str) -> Tuple[float, float, float, float]:
    """Returns (base, mid, high, peak) effort anchors for playful rowing workout profiles."""
    if intens == "easy":
        return (0.62, 0.70, 0.78, 0.86)
    if intens == "hard":
        return (0.64, 0.88, 1.10, 1.24)
    if intens == "intervals":
        return (0.60, 0.86, 1.16, 1.38)
    return (0.64, 0.80, 0.96, 1.10)


def _build_playful_bike_steps(
    style: str,
    intens: str,
    warmup_s: int,
    cooldown_s: int,
    main_s: int,
) -> Tuple[str, List[Tuple[str, str, float, float, int]]]:
    base, mid, high, peak = _intensity_profile_bike(intens)
    raw: List[Tuple[str, str, float, float, int]] = []
    half = warmup_s // 2
    raw.append(("Warm-Up 1", "warmup", float(half), 0.52, 84))
    raw.append(("Warm-Up 2", "warmup", float(warmup_s - half), 0.66, 90))

    if style == "pyramid":
        label = "Pyramid Ride"
        if main_s >= 900:
            shape = [
                ("Step 1 Up", "steady", 1.0, base, 84),
                ("Step 2 Up", "work", 1.2, mid, 88),
                ("Step 3 Up", "work", 1.4, high, 92),
                ("Peak!", "work", 1.0, peak, 96),
                ("Step 3 Down", "work", 1.4, high, 90),
                ("Step 2 Down", "steady", 1.2, mid, 86),
                ("Step 1 Down", "recovery", 1.0, base, 82),
            ]
        else:
            shape = [
                ("Climb 1", "steady", 1.0, mid, 86),
                ("Climb 2", "work", 1.2, high, 91),
                ("Peak!", "work", 1.1, peak, 96),
                ("Descend 2", "work", 1.2, high, 89),
                ("Descend 1", "recovery", 1.0, mid, 83),
            ]
        w_sum = sum(x[2] for x in shape)
        for nm, kind, w, pct, cad in shape:
            raw.append((nm, kind, main_s * (w / w_sum), pct, cad))
    elif style == "ramps":
        label = "Rolling Ramps"
        n_ramps = 3 if main_s >= 1500 else 2
        ramp_s = main_s / n_ramps
        for r in range(n_ramps):
            tag = f"{r + 1}/{n_ramps}"
            raw.append((f"Ramp {tag} · Base", "steady", ramp_s * 0.24, base, 82))
            raw.append((f"Ramp {tag} · Build", "work", ramp_s * 0.24, mid, 87))
            raw.append((f"Ramp {tag} · Push", "work", ramp_s * 0.20, high, 92))
            raw.append((f"Ramp {tag} · Summit", "work", ramp_s * 0.14, peak, 96))
            raw.append((f"Float {tag}", "recovery", ramp_s * 0.18, max(0.48, base - 0.04), 78))
    elif style == "surges":
        label = "Rolling Surges"
        pattern = [
            ("Cruise Wave", "steady", 2.0, mid, 86),
            ("Quick Kick", "work", 0.65, peak, 98),
            ("Float", "recovery", 0.9, base, 80),
            ("Long Surge", "work", 1.35, high, 92),
            ("Easy Spin", "recovery", 0.85, base, 79),
            ("Punch!", "work", 0.5, min(1.20, peak + 0.04), 100),
            ("Cruise Home", "steady", 1.5, mid, 85),
        ]
        rounds = 2 if main_s >= 1800 else 1
        total_w = sum(x[2] for x in pattern) * rounds
        for rd in range(rounds):
            suf = f" {rd + 1}" if rounds > 1 else ""
            for nm, kind, w, pct, cad in pattern:
                raw.append((f"{nm}{suf}", kind, main_s * (w / total_w), pct, cad))
    else:  # "mixed"
        label = "Playful Mix"
        blocks = [
            ("Steady Opener", "steady", 1.6, mid, 85),
            ("Climb 1/3", "steady", 0.9, base + (mid - base) * 0.5, 83),
            ("Climb 2/3", "work", 0.9, high, 89),
            ("Summit!", "work", 0.7, peak, 95),
            ("Breathe", "recovery", 0.85, base - 0.04, 78),
            ("Surge 1", "work", 0.55, min(1.18, peak + 0.02), 98),
            ("Float", "recovery", 0.55, base, 80),
            ("Surge 2", "work", 0.75, high, 94),
            ("Mini-Peak", "work", 0.55, peak, 97),
            ("Tempo Flush", "steady", 1.35, mid, 86),
        ]
        total_w = sum(x[2] for x in blocks)
        for nm, kind, w, pct, cad in blocks:
            raw.append((nm, kind, main_s * (w / total_w), pct, cad))

    raw.append(("Cool-Down", "cooldown", float(cooldown_s), 0.48, 76))
    return label, raw


def _build_playful_row_steps(
    style: str,
    intens: str,
    warmup_s: int,
    cooldown_s: int,
    main_s: int,
) -> Tuple[str, List[Tuple[str, str, float, float, int]]]:
    base, mid, high, peak = _intensity_profile_row(intens)
    raw: List[Tuple[str, str, float, float, int]] = []
    raw.append(("Warm-Up", "warmup", float(warmup_s), 0.65, 20))

    if style == "pyramid":
        label = "Pyramid Row"
        if main_s >= 780:
            shape = [
                ("Step 1 Up", "steady", 1.0, base, 20),
                ("Step 2 Up", "work", 1.2, mid, 23),
                ("Step 3 Up", "work", 1.4, high, 26),
                ("Peak!", "work", 1.0, peak, 29),
                ("Step 3 Down", "work", 1.4, high, 25),
                ("Step 2 Down", "steady", 1.2, mid, 22),
                ("Step 1 Down", "recovery", 1.0, base, 19),
            ]
        else:
            shape = [
                ("Build 1", "steady", 1.0, mid, 22),
                ("Build 2", "work", 1.25, high, 25),
                ("Peak!", "work", 1.0, peak, 29),
                ("Ease 2", "work", 1.25, high, 24),
                ("Ease 1", "recovery", 1.0, base, 19),
            ]
        w_sum = sum(x[2] for x in shape)
        for nm, kind, w, eff, spm in shape:
            raw.append((nm, kind, main_s * (w / w_sum), eff, spm))
    elif style == "ramps":
        label = "Ladder Row"
        n_ramps = 3 if main_s >= 1200 else 2
        ramp_s = main_s / n_ramps
        for r in range(n_ramps):
            tag = f"{r + 1}/{n_ramps}"
            raw.append((f"Ladder {tag} · Base", "steady", ramp_s * 0.24, base, 20))
            raw.append((f"Ladder {tag} · Drive", "work", ramp_s * 0.24, mid, 23))
            raw.append((f"Ladder {tag} · Hard", "work", ramp_s * 0.20, high, 26))
            raw.append((f"Ladder {tag} · Top", "work", ramp_s * 0.14, peak, 29))
            raw.append((f"Paddle {tag}", "recovery", ramp_s * 0.18, max(0.54, base - 0.06), 18))
    elif style == "surges":
        label = "Power Play Row"
        pattern = [
            ("Cruise Row", "steady", 1.8, mid, 22),
            ("Power 10s", "work", 0.6, peak, 30),
            ("Loose Paddle", "recovery", 0.85, base, 18),
            ("Long Drive", "work", 1.3, high, 26),
            ("Easy Glide", "recovery", 0.8, base, 19),
            ("Fast Burst", "work", 0.5, min(1.45, peak + 0.05), 31),
            ("Smooth Finish", "steady", 1.4, mid, 22),
        ]
        rounds = 2 if main_s >= 1320 else 1
        total_w = sum(x[2] for x in pattern) * rounds
        for rd in range(rounds):
            suf = f" {rd + 1}" if rounds > 1 else ""
            for nm, kind, w, eff, spm in pattern:
                raw.append((f"{nm}{suf}", kind, main_s * (w / total_w), eff, spm))
    else:  # "mixed"
        label = "Playful Mix Row"
        blocks = [
            ("Rhythm Opener", "steady", 1.5, mid, 21),
            ("Ladder 1/3", "steady", 0.85, base, 20),
            ("Ladder 2/3", "work", 0.85, high, 25),
            ("Peak Pull!", "work", 0.7, peak, 29),
            ("Catch Breath", "recovery", 0.85, max(0.54, base - 0.05), 18),
            ("Sprint Burst", "work", 0.55, min(1.45, peak + 0.04), 30),
            ("Easy Paddle", "recovery", 0.6, base, 19),
            ("Negative Split", "work", 1.1, high, 26),
            ("Final Cruise", "steady", 1.2, mid, 22),
        ]
        total_w = sum(x[2] for x in blocks)
        for nm, kind, w, eff, spm in blocks:
            raw.append((nm, kind, main_s * (w / total_w), eff, spm))

    raw.append(("Cool-Down", "cooldown", float(cooldown_s), 0.55, 18))
    return label, raw


def generate_structured_workout(
    duration_min: int,
    intensity: str,
    target_kcal: Optional[int],
    settings: Dict[str, Any],
    style: str = "classic",
) -> StructuredWorkout:
    dur_min = max(10, min(180, int(round(duration_min))))
    total_s = dur_min * 60
    intens = str(intensity or "moderate").lower()
    if intens not in ("easy", "moderate", "hard", "intervals"):
        intens = "moderate"
    st_mode = str(style or "classic").lower()
    if st_mode not in ("classic", "pyramid", "ramps", "surges", "mixed"):
        st_mode = "classic"

    ftp = max(50, int(settings.get("ftp_watts", 230)))
    weight_kg = float(settings.get("weight_kg", 85.0))
    height_cm = float(settings.get("height_cm", 188.0))
    age = int(settings.get("age", 32))
    sex = str(settings.get("sex", "male"))
    base_lvl = int(settings.get("base_level", 18))
    min_lvl = int(settings.get("min_level", 1))
    max_lvl = int(settings.get("max_level", 32))

    raw_steps: List[Tuple[str, str, float, float, int]] = []
    warmup_s = max(180, min(600, int(round((total_s * 0.14) / 30.0) * 30)))
    cooldown_s = max(120, min(480, int(round((total_s * 0.12) / 30.0) * 30)))
    if warmup_s + cooldown_s >= total_s - 180:
        warmup_s = int(round((total_s * 0.18) / 30.0) * 30)
        cooldown_s = int(round((total_s * 0.15) / 30.0) * 30)
    main_s = max(120, total_s - warmup_s - cooldown_s)

    if st_mode != "classic":
        label, raw_steps = _build_playful_bike_steps(st_mode, intens, warmup_s, cooldown_s, main_s)
    elif intens == "easy":
        label = "Easy Endurance"
        half = warmup_s // 2
        raw_steps.append(("Warm-Up 1", "warmup", float(half), 0.50, 82))
        raw_steps.append(("Warm-Up 2", "warmup", float(warmup_s - half), 0.58, 86))
        if main_s >= 1200:
            n_blocks = max(2, min(4, main_s // 600))
            b_len = main_s / n_blocks
            for i in range(n_blocks):
                pct = 0.64 if i % 2 == 0 else 0.68
                cad = 84 if i % 2 == 0 else 90
                raw_steps.append((f"Endurance {i + 1}/{n_blocks}", "steady", b_len, pct, cad))
        else:
            raw_steps.append(("Steady Z2 Spin", "steady", float(main_s), 0.65, 86))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.48, 76))
    elif intens == "moderate":
        label = "Tempo Builder"
        half = warmup_s // 2
        raw_steps.append(("Warm-Up 1", "warmup", float(half), 0.55, 84))
        raw_steps.append(("Warm-Up 2", "warmup", float(warmup_s - half), 0.66, 90))
        reps = max(2, min(5, int(round(main_s / 540.0))))
        work_share = 0.72
        unit_s = main_s / reps
        rec_s = max(60.0, round((unit_s * (1.0 - work_share)) / 15.0) * 15.0)
        work_s = max(120.0, unit_s - rec_s)
        for i in range(reps):
            raw_steps.append((f"Tempo {i + 1}/{reps}", "work", work_s, 0.84, 88))
            if i < reps - 1:
                raw_steps.append((f"Easy Spin {i + 1}/{reps - 1}", "recovery", rec_s, 0.60, 82))
            else:
                raw_steps.append(("Final Cruise", "steady", rec_s, 0.66, 85))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.50, 76))
    elif intens == "hard":
        label = "Sweet Spot & Threshold"
        half = warmup_s // 2
        raw_steps.append(("Warm-Up 1", "warmup", float(half), 0.55, 85))
        raw_steps.append(("Warm-Up 2", "warmup", float(warmup_s - half), 0.70, 92))
        reps = max(2, min(4, int(round(main_s / 600.0))))
        unit_s = main_s / reps
        rec_s = max(90.0, round((unit_s * 0.28) / 15.0) * 15.0)
        work_s = max(180.0, unit_s - rec_s)
        for i in range(reps):
            pct = 0.94 if (i % 2 == 1 or reps <= 2) else 0.90
            raw_steps.append((f"Threshold {i + 1}/{reps}", "work", work_s, pct, 90))
            if i < reps - 1:
                raw_steps.append((f"Recovery {i + 1}/{reps - 1}", "recovery", rec_s, 0.54, 78))
            else:
                raw_steps.append(("Steady Flush", "steady", rec_s, 0.60, 82))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.48, 75))
    else:
        label = "VO2 Intervals"
        w1 = int(warmup_s * 0.55)
        w2 = max(60, warmup_s - w1)
        raw_steps.append(("Warm-Up", "warmup", float(w1), 0.56, 85))
        raw_steps.append(("Opener Spin", "warmup", float(w2), 0.78, 95))
        if main_s >= 1500:
            work_len, rec_len = 180.0, 180.0
        elif main_s >= 900:
            work_len, rec_len = 120.0, 120.0
        else:
            work_len, rec_len = 90.0, 90.0
        reps = max(3, min(10, int(round(main_s / (work_len + rec_len)))))
        pair_s = main_s / reps
        w_s = pair_s * 0.5
        r_s = pair_s - w_s
        for i in range(reps):
            raw_steps.append((f"Interval {i + 1}/{reps}", "work", w_s, 1.10, 96))
            raw_steps.append((f"Recovery {i + 1}/{reps}", "recovery", r_s, 0.50, 76))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.46, 74))

    raw_sum = sum(r[2] for r in raw_steps)
    durs: List[int] = [max(30, int(round((r[2] / raw_sum) * total_s))) for r in raw_steps]
    diff_s = total_s - sum(durs)
    if durs:
        durs[-1] = max(30, durs[-1] + diff_s)
        if sum(durs) != total_s:
            longest_idx = max(range(len(durs)), key=lambda i: durs[i])
            durs[longest_idx] = max(30, durs[longest_idx] + (total_s - sum(durs)))

    def _eval_kcal(scale: float) -> Tuple[float, List[float], List[float]]:
        tot_k = 0.0
        pcts: List[float] = []
        ks: List[float] = []
        for idx, (_, kind, _, base_pct, _) in enumerate(raw_steps):
            if kind in ("warmup", "cooldown"):
                s_eff = 1.0 + (scale - 1.0) * 0.35
                p = max(0.40, min(0.85, base_pct * s_eff))
            elif kind == "recovery":
                s_eff = 1.0 + (scale - 1.0) * 0.50
                p = max(0.40, min(0.78, base_pct * s_eff))
            else:
                p = max(0.42, min(1.22, base_pct * scale))
            watts = ftp * p
            kcal_step = compute_cycling_kcal_per_s(watts, None, weight_kg, height_cm, age, sex) * durs[idx]
            pcts.append(p)
            ks.append(kcal_step)
            tot_k += kcal_step
        return tot_k, pcts, ks

    base_kcal, scaled_pcts, step_kcals = _eval_kcal(1.0)
    note = ""
    desired_kcal = int(target_kcal) if (target_kcal is not None and int(target_kcal) > 0) else int(round(base_kcal))

    if target_kcal is not None and int(target_kcal) > 0:
        lo_k, _, _ = _eval_kcal(0.55)
        hi_k, _, _ = _eval_kcal(1.30)
        if desired_kcal > hi_k:
            scale = 1.30
            base_kcal, scaled_pcts, step_kcals = _eval_kcal(scale)
            kcal_per_min = base_kcal / max(1.0, dur_min)
            need_min = int(round(desired_kcal / max(1.0, kcal_per_min)))
            note = f"Capped safely at max intensity (~{int(round(base_kcal))} kcal). Extend time to ~{need_min} min to hit {desired_kcal} kcal."
        elif desired_kcal < lo_k:
            scale = 0.55
            base_kcal, scaled_pcts, step_kcals = _eval_kcal(scale)
            note = f"Lowered to gentle recovery floor (~{int(round(base_kcal))} kcal)."
        else:
            lo_s, hi_s = 0.55, 1.30
            for _ in range(20):
                mid = 0.5 * (lo_s + hi_s)
                k_mid, _, _ = _eval_kcal(mid)
                if k_mid < desired_kcal:
                    lo_s = mid
                else:
                    hi_s = mid
            base_kcal, scaled_pcts, step_kcals = _eval_kcal(0.5 * (lo_s + hi_s))
            note = f"Scaled routine to match ~{int(round(base_kcal))} kcal target."

    steps: List[WorkoutStep] = []
    pwr_sum = 0.0
    pwr_1hz: List[int] = []
    for idx, (s_name, kind, _, _, cad) in enumerate(raw_steps):
        p = scaled_pcts[idx]
        w = max(25, int(round(ftp * p)))
        lvl = _pct_ftp_to_level(p, base_lvl, min_lvl, max_lvl)
        steps.append(
            WorkoutStep(
                name=s_name,
                kind=kind,
                duration_s=durs[idx],
                target_pct_ftp=p,
                target_watts=w,
                target_cadence_rpm=cad,
                target_level=lvl,
                est_kcal=step_kcals[idx],
            )
        )
        pwr_sum += w * durs[idx]
        pwr_1hz.extend([w] * durs[idx])

    avg_w = int(round(pwr_sum / max(1, total_s)))
    np_est = compute_normalized_power(pwr_1hz) or avg_w
    est_if = np_est / max(1.0, float(ftp))
    est_tss = (total_s * np_est * est_if) / (max(1.0, float(ftp)) * 36.0)
    final_kcal = int(round(base_kcal))

    return StructuredWorkout(
        name=f"{label} {dur_min}m",
        intensity=intens,
        duration_s=total_s,
        target_kcal=desired_kcal,
        est_kcal=final_kcal,
        avg_target_watts=avg_w,
        est_if=est_if,
        est_tss=est_tss,
        note=note,
        steps=steps,
    )


def _row_effort_to_level(
    target_effort: float,
    base_level: int = 1,
    min_level: int = 1,
    max_level: int = 15,
) -> int:
    # Anchored to the rower's baseline easy floor (base_level ≈ 0.62 effort) so
    # steps visibly climb from base_level upward (e.g. L1 -> L3 -> L5 -> L7 -> L5 -> L3 -> L1).
    raw = float(base_level) + (target_effort - 0.62) * 12.0
    return max(int(min_level), min(int(max_level), int(round(raw))))


def _row_watts_to_split_500m(watts: float) -> float:
    w = max(25.0, float(watts))
    v_mps = (w / 2.80) ** (1.0 / 3.0)
    return 500.0 / v_mps


def generate_rowing_workout(
    duration_min: int,
    intensity: str,
    target_kcal: Optional[int],
    settings: Dict[str, Any],
    style: str = "classic",
) -> StructuredWorkout:
    dur_min = max(10, min(120, int(round(duration_min))))
    total_s = dur_min * 60
    intens = str(intensity or "moderate").lower()
    if intens not in ("easy", "moderate", "hard", "intervals"):
        intens = "moderate"
    st_mode = str(style or "classic").lower()
    if st_mode not in ("classic", "pyramid", "ramps", "surges", "mixed"):
        st_mode = "classic"

    weight_kg = float(settings.get("weight_kg", 85.0))
    height_cm = float(settings.get("height_cm", 188.0))
    age = int(settings.get("age", 32))
    sex = str(settings.get("sex", "male"))
    base_lvl = max(1, min(15, int(settings.get("row_base_level", 1))))
    base_w = float(max(80, estimate_rowing_power_watts(None, 24.0, base_lvl, 15)))

    raw_steps: List[Tuple[str, str, float, float, int]] = []
    warmup_s = max(150, min(420, int(round((total_s * 0.14) / 30.0) * 30)))
    cooldown_s = max(120, min(360, int(round((total_s * 0.12) / 30.0) * 30)))
    if warmup_s + cooldown_s >= total_s - 180:
        warmup_s = int(round((total_s * 0.18) / 30.0) * 30)
        cooldown_s = int(round((total_s * 0.15) / 30.0) * 30)
    main_s = max(120, total_s - warmup_s - cooldown_s)

    if st_mode != "classic":
        label, raw_steps = _build_playful_row_steps(st_mode, intens, warmup_s, cooldown_s, main_s)
    elif intens == "easy":
        label = "Easy Row"
        raw_steps.append(("Warm-Up", "warmup", float(warmup_s), 0.65, 20))
        if main_s >= 900:
            n_blocks = max(2, min(4, main_s // 480))
            b_len = main_s / n_blocks
            for i in range(n_blocks):
                eff = 0.74 if i % 2 == 0 else 0.80
                spm = 20 if i % 2 == 0 else 22
                raw_steps.append((f"Steady {i + 1}/{n_blocks}", "steady", b_len, eff, spm))
        else:
            raw_steps.append(("Steady Z2 Row", "steady", float(main_s), 0.76, 21))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.55, 18))
    elif intens == "moderate":
        label = "Tempo Row"
        raw_steps.append(("Warm-Up", "warmup", float(warmup_s), 0.68, 20))
        reps = max(2, min(5, int(round(main_s / 420.0))))
        unit_s = main_s / reps
        rec_s = max(60.0, round((unit_s * 0.28) / 15.0) * 15.0)
        work_s = max(120.0, unit_s - rec_s)
        for i in range(reps):
            raw_steps.append((f"Tempo {i + 1}/{reps}", "work", work_s, 0.98, 24))
            if i < reps - 1:
                raw_steps.append((f"Easy Paddle {i + 1}/{reps - 1}", "recovery", rec_s, 0.66, 19))
            else:
                raw_steps.append(("Cruise Finish", "steady", rec_s, 0.74, 21))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.56, 18))
    elif intens == "hard":
        label = "Power Threshold Row"
        raw_steps.append(("Warm-Up", "warmup", float(warmup_s), 0.70, 21))
        reps = max(2, min(4, int(round(main_s / 480.0))))
        unit_s = main_s / reps
        rec_s = max(90.0, round((unit_s * 0.30) / 15.0) * 15.0)
        work_s = max(150.0, unit_s - rec_s)
        for i in range(reps):
            eff = 1.18 if (i % 2 == 1 or reps <= 2) else 1.12
            raw_steps.append((f"Power {i + 1}/{reps}", "work", work_s, eff, 26))
            if i < reps - 1:
                raw_steps.append((f"Recovery {i + 1}/{reps - 1}", "recovery", rec_s, 0.62, 18))
            else:
                raw_steps.append(("Steady Flush", "steady", rec_s, 0.70, 20))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.55, 18))
    else:
        label = "Row Sprints"
        w1 = int(warmup_s * 0.6)
        w2 = max(60, warmup_s - w1)
        raw_steps.append(("Warm-Up", "warmup", float(w1), 0.66, 20))
        raw_steps.append(("Power Opener", "warmup", float(w2), 0.90, 25))
        pair_target = 180.0 if main_s >= 900 else 120.0
        reps = max(3, min(10, int(round(main_s / pair_target))))
        pair_s = main_s / reps
        w_s = pair_s * 0.45
        r_s = pair_s - w_s
        for i in range(reps):
            raw_steps.append((f"Sprint {i + 1}/{reps}", "work", w_s, 1.32, 30))
            raw_steps.append((f"Paddle {i + 1}/{reps}", "recovery", r_s, 0.58, 18))
        raw_steps.append(("Cool-Down", "cooldown", float(cooldown_s), 0.54, 18))

    raw_sum = sum(r[2] for r in raw_steps)
    durs: List[int] = [max(30, int(round((r[2] / raw_sum) * total_s))) for r in raw_steps]
    diff_s = total_s - sum(durs)
    if durs:
        durs[-1] = max(30, durs[-1] + diff_s)
        if sum(durs) != total_s:
            longest_idx = max(range(len(durs)), key=lambda i: durs[i])
            durs[longest_idx] = max(30, durs[longest_idx] + (total_s - sum(durs)))

    def _eval_row_kcal(scale: float) -> Tuple[float, List[float], List[float]]:
        tot_k = 0.0
        effs: List[float] = []
        ks: List[float] = []
        for idx, (_, kind, _, base_eff, spm) in enumerate(raw_steps):
            if kind in ("warmup", "cooldown"):
                s_eff = 1.0 + (scale - 1.0) * 0.35
                p = max(0.45, min(0.95, base_eff * s_eff))
            elif kind == "recovery":
                s_eff = 1.0 + (scale - 1.0) * 0.45
                p = max(0.45, min(0.85, base_eff * s_eff))
            else:
                p = max(0.50, min(1.55, base_eff * scale))
            watts = max(30, int(round(base_w * p)))
            k_step = estimate_rowing_kcal_per_s(watts, float(spm), weight_kg, None, height_cm, age, sex) * durs[idx]
            effs.append(p)
            ks.append(k_step)
            tot_k += k_step
        return tot_k, effs, ks

    base_kcal, scaled_effs, step_kcals = _eval_row_kcal(1.0)
    note = ""
    desired_kcal = int(target_kcal) if (target_kcal is not None and int(target_kcal) > 0) else int(round(base_kcal))

    if target_kcal is not None and int(target_kcal) > 0:
        lo_k, _, _ = _eval_row_kcal(0.55)
        hi_k, _, _ = _eval_row_kcal(1.45)
        if desired_kcal > hi_k:
            base_kcal, scaled_effs, step_kcals = _eval_row_kcal(1.45)
            kcal_per_min = base_kcal / max(1.0, dur_min)
            need_min = int(round(desired_kcal / max(1.0, kcal_per_min)))
            note = f"Capped safely at max effort (~{int(round(base_kcal))} kcal). Extend time to ~{need_min} min to hit {desired_kcal} kcal."
        elif desired_kcal < lo_k:
            base_kcal, scaled_effs, step_kcals = _eval_row_kcal(0.55)
            note = f"Lowered to gentle recovery floor (~{int(round(base_kcal))} kcal)."
        else:
            lo_s, hi_s = 0.55, 1.45
            for _ in range(20):
                mid = 0.5 * (lo_s + hi_s)
                k_mid, _, _ = _eval_row_kcal(mid)
                if k_mid < desired_kcal:
                    lo_s = mid
                else:
                    hi_s = mid
            base_kcal, scaled_effs, step_kcals = _eval_row_kcal(0.5 * (lo_s + hi_s))
            note = f"Scaled routine to match ~{int(round(base_kcal))} kcal target."

    steps: List[WorkoutStep] = []
    pwr_sum = 0.0
    pwr_1hz: List[int] = []
    for idx, (s_name, kind, _, _, spm) in enumerate(raw_steps):
        p = scaled_effs[idx]
        w = max(30, int(round(base_w * p)))
        lvl = _row_effort_to_level(p, base_lvl, 1, 15)
        split_s = round(_row_watts_to_split_500m(w), 1)
        steps.append(
            WorkoutStep(
                name=s_name,
                kind=kind,
                duration_s=durs[idx],
                target_pct_ftp=p,
                target_watts=w,
                target_cadence_rpm=spm,
                target_level=lvl,
                est_kcal=step_kcals[idx],
                target_split_500m_s=split_s,
            )
        )
        pwr_sum += w * durs[idx]
        pwr_1hz.extend([w] * durs[idx])

    avg_w = int(round(pwr_sum / max(1, total_s)))
    np_est = compute_normalized_power(pwr_1hz) or avg_w
    est_if = np_est / max(1.0, base_w)
    est_tss = (total_s * np_est * est_if) / (max(1.0, base_w) * 36.0)
    final_kcal = int(round(base_kcal))

    return StructuredWorkout(
        name=f"{label} {dur_min}m",
        intensity=intens,
        duration_s=total_s,
        target_kcal=desired_kcal,
        est_kcal=final_kcal,
        avg_target_watts=avg_w,
        est_if=est_if,
        est_tss=est_tss,
        note=note,
        steps=steps,
    )


def estimate_treadmill_watts(speed_kmh: float, incline_pct: float, weight_kg: float = 85.0) -> int:
    if speed_kmh < 0.3:
        return 0
    v_mps = speed_kmh / 3.6
    grade = max(-0.10, incline_pct / 100.0)
    return max(0, min(1500, int(round(weight_kg * v_mps * 0.85 + weight_kg * 9.81 * v_mps * max(0.0, grade)))))


def estimate_walk_kcal_per_s(
    speed_kmh: float,
    incline_pct: float,
    weight_kg: float = 85.0,
    hr_bpm: Optional[int] = None,
    height_cm: float = 188.0,
    running: bool = False,
    age: int = 32,
    sex: str = "male",
) -> float:
    if speed_kmh < 0.2:
        return 0.0
    bmr_s = _mifflin_bmr_per_s(weight_kg, height_cm, age, sex)
    v_m_min = (speed_kmh * 1000.0) / 60.0
    grade = max(0.0, incline_pct / 100.0)
    # ACSM walking/running VO2 (mL/kg/min)
    vo2 = (0.2 * v_m_min + 0.9 * v_m_min * grade) if (running or speed_kmh >= 7.5) else (0.1 * v_m_min + 1.8 * v_m_min * grade)
    net_kcal_s = (vo2 * weight_kg / 200.0) / 60.0
    if hr_bpm is not None and 55 <= hr_bpm <= 220:
        expected_hr = 68.0 + speed_kmh * 8.5 + max(0.0, incline_pct) * 2.5
        hr_ratio = max(0.75, min(1.45, hr_bpm / max(65.0, expected_hr)))
        net_kcal_s *= 0.70 + 0.30 * hr_ratio
    return max(0.0, bmr_s + net_kcal_s)


def estimate_walk_cadence_spm(speed_kmh: float, height_cm: float = 188.0, running: bool = False) -> int:
    if speed_kmh < 0.3:
        return 0
    v_m_min = (speed_kmh * 1000.0) / 60.0
    if running or speed_kmh >= 7.5:
        stride_m = max(0.70, (height_cm / 100.0) * (0.48 + 0.03 * max(0.0, speed_kmh - 7.5)))
    else:
        # Calibrated to match outdoor Garmin Venu 4 walks (188 cm -> ~0.78m step at 5 km/h)
        stride_m = max(0.45, (height_cm / 100.0) * (0.365 + 0.012 * speed_kmh))
    return max(40, min(220, int(round(v_m_min / stride_m))))


def estimate_rowing_power_watts(
    split_500m_s: Optional[float],
    stroke_rate_spm: float,
    level: int,
    max_level: int = 15,
) -> int:
    if split_500m_s is not None and 50.0 <= split_500m_s <= 450.0:
        v_mps = 500.0 / split_500m_s
        return max(0, min(1500, int(round(2.80 * (v_mps ** 3)))))
    if stroke_rate_spm <= 2.0:
        return 0
    clamped = max(1, min(max_level, int(level)))
    lvl_ratio = (clamped - 1) / max(1.0, float(max_level - 1))
    base_w = 55.0 + lvl_ratio * 175.0
    spm_ratio = stroke_rate_spm / 24.0
    return max(0, min(1500, int(round(base_w * (0.65 * (spm_ratio ** 1.3) + 0.35 * (spm_ratio ** 2.2))))))


def estimate_rowing_kcal_per_s(
    power_watts: int,
    stroke_rate_spm: float,
    weight_kg: float = 85.0,
    hr_bpm: Optional[int] = None,
    height_cm: float = 188.0,
    age: int = 32,
    sex: str = "male",
) -> float:
    if power_watts <= 0 and stroke_rate_spm < 2.0:
        return 0.0
    bmr_s = _mifflin_bmr_per_s(weight_kg, height_cm, age, sex)
    net_mech = max(0.0, float(power_watts)) * 0.001062
    if hr_bpm is not None and 50 <= hr_bpm <= 220:
        expected_hr = 68.0 + power_watts * 0.42
        hr_ratio = max(0.75, min(1.45, hr_bpm / max(65.0, expected_hr)))
        net_mech *= 0.70 + 0.30 * hr_ratio
    return max(0.0, bmr_s + net_mech)


# ---------------------------------------------------------------------------
# BLE Decoders (FTMS Bike 0x2AD2, Treadmill 0x2ACD, Rower 0x2AD1, Domyos UART, HR 0x2A37)
# ---------------------------------------------------------------------------
@dataclass
class TreadmillTelemetry:
    inst_speed_kmh: float = 0.0
    incline_pct: Optional[float] = None
    native_distance_m: Optional[int] = None
    native_steps: Optional[int] = None
    native_power_watts: Optional[int] = None
    treadmill_hr_bpm: Optional[int] = None
    min_speed_kmh: float = 0.5
    max_speed_kmh: float = 16.0
    min_incline_pct: float = 0.0
    max_incline_pct: float = 15.0
    last_packet_ts: float = 0.0


@dataclass
class RowerTelemetry:
    stroke_rate_spm: float = 0.0
    native_strokes: Optional[int] = None
    native_distance_m: Optional[int] = None
    inst_pace_500m_s: Optional[float] = None
    inst_power_watts: Optional[int] = None
    native_level: Optional[int] = None
    rower_hr_bpm: Optional[int] = None
    last_packet_ts: float = 0.0


def parse_ftms_treadmill_data(raw: bytes, tel: TreadmillTelemetry) -> None:
    if len(raw) < 2:
        return
    tel.last_packet_ts = time.time()
    (flags,) = struct.unpack_from("<H", raw, 0)
    offset = 2
    if (flags & (1 << 0)) == 0 and len(raw) >= offset + 2:
        (raw_spd,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_spd != 0xFFFF:
            tel.inst_speed_kmh = round(raw_spd / 100.0, 2)
    if (flags & (1 << 1)) != 0 and len(raw) >= offset + 2:
        offset += 2
    if (flags & (1 << 2)) != 0 and len(raw) >= offset + 3:
        raw_d = raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
        offset += 3
        if raw_d != 0xFFFFFF:
            tel.native_distance_m = raw_d
    if (flags & (1 << 3)) != 0 and len(raw) >= offset + 4:
        raw_inc, _ = struct.unpack_from("<hh", raw, offset)
        offset += 4
        if raw_inc != 0x7FFF:
            tel.incline_pct = round(raw_inc / 10.0, 1)
    if (flags & (1 << 4)) != 0 and len(raw) >= offset + 4:
        offset += 4
    if (flags & (1 << 5)) != 0 and len(raw) >= offset + 1:
        offset += 1
    if (flags & (1 << 6)) != 0 and len(raw) >= offset + 1:
        offset += 1
    if (flags & (1 << 7)) != 0 and len(raw) >= offset + 5:
        offset += 5
    if (flags & (1 << 8)) != 0 and len(raw) >= offset + 1:
        hr = raw[offset]
        offset += 1
        if 25 <= hr <= 240:
            tel.treadmill_hr_bpm = int(hr)
    if (flags & (1 << 9)) != 0 and len(raw) >= offset + 1:
        offset += 1
    if (flags & (1 << 10)) != 0 and len(raw) >= offset + 2:
        offset += 2
    if (flags & (1 << 11)) != 0 and len(raw) >= offset + 2:
        offset += 2
    if (flags & (1 << 12)) != 0 and len(raw) >= offset + 4:
        _, raw_p = struct.unpack_from("<hh", raw, offset)
        offset += 4
        if raw_p != 0x7FFF and raw_p >= 0:
            tel.native_power_watts = int(raw_p)
    rem = len(raw) - offset
    if rem >= 2 and (flags & (1 << 13)) != 0:
        raw_st = (
            raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
            if rem == 3
            else struct.unpack_from("<H", raw, offset)[0]
        )
        if 0 < raw_st < 0xFFFF:
            tel.native_steps = int(raw_st)


def parse_ftms_rower_data(raw: bytes, tel: RowerTelemetry) -> None:
    if len(raw) < 2:
        return
    tel.last_packet_ts = time.time()
    (flags,) = struct.unpack_from("<H", raw, 0)
    offset = 2
    if (flags & (1 << 0)) == 0 and len(raw) >= offset + 3:
        raw_sr = raw[offset]
        (raw_sc,) = struct.unpack_from("<H", raw, offset + 1)
        offset += 3
        if raw_sr != 0xFF:
            tel.stroke_rate_spm = round(raw_sr / 2.0, 1)
        if raw_sc != 0xFFFF:
            tel.native_strokes = int(raw_sc)
    if (flags & (1 << 1)) != 0 and len(raw) >= offset + 1:
        offset += 1
    if (flags & (1 << 2)) != 0 and len(raw) >= offset + 3:
        raw_d = raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
        offset += 3
        if raw_d != 0xFFFFFF:
            tel.native_distance_m = int(raw_d)
    if (flags & (1 << 3)) != 0 and len(raw) >= offset + 2:
        (raw_p,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_p not in (0, 0xFFFF):
            tel.inst_pace_500m_s = raw_p / 10.0 if raw_p > 600 else float(raw_p)
    if (flags & (1 << 4)) != 0 and len(raw) >= offset + 2:
        offset += 2
    if (flags & (1 << 5)) != 0 and len(raw) >= offset + 2:
        (raw_w,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_w != 0x7FFF and raw_w >= 0:
            tel.inst_power_watts = int(raw_w)
    if (flags & (1 << 6)) != 0 and len(raw) >= offset + 2:
        offset += 2
    if (flags & (1 << 7)) != 0 and len(raw) >= offset + 2:
        (raw_r,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_r != 0x7FFF and raw_r > 0:
            tel.native_level = int(round(raw_r / 10.0)) if raw_r > 32 else int(raw_r)
    if (flags & (1 << 8)) != 0 and len(raw) >= offset + 5:
        offset += 5
    if (flags & (1 << 9)) != 0 and len(raw) >= offset + 1:
        hr = raw[offset]
        offset += 1
        if 25 <= hr <= 240:
            tel.rower_hr_bpm = int(hr)


@dataclass
class BikeTelemetry:
    protocol_used: str = "-"
    inst_speed_kmh: float = 0.0
    cadence_rpm: float = 0.0
    power_watts: Optional[int] = None
    resistance_level: Optional[int] = None
    native_distance_m: Optional[int] = None
    bike_hr_bpm: Optional[int] = None
    min_res: float = 1.0
    max_res: float = 32.0
    res_step: float = 1.0
    res_is_tenths: bool = False
    supports_sim_mode: bool = False
    supports_target_res: bool = True
    last_packet_ts: float = 0.0


def parse_ftms_indoor_bike_data(raw: bytes, tel: BikeTelemetry) -> None:
    """Decodes standard Bluetooth SIG FTMS Indoor Bike Data (0x2AD2)."""
    if len(raw) < 2:
        return
    tel.protocol_used = "FTMS 0x2AD2 (Indoor Bike)"
    tel.last_packet_ts = time.time()
    (flags,) = struct.unpack_from("<H", raw, 0)
    offset = 2

    # Bit 0 == 0: Instantaneous Speed Present (uint16, 0.01 km/h)
    if (flags & (1 << 0)) == 0 and len(raw) >= offset + 2:
        (raw_spd,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_spd != 0xFFFF:
            tel.inst_speed_kmh = raw_spd / 100.0

    # Bit 1: Average Speed Present (uint16, 0.01 km/h)
    if (flags & (1 << 1)) != 0 and len(raw) >= offset + 2:
        offset += 2

    # Bit 2: Instantaneous Cadence Present (uint16, 0.5 rpm)
    if (flags & (1 << 2)) != 0 and len(raw) >= offset + 2:
        (raw_cad,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if raw_cad != 0xFFFF:
            tel.cadence_rpm = raw_cad / 2.0

    # Bit 3: Average Cadence Present (uint16, 0.5 rpm)
    if (flags & (1 << 3)) != 0 and len(raw) >= offset + 2:
        offset += 2

    # Bit 4: Total Distance Present (uint24, 1 m)
    if (flags & (1 << 4)) != 0 and len(raw) >= offset + 3:
        raw_dist = raw[offset] | (raw[offset + 1] << 8) | (raw[offset + 2] << 16)
        offset += 3
        if raw_dist != 0xFFFFFF:
            tel.native_distance_m = raw_dist

    # Bit 5: Resistance Level Present (sint16)
    if (flags & (1 << 5)) != 0 and len(raw) >= offset + 2:
        (raw_res,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_res != 0x7FFF and raw_res >= 0:
            lvl = int(round(raw_res / 10.0)) if raw_res > 40 else int(raw_res)
            tel.resistance_level = max(1, lvl)

    # Bit 6: Instantaneous Power Present (sint16, 1 W)
    if (flags & (1 << 6)) != 0 and len(raw) >= offset + 2:
        (raw_pwr,) = struct.unpack_from("<h", raw, offset)
        offset += 2
        if raw_pwr != 0x7FFF and raw_pwr >= 0:
            tel.power_watts = int(raw_pwr)

    # Bit 7: Average Power Present (sint16)
    if (flags & (1 << 7)) != 0 and len(raw) >= offset + 2:
        offset += 2

    # Bit 8: Expended Energy Present (2+2+1 bytes)
    if (flags & (1 << 8)) != 0 and len(raw) >= offset + 5:
        offset += 5

    # Bit 9: Heart Rate Present (uint8, bpm)
    if (flags & (1 << 9)) != 0 and len(raw) >= offset + 1:
        raw_hr = raw[offset]
        offset += 1
        if 25 <= raw_hr <= 240:
            tel.bike_hr_bpm = int(raw_hr)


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
    return int(hr_bpm), rr_ms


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
    return bytes(prefix) + bytes([sum(prefix) & 0xFF])


# ---------------------------------------------------------------------------
# Dual BLE Central Manager (Indoor Bike/Trainer + Garmin Watch HR)
# ---------------------------------------------------------------------------
@dataclass
class DiscoveredBleDevice:
    path: str
    address: str
    name: str
    rssi: Optional[int] = None
    uuids: List[str] = field(default_factory=list)
    connected: bool = False

    @property
    def is_bike_candidate(self) -> bool:
        if any(
            u in self.uuids
            for u in (
                FTMS_SERVICE_UUID,
                CPS_SERVICE_UUID,
                DOMYOS_ISSC_SERVICE_UUID,
                DOMYOS_FFF0_SERVICE_UUID,
            )
        ):
            return True
        up = self.name.upper()
        return any(h in up for h in (BIKE_NAME_HINTS + TREADMILL_NAME_HINTS + ROWER_NAME_HINTS))

    @property
    def is_hr_candidate(self) -> bool:
        if HRS_SERVICE_UUID in self.uuids:
            return True
        up = self.name.upper()
        return any(h in up for h in HR_NAME_HINTS)

    @property
    def is_venu_match(self) -> bool:
        up = self.name.upper()
        return "VENU" in up or "GARMIN" in up


class BikeHrBleManager:
    """BlueZ D-Bus BLE manager for simultaneous Bike/Trainer + Garmin Watch HR."""

    def __init__(self, controller: "RideController"):
        self.ctrl = controller
        self.bus = None
        self.adapter_path: Optional[str] = None
        self.adapter = None
        self.obj_manager = None
        self.mainloop = None
        self.thread: Optional[threading.Thread] = None

        self.devices: Dict[str, DiscoveredBleDevice] = {}
        self._uuid_by_char_path: Dict[str, str] = {}

        # Bike state
        self.bike_path: Optional[str] = None
        self.bike_connecting: bool = False
        self.bike_gatt_ready: bool = False
        self.ftms_cp_path: Optional[str] = None
        self.prop_write_path: Optional[str] = None
        self._rx_partial: bytes = b""
        self._last_write_ts: float = 0.0
        self._last_sent_level: int = -1
        self._last_sent_grade: float = -999.0

        # HR state
        self.hr_path: Optional[str] = None
        self.hr_connecting: bool = False
        self.hr_gatt_ready: bool = False

    def start(self) -> None:
        if not HAS_BLUEZ:
            self.ctrl.bike_status = "BlueZ unavailable (Simulation Mode)"
            self.ctrl.hr_status = "BlueZ unavailable"
            return
        self.thread = threading.Thread(target=self._run_loop, name="bluez-ble", daemon=True)
        self.thread.start()

    def _run_loop(self) -> None:
        try:
            dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
            self.bus = dbus.SystemBus()
            self.obj_manager = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, "/"), DBUS_OM_IFACE
            )
            objects = self.obj_manager.GetManagedObjects()
            for path, ifaces in objects.items():
                if ADAPTER_IFACE in ifaces:
                    self.adapter_path = str(path)
                    break
            if not self.adapter_path:
                self.ctrl.bike_status = "No Bluetooth adapter found"
                return
            self.adapter = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.adapter_path),
                ADAPTER_IFACE,
            )
            self.bus.add_signal_receiver(
                self._on_interfaces_added,
                dbus_interface=DBUS_OM_IFACE,
                signal_name="InterfacesAdded",
            )
            self.bus.add_signal_receiver(
                self._on_interfaces_removed,
                dbus_interface=DBUS_OM_IFACE,
                signal_name="InterfacesRemoved",
            )
            self.bus.add_signal_receiver(
                self._on_properties_changed,
                dbus_interface=DBUS_PROP_IFACE,
                signal_name="PropertiesChanged",
                path_keyword="path",
            )
            self._start_discovery()
            GLib.timeout_add_seconds(3, self._periodic_scan_tick)
            GLib.timeout_add(300, self._domyos_keepalive_tick)
            self.mainloop = GLib.MainLoop()
            self.mainloop.run()
        except Exception as exc:
            self.ctrl.bike_status = f"BLE Error: {exc}"

    def stop(self) -> None:
        if not self.bus:
            return
        try:
            if self.adapter:
                self.adapter.StopDiscovery()
        except Exception:
            pass
        for dev_path in (self.bike_path, self.hr_path):
            if dev_path:
                try:
                    dev = dbus.Interface(
                        self.bus.get_object(BLUEZ_SERVICE_NAME, dev_path), DEVICE_IFACE
                    )
                    dev.Disconnect()
                except Exception:
                    pass
        if self.mainloop:
            try:
                GLib.idle_add(self.mainloop.quit)
            except Exception:
                pass

    def _start_discovery(self) -> None:
        if not self.adapter:
            return
        try:
            self.adapter.SetDiscoveryFilter(dbus.Dictionary({"Transport": "le"}, signature="sv"))
        except Exception:
            pass
        try:
            self.adapter.StartDiscovery()
        except Exception:
            pass
        self._refresh_registry()

    def trigger_scan(self) -> None:
        if self.mainloop:
            GLib.idle_add(self._start_discovery)

    def _periodic_scan_tick(self) -> bool:
        self._refresh_registry()
        return True

    def _refresh_registry(self) -> None:
        if not self.obj_manager or not self.adapter_path:
            return
        try:
            objects = self.obj_manager.GetManagedObjects()
            live_paths = set()
            for path, ifaces in objects.items():
                if DEVICE_IFACE in ifaces:
                    p_str = str(path)
                    live_paths.add(p_str)
                    self._update_device(p_str, ifaces[DEVICE_IFACE])
            # Prune stale BlueZ paths that were removed so Connect() never hits UnknownObject
            for stale in [p for p in list(self.devices.keys()) if p not in live_paths]:
                self.devices.pop(stale, None)
        except Exception:
            pass
        if not self.ctrl.simulation_mode:
            self._auto_connect()

    def _update_device(self, path: str, props: dict) -> None:
        if not self.adapter_path or not path.startswith(self.adapter_path):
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
        connected = bool(props.get("Connected", False))

        existing = self.devices.get(path)
        if existing:
            if name and not name.startswith("BLE ("):
                existing.name = name
            if rssi is not None:
                existing.rssi = rssi
            if uuids:
                existing.uuids = list(set(existing.uuids + uuids))
            existing.connected = connected
        else:
            self.devices[path] = DiscoveredBleDevice(
                path=path,
                address=addr,
                name=name,
                rssi=rssi,
                uuids=uuids,
                connected=connected,
            )

    def _auto_connect(self) -> None:
        # 1. Auto-connect Equipment matched to active mode (bike / walk / row)
        if not self.bike_path and not self.bike_connecting:
            mode = self.ctrl.activity_mode
            pref_key = self.ctrl.get_preferred_equipment_key(mode)
            pref = self.ctrl.settings.get(pref_key, "").strip().upper()
            best: Optional[DiscoveredBleDevice] = None
            if pref:
                for dev in self.devices.values():
                    if dev.path == self.hr_path or dev.is_venu_match:
                        continue
                    up = dev.name.upper()
                    if pref == dev.address.upper() or pref in up:
                        best = dev
                        break
            if not best:
                for dev in self.devices.values():
                    if dev.path == self.hr_path or dev.is_venu_match:
                        continue
                    up = dev.name.upper()
                    if mode == "bike":
                        if ("ROW" in up or "TREADMILL" in up or "WALK" in up):
                            continue
                        if any(h in up for h in BIKE_NAME_HINTS) or FTMS_SERVICE_UUID in dev.uuids:
                            best = dev
                            if "BIKE" in up or "DOMYOS" in up:
                                break
                    elif mode == "walk":
                        if ("BIKE" in up or "ROW" in up):
                            continue
                        if any(h in up for h in TREADMILL_NAME_HINTS):
                            best = dev
                            if "TREADMILL" in up or "WALK" in up or "PAD" in up:
                                break
                    elif mode == "row":
                        if ("BIKE" in up or "TREADMILL" in up or "WALK" in up):
                            continue
                        if any(h in up for h in ROWER_NAME_HINTS):
                            best = dev
                            if "ROW" in up or "DOMYOS" in up:
                                break
            if best:
                self.connect_bike(best.path)

        # 2. Auto-connect Garmin Watch HR (0x180D)
        if not self.hr_path and not self.hr_connecting:
            pref_hr = self.ctrl.settings.get("preferred_hr", "VENU 4").strip().upper()
            best_hr: Optional[DiscoveredBleDevice] = None
            if pref_hr:
                for dev in self.devices.values():
                    if dev.path == self.bike_path:
                        continue
                    if pref_hr in dev.name.upper() or pref_hr == dev.address.upper():
                        best_hr = dev
                        break
            if not best_hr:
                for dev in self.devices.values():
                    if dev.path == self.bike_path:
                        continue
                    if dev.is_venu_match or HRS_SERVICE_UUID in dev.uuids:
                        best_hr = dev
                        break
            if best_hr:
                self.connect_hr(best_hr.path)

    def connect_bike(self, device_path: str) -> None:
        if not self.mainloop:
            return
        GLib.idle_add(self._do_connect_bike, device_path)

    def disconnect_bike(self) -> None:
        if not self.mainloop:
            return
        GLib.idle_add(self._do_disconnect_bike)

    def _do_disconnect_bike(self) -> bool:
        if self.bike_path and self.bus:
            try:
                old = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, self.bike_path), DEVICE_IFACE
                )
                old.Disconnect()
            except Exception:
                pass
        self.bike_path = None
        self.bike_connecting = False
        self.bike_gatt_ready = False
        self.ftms_cp_path = None
        self.prop_write_path = None
        self._last_sent_level = -1
        self._last_sent_grade = -999.0
        self._last_write_ts = 0.0
        self.ctrl.bike_connected = False
        if not self.ctrl.simulation_mode:
            self.ctrl.bike_name = "Not Connected"
            self.ctrl.bike_status = f"Scanning for {self.ctrl.activity_mode.title()} equipment..."
            self._start_discovery()
        return False

    def _do_connect_bike(self, device_path: str) -> bool:
        if self.bike_path and self.bike_path != device_path:
            try:
                old = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, self.bike_path), DEVICE_IFACE
                )
                old.Disconnect()
            except Exception:
                pass
        self.bike_path = device_path
        self.bike_connecting = True
        self.bike_gatt_ready = False
        self.ftms_cp_path = None
        self.prop_write_path = None
        info = self.devices.get(device_path)
        self.ctrl.bike_name = info.name if info else device_path.split("/")[-1]
        self.ctrl.bike_status = f"Connecting to {self.ctrl.bike_name}..."
        try:
            dev = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, device_path), DEVICE_IFACE
            )
            dev.Connect(
                reply_handler=self._on_bike_connected,
                error_handler=self._on_bike_error,
            )
        except Exception as exc:
            self._on_bike_error(exc)
        return False

    def _on_bike_connected(self) -> None:
        self.bike_connecting = False
        self.ctrl.bike_status = f"Connected ({self.ctrl.bike_name}) — Resolving GATT..."
        GLib.timeout_add(600, self._setup_bike_gatt)

    def _on_bike_error(self, err) -> None:
        err_str = str(err)
        failed_path = self.bike_path
        self.bike_connecting = False
        self.bike_path = None
        if "UnknownObject" in err_str:
            if failed_path:
                self.devices.pop(failed_path, None)
            self.ctrl.bike_status = "Equipment asleep / out of range — wake device & scanning..."
        else:
            self.ctrl.bike_status = f"Connect failed: {err_str[:65]}"

    def _setup_bike_gatt(self) -> bool:
        if not self.bike_path or not self.obj_manager:
            return False
        try:
            objects = self.obj_manager.GetManagedObjects()
            found_any = False
            for path, ifaces in objects.items():
                p_str = str(path)
                if not p_str.startswith(self.bike_path + "/") or GATT_CHRC_IFACE not in ifaces:
                    continue
                uuid = str(ifaces[GATT_CHRC_IFACE].get("UUID", "")).lower()
                self._uuid_by_char_path[p_str] = uuid
                chrc = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, p_str), GATT_CHRC_IFACE
                )
                if uuid in (
                    INDOOR_BIKE_DATA_UUID,
                    TREADMILL_DATA_UUID,
                    ROWER_DATA_UUID,
                    FTMS_STATUS_UUID,
                    CPS_MEASUREMENT_UUID,
                    DOMYOS_ISSC_NOTIFY_UUID,
                    DOMYOS_FFF1_NOTIFY_UUID,
                ):
                    try:
                        chrc.StartNotify()
                        found_any = True
                    except Exception:
                        pass
                elif uuid == FTMS_CONTROL_POINT_UUID:
                    self.ftms_cp_path = p_str
                    found_any = True
                    try:
                        chrc.StartNotify()
                    except Exception:
                        pass
                elif uuid in (DOMYOS_ISSC_WRITE_UUID, DOMYOS_FFF2_WRITE_UUID):
                    self.prop_write_path = p_str
                    found_any = True
                elif uuid == SUPPORTED_SPEED_RANGE_UUID:
                    try:
                        val = bytes(chrc.ReadValue({}))
                        if len(val) >= 6:
                            mn, mx, _ = struct.unpack_from("<HHH", val, 0)
                            self.ctrl.walk_tel.min_speed_kmh = max(0.5, mn / 100.0)
                            self.ctrl.walk_tel.max_speed_kmh = min(25.0, mx / 100.0)
                    except Exception:
                        pass
                elif uuid == SUPPORTED_INCLINE_RANGE_UUID:
                    try:
                        val = bytes(chrc.ReadValue({}))
                        if len(val) >= 6:
                            mn, mx, _ = struct.unpack_from("<hhH", val, 0)
                            self.ctrl.walk_tel.min_incline_pct = max(-10.0, mn / 10.0)
                            self.ctrl.walk_tel.max_incline_pct = min(30.0, mx / 10.0)
                    except Exception:
                        pass
                elif uuid == SUPPORTED_RES_RANGE_UUID:
                    try:
                        val = bytes(chrc.ReadValue({}))
                        if len(val) >= 6:
                            mn, mx, inc = struct.unpack_from("<hhH", val, 0)
                            is_tenths = mx > 40
                            self.ctrl.bike_tel.res_is_tenths = is_tenths
                            self.ctrl.bike_tel.min_res = max(1.0, mn / 10.0 if is_tenths else float(mn))
                            self.ctrl.bike_tel.max_res = mx / 10.0 if is_tenths else float(mx)
                            self.ctrl.bike_tel.res_step = max(0.1, inc / 10.0 if is_tenths else float(inc))
                    except Exception:
                        pass
                elif uuid == FTMS_FEATURE_UUID:
                    try:
                        val = bytes(chrc.ReadValue({}))
                        if len(val) >= 8:
                            _, target_feat = struct.unpack_from("<II", val, 0)
                            # Bit 13 of Target Setting Features = Indoor Bike Simulation Parameters Supported
                            self.ctrl.bike_tel.supports_sim_mode = bool(target_feat & (1 << 13))
                            # Bit 2 = Resistance Target Setting Supported
                            self.ctrl.bike_tel.supports_target_res = bool(target_feat & (1 << 2))
                    except Exception:
                        pass

            if not found_any:
                return True  # retry once GATT finishes resolving

            self.bike_gatt_ready = True
            self.ctrl.bike_connected = True
            self.ctrl.bike_status = f"Connected ({self.ctrl.bike_name})"
            # C4: Reset cached resistance write state so reconnected bike immediately receives target level
            self._last_sent_level = -1
            self._last_sent_grade = -999.0
            self._last_write_ts = 0.0
            # Request FTMS control (only in actively controlled modes; Row only when experimental toggle is enabled)
            if self.ftms_cp_path and (
                self.ctrl.activity_mode in ("bike", "walk")
                or (self.ctrl.activity_mode == "row" and self.ctrl.settings.get("row_auto_resistance", False))
            ):
                self._write_ftms(bytes([0x00]))  # Request Control
                GLib.timeout_add(300, lambda: (self._write_ftms(bytes([0x07])), False)[1])
            if self.prop_write_path:
                self._send_domyos_init()
            if self.ctrl.activity_mode == "bike":
                GLib.timeout_add(700, lambda: (self.ctrl._recompute_target_resistance(force_ble=True), False)[1])
            elif self.ctrl.activity_mode == "row" and self.ctrl.settings.get("row_auto_resistance", False):
                GLib.timeout_add(700, lambda: (self.ctrl._recompute_rower_resistance(force_ble=True), False)[1])
        except Exception as exc:
            self.ctrl.bike_status = f"GATT error: {str(exc)[:60]}"
        return False

    def _send_domyos_init(self) -> None:
        for idx, frame in enumerate(DOMYOS_INIT_SEQUENCE):
            GLib.timeout_add(120 * idx, self._write_domyos_frame, frame)

    def _write_domyos_frame(self, frame: bytes) -> bool:
        if not self.prop_write_path or not self.bus:
            return False
        try:
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.prop_write_path),
                GATT_CHRC_IFACE,
            )
            for i in range(0, len(frame), DOMYOS_ATT_CHUNK):
                chunk = frame[i : i + DOMYOS_ATT_CHUNK]
                chrc.WriteValue(
                    dbus.Array([dbus.Byte(b) for b in chunk], signature="y"),
                    dbus.Dictionary({"type": "command"}, signature="sv"),
                )
        except Exception:
            pass
        return False

    def _domyos_keepalive_tick(self) -> bool:
        if self.bike_gatt_ready and self.prop_write_path and not self.ctrl.simulation_mode:
            self._write_domyos_frame(DOMYOS_NOOP_FRAME)
        return True

    def _write_ftms(self, payload: bytes) -> None:
        if not self.ftms_cp_path or not self.bus:
            return
        try:
            chrc = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, self.ftms_cp_path),
                GATT_CHRC_IFACE,
            )
            chrc.WriteValue(
                dbus.Array([dbus.Byte(b) for b in payload], signature="y"),
                dbus.Dictionary({}, signature="sv"),
            )
        except Exception:
            pass

    def apply_auto_resistance(self, grade_pct: float, target_level: int, force: bool = False) -> bool:
        """Pushes grade (FTMS 0x11) or discrete resistance level (FTMS 0x04 / Domyos 0xF0 0xAD).
        Returns True if a BLE write was dispatched, False if skipped/rate-limited."""
        if self.ctrl.activity_mode != "bike":
            return False  # never write resistance to the rower / treadmill
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return False
        now = time.time()
        # Calm 4.0s minimum interval between automatic motor adjustments (manual +/- uses force=True)
        if not force and (now - self._last_write_ts) < 4.0:
            return False
        mode = self.ctrl.settings.get("resistance_mode", "level")
        use_sim = self.ftms_cp_path is not None and (
            mode == "sim" or (mode == "auto" and self.ctrl.bike_tel.supports_sim_mode)
        )
        if not force:
            if use_sim and abs(grade_pct - self._last_sent_grade) < 0.6:
                return False
            if not use_sim and target_level == self._last_sent_level:
                return False
        self._last_write_ts = now
        self._last_sent_level = target_level
        self._last_sent_grade = grade_pct
        GLib.idle_add(self._do_apply_resistance, grade_pct, target_level)
        return True

    def _do_apply_resistance(self, grade_pct: float, target_level: int) -> bool:
        mode = self.ctrl.settings.get("resistance_mode", "level")
        use_sim = (
            self.ftms_cp_path is not None
            and (mode == "sim" or (mode == "auto" and self.ctrl.bike_tel.supports_sim_mode))
        )
        if use_sim:
            # FTMS 0x11: wind_speed (sint16 0.001 m/s), grade (sint16 0.01%), crr (uint8 0.0001), cw (uint8 0.01)
            g_raw = max(-2000, min(2500, int(round(grade_pct * 100.0))))
            payload = struct.pack("<BhhBB", 0x11, 0, g_raw, 40, 51)
            self._write_ftms(payload)
        else:
            clamped = max(1, min(100, int(target_level)))
            if self.prop_write_path:
                self._write_domyos_frame(build_domyos_23byte_ad_frame(clamped))
            if self.ftms_cp_path:
                # Domyos FTMS 0x04 takes direct integer level (1..32); 0.1-unit FTMS bikes scale x10
                if self.ctrl.bike_tel.res_is_tenths:
                    raw_lvl = max(1, min(250, int(round(clamped * 10))))
                else:
                    raw_lvl = clamped
                self._write_ftms(struct.pack("<BB", 0x04, raw_lvl))
        return False

    def send_treadmill_start(self) -> None:
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return
        GLib.idle_add(lambda: (self._write_ftms(bytes([0x00])), self._write_ftms(bytes([0x07])), False)[2])

    def send_treadmill_pause(self) -> None:
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return
        GLib.idle_add(lambda: (self._write_ftms(bytes([0x08, 0x02])), False)[1])

    def send_treadmill_stop(self) -> None:
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return
        GLib.idle_add(lambda: (self._write_ftms(bytes([0x08, 0x01])), False)[1])

    def send_treadmill_speed(self, speed_kmh: float) -> None:
        if self.ctrl.activity_mode != "walk":
            return
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return
        raw_spd = max(0, min(65534, int(round(speed_kmh * 100.0))))
        GLib.idle_add(lambda: (self._write_ftms(bytes([0x00])), self._write_ftms(struct.pack("<BH", 0x02, raw_spd)), False)[2])

    def send_treadmill_incline(self, incline_pct: float) -> None:
        if self.ctrl.activity_mode != "walk":
            return
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return
        raw_inc = max(-32767, min(32766, int(round(incline_pct * 10.0))))
        GLib.idle_add(lambda: (self._write_ftms(bytes([0x00])), self._write_ftms(struct.pack("<Bh", 0x03, raw_inc)), False)[2])

    def request_rower_control(self) -> None:
        if self.ctrl.activity_mode != "row" or not self.ctrl.settings.get("row_auto_resistance", False):
            return
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return
        self._last_sent_level = -1
        if self.ftms_cp_path:
            GLib.idle_add(lambda: (self._write_ftms(bytes([0x00])), self._write_ftms(bytes([0x07])), False)[2])

    def send_rower_level(self, level: int, force: bool = False) -> bool:
        """Experimental rower resistance control. Strictly no-op unless row_auto_resistance is enabled."""
        if self.ctrl.activity_mode != "row" or not self.ctrl.settings.get("row_auto_resistance", False):
            return False
        if not self.bike_gatt_ready or self.ctrl.simulation_mode or not self.mainloop:
            return False
        clamped = max(1, min(self.ctrl.row_max_level, int(level)))
        now = time.time()
        if not force:
            if (now - self._last_write_ts) < 4.0:
                return False
            if clamped == self._last_sent_level:
                return False
        self._last_write_ts = now
        self._last_sent_level = clamped

        def _do_send_row() -> bool:
            if self.prop_write_path:
                self._write_domyos_frame(build_domyos_23byte_ad_frame(clamped))
            if self.ftms_cp_path:
                raw_lvl = max(1, min(250, int(round(clamped * 10)))) if self.ctrl.bike_tel.res_is_tenths else clamped
                self._write_ftms(struct.pack("<BB", 0x04, raw_lvl))
            return False

        GLib.idle_add(_do_send_row)
        return True

    # --- Heart Rate Watch (0x180D) ---
    def connect_hr(self, device_path: str) -> None:
        if not self.mainloop:
            return
        GLib.idle_add(self._do_connect_hr, device_path)

    def _do_connect_hr(self, device_path: str) -> bool:
        if self.hr_path and self.hr_path != device_path:
            try:
                old = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, self.hr_path), DEVICE_IFACE
                )
                old.Disconnect()
            except Exception:
                pass
        self.hr_path = device_path
        self.hr_connecting = True
        self.hr_gatt_ready = False
        info = self.devices.get(device_path)
        self.ctrl.hr_name = info.name if info else device_path.split("/")[-1]
        self.ctrl.hr_status = f"Connecting to {self.ctrl.hr_name}..."
        try:
            dev = dbus.Interface(
                self.bus.get_object(BLUEZ_SERVICE_NAME, device_path), DEVICE_IFACE
            )
            dev.Connect(
                reply_handler=self._on_hr_connected,
                error_handler=self._on_hr_error,
            )
        except Exception as exc:
            self._on_hr_error(exc)
        return False

    def _on_hr_connected(self) -> None:
        self.hr_connecting = False
        self.ctrl.hr_status = f"Connected ({self.ctrl.hr_name}) — Resolving HR..."
        GLib.timeout_add(600, self._setup_hr_gatt)

    def _on_hr_error(self, err) -> None:
        err_str = str(err)
        failed_path = self.hr_path
        self.hr_connecting = False
        self.hr_path = None
        if "UnknownObject" in err_str:
            if failed_path:
                self.devices.pop(failed_path, None)
            self.ctrl.hr_status = "Watch not broadcasting — scanning..."
        else:
            self.ctrl.hr_status = f"HR connect failed: {err_str[:55]}"

    def _setup_hr_gatt(self) -> bool:
        if not self.hr_path or not self.obj_manager:
            return False
        try:
            objects = self.obj_manager.GetManagedObjects()
            found_hr = False
            for path, ifaces in objects.items():
                p_str = str(path)
                if not p_str.startswith(self.hr_path + "/") or GATT_CHRC_IFACE not in ifaces:
                    continue
                uuid = str(ifaces[GATT_CHRC_IFACE].get("UUID", "")).lower()
                self._uuid_by_char_path[p_str] = uuid
                chrc = dbus.Interface(
                    self.bus.get_object(BLUEZ_SERVICE_NAME, p_str), GATT_CHRC_IFACE
                )
                if uuid == HR_MEASUREMENT_UUID:
                    try:
                        chrc.StartNotify()
                        found_hr = True
                    except Exception:
                        return True  # M10: retry on transient BlueZ InProgress / Failed
                elif uuid == BATTERY_LEVEL_UUID:
                    try:
                        val = bytes(chrc.ReadValue({}))
                        if val:
                            self.ctrl.hr_battery_pct = int(val[0])
                    except Exception:
                        pass
            if not found_hr:
                return True
            self.hr_gatt_ready = True
            self.ctrl.hr_connected = True
            self.ctrl.hr_status = f"Connected ({self.ctrl.hr_name})"
        except Exception as exc:
            self.ctrl.hr_status = f"HR GATT error: {str(exc)[:55]}"
        return False

    def _on_interfaces_added(self, path, ifaces) -> None:
        if DEVICE_IFACE in ifaces:
            self._update_device(str(path), ifaces[DEVICE_IFACE])

    def _on_interfaces_removed(self, path, interfaces) -> None:
        p_str = str(path)
        if DEVICE_IFACE in [str(i) for i in interfaces]:
            self.devices.pop(p_str, None)
            if p_str == self.bike_path:
                self.bike_path = None
                self.bike_connecting = False
                self.bike_gatt_ready = False
                self._last_sent_level = -1
                self._last_sent_grade = -999.0
                self._last_write_ts = 0.0
                self.ctrl.bike_connected = False
                self.ctrl.bike_status = "Equipment disconnected (scanning...)"
            elif p_str == self.hr_path:
                self.hr_path = None
                self.hr_connecting = False
                self.hr_gatt_ready = False
                self.ctrl.hr_connected = False
                self.ctrl.hr_bpm = None
                self.ctrl.hr_status = "Garmin watch disconnected (scanning...)"

    def _on_properties_changed(self, iface, changed, invalidated, path=None) -> None:
        p_str = str(path or "")
        if iface == DEVICE_IFACE and p_str in self.devices:
            if "Connected" in changed and not bool(changed["Connected"]):
                if p_str == self.bike_path:
                    self.bike_path = None
                    self.bike_gatt_ready = False
                    self._last_sent_level = -1
                    self._last_sent_grade = -999.0
                    self._last_write_ts = 0.0
                    self.ctrl.bike_connected = False
                    self.ctrl.bike_status = "Bike disconnected (scanning...)"
                elif p_str == self.hr_path:
                    self.hr_path = None
                    self.hr_gatt_ready = False
                    self.ctrl.hr_connected = False
                    self.ctrl.hr_bpm = None
                    self.ctrl.hr_status = "Garmin watch disconnected (scanning...)"
            return

        if iface != GATT_CHRC_IFACE or "Value" not in changed:
            return
        uuid = self._uuid_by_char_path.get(p_str, "")
        raw = bytes(changed["Value"])

        if uuid == HR_MEASUREMENT_UUID:
            bpm, rr_ms = parse_hr_measurement(raw)
            if bpm is not None:
                self.ctrl.hr_bpm = bpm
                self.ctrl.hr_rr_ms = rr_ms
                self.ctrl.hr_last_ts = time.time()
        elif uuid == FTMS_CONTROL_POINT_UUID and len(raw) >= 3:
            # Recover FTMS control if bike responds with Control Not Permitted (0x05)
            if raw[0] == 0x80 and raw[1] in (0x04, 0x11) and raw[2] == 0x05 and self.ftms_cp_path:
                self._last_sent_level = -1
                self._write_ftms(bytes([0x00]))
                self._write_ftms(bytes([0x07]))
        elif uuid == INDOOR_BIKE_DATA_UUID:
            parse_ftms_indoor_bike_data(raw, self.ctrl.bike_tel)
        elif uuid == TREADMILL_DATA_UUID:
            parse_ftms_treadmill_data(raw, self.ctrl.walk_tel)
        elif uuid == ROWER_DATA_UUID:
            parse_ftms_rower_data(raw, self.ctrl.row_tel)
        elif uuid == CPS_MEASUREMENT_UUID and len(raw) >= 4:
            (_, pwr) = struct.unpack_from("<Hh", raw, 0)
            if pwr >= 0:
                self.ctrl.bike_tel.power_watts = int(pwr)
                self.ctrl.bike_tel.last_packet_ts = time.time()
        elif uuid in (DOMYOS_ISSC_NOTIFY_UUID, DOMYOS_FFF1_NOTIFY_UUID):
            self._parse_domyos_rx(raw)

    def _parse_domyos_rx(self, chunk: bytes) -> None:
        self._rx_partial += chunk
        while len(self._rx_partial) >= 26:
            idx = self._rx_partial.find(b"\xf0\xbc")
            if idx < 0:
                self._rx_partial = self._rx_partial[-2:]
                return
            if idx > 0:
                self._rx_partial = self._rx_partial[idx:]
            if len(self._rx_partial) < 26:
                return
            frame = self._rx_partial[:26]
            if (sum(frame[:25]) & 0xFF) != frame[25]:
                self._rx_partial = self._rx_partial[1:]  # m7: drop 1 byte to resync stream
                continue
            self._rx_partial = self._rx_partial[26:]
            self.ctrl.bike_tel.protocol_used = "Domyos UART (0xF0 0xBC)"
            self.ctrl.bike_tel.last_packet_ts = time.time()
            # Domyos telemetry: bytes [6..7] speed (0.1 km/h), [9] rpm/spm, [14] resistance
            raw_spd = (frame[6] << 8) | frame[7]
            if self.ctrl.activity_mode == "row":
                self.ctrl.row_tel.last_packet_ts = time.time()
                self.ctrl.row_tel.stroke_rate_spm = float(frame[9])
                if raw_spd > 0:
                    spd_mps = (raw_spd / 10.0) / 3.6
                    self.ctrl.row_tel.inst_pace_500m_s = 500.0 / spd_mps if spd_mps > 0.2 else None
                if frame[14] > 0:
                    self.ctrl.row_tel.native_level = int(frame[14])
            else:
                self.ctrl.bike_tel.inst_speed_kmh = raw_spd / 10.0
                self.ctrl.bike_tel.cadence_rpm = float(frame[9])
                if frame[14] > 0:
                    self.ctrl.bike_tel.resistance_level = int(frame[14])

    def list_devices(self) -> Dict[str, List[Dict[str, Any]]]:
        bikes, hrs = [], []
        pref_eq = self.ctrl.settings.get(
            self.ctrl.get_preferred_equipment_key(self.ctrl.activity_mode), ""
        ).strip().upper()
        pref_hr = self.ctrl.settings.get("preferred_hr", "").strip().upper()
        for dev in sorted(self.devices.values(), key=lambda d: d.rssi if d.rssi is not None else -120, reverse=True):
            up = dev.name.upper()
            addr_up = dev.address.upper()
            is_pref_eq = bool(pref_eq and (pref_eq == addr_up or pref_eq in up))
            is_pref_hr = bool(pref_hr and (pref_hr == addr_up or pref_hr in up))
            entry = {
                "path": dev.path,
                "address": dev.address,
                "name": dev.name,
                "rssi": dev.rssi,
                "connected": dev.path in (self.bike_path, self.hr_path),
                "ftms": FTMS_SERVICE_UUID in dev.uuids,
                "hr_service": HRS_SERVICE_UUID in dev.uuids,
            }
            if dev.is_bike_candidate or dev.path == self.bike_path or is_pref_eq:
                bikes.append({**entry, "preferred": is_pref_eq})
            if dev.is_hr_candidate or dev.path == self.hr_path or is_pref_hr:
                hrs.append({**entry, "preferred": is_pref_hr})
        return {"bikes": bikes, "hrs": hrs}


# ---------------------------------------------------------------------------
# Native Counter Delta Tracker & Desktop Screen Wake-Lock Inhibitor
# ---------------------------------------------------------------------------
class _NativeCounterTracker:
    """
    Reconciles an integer hardware counter (e.g. FTMS treadmill meters/steps or
    rower meters/strokes) with smooth continuous integration. When the hardware
    counter advances, total stays locked to machine deltas (with sub-unit
    interpolation between integer ticks). If the machine never reports or
    stalls > 5s while active, falls back cleanly to continuous integration.
    """

    def __init__(self, max_step: float = 35.0, stall_timeout_s: float = 5.0):
        self.max_step = max_step
        self.stall_timeout_s = stall_timeout_s
        self.last_raw: Optional[int] = None
        self.active: bool = False
        self.last_advance_ts: float = 0.0
        self.native_total: float = 0.0
        self.sub_unit: float = 0.0

    def reset(self, initial_raw: Optional[int] = None) -> None:
        self.last_raw = initial_raw
        self.active = False
        self.last_advance_ts = 0.0
        self.native_total = 0.0
        self.sub_unit = 0.0

    def update(
        self,
        current_total: float,
        integrated_delta: float,
        raw_val: Optional[int],
        now: float,
        is_moving: bool,
    ) -> float:
        if raw_val is None:
            self.active = False
            return current_total + integrated_delta

        if self.last_raw is None:
            self.last_raw = raw_val
            self.native_total = current_total
            return current_total + integrated_delta

        delta_raw = raw_val - self.last_raw
        if 0 < delta_raw <= self.max_step:
            if not self.active:
                self.native_total = current_total
                self.active = True
            self.native_total += float(delta_raw)
            self.sub_unit = 0.0
            self.last_raw = raw_val
            self.last_advance_ts = now
            return self.native_total
        elif delta_raw < 0 or delta_raw > self.max_step:
            # Equipment counter reset (e.g. new console session) or bogus jump -> rebase
            self.last_raw = raw_val
            self.native_total = current_total
            self.sub_unit = 0.0
            return current_total + integrated_delta

        # delta_raw == 0: either between integer ticks or counter frozen/unsupported
        if self.active:
            if is_moving and (now - self.last_advance_ts) > self.stall_timeout_s:
                # Counter stopped advancing while moving -> fall back to integration
                self.active = False
                return current_total + integrated_delta
            self.sub_unit = min(0.95, self.sub_unit + max(0.0, integrated_delta))
            return self.native_total + self.sub_unit

        return current_total + integrated_delta


class _ScreenInhibitor:
    """Best-effort Linux desktop screensaver/sleep inhibitor over D-Bus SessionBus."""

    def __init__(self):
        self._cookie: Optional[int] = None
        self._iface = None
        self._method_un = "UnInhibit"

    @property
    def is_inhibited(self) -> bool:
        return self._cookie is not None

    def set_active(self, active: bool) -> None:
        if active and self._cookie is None:
            self._acquire()
        elif not active and self._cookie is not None:
            self._release()

    def _acquire(self) -> None:
        if not HAS_BLUEZ:
            return
        try:
            sbus = dbus.SessionBus()
        except Exception:
            return
        # 1. FreeDesktop ScreenSaver (KDE, XFCE, Cinnamon, MATE, wlroots portals)
        try:
            obj = sbus.get_object("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver")
            iface = dbus.Interface(obj, "org.freedesktop.ScreenSaver")
            self._cookie = int(iface.Inhibit("AnythingToGarmin", "Indoor workout in progress"))
            self._iface = iface
            self._method_un = "UnInhibit"
            return
        except Exception:
            pass
        # 2. GNOME SessionManager fallback (flag 8 = inhibit idle, 4 = inhibit suspend -> 12)
        try:
            obj = sbus.get_object("org.gnome.SessionManager", "/org/gnome/SessionManager")
            iface = dbus.Interface(obj, "org.gnome.SessionManager")
            self._cookie = int(iface.Inhibit("AnythingToGarmin", dbus.UInt32(0), "Indoor workout in progress", dbus.UInt32(12)))
            self._iface = iface
            self._method_un = "Uninhibit"
        except Exception:
            self._cookie = None
            self._iface = None

    def _release(self) -> None:
        if self._cookie is not None and self._iface is not None:
            try:
                getattr(self._iface, self._method_un)(dbus.UInt32(self._cookie))
            except Exception:
                pass
        self._cookie = None
        self._iface = None


# ---------------------------------------------------------------------------
# Main Ride Controller (State, Auto-Resistance, Recording, FIT & Garmin)
# ---------------------------------------------------------------------------
_SETTING_RULES = {
    "weight_kg": (float, 30.0, 250.0), "bike_weight_kg": (float, 3.0, 40.0),
    "height_cm": (float, 100.0, 250.0), "age": (int, 12, 100),
    "ftp_watts": (int, 50, 600),
    "max_hr_bpm": (int, 100, 230), "difficulty_pct": (float, 0.0, 200.0),
    "base_level": (int, 1, 32), "grade_sensitivity": (float, 0.0, 5.0),
    "min_level": (int, 1, 32), "max_level": (int, 1, 32), "auto_lap_km": (float, 0.0, 200.0),
    "auto_pause_delay_s": (int, 3, 60),
    "row_base_level": (int, 1, 15),
}
_SETTING_BOOLS = ("auto_start", "auto_pause", "row_auto_resistance")
_SETTING_ENUMS = {
    "sport_mode": ("virtual", "road"),
    "resistance_mode": ("level", "auto", "sim"),
    "sex": ("male", "female"),
}
_SETTING_STRINGS = ("preferred_bike", "preferred_treadmill", "preferred_rower", "preferred_hr")


def _validate_setting(key: str, value: Any) -> Tuple[bool, Any]:
    """Type-check and clamp a setting; returns (ok, cleaned_value)."""
    try:
        if key in _SETTING_ENUMS:
            return (str(value) in _SETTING_ENUMS[key]), str(value)
        if key in _SETTING_BOOLS:
            if isinstance(value, bool):
                return True, value
            if isinstance(value, (int, float)):
                return True, bool(value)
            if isinstance(value, str):
                low = value.strip().lower()
                if low in ("true", "1", "yes", "on"):
                    return True, True
                if low in ("false", "0", "no", "off"):
                    return True, False
            return False, None
        if key in _SETTING_RULES:
            typ, lo, hi = _SETTING_RULES[key]
            v = float(value)
            if not math.isfinite(v):
                return False, None
            v = max(lo, min(hi, v))
            return True, (int(round(v)) if typ is int else v)
        if key in _SETTING_STRINGS:
            return True, str(value)[:60]
    except (TypeError, ValueError):
        pass
    return False, None


class RideController:
    def __init__(
        self,
        simulation_mode: bool = False,
        debug_mode: bool = False,
        token_dir: str = DEFAULT_TOKEN_DIR,
    ):
        self.lock = threading.RLock()
        self.simulation_mode = simulation_mode
        self.debug_mode = bool(debug_mode or simulation_mode)
        self.garmin = GarminSyncClient(token_dir=token_dir)
        self.garmin_status = self.garmin.get_status_label()

        # Persistent user settings
        self.settings: Dict[str, Any] = {
            "weight_kg": 85.0,
            "bike_weight_kg": 8.5,
            "height_cm": 188.0,
            "age": 32,
            "sex": "male",
            "ftp_watts": 230,
            "max_hr_bpm": 190,
            "sport_mode": "virtual",  # "virtual" (sub_sport=58) or "road" (sub_sport=7)
            "resistance_mode": "level",  # "level" (Domyos 1-32), "auto", or "sim"
            "difficulty_pct": 50,  # Matches MyWhoosh default 50% Gradient Feel
            "base_level": 18,
            "grade_sensitivity": 1.0,  # resistance levels per 1% grade
            "min_level": 1,
            "max_level": 32,
            "row_base_level": 1,
            "row_auto_resistance": False,
            "auto_lap_km": 0.0,
            "auto_start": True,
            "auto_pause": True,
            "auto_pause_delay_s": 8,
            "preferred_bike": "",
            "preferred_treadmill": "",
            "preferred_rower": "",
            "preferred_hr": "VENU 4",
        }
        self._load_config()

        # Route & position state (clean Szeged map in normal mode; demo loop only in --debug/--simulate)
        self.route: Optional[RouteModel] = generate_offline_demo_route() if self.debug_mode else None
        self.route_dist_m: float = 0.0
        self._route_reversed: bool = False
        if self.route:
            self.lat = self.route.points[0].lat
            self.lon = self.route.points[0].lon
            self.elev_m = self.route.points[0].elev_m
            self.bearing_deg = self.route.points[0].bearing_deg
            self.grade_pct = self.route.points[0].grade_pct
        else:
            self.lat = 46.2530
            self.lon = 20.1414
            self.elev_m = 80.0
            self.bearing_deg = 0.0
            self.grade_pct = 0.0

        # Hardware telemetry (shared BLE slot across Bike / Treadmill / Rower + Garmin Venu 4 HR)
        self.activity_mode: str = "bike"  # "bike" | "walk" | "row"
        self.bike_submode: str = "route"  # "route" | "workout"
        self.structured_workout: Optional[StructuredWorkout] = None
        self._workout_step_idx: int = 0
        self._workout_step_offset_s: float = 0.0
        self._workout_completed: bool = False
        self.bike_tel = BikeTelemetry()
        self.walk_tel = TreadmillTelemetry()
        self.row_tel = RowerTelemetry()
        self.bike_connected: bool = False
        self.bike_name: str = "Simulated Equipment" if simulation_mode else "Not Connected"
        self.bike_status: str = "Simulation Mode" if simulation_mode else "Scanning for Equipment..."

        # Walk (Treadmill) & Row (Domyos Rower 900) controls/metrics
        self.walk_sport: str = "walking"  # "walking" | "running"
        self.walk_target_speed_kmh: float = 5.0
        self.walk_target_incline_pct: float = 0.0
        self.walk_steps_total: float = 0.0
        self.walk_cadence_spm: int = 0
        self.walk_samples: List[WalkRecordSample] = []

        self.row_level: int = 1
        self.row_max_level: int = 15
        self.row_submode: str = "free"  # "free" | "workout"
        self.row_structured_workout: Optional[StructuredWorkout] = None
        self._row_wo_step_idx: int = 0
        self._row_wo_step_offset_s: float = 0.0
        self._row_wo_completed: bool = False
        self.row_manual_offset: int = 0
        self.row_target_level: int = 1
        self.walk_laps: List[WalkLapSummary] = []
        self._walk_lap_start_idx: int = 0
        self._walk_lap_start_ts: float = 0.0
        self._walk_lap_start_timer_s: float = 0.0
        self._walk_lap_start_dist_m: float = 0.0
        self._walk_lap_start_kcal: float = 0.0
        self._walk_lap_start_strokes: float = 0.0
        self.row_spm: int = 0
        self.row_strokes_total: float = 0.0
        self.row_split_500m_s: Optional[float] = None
        self.row_best_split_500m_s: Optional[float] = None
        self._walk_dist_tracker = _NativeCounterTracker(max_step=30.0, stall_timeout_s=5.0)
        self._walk_steps_tracker = _NativeCounterTracker(max_step=40.0, stall_timeout_s=6.0)
        self._row_dist_tracker = _NativeCounterTracker(max_step=40.0, stall_timeout_s=6.0)
        self._row_strokes_tracker = _NativeCounterTracker(max_step=15.0, stall_timeout_s=8.0)

        self.hr_connected: bool = False
        self.hr_name: str = "Simulated Venu 4" if simulation_mode else "Not Connected"
        self.hr_status: str = "Simulation Mode" if simulation_mode else "Scanning for Garmin Venu 4..."
        self.hr_bpm: Optional[int] = None
        self.hr_rr_ms: Optional[int] = None
        self.hr_battery_pct: Optional[int] = None
        self.hr_last_ts: float = 0.0

        # Live riding metrics
        self.ride_state: str = "IDLE"  # IDLE, RIDING, PAUSED, FINISHED
        self.auto_paused: bool = False
        self._inactive_since_ts: Optional[float] = None
        self._active_since_ts: Optional[float] = None
        self.speed_kmh: float = 0.0
        self.power_watts: int = 0
        self.cadence_rpm: int = 0
        self._last_native_power_w: int = 0
        self._last_native_power_ts: float = 0.0
        self.target_level: int = int(self.settings["base_level"])
        self.manual_offset: int = 0
        self.effective_grade_pct: float = 0.0

        # Live rolling power & session analytics (3s/10s power, live NP/IF/TSS, chart history)
        self._power_ticks: deque = deque(maxlen=60)
        self._np_win30: deque = deque(maxlen=30)
        self._np_win30_sum: float = 0.0
        self._np_fourth_sum: float = 0.0
        self._np_fourth_count: int = 0
        self._pwr_1hz_sum: float = 0.0
        self._pwr_1hz_count: int = 0
        self._chart_history: deque = deque(maxlen=900)
        self._screen_inhibitor = _ScreenInhibitor()

        # Session accumulators
        self.session_start_ts: float = 0.0
        self.session_elapsed_s: float = 0.0
        self.session_timer_s: float = 0.0
        self.session_distance_m: float = 0.0
        self.session_calories_kcal: float = 0.0
        self.session_ascent_m: float = 0.0
        self.session_descent_m: float = 0.0
        self.session_work_j: float = 0.0
        self._last_elev_m: float = self.elev_m
        self._last_record_sec: int = -1

        self.samples: List[CyclingRecordSample] = []
        self.laps: List[CyclingLapSummary] = []
        self.pause_events: List[Tuple[float, int]] = []
        self._lap_start_idx: int = 0
        self._lap_start_ts: float = 0.0
        self._lap_start_timer_s: float = 0.0
        self._lap_start_dist_m: float = 0.0
        self._lap_start_kcal: float = 0.0
        self._lap_start_asc: float = 0.0
        self._lap_start_desc: float = 0.0
        self._lap_start_work_j: float = 0.0
        self._next_auto_lap_m: float = float(self.settings["auto_lap_km"]) * 1000.0

        self.last_fit_path: Optional[str] = None
        self.last_activity_name: str = ""
        self.last_start_unix_ts: Optional[float] = None
        self.last_upload_msg: str = ""
        self.last_event: str = "Build a route or press Start to ride."
        self._last_checkpoint_ts: float = 0.0
        self._sync_manifest: Dict[str, Dict[str, Any]] = {}
        self._fit_summary_cache: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}
        self._power_bins_cache: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}
        self._rider_power_profile: Optional[Dict[str, Any]] = None
        self._load_sync_manifest()

        # Promote any leftover autosave checkpoint from an unexpected power loss / crash
        self._recover_previous_checkpoint()

        # SSE subscribers
        self._sse_clients: List[queue.Queue] = []
        self._running = True

        self.ble = BikeHrBleManager(self)
        self.ble.start()
        self._tick_thread = threading.Thread(target=self._physics_loop, name="ride-loop", daemon=True)
        self._tick_thread.start()

    def _load_config(self) -> None:
        if os.path.isfile(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    for k, v in saved.items():
                        ok, val = _validate_setting(k, v)
                        if ok:
                            self.settings[k] = val
            except Exception:
                pass

    def _save_config(self) -> None:
        try:
            os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except Exception:
            pass

    @staticmethod
    def get_preferred_equipment_key(mode: str) -> str:
        if mode == "walk":
            return "preferred_treadmill"
        if mode == "row":
            return "preferred_rower"
        return "preferred_bike"

    def save_preferred_ble_device(self, role: str, dev_path: str) -> None:
        dev = self.ble.devices.get(dev_path)
        if not dev:
            return
        ident = dev.name.strip() if (dev.name and not dev.name.startswith("BLE (")) else dev.address.strip()
        if not ident:
            return
        with self.lock:
            key = "preferred_hr" if role == "hr" else self.get_preferred_equipment_key(self.activity_mode)
            self.settings[key] = ident[:60]
            self._save_config()

    def clear_preferred_ble_device(self, role: str) -> Dict[str, Any]:
        with self.lock:
            key = "preferred_hr" if role == "hr" else self.get_preferred_equipment_key(self.activity_mode)
            self.settings[key] = ""
            self._save_config()
            return {"ok": True, "key": key, "settings": self.settings}

    # --- Local Activity History & Sync Queue ---
    def _load_sync_manifest(self) -> None:
        if os.path.isfile(SYNC_MANIFEST_PATH):
            try:
                with open(SYNC_MANIFEST_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._sync_manifest = data
            except Exception:
                self._sync_manifest = {}

    def _save_sync_manifest(self) -> None:
        try:
            os.makedirs(ACTIVITIES_DIR, exist_ok=True)
            tmp = SYNC_MANIFEST_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._sync_manifest, f, indent=2)
            os.replace(tmp, SYNC_MANIFEST_PATH)
        except Exception:
            pass

    def _record_sync_entry(
        self,
        filename: str,
        synced: bool,
        activity_name: str = "",
        start_unix_ts: Optional[float] = None,
        activity_id: Optional[str] = None,
        last_error: str = "",
    ) -> None:
        with self.lock:
            prev = dict(self._sync_manifest.get(filename) or {})
            entry = {
                "synced": bool(synced),
                "activity_name": activity_name or prev.get("activity_name", ""),
                "start_unix_ts": start_unix_ts if start_unix_ts is not None else prev.get("start_unix_ts"),
                "activity_id": activity_id or prev.get("activity_id"),
                "uploaded_at": time.time() if synced else prev.get("uploaded_at"),
                "last_error": "" if synced else (last_error or prev.get("last_error", "")),
            }
            self._sync_manifest[filename] = entry
            self._save_sync_manifest()

    def _get_cached_fit_summary(self, filepath: str, filename: str) -> Dict[str, Any]:
        try:
            st = os.stat(filepath)
            cached = self._fit_summary_cache.get(filename)
            if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
                return cached[2]
            info = read_fit_summary(filepath)
            self._fit_summary_cache[filename] = (st.st_mtime, st.st_size, info)
            return info
        except Exception:
            return {}

    def _get_cached_power_bins(self, filepath: str, filename: str) -> Dict[str, Any]:
        try:
            st = os.stat(filepath)
            cached = self._power_bins_cache.get(filename)
            if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
                return cached[2]
            bins = read_fit_power_grade_bins(filepath)
            self._power_bins_cache[filename] = (st.st_mtime, st.st_size, bins)
            return bins
        except Exception:
            return {}

    def compute_rider_power_profile(self, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Learns the rider's actual flat cruising power and climb power boost from
        recent completed cycling .fit files in activities/ so route ETAs match
        real-world performance instead of a generic 75% FTP assumption.
        """
        if self._rider_power_profile is not None and not force_refresh:
            return dict(self._rider_power_profile)

        ftp = int(self.settings.get("ftp_watts") or 230)
        fallback = {
            "flat_power_w": int(round(ftp * 0.85)),
            "avg_power_w": int(round(ftp * 0.85)),
            "climb_boost_per_pct": 0.025,
            "max_climb_boost": 0.28,
            "sample_rides": 0,
            "source": "ftp",
        }
        try:
            listing = self.list_local_activities()
            bike_acts = [
                a
                for a in listing.get("activities", [])
                if a.get("mode") == "bike"
                and float(a.get("timer_s") or 0) >= 600.0
                and float(a.get("distance_m") or 0) >= 5000.0
                and (a.get("avg_power") or 0) >= 50
            ]
            # Prefer recent RouteRide sessions; supplement with other cycling FITs if < 3
            native_rides = [
                a for a in bike_acts if a["filename"].startswith(("virtual_ride_", "cycling_ride_"))
            ]
            chosen = native_rides[:6]
            if len(chosen) < 3:
                seen = {a["filename"] for a in chosen}
                for a in bike_acts:
                    if a["filename"] not in seen:
                        chosen.append(a)
                        seen.add(a["filename"])
                    if len(chosen) >= 6:
                        break
            if not chosen:
                self._rider_power_profile = fallback
                return dict(fallback)

            flat_sum = 0.0
            flat_n = 0
            climb_sum = 0.0
            climb_n = 0
            climb_grade_sum = 0.0
            all_sum = 0.0
            all_n = 0
            for item in chosen:
                fn = item["filename"]
                fp = os.path.join(ACTIVITIES_DIR, fn)
                bins = self._get_cached_power_bins(fp, fn)
                flat_sum += float(bins.get("flat_sum", 0.0))
                flat_n += int(bins.get("flat_n", 0))
                climb_sum += float(bins.get("climb_sum", 0.0))
                climb_n += int(bins.get("climb_n", 0))
                climb_grade_sum += float(bins.get("climb_grade_sum", 0.0))
                all_sum += float(bins.get("all_sum", 0.0))
                all_n += int(bins.get("all_n", 0))

            if all_n < 60:
                avg_p = sum(float(a["avg_power"]) for a in chosen) / len(chosen)
                prof = {
                    "flat_power_w": int(round(avg_p)),
                    "avg_power_w": int(round(avg_p)),
                    "climb_boost_per_pct": 0.025,
                    "max_climb_boost": 0.28,
                    "sample_rides": len(chosen),
                    "source": "history",
                }
            else:
                avg_p = all_sum / all_n
                flat_p = (flat_sum / flat_n) if flat_n >= 120 else avg_p
                boost_per_pct = 0.025
                if climb_n >= 120 and flat_p > 30.0:
                    climb_p = climb_sum / climb_n
                    avg_climb_g = climb_grade_sum / climb_n
                    ratio_gain = max(0.0, (climb_p / flat_p) - 1.0)
                    boost_per_pct = max(0.0, min(0.05, ratio_gain / max(2.0, avg_climb_g - 1.5)))
                prof = {
                    "flat_power_w": int(round(flat_p)),
                    "avg_power_w": int(round(avg_p)),
                    "climb_boost_per_pct": round(boost_per_pct, 4),
                    "max_climb_boost": 0.28,
                    "sample_rides": len(chosen),
                    "source": "history",
                }
            self._rider_power_profile = prof
            return dict(prof)
        except Exception:
            self._rider_power_profile = fallback
            return dict(fallback)

    def list_local_activities(self) -> Dict[str, Any]:
        os.makedirs(ACTIVITIES_DIR, exist_ok=True)
        items: List[Dict[str, Any]] = []
        with self.lock:
            manifest = dict(self._sync_manifest)

        try:
            entries = os.listdir(ACTIVITIES_DIR)
        except Exception:
            entries = []

        for fn in entries:
            if fn.startswith(".") or not fn.lower().endswith(".fit"):
                continue
            fp = os.path.join(ACTIVITIES_DIR, fn)
            if not os.path.isfile(fp):
                continue
            try:
                st = os.stat(fp)
            except Exception:
                continue
            if st.st_size < 32:
                continue
            meta = self._get_cached_fit_summary(fp, fn)
            sync_info = manifest.get(fn)
            # Only activities explicitly recorded in manifest as synced are marked synced;
            # legacy pre-manifest files show as "unknown" (still 1-click uploadable, 409 marks synced)
            if sync_info is None:
                sync_state = "untracked"
                synced = False
            else:
                synced = bool(sync_info.get("synced"))
                sync_state = "synced" if synced else "unsynced"

            start_ts = (
                (sync_info or {}).get("start_unix_ts")
                or meta.get("start_unix_ts")
                or st.st_mtime
            )
            act_name = (
                (sync_info or {}).get("activity_name")
                or meta.get("activity_name")
                or os.path.splitext(fn)[0]
            )
            items.append(
                {
                    "filename": fn,
                    "size_kb": round(st.st_size / 1024.0, 1),
                    "mtime": st.st_mtime,
                    "start_unix_ts": start_ts,
                    "mode": meta.get("mode", "other"),
                    "sport_label": meta.get("sport_label", "Activity"),
                    "activity_name": act_name,
                    "distance_m": round(float(meta.get("distance_m") or 0.0), 1),
                    "timer_s": round(float(meta.get("timer_s") or 0.0), 1),
                    "calories_kcal": int(meta.get("calories_kcal") or 0),
                    "avg_hr": meta.get("avg_hr"),
                    "avg_power": meta.get("avg_power"),
                    "np_watts": meta.get("np_watts"),
                    "ascent_m": round(float(meta.get("ascent_m") or 0.0), 0),
                    "synced": synced,
                    "sync_state": sync_state,
                    "activity_id": (sync_info or {}).get("activity_id"),
                    "last_error": (sync_info or {}).get("last_error", ""),
                }
            )

        items.sort(key=lambda x: (x["start_unix_ts"] or x["mtime"]), reverse=True)
        unsynced_count = sum(1 for it in items if it["sync_state"] == "unsynced")
        return {
            "activities": items,
            "total": len(items),
            "unsynced_count": unsynced_count,
        }

    def upload_activity_file(self, filename: str) -> Dict[str, Any]:
        fn = os.path.basename(str(filename or ""))
        if not fn or fn.startswith(".") or not fn.lower().endswith(".fit"):
            return {"ok": False, "message": "Invalid FIT filename"}
        fp = os.path.join(ACTIVITIES_DIR, fn)
        if not os.path.isfile(fp):
            return {"ok": False, "message": f"FIT file not found: {fn}"}

        with self.lock:
            manifest_entry = dict(self._sync_manifest.get(fn) or {})
        meta = self._get_cached_fit_summary(fp, fn)
        act_name = (
            manifest_entry.get("activity_name")
            or meta.get("activity_name")
            or os.path.splitext(fn)[0]
        )
        start_ts = manifest_entry.get("start_unix_ts") or meta.get("start_unix_ts")

        if self.garmin.is_authenticated:
            self.garmin.resolve_garmin_watch_profile()
        res = self.garmin.upload_fit_file(
            fp,
            activity_name=act_name,
            expected_start_unix_ts=start_ts,
        )
        is_duplicate = (not res.success) and ("Duplicate 409" in res.message)
        if res.success or is_duplicate:
            self._record_sync_entry(
                fn,
                synced=True,
                activity_name=act_name,
                start_unix_ts=start_ts,
                activity_id=res.activity_id,
            )
            msg = res.message if res.success else f"Already on Garmin Connect ({fn})"
            with self.lock:
                self.last_upload_msg = msg
                self.last_event = msg
            return {
                "ok": True,
                "duplicate": is_duplicate,
                "filename": fn,
                "activity_id": res.activity_id,
                "message": msg,
            }

        self._record_sync_entry(
            fn,
            synced=False,
            activity_name=act_name,
            start_unix_ts=start_ts,
            last_error=res.message,
        )
        with self.lock:
            self.last_upload_msg = res.message
            self.last_event = res.message
        return {"ok": False, "filename": fn, "message": res.message}

    def sync_all_unsynced(self, include_untracked: bool = False) -> Dict[str, Any]:
        if not self.garmin.is_authenticated:
            return {
                "ok": False,
                "message": "Not logged into Garmin Connect. Run --garmin-login first.",
            }
        listing = self.list_local_activities()
        allowed_states = ("unsynced", "untracked") if include_untracked else ("unsynced",)
        targets = [a for a in listing["activities"] if a["sync_state"] in allowed_states]
        if not targets:
            return {
                "ok": True,
                "uploaded": 0,
                "duplicates": 0,
                "failed": 0,
                "message": "All tracked activities are already synced!",
            }
        uploaded = 0
        duplicates = 0
        failed = 0
        results = []
        for item in reversed(targets):  # oldest first
            r = self.upload_activity_file(item["filename"])
            results.append(r)
            if r.get("ok"):
                if r.get("duplicate"):
                    duplicates += 1
                else:
                    uploaded += 1
            else:
                failed += 1
        msg = f"Sync complete: {uploaded} uploaded, {duplicates} already on Garmin, {failed} failed"
        return {
            "ok": failed == 0,
            "uploaded": uploaded,
            "duplicates": duplicates,
            "failed": failed,
            "message": msg,
            "results": results,
        }

    # --- Live Analytics, Chart History & Auto-Start / Auto-Pause ---
    def _reset_live_analytics(self) -> None:
        self._power_ticks.clear()
        self._np_win30.clear()
        self._np_win30_sum = 0.0
        self._np_fourth_sum = 0.0
        self._np_fourth_count = 0
        self._pwr_1hz_sum = 0.0
        self._pwr_1hz_count = 0
        self._chart_history.clear()

    def _record_1hz_power_analytics(self, power_w: int) -> None:
        pw = max(0.0, float(power_w))
        self._pwr_1hz_sum += pw
        self._pwr_1hz_count += 1
        if len(self._np_win30) == 30:
            self._np_win30_sum -= self._np_win30[0]
        self._np_win30.append(pw)
        self._np_win30_sum += pw
        if len(self._np_win30) == 30:
            avg30 = self._np_win30_sum / 30.0
            self._np_fourth_sum += avg30 ** 4
            self._np_fourth_count += 1

    def _push_chart_point(self, now: float) -> None:
        self._chart_history.append(
            {
                "t": round(self.session_timer_s, 1),
                "hr": self.hr_bpm,
                "pwr": int(self.power_watts),
                "spd": round(self.speed_kmh, 2),
                "inc": round(self.walk_target_incline_pct, 1) if self.activity_mode == "walk" else round(self.grade_pct, 1),
                "split": round(self.row_split_500m_s, 1) if self.row_split_500m_s else None,
                "spm": int(self.row_spm if self.activity_mode == "row" else self.walk_cadence_spm),
            }
        )

    def _compute_smoothed_power(self, now: float, window_s: float) -> int:
        cutoff = now - window_s
        vals = [w for ts, w in self._power_ticks if ts >= cutoff]
        if not vals:
            return int(self.power_watts)
        return int(round(sum(vals) / len(vals)))

    def _compute_live_np_if_tss(self) -> Tuple[int, Optional[int], Optional[float], Optional[float]]:
        avg_w = int(round(self._pwr_1hz_sum / self._pwr_1hz_count)) if self._pwr_1hz_count > 0 else 0
        np_w: Optional[int] = None
        if self._np_fourth_count > 0:
            mean4 = self._np_fourth_sum / self._np_fourth_count
            if mean4 > 0:
                np_w = max(1, int(round(mean4 ** 0.25)))
        elif avg_w > 0:
            np_w = avg_w

        ftp = int(self.settings.get("ftp_watts") or 230)
        if np_w and ftp > 0 and self.session_timer_s >= 1.0:
            if_val = np_w / float(ftp)
            tss_val = (self.session_timer_s * np_w * if_val) / (ftp * 36.0)
            return avg_w, np_w, round(if_val, 2), round(tss_val, 1)
        return avg_w, np_w, None, None

    def _handle_auto_start_pause(self, now: float, is_active: bool, is_idle: bool) -> None:
        if self.simulation_mode:
            return
        auto_start_on = bool(self.settings.get("auto_start", True))
        auto_pause_on = bool(self.settings.get("auto_pause", True))
        delay_s = float(self.settings.get("auto_pause_delay_s", 8))

        if self.ride_state == "IDLE":
            if auto_start_on and is_active:
                if self.activity_mode == "bike":
                    if self.bike_submode == "workout" and not self.structured_workout:
                        self._active_since_ts = None
                        return
                    if self.bike_submode != "workout" and not self.route:
                        self._active_since_ts = None
                        return
                elif self.activity_mode == "row":
                    if self.row_submode == "workout" and not self.row_structured_workout:
                        self._active_since_ts = None
                        return
                if self._active_since_ts is None:
                    self._active_since_ts = now
                elif (now - self._active_since_ts) >= 0.8:
                    self._active_since_ts = None
                    self.start_or_resume(auto=True)
            else:
                self._active_since_ts = None
        elif self.ride_state == "RIDING":
            self._active_since_ts = None
            if auto_pause_on and is_idle:
                if self._inactive_since_ts is None:
                    self._inactive_since_ts = now
                elif (now - self._inactive_since_ts) >= delay_s:
                    self._inactive_since_ts = None
                    self.pause(auto=True)
            else:
                self._inactive_since_ts = None
        elif self.ride_state == "PAUSED" and self.auto_paused:
            if is_active:
                self._inactive_since_ts = None
                self.start_or_resume(auto=True)

    def _recover_previous_checkpoint(self) -> None:
        if os.path.isfile(CHECKPOINT_FIT_PATH) and os.path.getsize(CHECKPOINT_FIT_PATH) > 64:
            try:
                ts_str = datetime.datetime.fromtimestamp(
                    os.path.getmtime(CHECKPOINT_FIT_PATH)
                ).strftime("%Y%m%d_%H%M%S")
                recovered = os.path.abspath(
                    os.path.join(ACTIVITIES_DIR, f"recovered_ride_{ts_str}.fit")
                )
                os.replace(CHECKPOINT_FIT_PATH, recovered)
                self.last_fit_path = recovered
                meta = self._get_cached_fit_summary(recovered, os.path.basename(recovered))
                self.last_activity_name = meta.get("activity_name") or "Recovered Workout"
                self.last_start_unix_ts = meta.get("start_unix_ts")
                self._record_sync_entry(
                    os.path.basename(recovered),
                    synced=False,
                    activity_name=self.last_activity_name,
                    start_unix_ts=self.last_start_unix_ts,
                    last_error="Recovered after unexpected exit",
                )
                self.last_event = (
                    f"Recovered unsaved workout: {os.path.basename(recovered)} "
                    "(sync from History tab or click 'Retry Last Garmin Upload')"
                )
                print(f"[RECOVERY] Saved crashed ride to: {recovered}")
            except Exception:
                pass

    def _build_session_summary(self, now: float) -> Tuple[CyclingSessionSummary, str]:
        prof = self.garmin.device_profile
        sub_sport = (
            SUB_SPORT_INDOOR_CYCLING
            if self.bike_submode == "workout"
            else (
                SUB_SPORT_ROAD
                if self.settings.get("sport_mode") == "road"
                else SUB_SPORT_VIRTUAL_ACTIVITY
            )
        )
        act_name = (
            self.structured_workout.name
            if (self.bike_submode == "workout" and self.structured_workout)
            else (
                self.route.name
                if self.route and self.route.name
                else ("Road Ride" if sub_sport == SUB_SPORT_ROAD else "Virtual Ride")
            )
        )
        summary = CyclingSessionSummary(
            start_unix_ts=self.session_start_ts or (now - max(1.0, self.session_timer_s)),
            end_unix_ts=now,
            total_elapsed_s=max(1.0, self.session_elapsed_s),
            total_timer_s=max(1.0, self.session_timer_s),
            total_distance_m=self.session_distance_m,
            total_calories_kcal=int(round(self.session_calories_kcal)),
            total_ascent_m=self.session_ascent_m,
            total_descent_m=self.session_descent_m,
            total_work_joules=int(round(self.session_work_j)),
            ftp_watts=int(self.settings.get("ftp_watts") or 230),
            bike_name=self.bike_name,
            hr_device_name=self.hr_name,
            activity_name=act_name,
            sport=SPORT_CYCLING,
            sub_sport=sub_sport,
            garmin_product_id=prof.product_id,
            garmin_serial_number=prof.serial_number,
            garmin_software_version=prof.software_version,
            samples=list(self.samples),
            laps=list(self.laps),
            pause_events=list(self.pause_events),
        )
        return summary, act_name

    def _build_walk_or_row_summary(self, now: float) -> Tuple[WalkSessionSummary, str]:
        prof = self.garmin.device_profile
        if self.activity_mode == "row":
            sport = SPORT_ROWING
            sub_sport = SUB_SPORT_INDOOR_ROWING
            act_name = (
                self.row_structured_workout.name
                if (self.row_submode == "workout" and self.row_structured_workout)
                else "Indoor Rowing"
            )
            total_steps = int(round(self.row_strokes_total))
        else:
            sport = SPORT_RUNNING if self.walk_sport == "running" else SPORT_WALKING
            sub_sport = SUB_SPORT_VIRTUAL_ACTIVITY
            act_name = "Virtual Run" if self.walk_sport == "running" else "Virtual Walk"
            total_steps = int(round(self.walk_steps_total))

        summary = WalkSessionSummary(
            start_unix_ts=self.session_start_ts or (now - max(1.0, self.session_timer_s)),
            end_unix_ts=now,
            total_elapsed_s=max(1.0, self.session_elapsed_s),
            total_timer_s=max(1.0, self.session_timer_s),
            total_distance_m=self.session_distance_m,
            total_calories_kcal=int(round(self.session_calories_kcal)),
            total_ascent_m=self.session_ascent_m,
            total_descent_m=self.session_descent_m,
            total_steps=total_steps,
            total_work_joules=int(round(self.session_work_j)),
            treadmill_name=self.bike_name,
            hr_device_name=self.hr_name,
            activity_name=act_name,
            sport=sport,
            sub_sport=sub_sport,
            garmin_product_id=prof.product_id,
            garmin_serial_number=prof.serial_number,
            garmin_software_version=prof.software_version,
            samples=list(self.walk_samples),
            laps=list(self.walk_laps) if (self.activity_mode == "row" and self.row_submode == "workout") else [],
        )
        return summary, act_name

    def _close_walk_lap(self, trigger: int = 2) -> None:
        now = time.time()
        seg = self.walk_samples[self._walk_lap_start_idx :]
        timer_s = max(1.0, self.session_timer_s - self._walk_lap_start_timer_s)
        elapsed_s = max(timer_s, now - (self._walk_lap_start_ts or self.session_start_ts or now))
        dist_m = max(0.0, self.session_distance_m - self._walk_lap_start_dist_m)
        kcal = max(0, int(round(self.session_calories_kcal - self._walk_lap_start_kcal)))
        strokes = max(0, int(round(self.row_strokes_total - self._walk_lap_start_strokes)))
        hrs = [s.heart_rate_bpm for s in seg if s.heart_rate_bpm is not None]
        cads = [s.cadence_spm for s in seg if s.cadence_spm is not None and s.cadence_spm > 0]
        pwrs = [s.power_watts for s in seg if s.power_watts is not None]
        spds = [s.speed_kmh / 3.6 for s in seg]
        avg_spd = dist_m / timer_s if timer_s > 0 else 0.0
        self.walk_laps.append(
            WalkLapSummary(
                start_unix_ts=self._walk_lap_start_ts or self.session_start_ts or (now - timer_s),
                end_unix_ts=now,
                elapsed_s=elapsed_s,
                timer_s=timer_s,
                distance_m=dist_m,
                calories_kcal=kcal,
                total_strides=strokes,
                avg_speed_mps=avg_spd,
                max_speed_mps=max(spds) if spds else avg_spd,
                avg_hr=int(round(sum(hrs) / len(hrs))) if hrs else None,
                max_hr=max(hrs) if hrs else None,
                avg_cadence=int(round(sum(cads) / len(cads))) if cads else None,
                max_cadence=max(cads) if cads else None,
                avg_power=int(round(sum(pwrs) / len(pwrs))) if pwrs else None,
                max_power=max(pwrs) if pwrs else None,
                lap_trigger=trigger,
            )
        )
        self._walk_lap_start_idx = len(self.walk_samples)
        self._walk_lap_start_ts = now
        self._walk_lap_start_timer_s = self.session_timer_s
        self._walk_lap_start_dist_m = self.session_distance_m
        self._walk_lap_start_kcal = self.session_calories_kcal
        self._walk_lap_start_strokes = self.row_strokes_total

    def _write_checkpoint_fit(self) -> None:
        """Atomically writes a valid .fit checkpoint so power loss never loses >60s of workout."""
        active_len = len(self.samples) if self.activity_mode == "bike" else len(self.walk_samples)
        if active_len < 5:
            return
        try:
            os.makedirs(ACTIVITIES_DIR, exist_ok=True)
            if self.activity_mode == "bike":
                summary, _ = self._build_session_summary(time.time())
                fit_bytes = encode_cycling_fit_bytes(summary)
            else:
                summary, _ = self._build_walk_or_row_summary(time.time())
                fit_bytes = encode_walk_fit_bytes(summary)
            tmp_path = CHECKPOINT_FIT_PATH + ".tmp"
            with open(tmp_path, "wb") as f:
                f.write(fit_bytes)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, CHECKPOINT_FIT_PATH)
        except Exception:
            pass

    def _clear_checkpoint(self) -> None:
        try:
            if os.path.isfile(CHECKPOINT_FIT_PATH):
                os.remove(CHECKPOINT_FIT_PATH)
        except Exception:
            pass

    def shutdown(self) -> None:
        self._running = False
        stop_belt = False
        # Auto-save active workout if stopped via Ctrl+C / SIGTERM / SIGHUP
        with self.lock:
            if self.activity_mode == "walk" and self.ride_state in ("RIDING", "PAUSED"):
                stop_belt = True
            active_len = len(self.samples) if self.activity_mode == "bike" else len(self.walk_samples)
            if self.ride_state in ("RIDING", "PAUSED") and active_len >= 5:
                try:
                    if self.activity_mode == "bike":
                        self._close_lap(trigger=7)
                        summary, act_name = self._build_session_summary(time.time())
                        saved = save_cycling_fit_file(summary, ACTIVITIES_DIR)
                    else:
                        summary, act_name = self._build_walk_or_row_summary(time.time())
                        saved = save_walk_fit_file(summary, ACTIVITIES_DIR)
                    self.last_fit_path = saved
                    self.last_activity_name = act_name
                    self.last_start_unix_ts = summary.start_unix_ts
                    self._record_sync_entry(
                        os.path.basename(saved),
                        synced=False,
                        activity_name=act_name,
                        start_unix_ts=summary.start_unix_ts,
                        last_error="Auto-saved on exit (not yet uploaded)",
                    )
                    self.ride_state = "FINISHED"
                    self._clear_checkpoint()
                    print(f"[AUTO-SAVE] Preserved active workout on exit: {saved}")
                except Exception as exc:
                    print(f"[AUTO-SAVE] Failed to save on exit: {exc}")
        self._screen_inhibitor.set_active(False)
        if stop_belt:
            self.ble.send_treadmill_stop()
            time.sleep(0.15)  # allow GLib idle write to flush before disconnecting
        self.ble.stop()

    def set_activity_mode(self, mode: str) -> Dict[str, Any]:
        if mode not in ("bike", "walk", "row"):
            return {"ok": False, "error": "Invalid mode"}
        need_ble_switch = False
        with self.lock:
            if self.ride_state in ("RIDING", "PAUSED"):
                return {"ok": False, "error": "Finish or stop the active workout before switching mode"}
            if self.activity_mode != mode:
                need_ble_switch = not self.simulation_mode
            self.activity_mode = mode
            self.ride_state = "IDLE"
            self.auto_paused = False
            self._inactive_since_ts = None
            self._active_since_ts = None
            self.speed_kmh = 0.0
            self.power_watts = 0
            self.cadence_rpm = 0
            self.session_elapsed_s = 0.0
            self.session_timer_s = 0.0
            self.session_distance_m = 0.0
            self.session_calories_kcal = 0.0
            self.session_ascent_m = 0.0
            self.session_descent_m = 0.0
            self.session_work_j = 0.0
            self.walk_steps_total = 0.0
            self.walk_cadence_spm = 0
            self.row_spm = 0
            self.row_strokes_total = 0.0
            self.row_split_500m_s = None
            self.row_best_split_500m_s = None
            self._reset_live_analytics()
            self._screen_inhibitor.set_active(False)
            self.last_event = f"Switched mode to {mode.upper()}"
        if need_ble_switch:
            self.ble.disconnect_bike()
        return {"ok": True, "activity_mode": self.activity_mode}

    def set_walk_speed(self, delta: Optional[float] = None, speed_kmh: Optional[float] = None) -> Dict[str, Any]:
        with self.lock:
            if speed_kmh is not None:
                target = float(speed_kmh)
            else:
                target = self.walk_target_speed_kmh + float(delta or 0.0)
            target = round(max(self.walk_tel.min_speed_kmh, min(self.walk_tel.max_speed_kmh, target)), 1)
            self.walk_target_speed_kmh = target
            self.ble.send_treadmill_speed(target)
            self.last_event = f"Treadmill speed: {target:.1f} km/h"
            return {"ok": True, "walk_target_speed_kmh": target}

    def set_walk_incline(self, delta: Optional[float] = None, incline_pct: Optional[float] = None) -> Dict[str, Any]:
        with self.lock:
            if incline_pct is not None:
                target = float(incline_pct)
            else:
                target = self.walk_target_incline_pct + float(delta or 0.0)
            target = round(max(self.walk_tel.min_incline_pct, min(self.walk_tel.max_incline_pct, target)), 1)
            self.walk_target_incline_pct = target
            self.ble.send_treadmill_incline(target)
            self.last_event = f"Treadmill incline: {target:.1f}%"
            return {"ok": True, "walk_target_incline_pct": target}

    def set_walk_sport(self, sport: str) -> Dict[str, Any]:
        with self.lock:
            self.walk_sport = "running" if sport == "running" else "walking"
            self.last_event = f"Treadmill mode: {self.walk_sport.title()}"
            return {"ok": True, "walk_sport": self.walk_sport}

    def set_row_level(self, delta: Optional[int] = None, level: Optional[int] = None) -> Dict[str, Any]:
        with self.lock:
            if not self.settings.get("row_auto_resistance", False):
                return {"ok": False, "error": "Enable experimental Rower Auto-Resistance in Setup first", "row_level": self.row_level}
            if self.row_submode == "workout" and self.row_structured_workout:
                if level is not None:
                    wo_t = self.session_timer_s + self._row_wo_step_offset_s
                    _, st_cur, _, _ = self.row_structured_workout.step_at(wo_t)
                    self.row_manual_offset = max(-10, min(10, int(level) - st_cur.target_level))
                else:
                    self.row_manual_offset = max(-10, min(10, self.row_manual_offset + int(delta or 0)))
                self._recompute_rower_resistance(force_ble=True)
                self.last_event = f"Rower resistance offset: {self.row_manual_offset:+d} (Target Lvl {self.row_target_level})"
                return {"ok": True, "row_level": self.row_target_level, "row_manual_offset": self.row_manual_offset}
            target = int(level) if level is not None else self.row_level + int(delta or 0)
            target = max(1, min(self.row_max_level, target))
            self.row_level = target
            self.row_target_level = target
            self.ble.send_rower_level(target, force=True)
            self.last_event = f"Rower target resistance: Lvl {target}"
            return {"ok": True, "row_level": target, "row_manual_offset": 0}

    def set_row_submode(self, submode: str) -> Dict[str, Any]:
        if submode not in ("free", "workout"):
            return {"ok": False, "error": "Invalid row submode"}
        with self.lock:
            if self.ride_state in ("RIDING", "PAUSED"):
                return {"ok": False, "error": "Stop the active workout before switching between Free Row and Workout"}
            self.row_submode = submode
            self._row_wo_step_idx = 0
            self._row_wo_step_offset_s = 0.0
            self._row_wo_completed = False
            if submode == "workout":
                if not self.row_structured_workout:
                    self.row_structured_workout = generate_rowing_workout(25, "moderate", None, self.settings)
                self._recompute_rower_resistance(force_ble=True)
                self.last_event = f"Row workout ready: {self.row_structured_workout.name}"
            else:
                self.last_event = "Switched to Free Row mode"
        return {
            "ok": True,
            "row_submode": self.row_submode,
            "row_workout": self.row_structured_workout.to_dict() if self.row_structured_workout else None,
        }

    def generate_row_workout(
        self,
        duration_min: int = 25,
        intensity: str = "moderate",
        target_kcal: Optional[int] = None,
        style: str = "classic",
    ) -> Dict[str, Any]:
        with self.lock:
            if self.ride_state in ("RIDING", "PAUSED"):
                return {"ok": False, "error": "Stop the active workout before generating a new routine"}
            wo = generate_rowing_workout(duration_min, intensity, target_kcal, self.settings, style=style)
            self.row_structured_workout = wo
            self.row_submode = "workout"
            self._row_wo_step_idx = 0
            self._row_wo_step_offset_s = 0.0
            self._row_wo_completed = False
            self.row_manual_offset = 0
            self._recompute_rower_resistance(force_ble=True)
            self.last_event = f"Generated row routine: {wo.name} (~{wo.est_kcal} kcal)"
            return {"ok": True, "row_workout": wo.to_dict(), "row_submode": self.row_submode}

    def skip_row_workout_step(self) -> Dict[str, Any]:
        with self.lock:
            if (
                self.activity_mode != "row"
                or self.row_submode != "workout"
                or not self.row_structured_workout
                or self.ride_state not in ("RIDING", "PAUSED")
            ):
                return {"ok": False, "error": "No active rowing workout"}
            wo = self.row_structured_workout
            wo_t = self.session_timer_s + self._row_wo_step_offset_s
            idx, _, _, rem = wo.step_at(wo_t)
            if idx + 1 >= len(wo.steps):
                self._row_wo_completed = True
                self.last_event = "Rowing workout complete! Cool down or press Stop to save."
                return {"ok": True, "completed": True}
            self._row_wo_step_offset_s += rem + 0.05
            self._row_wo_step_idx = idx + 1
            if self.walk_samples:
                self._close_walk_lap(trigger=2)
            self._recompute_rower_resistance(force_ble=True)
            nxt = wo.steps[idx + 1]
            self.last_event = f"Next row block: {nxt.name} ({nxt.target_watts}W · {nxt.target_cadence_rpm} spm · Lvl {nxt.target_level})"
            return {"ok": True, "step_idx": idx + 1, "step_name": nxt.name}

    def _recompute_rower_resistance(self, force_ble: bool = False) -> None:
        if self.activity_mode != "row":
            return
        if self.row_submode == "workout" and self.row_structured_workout:
            wo_t = self.session_timer_s + self._row_wo_step_offset_s
            _, st, _, _ = self.row_structured_workout.step_at(wo_t)
            tgt = max(1, min(self.row_max_level, st.target_level + self.row_manual_offset))
        else:
            tgt = max(1, min(self.row_max_level, self.row_level))
        self.row_target_level = tgt
        if self.settings.get("row_auto_resistance", False) and (self.ride_state == "RIDING" or force_ble):
            self.ble.send_rower_level(tgt, force=force_ble)

    def set_route(self, route: RouteModel) -> None:
        with self.lock:
            if self.ride_state in ("RIDING", "PAUSED"):
                raise RuntimeError("Stop the active ride before loading a new route")
            self.route = route
            self.route_dist_m = 0.0
            self._route_reversed = False
            self.manual_offset = 0
            self.lat, self.lon, self.elev_m, self.bearing_deg, self.grade_pct = route.sample_at_distance(0.0)
            self._last_elev_m = self.elev_m
            if self.ride_state == "FINISHED":
                self.ride_state = "IDLE"
            self.last_event = (
                f"Route loaded: {route.name} ({route.total_distance_m/1000:.2f} km, "
                f"+{route.total_ascent_m:.0f}m / -{route.total_descent_m:.0f}m)"
            )

    def clear_route(self) -> Dict[str, Any]:
        with self.lock:
            if self.ride_state == "RIDING":
                return {"ok": False, "error": "Pause or stop the active ride before clearing the route"}
            self.route = None
            self.route_dist_m = 0.0
            self._route_reversed = False
            self.grade_pct = 0.0
            self.effective_grade_pct = 0.0
            if self.ride_state in ("PAUSED", "FINISHED"):
                self.ride_state = "IDLE"
            self.last_event = "Route cleared"
            return {"ok": True}

    def start_or_resume(self, auto: bool = False) -> Dict[str, Any]:
        with self.lock:
            now = time.time()
            if self.ride_state in ("IDLE", "FINISHED"):
                if self.activity_mode == "bike":
                    if self.bike_submode == "workout":
                        if not self.structured_workout:
                            return {"ok": False, "error": "Generate a structured workout first"}
                    elif not self.route:
                        return {"ok": False, "error": "Create, generate, or import a route first"}
                elif self.activity_mode == "row" and self.row_submode == "workout" and not self.row_structured_workout:
                    return {"ok": False, "error": "Generate a rowing workout first"}
                self.session_start_ts = now
                self.session_elapsed_s = 0.0
                self.session_timer_s = 0.0
                self.session_distance_m = 0.0
                self.route_dist_m = 0.0
                self._route_reversed = False
                self.session_calories_kcal = 0.0
                self.session_ascent_m = 0.0
                self.session_descent_m = 0.0
                self.session_work_j = 0.0
                self.samples = []
                self.walk_samples = []
                self.laps = []
                self.walk_laps = []
                self._walk_lap_start_idx = 0
                self._walk_lap_start_ts = now
                self._walk_lap_start_timer_s = 0.0
                self._walk_lap_start_dist_m = 0.0
                self._walk_lap_start_kcal = 0.0
                self._walk_lap_start_strokes = 0.0
                self.pause_events = []
                self._last_record_sec = -1
                self._last_native_power_w = 0
                self._last_native_power_ts = 0.0
                self.walk_steps_total = 0.0
                self.row_strokes_total = 0.0
                self.row_best_split_500m_s = None
                self._walk_dist_tracker.reset(self.walk_tel.native_distance_m)
                self._walk_steps_tracker.reset(self.walk_tel.native_steps)
                self._row_dist_tracker.reset(self.row_tel.native_distance_m)
                self._row_strokes_tracker.reset(self.row_tel.native_strokes)
                self._reset_live_analytics()
                self.auto_paused = False
                self._inactive_since_ts = None
                self._active_since_ts = None

                if self.activity_mode == "bike":
                    self.manual_offset = 0
                    self._workout_step_idx = 0
                    self._workout_step_offset_s = 0.0
                    self._workout_completed = False
                    if self.bike_submode == "workout" and self.structured_workout:
                        self.grade_pct = 0.0
                        self.effective_grade_pct = 0.0
                        _, st0, _, _ = self.structured_workout.step_at(0.0)
                        self.target_level = st0.target_level
                        self._lap_start_idx = 0
                        self._lap_start_ts = now
                        self._lap_start_timer_s = 0.0
                        self._lap_start_dist_m = 0.0
                        self._lap_start_kcal = 0.0
                        self._lap_start_asc = 0.0
                        self._lap_start_desc = 0.0
                        self._lap_start_work_j = 0.0
                        self._next_auto_lap_m = 1e12
                        self.last_event = f"{'Auto-started' if auto else 'Workout started'}: {self.structured_workout.name}"
                    elif self.route:
                        self.lat, self.lon, self.elev_m, self.bearing_deg, self.grade_pct = self.route.sample_at_distance(0.0)
                        self._last_elev_m = self.elev_m
                        self._lap_start_idx = 0
                        self._lap_start_ts = now
                        self._lap_start_timer_s = 0.0
                        self._lap_start_dist_m = 0.0
                        self._lap_start_kcal = 0.0
                        self._lap_start_asc = 0.0
                        self._lap_start_desc = 0.0
                        self._lap_start_work_j = 0.0
                        auto_km = float(self.settings.get("auto_lap_km", 0.0))
                        self._next_auto_lap_m = auto_km * 1000.0 if auto_km > 0 else 1e12
                        self.last_event = f"{'Auto-started' if auto else 'Ride started'}: {self.route.name}"
                elif self.activity_mode == "walk":
                    if auto and self.speed_kmh >= 0.4:
                        self.walk_target_speed_kmh = round(self.speed_kmh, 1)
                    else:
                        self.ble.send_treadmill_start()
                        self.ble.send_treadmill_speed(self.walk_target_speed_kmh)
                    self.last_event = f"{'Auto-started' if auto else 'Started'} Virtual {self.walk_sport.title()}"
                else:
                    self.row_manual_offset = 0
                    self._row_wo_step_idx = 0
                    self._row_wo_step_offset_s = 0.0
                    self._row_wo_completed = False
                    if self.row_submode == "workout" and self.row_structured_workout:
                        _, st0, _, _ = self.row_structured_workout.step_at(0.0)
                        self.row_target_level = st0.target_level
                        if self.settings.get("row_auto_resistance", False):
                            self.ble.request_rower_control()
                            self.ble.send_rower_level(st0.target_level, force=True)
                        self.last_event = f"{'Auto-started' if auto else 'Row workout started'}: {self.row_structured_workout.name}"
                    else:
                        self.last_event = "Auto-started Indoor Rowing" if auto else "Indoor Rowing started"
                self.ride_state = "RIDING"
                self._screen_inhibitor.set_active(True)
            elif self.ride_state == "PAUSED":
                self.pause_events.append((now, 0))  # timer resume
                if self.activity_mode == "walk" and not auto:
                    self.ble.send_treadmill_start()
                self.ride_state = "RIDING"
                self.auto_paused = False
                self._inactive_since_ts = None
                self._screen_inhibitor.set_active(True)
                self.last_event = "Auto-resumed" if auto else "Workout resumed"
            return {"ok": True, "ride_state": self.ride_state, "auto_paused": self.auto_paused}

    def pause(self, auto: bool = False) -> Dict[str, Any]:
        with self.lock:
            if self.ride_state == "RIDING":
                self.pause_events.append((time.time(), 4))  # timer stop/pause
                if self.activity_mode == "walk" and not auto:
                    self.ble.send_treadmill_pause()
                self.ride_state = "PAUSED"
                self.auto_paused = bool(auto)
                self._inactive_since_ts = None
                self._screen_inhibitor.set_active(False)
                self.last_event = "Auto-paused (waiting for movement)" if auto else "Workout paused"
            return {"ok": True, "ride_state": self.ride_state, "auto_paused": self.auto_paused}

    def _close_lap(self, trigger: int = 0) -> None:
        now = time.time()
        lap_samples = self.samples[self._lap_start_idx :]
        if not lap_samples:
            return
        hrs = [s.heart_rate_bpm for s in lap_samples if s.heart_rate_bpm is not None]
        cads = [s.cadence_rpm for s in lap_samples if s.cadence_rpm is not None and s.cadence_rpm > 0]
        pwrs = [s.power_watts for s in lap_samples if s.power_watts is not None]
        spds = [s.speed_kmh / 3.6 for s in lap_samples]
        lap_timer = max(1.0, self.session_timer_s - self._lap_start_timer_s)
        lap_dist = max(0.0, self.session_distance_m - self._lap_start_dist_m)
        self.laps.append(
            CyclingLapSummary(
                start_unix_ts=self._lap_start_ts,
                end_unix_ts=now,
                elapsed_s=max(1.0, now - self._lap_start_ts),
                timer_s=lap_timer,
                distance_m=lap_dist,
                calories_kcal=max(0, int(round(self.session_calories_kcal - self._lap_start_kcal))),
                ascent_m=max(0.0, self.session_ascent_m - self._lap_start_asc),
                descent_m=max(0.0, self.session_descent_m - self._lap_start_desc),
                start_lat_deg=lap_samples[0].latitude_deg,
                start_lon_deg=lap_samples[0].longitude_deg,
                end_lat_deg=lap_samples[-1].latitude_deg,
                end_lon_deg=lap_samples[-1].longitude_deg,
                avg_speed_mps=lap_dist / lap_timer,
                max_speed_mps=max(spds) if spds else 0.0,
                avg_hr=int(round(sum(hrs) / len(hrs))) if hrs else None,
                max_hr=max(hrs) if hrs else None,
                avg_cadence=int(round(sum(cads) / len(cads))) if cads else None,
                max_cadence=max(cads) if cads else None,
                avg_power=int(round(sum(pwrs) / len(pwrs))) if pwrs else None,
                max_power=max(pwrs) if pwrs else None,
                normalized_power=compute_normalized_power(pwrs),
                total_work_joules=max(0, int(round(self.session_work_j - self._lap_start_work_j))),
                lap_trigger=trigger,
            )
        )
        self._lap_start_idx = len(self.samples)
        self._lap_start_ts = now
        self._lap_start_timer_s = self.session_timer_s
        self._lap_start_dist_m = self.session_distance_m
        self._lap_start_kcal = self.session_calories_kcal
        self._lap_start_asc = self.session_ascent_m
        self._lap_start_desc = self.session_descent_m
        self._lap_start_work_j = self.session_work_j

    def manual_lap(self) -> Dict[str, Any]:
        with self.lock:
            if self.ride_state == "RIDING":
                self._close_lap(trigger=0)
                self.last_event = f"Lap {len(self.laps)} recorded"
            return {"ok": True, "laps": len(self.laps)}

    def discard_workout(self) -> Dict[str, Any]:
        with self.lock:
            if self.ride_state not in ("RIDING", "PAUSED"):
                return {"ok": False, "message": "No active workout to discard"}
            mode = self.activity_mode
            if mode == "walk":
                self.ble.send_treadmill_stop()
            self.ride_state = "IDLE"
            self.auto_paused = False
            self._inactive_since_ts = None
            self._active_since_ts = None
            self._workout_step_idx = 0
            self._workout_step_offset_s = 0.0
            self._workout_completed = False
            self._row_wo_step_idx = 0
            self._row_wo_step_offset_s = 0.0
            self._row_wo_completed = False
            self.row_manual_offset = 0
            self._screen_inhibitor.set_active(False)

            self.session_elapsed_s = 0.0
            self.session_timer_s = 0.0
            self.session_distance_m = 0.0
            self.route_dist_m = 0.0
            self._route_reversed = False
            self.session_calories_kcal = 0.0
            self.session_ascent_m = 0.0
            self.session_descent_m = 0.0
            self.session_work_j = 0.0
            self.samples = []
            self.walk_samples = []
            self.laps = []
            self.walk_laps = []
            self.pause_events = []
            self._last_record_sec = -1
            self.walk_steps_total = 0.0
            self.row_strokes_total = 0.0
            self.row_best_split_500m_s = None
            self._walk_dist_tracker.reset(self.walk_tel.native_distance_m)
            self._walk_steps_tracker.reset(self.walk_tel.native_steps)
            self._row_dist_tracker.reset(self.row_tel.native_distance_m)
            self._row_strokes_tracker.reset(self.row_tel.native_strokes)
            self._reset_live_analytics()
            if mode == "bike" and self.route:
                self.lat, self.lon, self.elev_m, self.bearing_deg, self.grade_pct = self.route.sample_at_distance(0.0)
                self._last_elev_m = self.elev_m
            self._clear_checkpoint()
            self.last_event = "Workout discarded (not saved)"
        return {"ok": True, "message": "Workout discarded (not saved)"}

    def stop_and_save(self, upload_to_garmin: bool = True) -> Dict[str, Any]:
        # M4: Resolve Garmin watch profile outside self.lock so network latency never stalls SSE/HTTP
        if upload_to_garmin and self.garmin.is_authenticated:
            self.garmin.resolve_garmin_watch_profile()
        with self.lock:
            if self.ride_state not in ("RIDING", "PAUSED"):
                return {"ok": False, "message": "No active workout to save"}
            now = time.time()
            mode = self.activity_mode
            if mode == "walk":
                self.ble.send_treadmill_stop()
            if mode == "bike":
                self._close_lap(trigger=7)
            elif mode == "row" and self.row_submode == "workout":
                self._close_walk_lap(trigger=7)
            self.ride_state = "FINISHED"
            self.auto_paused = False
            self._inactive_since_ts = None
            self._active_since_ts = None
            self._screen_inhibitor.set_active(False)

            if mode == "bike":
                summary, act_name = self._build_session_summary(now)
                fit_path = save_cycling_fit_file(summary, ACTIVITIES_DIR)
                sample_list = summary.samples
            else:
                summary, act_name = self._build_walk_or_row_summary(now)
                fit_path = save_walk_fit_file(summary, ACTIVITIES_DIR)
                sample_list = summary.samples

            self._clear_checkpoint()
            self.last_fit_path = fit_path
            self.last_activity_name = act_name
            self.last_start_unix_ts = summary.start_unix_ts
            fit_fn = os.path.basename(fit_path)
            self.last_event = f"Saved FIT: {fit_fn}"

        # Track in local activity history manifest immediately (before upload)
        self._record_sync_entry(
            fit_fn,
            synced=False,
            activity_name=act_name,
            start_unix_ts=summary.start_unix_ts,
        )
        if mode == "bike":
            self._rider_power_profile = None

        upload_msg = "Saved locally"
        uploaded = False
        if upload_to_garmin:
            res = self.garmin.upload_fit_file(
                fit_path,
                activity_name=act_name,
                expected_start_unix_ts=summary.start_unix_ts,
            )
            is_dup = (not res.success) and ("Duplicate 409" in res.message)
            uploaded = res.success or is_dup
            upload_msg = res.message
            self._record_sync_entry(
                fit_fn,
                synced=uploaded,
                activity_name=act_name,
                start_unix_ts=summary.start_unix_ts,
                activity_id=res.activity_id,
                last_error="" if uploaded else res.message,
            )
            with self.lock:
                self.last_upload_msg = upload_msg
                self.last_event = upload_msg

        pwrs = [s.power_watts for s in sample_list if s.power_watts is not None]
        hrs = [s.heart_rate_bpm for s in sample_list if s.heart_rate_bpm is not None]
        if mode == "bike":
            cads = [s.cadence_rpm for s in sample_list if s.cadence_rpm is not None and s.cadence_rpm > 0]
        else:
            cads = [s.cadence_spm for s in sample_list if s.cadence_spm is not None and s.cadence_spm > 0]
        spds = [s.speed_kmh for s in sample_list]
        avg_spd = (summary.total_distance_m / summary.total_timer_s) * 3.6 if summary.total_timer_s > 0 else 0.0

        return {
            "ok": True,
            "activity_mode": mode,
            "fit_path": fit_path,
            "fit_filename": os.path.basename(fit_path),
            "uploaded": uploaded,
            "message": upload_msg,
            "samples": len(sample_list),
            "laps": (
                len(summary.laps)
                if getattr(summary, "laps", None)
                else 1
            ),
            "rider_profile": self.compute_rider_power_profile(force_refresh=(mode == "bike")),
            "summary": {
                "activity_mode": mode,
                "activity_name": act_name,
                "distance_km": round(summary.total_distance_m / 1000.0, 2),
                "timer_s": round(summary.total_timer_s, 1),
                "avg_speed_kmh": round(avg_spd, 1),
                "max_speed_kmh": round(max(spds), 1) if spds else 0.0,
                "avg_power_w": int(round(sum(pwrs) / len(pwrs))) if pwrs else 0,
                "max_power_w": max(pwrs) if pwrs else 0,
                "np_watts": compute_normalized_power(pwrs) or 0,
                "avg_hr_bpm": int(round(sum(hrs) / len(hrs))) if hrs else None,
                "max_hr_bpm": max(hrs) if hrs else None,
                "avg_cadence_rpm": int(round(sum(cads) / len(cads))) if cads else 0,
                "ascent_m": round(summary.total_ascent_m, 0),
                "descent_m": round(summary.total_descent_m, 0),
                "calories_kcal": int(summary.total_calories_kcal),
                "work_kj": round(summary.total_work_joules / 1000.0, 1),
                "total_steps": int(getattr(summary, "total_steps", 0)),
            },
        }

    def adjust_resistance_offset(self, delta: int, reset: bool = False) -> Dict[str, Any]:
        with self.lock:
            if reset:
                self.manual_offset = 0
            else:
                self.manual_offset = max(-31, min(31, self.manual_offset + int(delta)))
            if self.activity_mode == "bike":
                self._recompute_target_resistance(force_ble=True)
            self.last_event = f"Resistance offset: {self.manual_offset:+d} (Target Lvl {self.target_level})"
            return {"ok": True, "manual_offset": self.manual_offset, "target_level": self.target_level}

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        prev_row_auto = False
        new_row_auto = False
        with self.lock:
            prev_row_auto = bool(self.settings.get("row_auto_resistance", False))
            for k in (
                "weight_kg",
                "bike_weight_kg",
                "height_cm",
                "age",
                "sex",
                "ftp_watts",
                "max_hr_bpm",
                "sport_mode",
                "resistance_mode",
                "difficulty_pct",
                "base_level",
                "grade_sensitivity",
                "min_level",
                "max_level",
                "row_base_level",
                "row_auto_resistance",
                "auto_lap_km",
                "auto_start",
                "auto_pause",
                "auto_pause_delay_s",
                "preferred_bike",
                "preferred_treadmill",
                "preferred_rower",
                "preferred_hr",
            ):
                if k in patch:
                    ok, val = _validate_setting(k, patch[k])
                    if ok:
                        self.settings[k] = val
            new_row_auto = bool(self.settings.get("row_auto_resistance", False))
            self._save_config()
            if self.activity_mode == "bike":
                self._recompute_target_resistance(force_ble=True)
            elif self.activity_mode == "row" and new_row_auto:
                self._recompute_rower_resistance(force_ble=True)
        if self.activity_mode == "row" and new_row_auto and not prev_row_auto:
            self.ble.request_rower_control()
        return {"ok": True, "settings": self.settings}

    def set_bike_submode(self, submode: str) -> Dict[str, Any]:
        if submode not in ("route", "workout"):
            return {"ok": False, "error": "Invalid bike submode"}
        with self.lock:
            if self.ride_state in ("RIDING", "PAUSED"):
                return {"ok": False, "error": "Stop the active workout before switching between Route and Workout"}
            self.bike_submode = submode
            self._workout_step_idx = 0
            self._workout_step_offset_s = 0.0
            self._workout_completed = False
            if submode == "workout":
                self.grade_pct = 0.0
                self.effective_grade_pct = 0.0
                if not self.structured_workout:
                    self.structured_workout = generate_structured_workout(40, "moderate", None, self.settings)
                self._recompute_target_resistance(force_ble=True)
                self.last_event = f"Workout ready: {self.structured_workout.name}"
            else:
                self._recompute_target_resistance(force_ble=True)
                self.last_event = "Switched to Route mode"
        return {
            "ok": True,
            "bike_submode": self.bike_submode,
            "workout": self.structured_workout.to_dict() if self.structured_workout else None,
        }

    def generate_workout(
        self,
        duration_min: int = 40,
        intensity: str = "moderate",
        target_kcal: Optional[int] = None,
        style: str = "classic",
    ) -> Dict[str, Any]:
        with self.lock:
            if self.ride_state in ("RIDING", "PAUSED"):
                return {"ok": False, "error": "Stop the active workout before generating a new routine"}
            wo = generate_structured_workout(duration_min, intensity, target_kcal, self.settings, style=style)
            self.structured_workout = wo
            self.bike_submode = "workout"
            self._workout_step_idx = 0
            self._workout_step_offset_s = 0.0
            self._workout_completed = False
            self.manual_offset = 0
            self.grade_pct = 0.0
            self.effective_grade_pct = 0.0
            self._recompute_target_resistance(force_ble=True)
            self.last_event = f"Generated routine: {wo.name} (~{wo.est_kcal} kcal)"
            return {"ok": True, "workout": wo.to_dict(), "bike_submode": self.bike_submode}

    def skip_workout_step(self) -> Dict[str, Any]:
        with self.lock:
            if (
                self.activity_mode != "bike"
                or self.bike_submode != "workout"
                or not self.structured_workout
                or self.ride_state not in ("RIDING", "PAUSED")
            ):
                return {"ok": False, "error": "No active structured workout"}
            wo = self.structured_workout
            wo_t = self.session_timer_s + self._workout_step_offset_s
            idx, _, _, _ = wo.step_at(wo_t)
            if idx + 1 >= len(wo.steps):
                self._workout_completed = True
                self.last_event = "Workout complete! Cool down or press Stop to save."
                return {"ok": True, "completed": True}
            acc = sum(s.duration_s for s in wo.steps[: idx + 1])
            self._workout_step_offset_s = float(acc) - self.session_timer_s
            self._workout_step_idx = idx + 1
            self._close_lap(trigger=0)
            self._recompute_target_resistance(force_ble=True)
            nxt = wo.steps[idx + 1]
            self.last_event = f"Skipped to: {nxt.name} ({nxt.target_watts}W · Lvl {nxt.target_level})"
            return {"ok": True, "step_idx": idx + 1, "step_name": nxt.name}

    def _recompute_target_resistance(self, force_ble: bool = False) -> None:
        min_lvl = int(self.settings.get("min_level", 1))
        max_lvl = int(self.settings.get("max_level", 32))
        if self.bike_submode == "workout" and self.structured_workout:
            wo_t = self.session_timer_s + self._workout_step_offset_s
            _, st, _, _ = self.structured_workout.step_at(wo_t)
            self.effective_grade_pct = 0.0
            desired_clamped = max(float(min_lvl), min(float(max_lvl), float(st.target_level + self.manual_offset)))
        else:
            diff_scale = float(self.settings.get("difficulty_pct", 100)) / 100.0
            self.effective_grade_pct = max(-15.0, min(20.0, self.grade_pct * diff_scale))
            base_lvl = float(self.settings.get("base_level", 18))
            sens = float(self.settings.get("grade_sensitivity", 1.0))
            grade_for_lvl = self.effective_grade_pct * (0.6 if self.effective_grade_pct < 0 else 1.0)
            desired_lvl = base_lvl + grade_for_lvl * sens + self.manual_offset
            desired_clamped = max(float(min_lvl), min(float(max_lvl), desired_lvl))

        live_ble = (
            self.activity_mode == "bike"
            and not self.simulation_mode
            and self.ble.bike_gatt_ready
            and self.ble.mainloop is not None
        )
        # Compare hysteresis against the level actually active on the bike (prevents
        # stalling 4s on a stale intermediate level after fast crest transitions)
        ref_lvl = (
            self.ble._last_sent_level
            if (live_ble and self.ble._last_sent_level > 0)
            else self.target_level
        )
        need_lvl_change = force_ble or abs(desired_clamped - ref_lvl) >= 0.85
        candidate_lvl = (
            max(min_lvl, min(max_lvl, int(round(desired_clamped))))
            if need_lvl_change
            else ref_lvl
        )

        if self.ride_state == "RIDING" or force_ble:
            if live_ble:
                if self.ble.apply_auto_resistance(
                    self.effective_grade_pct, candidate_lvl, force=force_ble
                ):
                    self.target_level = candidate_lvl
            elif need_lvl_change:
                self.target_level = candidate_lvl
        elif need_lvl_change:
            self.target_level = candidate_lvl

    def _tick_walk_mode(self, now: float, dt: float, sim_phase: float) -> None:
        weight_kg = float(self.settings.get("weight_kg", 85.0))
        height_cm = float(self.settings.get("height_cm", 188.0))
        is_run = self.walk_sport == "running"

        if self.simulation_mode:
            if self.ride_state == "RIDING":
                self.speed_kmh = self.walk_target_speed_kmh
                incline = self.walk_target_incline_pct
                self.walk_cadence_spm = estimate_walk_cadence_spm(self.speed_kmh, height_cm, is_run)
                self.power_watts = estimate_treadmill_watts(self.speed_kmh, incline, weight_kg)
                target_hr = 95 + self.speed_kmh * 8.0 + max(0.0, incline) * 3.0 + 3.0 * math.sin(sim_phase * 0.3)
                prev_hr = self.hr_bpm if self.hr_bpm is not None else 95
                self.hr_bpm = int(round(prev_hr + (target_hr - prev_hr) * 0.06))
            else:
                self.speed_kmh = 0.0
                self.walk_cadence_spm = 0
                self.power_watts = 0
                if self.hr_bpm is None:
                    self.hr_bpm = 70
        else:
            fresh = (now - self.walk_tel.last_packet_ts) < 4.0
            incline = self.walk_tel.incline_pct if (fresh and self.walk_tel.incline_pct is not None) else self.walk_target_incline_pct
            if fresh:
                self.speed_kmh = float(self.walk_tel.inst_speed_kmh)
                if self.walk_tel.incline_pct is not None:
                    self.walk_target_incline_pct = self.walk_tel.incline_pct
            else:
                self.speed_kmh = 0.0
            self.walk_cadence_spm = estimate_walk_cadence_spm(self.speed_kmh, height_cm, is_run)
            self.power_watts = (
                int(self.walk_tel.native_power_watts)
                if (fresh and self.walk_tel.native_power_watts is not None)
                else estimate_treadmill_watts(self.speed_kmh, incline, weight_kg)
            )
            if (now - self.hr_last_ts) > 10.0:
                self.hr_bpm = self.walk_tel.treadmill_hr_bpm if fresh else None

        self.grade_pct = self.walk_target_incline_pct
        self.cadence_rpm = self.walk_cadence_spm
        self._power_ticks.append((now, self.power_watts))
        self._handle_auto_start_pause(
            now,
            is_active=(self.speed_kmh >= 0.4),
            is_idle=(self.speed_kmh < 0.2),
        )

        if self.ride_state == "RIDING":
            v_mps = self.speed_kmh / 3.6
            ds_int = v_mps * dt
            self.session_elapsed_s = now - self.session_start_ts
            self.session_timer_s += dt
            new_dist = self._walk_dist_tracker.update(
                self.session_distance_m,
                ds_int,
                None if self.simulation_mode else self.walk_tel.native_distance_m,
                now,
                is_moving=(self.speed_kmh >= 0.3),
            )
            ds = max(0.0, new_dist - self.session_distance_m)
            self.session_distance_m = new_dist
            self.session_work_j += self.power_watts * dt
            if self.walk_target_incline_pct > 0:
                self.session_ascent_m += ds * (self.walk_target_incline_pct / 100.0)
            self.walk_steps_total = self._walk_steps_tracker.update(
                self.walk_steps_total,
                (self.walk_cadence_spm / 60.0) * dt,
                None if self.simulation_mode else self.walk_tel.native_steps,
                now,
                is_moving=(self.speed_kmh >= 0.3),
            )
            self.session_calories_kcal += (
                estimate_walk_kcal_per_s(
                    self.speed_kmh,
                    self.walk_target_incline_pct,
                    weight_kg,
                    self.hr_bpm,
                    height_cm,
                    running=is_run,
                    age=int(self.settings.get("age", 32)),
                    sex=str(self.settings.get("sex", "male")),
                )
                * dt
            )
            rec_sec = int(self.session_timer_s)
            if rec_sec > self._last_record_sec:
                self._last_record_sec = rec_sec
                self._record_1hz_power_analytics(self.power_watts)
                self._push_chart_point(now)
                self.walk_samples.append(
                    WalkRecordSample(
                        unix_timestamp=now,
                        elapsed_s=self.session_timer_s,
                        speed_kmh=self.speed_kmh,
                        distance_m=self.session_distance_m,
                        incline_pct=self.walk_target_incline_pct,
                        altitude_m=80.0 + self.session_ascent_m,
                        heart_rate_bpm=self.hr_bpm,
                        cadence_spm=self.walk_cadence_spm if self.walk_cadence_spm > 0 else None,
                        power_watts=self.power_watts,
                        calories_kcal=int(round(self.session_calories_kcal)),
                        steps_total=int(round(self.walk_steps_total)),
                    )
                )
                if (now - self._last_checkpoint_ts) >= CHECKPOINT_INTERVAL_S and len(self.walk_samples) >= 5:
                    self._last_checkpoint_ts = now
                    self._write_checkpoint_fit()
        elif self.ride_state == "PAUSED":
            self.speed_kmh = 0.0
            self.session_elapsed_s = now - self.session_start_ts

    def _tick_row_mode(self, now: float, dt: float, sim_phase: float) -> None:
        weight_kg = float(self.settings.get("weight_kg", 85.0))
        height_cm = float(self.settings.get("height_cm", 188.0))

        if self.simulation_mode:
            if self.ride_state == "RIDING":
                if self.row_submode == "workout" and self.row_structured_workout:
                    wo_t = self.session_timer_s + self._row_wo_step_offset_s
                    _, st_sim, _, _ = self.row_structured_workout.step_at(wo_t)
                    self.row_spm = max(12, int(round(st_sim.target_cadence_rpm + math.sin(sim_phase * 0.4))))
                    self.power_watts = max(25, int(round(st_sim.target_watts + 4.0 * math.sin(sim_phase * 0.5))))
                    self.row_level = max(1, min(self.row_max_level, st_sim.target_level + self.row_manual_offset))
                else:
                    self.row_spm = int(round(24 + 2.0 * math.sin(sim_phase * 0.45)))
                    self.power_watts = estimate_rowing_power_watts(None, float(self.row_spm), self.row_level, self.row_max_level)
                v_mps = (self.power_watts / 2.80) ** (1.0 / 3.0) if self.power_watts > 1 else 0.0
                self.row_split_500m_s = (500.0 / v_mps) if v_mps > 0.2 else None
                self.speed_kmh = v_mps * 3.6
                target_hr = 115 + self.power_watts * 0.28 + 3.0 * math.cos(sim_phase * 0.35)
                prev_hr = self.hr_bpm if self.hr_bpm is not None else 110
                self.hr_bpm = int(round(prev_hr + (target_hr - prev_hr) * 0.06))
            else:
                self.row_spm = 0
                self.power_watts = 0
                self.row_split_500m_s = None
                self.speed_kmh = 0.0
                if self.hr_bpm is None:
                    self.hr_bpm = 70
        else:
            fresh = (now - self.row_tel.last_packet_ts) < 4.0
            if fresh:
                self.row_spm = int(round(self.row_tel.stroke_rate_spm))
                if self.row_tel.native_level is not None:
                    self.row_level = max(1, min(self.row_max_level, int(self.row_tel.native_level)))
                self.row_split_500m_s = self.row_tel.inst_pace_500m_s
                self.power_watts = (
                    int(self.row_tel.inst_power_watts)
                    if self.row_tel.inst_power_watts is not None
                    else estimate_rowing_power_watts(self.row_split_500m_s, float(self.row_spm), self.row_level, self.row_max_level)
                )
                if self.row_split_500m_s and self.row_split_500m_s > 0:
                    self.speed_kmh = (500.0 / self.row_split_500m_s) * 3.6
                elif self.power_watts > 1:
                    v_mps = (self.power_watts / 2.80) ** (1.0 / 3.0)
                    self.row_split_500m_s = 500.0 / v_mps
                    self.speed_kmh = v_mps * 3.6
                else:
                    self.speed_kmh = 0.0
            else:
                self.row_spm = 0
                self.power_watts = 0
                self.row_split_500m_s = None
                self.speed_kmh = 0.0
            if (now - self.hr_last_ts) > 10.0:
                self.hr_bpm = self.row_tel.rower_hr_bpm if fresh else None

        self.cadence_rpm = self.row_spm
        self.target_level = self.row_level
        self._power_ticks.append((now, self.power_watts))
        self._handle_auto_start_pause(
            now,
            is_active=(self.row_spm >= 4),
            is_idle=(self.row_spm < 2 and self.power_watts < 5),
        )

        if self.ride_state == "RIDING":
            v_mps = self.speed_kmh / 3.6
            ds_int = v_mps * dt
            self.session_elapsed_s = now - self.session_start_ts
            self.session_timer_s += dt
            self.session_distance_m = self._row_dist_tracker.update(
                self.session_distance_m,
                ds_int,
                None if self.simulation_mode else self.row_tel.native_distance_m,
                now,
                is_moving=(self.row_spm >= 4 or self.speed_kmh >= 0.5),
            )
            self.session_work_j += self.power_watts * dt
            self.row_strokes_total = self._row_strokes_tracker.update(
                self.row_strokes_total,
                (self.row_spm / 60.0) * dt,
                None if self.simulation_mode else self.row_tel.native_strokes,
                now,
                is_moving=(self.row_spm >= 4),
            )
            if self.row_split_500m_s and 50.0 <= self.row_split_500m_s <= 400.0:
                if self.row_best_split_500m_s is None or self.row_split_500m_s < self.row_best_split_500m_s:
                    self.row_best_split_500m_s = self.row_split_500m_s
            if self.row_submode == "workout" and self.row_structured_workout:
                wo = self.row_structured_workout
                wo_t = self.session_timer_s + self._row_wo_step_offset_s
                s_idx, st_cur, _, _ = wo.step_at(wo_t)
                if s_idx > self._row_wo_step_idx:
                    self._row_wo_step_idx = s_idx
                    self._close_walk_lap(trigger=2)
                    self._recompute_rower_resistance(force_ble=True)
                    self.last_event = f"Next row block: {st_cur.name} ({st_cur.target_watts}W · {st_cur.target_cadence_rpm} spm · Lvl {st_cur.target_level})"
                if wo_t >= wo.duration_s and not self._row_wo_completed:
                    self._row_wo_completed = True
                    self._close_walk_lap(trigger=2)
                    self.last_event = "Rowing workout complete! Cool down or press Stop to save."
            self.session_calories_kcal += (
                estimate_rowing_kcal_per_s(
                    self.power_watts,
                    float(self.row_spm),
                    weight_kg,
                    self.hr_bpm,
                    height_cm,
                    age=int(self.settings.get("age", 32)),
                    sex=str(self.settings.get("sex", "male")),
                )
                * dt
            )
            rec_sec = int(self.session_timer_s)
            if rec_sec > self._last_record_sec:
                self._last_record_sec = rec_sec
                self._record_1hz_power_analytics(self.power_watts)
                self._push_chart_point(now)
                self.walk_samples.append(
                    WalkRecordSample(
                        unix_timestamp=now,
                        elapsed_s=self.session_timer_s,
                        speed_kmh=self.speed_kmh,
                        distance_m=self.session_distance_m,
                        altitude_m=80.0,
                        heart_rate_bpm=self.hr_bpm,
                        cadence_spm=self.row_spm if self.row_spm > 0 else None,
                        power_watts=self.power_watts,
                        resistance_level=self.row_level,
                        calories_kcal=int(round(self.session_calories_kcal)),
                        steps_total=int(round(self.row_strokes_total)),
                    )
                )
                if (now - self._last_checkpoint_ts) >= CHECKPOINT_INTERVAL_S and len(self.walk_samples) >= 5:
                    self._last_checkpoint_ts = now
                    self._write_checkpoint_fit()
        elif self.ride_state == "PAUSED":
            self.speed_kmh = 0.0
            self.session_elapsed_s = now - self.session_start_ts

    def _physics_loop(self) -> None:
        tick = 0.2
        dt = tick
        sim_phase = 0.0
        last_t = time.monotonic()
        while self._running:
            t0 = time.monotonic()
            dt = max(0.05, min(0.5, t0 - last_t))  # real elapsed time (no timer drift)
            last_t = t0
            skip_bike = False
            try:
              with self.lock:
                now = time.time()
                sim_phase += dt

                if self.activity_mode in ("walk", "row"):
                    if self.activity_mode == "walk":
                        self._tick_walk_mode(now, dt, sim_phase)
                    else:
                        self._tick_row_mode(now, dt, sim_phase)
                    payload = self.get_telemetry_snapshot()
                    skip_bike = True

                if not skip_bike:
                    # 1. Read telemetry (Simulation vs Real BLE)
                    if self.simulation_mode:
                        if self.ride_state == "RIDING":
                            if self.bike_submode == "workout" and self.structured_workout:
                                wo_t = self.session_timer_s + self._workout_step_offset_s
                                _, st_sim, _, _ = self.structured_workout.step_at(wo_t)
                                self.power_watts = int(
                                    max(40, min(500, st_sim.target_watts + 6.0 * math.sin(sim_phase * 0.6)))
                                )
                                self.cadence_rpm = int(
                                    max(60, min(110, st_sim.target_cadence_rpm + 2.0 * math.cos(sim_phase * 0.7)))
                                )
                            else:
                                climb_boost = max(0.0, self.grade_pct) * 9.0
                                self.power_watts = int(
                                    max(85, min(360, 195 + climb_boost + 14.0 * math.sin(sim_phase * 0.4)))
                                )
                                self.cadence_rpm = int(
                                    max(62, min(102, 86 - max(0.0, self.grade_pct) * 1.6 + 3.0 * math.cos(sim_phase * 0.7)))
                                )
                            target_hr = 128 + (self.power_watts - 140) * 0.24
                            prev_hr = self.hr_bpm if self.hr_bpm is not None else 120
                            self.hr_bpm = int(round(prev_hr + (target_hr - prev_hr) * 0.06))
                        else:
                            self.power_watts = 0
                            self.cadence_rpm = 0
                            if self.hr_bpm is None:
                                self.hr_bpm = 72
                    else:
                        # Live BLE Bike
                        fresh_bike = (now - self.bike_tel.last_packet_ts) < 4.0
                        if fresh_bike:
                            self.cadence_rpm = int(round(self.bike_tel.cadence_rpm))
                            native_p = self.bike_tel.power_watts
                            if native_p is not None and native_p > 0:
                                self.power_watts = int(native_p)
                                self._last_native_power_w = self.power_watts
                                self._last_native_power_ts = now
                            elif native_p is not None and self.cadence_rpm < 15:
                                self.power_watts = 0
                            elif (
                                native_p is not None
                                and self._last_native_power_w > 0
                                and (now - self._last_native_power_ts) <= 2.0
                            ):
                                # Hold last valid native power across brief 0W BLE dropouts while pedaling
                                self.power_watts = self._last_native_power_w
                            elif self.cadence_rpm > 0:
                                # Calibrated Domyos Bike 900 1..32 curve (fallback when native power unavailable)
                                lvl = self.bike_tel.resistance_level or self.target_level
                                max_lvl = max(15.0, float(self.settings.get("max_level", 32)))
                                lvl_frac = max(0.0, min(1.2, lvl / max_lvl))
                                rpm_ratio = self.cadence_rpm / 80.0
                                base_w = 35.0 + 170.0 * lvl_frac + 420.0 * (lvl_frac ** 2)
                                self.power_watts = int(round(base_w * (rpm_ratio ** 1.2)))
                            else:
                                self.power_watts = 0
                        else:
                            self.power_watts = 0
                            self.cadence_rpm = 0

                        # Stale HR check (M9: expire stale watch HR after 10s even if BlueZ stays connected)
                        if (now - self.hr_last_ts) > 10.0:
                            self.hr_bpm = self.bike_tel.bike_hr_bpm if fresh_bike else None

                    # 2. Auto-resistance & hands-free auto-start / auto-pause
                    self._power_ticks.append((now, self.power_watts))
                    self._handle_auto_start_pause(
                        now,
                        is_active=(self.cadence_rpm >= 15 or self.power_watts >= 20),
                        is_idle=(self.cadence_rpm < 5 and self.power_watts < 10 and self.speed_kmh < 2.0),
                    )
                    self._recompute_target_resistance(force_ble=False)

                    # 3. Advance position along route when RIDING
                    if self.ride_state == "RIDING":
                        total_mass = float(self.settings.get("weight_kg", 85.0)) + float(
                            self.settings.get("bike_weight_kg", 8.5)
                        )
                        cur_v = self.speed_kmh / 3.6
                        if (
                            self.power_watts == 0
                            and not self.simulation_mode
                            and self.bike_tel.inst_speed_kmh > 0.5
                            and self.cadence_rpm > 0
                        ):
                            # Rare fallback for speed-only BLE bikes without power or resistance
                            target_v = self.bike_tel.inst_speed_kmh / 3.6
                            tau = 3.5 if target_v > cur_v else 5.0
                            v_mps = cur_v + (target_v - cur_v) * (1.0 - math.exp(-dt / tau))
                        else:
                            # True Newtonian F = m_eff * a integration (energy-conserving inertia & coasting)
                            v_mps = step_cycling_speed_mps(
                                cur_v,
                                float(self.power_watts),
                                self.grade_pct,
                                dt,
                                total_mass_kg=total_mass,
                            )

                        self.speed_kmh = v_mps * 3.6
                        ds = v_mps * dt
                        self.session_elapsed_s = now - self.session_start_ts
                        self.session_timer_s += dt
                        self.session_distance_m += ds
                        self.session_work_j += self.power_watts * dt
                        self.session_calories_kcal += (
                            compute_cycling_kcal_per_s(
                                float(self.power_watts),
                                self.hr_bpm,
                                weight_kg=float(self.settings.get("weight_kg", 85.0)),
                                height_cm=float(self.settings.get("height_cm", 188.0)),
                                age=int(self.settings.get("age", 32)),
                                sex=str(self.settings.get("sex", "male")),
                            )
                            * dt
                        )

                        # Structured workout progression & automatic block laps vs route GPS tracking
                        if self.bike_submode == "workout" and self.structured_workout:
                            wo = self.structured_workout
                            wo_t = self.session_timer_s + self._workout_step_offset_s
                            s_idx, st_cur, _, _ = wo.step_at(wo_t)
                            if s_idx > self._workout_step_idx:
                                self._workout_step_idx = s_idx
                                self._close_lap(trigger=2)
                                self._recompute_target_resistance(force_ble=True)
                                self.last_event = f"Next block: {st_cur.name} ({st_cur.target_watts}W · Lvl {st_cur.target_level})"
                            if wo_t >= wo.duration_s and not self._workout_completed:
                                self._workout_completed = True
                                self._close_lap(trigger=2)
                                self.last_event = "Structured workout complete! Cool down or press Stop to save."
                            self.grade_pct = 0.0
                        elif self.route and self.route.total_distance_m > 1.0:
                            tot_d = self.route.total_distance_m
                            p0, p1 = self.route.points[0], self.route.points[-1]
                            is_loop = haversine_m(p0.lat, p0.lon, p1.lat, p1.lon) <= 250.0
                            if not self._route_reversed:
                                self.route_dist_m += ds
                                if self.route_dist_m >= tot_d:
                                    overflow = self.route_dist_m - tot_d
                                    if is_loop:
                                        self.route_dist_m = overflow % tot_d
                                        self.last_event = "Completed route loop — continuing!"
                                    else:
                                        self._route_reversed = True
                                        self.route_dist_m = max(0.0, tot_d - overflow)
                                        self.last_event = "Reached destination — turning around (out & back)!"
                            else:
                                self.route_dist_m -= ds
                                if self.route_dist_m <= 0.0:
                                    overflow = -self.route_dist_m
                                    self._route_reversed = False
                                    self.route_dist_m = min(tot_d, overflow)
                                    self.last_event = "Back at start — continuing!"

                            lat, lon, elev, brg, grd = self.route.sample_at_distance(self.route_dist_m)
                            if self._route_reversed:
                                brg = (brg + 180.0) % 360.0
                                grd = -grd
                            self.lat, self.lon, self.elev_m, self.bearing_deg, self.grade_pct = (
                                lat, lon, elev, brg, grd
                            )
                        de = self.elev_m - self._last_elev_m
                        if self.bike_submode != "workout" and abs(de) < 50.0:  # ignore wrap-around jump
                            if de > 0:
                                self.session_ascent_m += de
                            else:
                                self.session_descent_m += -de
                        self._last_elev_m = self.elev_m

                        # Auto-lap check
                        if self.session_distance_m >= self._next_auto_lap_m:
                            self._close_lap(trigger=2)  # distance lap
                            auto_km = float(self.settings.get("auto_lap_km", 5.0))
                            self._next_auto_lap_m += max(0.5, auto_km) * 1000.0

                        # Record 1 Hz FIT sample
                        rec_sec = int(self.session_timer_s)
                        if rec_sec > self._last_record_sec:
                            self._last_record_sec = rec_sec
                            self._record_1hz_power_analytics(self.power_watts)
                            self._push_chart_point(now)
                            self.samples.append(
                                CyclingRecordSample(
                                    unix_timestamp=now,
                                    elapsed_s=self.session_timer_s,
                                    speed_kmh=self.speed_kmh,
                                    distance_m=self.session_distance_m,
                                    latitude_deg=None if self.bike_submode == "workout" else self.lat,
                                    longitude_deg=None if self.bike_submode == "workout" else self.lon,
                                    altitude_m=80.0 if self.bike_submode == "workout" else self.elev_m,
                                    grade_pct=0.0 if self.bike_submode == "workout" else self.grade_pct,
                                    heart_rate_bpm=self.hr_bpm,
                                    cadence_rpm=self.cadence_rpm if (self.bike_connected or self.simulation_mode) else None,
                                    power_watts=self.power_watts,
                                    resistance_level=self.bike_tel.resistance_level or self.target_level,
                                    calories_kcal=int(round(self.session_calories_kcal)),
                                )
                            )
                            if (now - self._last_checkpoint_ts) >= CHECKPOINT_INTERVAL_S and len(self.samples) >= 5:
                                self._last_checkpoint_ts = now
                                self._write_checkpoint_fit()
                    elif self.ride_state == "PAUSED":
                        self.speed_kmh = 0.0
                        self.session_elapsed_s = now - self.session_start_ts
                    else:
                        self.speed_kmh = 0.0

                    payload = self.get_telemetry_snapshot()

              self._broadcast_sse(payload)
            except Exception:
                traceback.print_exc()  # never let one bad tick kill the physics thread
            sleep_s = tick - (time.monotonic() - t0)
            if sleep_s > 0.01:
                time.sleep(sleep_s)

    def get_telemetry_snapshot(self) -> Dict[str, Any]:
        now = time.time()
        avg_row_split = None
        if self.activity_mode == "row" and self.session_distance_m > 5.0 and self.session_timer_s > 1.0:
            avg_spd = self.session_distance_m / self.session_timer_s
            avg_row_split = round(500.0 / avg_spd, 1) if avg_spd > 0.1 else None
        dist_per_stroke = (
            round(self.session_distance_m / self.row_strokes_total, 2)
            if self.row_strokes_total >= 1.0
            else 0.0
        )
        pwr_3s = self._compute_smoothed_power(now, 3.0)
        pwr_10s = self._compute_smoothed_power(now, 10.0)
        avg_pwr_w, np_watts, if_val, tss_val = self._compute_live_np_if_tss()
        weight_kg = max(30.0, float(self.settings.get("weight_kg", 85.0)))
        w_per_kg = round(pwr_3s / weight_kg, 2) if pwr_3s > 0 else 0.0
        unsynced_count = sum(
            1 for v in self._sync_manifest.values() if isinstance(v, dict) and not v.get("synced")
        )
        wo_info = None
        if self.bike_submode == "workout" and self.structured_workout:
            wo = self.structured_workout
            wo_t = self.session_timer_s + self._workout_step_offset_s
            s_idx, st_cur, st_el, st_rem = wo.step_at(wo_t)
            nxt = wo.steps[s_idx + 1] if (s_idx + 1) < len(wo.steps) else None
            wo_info = {
                "name": wo.name,
                "intensity": wo.intensity,
                "duration_s": wo.duration_s,
                "elapsed_s": round(min(float(wo.duration_s), wo_t), 1),
                "remaining_s": round(max(0.0, float(wo.duration_s) - wo_t), 1),
                "completed": self._workout_completed,
                "target_kcal": wo.target_kcal,
                "est_kcal": wo.est_kcal,
                "step_idx": s_idx,
                "step_count": len(wo.steps),
                "step_name": st_cur.name,
                "step_kind": st_cur.kind,
                "step_duration_s": st_cur.duration_s,
                "step_elapsed_s": round(st_el, 1),
                "step_remaining_s": round(st_rem, 1),
                "target_watts": st_cur.target_watts,
                "target_pct_ftp": round(st_cur.target_pct_ftp, 3),
                "target_cadence_rpm": st_cur.target_cadence_rpm,
                "target_level": max(int(self.settings.get("min_level", 1)), min(int(self.settings.get("max_level", 32)), st_cur.target_level + self.manual_offset)),
                "next_name": nxt.name if nxt else "Finish",
                "next_watts": nxt.target_watts if nxt else 0,
                "next_duration_s": nxt.duration_s if nxt else 0,
            }
        row_wo_info = None
        if self.row_submode == "workout" and self.row_structured_workout:
            rwo = self.row_structured_workout
            rwo_t = self.session_timer_s + self._row_wo_step_offset_s
            rs_idx, rst_cur, rst_el, rst_rem = rwo.step_at(rwo_t)
            rnxt = rwo.steps[rs_idx + 1] if (rs_idx + 1) < len(rwo.steps) else None
            row_wo_info = {
                "name": rwo.name,
                "intensity": rwo.intensity,
                "duration_s": rwo.duration_s,
                "elapsed_s": round(min(float(rwo.duration_s), rwo_t), 1),
                "remaining_s": round(max(0.0, float(rwo.duration_s) - rwo_t), 1),
                "completed": self._row_wo_completed,
                "target_kcal": rwo.target_kcal,
                "est_kcal": rwo.est_kcal,
                "step_idx": rs_idx,
                "step_count": len(rwo.steps),
                "step_name": rst_cur.name,
                "step_kind": rst_cur.kind,
                "step_duration_s": rst_cur.duration_s,
                "step_elapsed_s": round(rst_el, 1),
                "step_remaining_s": round(rst_rem, 1),
                "target_watts": rst_cur.target_watts,
                "target_pct_ftp": round(rst_cur.target_pct_ftp, 3),
                "target_cadence_rpm": rst_cur.target_cadence_rpm,
                "target_split_500m_s": round(rst_cur.target_split_500m_s or _row_watts_to_split_500m(rst_cur.target_watts), 1),
                "target_level": max(1, min(self.row_max_level, rst_cur.target_level + self.row_manual_offset)),
                "next_name": rnxt.name if rnxt else "Finish",
                "next_watts": rnxt.target_watts if rnxt else 0,
                "next_duration_s": rnxt.duration_s if rnxt else 0,
            }
        return {
            "activity_mode": self.activity_mode,
            "bike_submode": self.bike_submode,
            "workout_state": wo_info,
            "row_submode": self.row_submode,
            "row_workout_state": row_wo_info,
            "row_auto_resistance": bool(self.settings.get("row_auto_resistance", False)),
            "row_manual_offset": int(self.row_manual_offset),
            "row_target_level": int(self.row_target_level),
            "ride_state": self.ride_state,
            "auto_paused": self.auto_paused,
            "wake_lock_inhibited": self._screen_inhibitor.is_inhibited,
            "simulation_mode": self.simulation_mode,
            "debug_mode": self.debug_mode,
            "lat": round(self.lat, 6),
            "lon": round(self.lon, 6),
            "elev_m": round(self.elev_m, 1),
            "bearing_deg": round(self.bearing_deg, 1),
            "grade_pct": round(self.grade_pct, 2),
            "effective_grade_pct": round(self.effective_grade_pct, 2),
            "route_dist_m": round(self.route_dist_m, 1),
            "route_total_m": round(self.route.total_distance_m, 1) if self.route else 0.0,
            "speed_kmh": round(self.speed_kmh, 1),
            "power_watts": int(self.power_watts),
            "power_3s_w": int(pwr_3s),
            "power_10s_w": int(pwr_10s),
            "avg_power_w": int(avg_pwr_w),
            "np_watts": np_watts,
            "intensity_factor": if_val,
            "tss": tss_val,
            "w_per_kg": w_per_kg,
            "cadence_rpm": int(self.cadence_rpm),
            "hr_bpm": self.hr_bpm,
            "hr_battery_pct": self.hr_battery_pct,
            "target_level": int(self.target_level),
            "bike_level": self.bike_tel.resistance_level or int(self.target_level),
            "manual_offset": int(self.manual_offset),
            "timer_s": round(self.session_timer_s, 1),
            "elapsed_s": round(self.session_elapsed_s, 1),
            "distance_m": round(self.session_distance_m, 1),
            "ascent_m": round(self.session_ascent_m, 1),
            "descent_m": round(self.session_descent_m, 1),
            "calories_kcal": int(round(self.session_calories_kcal)),
            "work_kj": round(self.session_work_j / 1000.0, 1),
            "laps": len(self.laps),
            # Walk metrics
            "walk_sport": self.walk_sport,
            "walk_target_speed_kmh": round(self.walk_target_speed_kmh, 1),
            "walk_target_incline_pct": round(self.walk_target_incline_pct, 1),
            "walk_steps": int(round(self.walk_steps_total)),
            "walk_cadence_spm": int(self.walk_cadence_spm),
            "native_walk_dist_active": self._walk_dist_tracker.active,
            "native_walk_steps_active": self._walk_steps_tracker.active,
            # Row metrics (read-only resistance reported directly by the rower)
            "row_level": int(self.row_level) if self.simulation_mode else self.row_tel.native_level,
            "row_max_level": int(self.row_max_level),
            "row_spm": int(self.row_spm),
            "row_strokes": int(round(self.row_strokes_total)),
            "row_split_500m_s": round(self.row_split_500m_s, 1) if self.row_split_500m_s else None,
            "row_avg_split_500m_s": avg_row_split,
            "row_best_split_500m_s": round(self.row_best_split_500m_s, 1) if self.row_best_split_500m_s else None,
            "row_dist_per_stroke_m": dist_per_stroke,
            "native_row_dist_active": self._row_dist_tracker.active,
            "native_row_strokes_active": self._row_strokes_tracker.active,
            "unsynced_count": unsynced_count,
            "bike_connected": self.bike_connected or self.simulation_mode,
            "bike_name": self.bike_name,
            "bike_status": self.bike_status,
            "hr_connected": self.hr_connected or self.simulation_mode,
            "hr_name": self.hr_name,
            "hr_status": self.hr_status,
            "garmin_authenticated": self.garmin.is_authenticated,
            "garmin_status": self.garmin_status,
            "garmin_info": {
                "authenticated": self.garmin.is_authenticated,
                "email": (self.garmin.oauth1 or {}).get("user_email", "") if self.garmin.is_authenticated else "",
                "device_name": self.garmin.device_profile.display_name,
                "product_id": self.garmin.device_profile.product_id,
                "software_version": f"{self.garmin.device_profile.software_version // 100}.{self.garmin.device_profile.software_version % 100:02d}",
                "part_number": self.garmin.device_profile.part_number,
            },
            "last_fit_filename": os.path.basename(self.last_fit_path) if self.last_fit_path else None,
            "last_event": self.last_event,
        }

    def subscribe_sse(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=4)
        with self.lock:
            self._sse_clients.append(q)
        return q

    def unsubscribe_sse(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self._sse_clients:
                self._sse_clients.remove(q)

    def _broadcast_sse(self, payload: Dict[str, Any]) -> None:
        msg = f"data: {json.dumps(payload)}\n\n".encode("utf-8")
        with self.lock:
            clients = list(self._sse_clients)
        for q in clients:
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Local HTTP + SSE Server
# ---------------------------------------------------------------------------
def make_handler(controller: RideController):
    class RouteRideHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            return  # keep terminal clean

        def _send_json(self, data: Any, status: int = 200) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _check_local_origin(self, require_json: bool = False) -> bool:
            # M6: Block DNS rebinding & cross-site CSRF from other browser tabs
            host = (self.headers.get("Host") or "").split(":")[0].lower()
            if host not in ("127.0.0.1", "localhost", ""):
                self._send_json({"ok": False, "error": "Forbidden host"}, status=403)
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                p = urllib.parse.urlparse(origin)
                if p.scheme != "http" or (p.hostname or "").lower() not in ("127.0.0.1", "localhost"):
                    self._send_json({"ok": False, "error": "Forbidden origin"}, status=403)
                    return False
            if require_json:
                ctype = (self.headers.get("Content-Type") or "").lower()
                if "application/json" not in ctype:
                    self._send_json({"ok": False, "error": "Content-Type must be application/json"}, status=415)
                    return False
            return True

        def do_GET(self) -> None:
            if not self._check_local_origin(require_json=False):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                try:
                    with open(UI_HTML_PATH, "rb") as f:
                        content = f.read()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=500)
                return

            if path == "/api/state":
                rider_prof = controller.compute_rider_power_profile()
                with controller.lock:
                    resp = {
                        "debug_mode": controller.debug_mode,
                        "telemetry": controller.get_telemetry_snapshot(),
                        "route": controller.route.to_client_dict() if controller.route else None,
                        "bike_submode": controller.bike_submode,
                        "workout": controller.structured_workout.to_dict() if controller.structured_workout else None,
                        "row_submode": controller.row_submode,
                        "row_workout": controller.row_structured_workout.to_dict() if controller.row_structured_workout else None,
                        "settings": controller.settings,
                        "chart_history": list(controller._chart_history),
                        "rider_profile": rider_prof,
                    }
                self._send_json(resp)
                return

            if path == "/api/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = controller.subscribe_sse()
                try:
                    # Send immediate snapshot
                    with controller.lock:
                        init_msg = f"data: {json.dumps(controller.get_telemetry_snapshot())}\n\n".encode("utf-8")
                    self.wfile.write(init_msg)
                    self.wfile.flush()
                    while controller._running:
                        try:
                            chunk = q.get(timeout=1.5)
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except Exception:
                    pass
                finally:
                    controller.unsubscribe_sse(q)
                return

            if path == "/api/ble/devices":
                self._send_json(controller.ble.list_devices())
                return

            if path == "/api/geocode":
                q_str = (qs.get("q") or [""])[0].strip()
                if not q_str:
                    self._send_json({"results": []})
                    return
                try:
                    self._send_json({"results": geocode_nominatim(q_str)})
                except Exception as exc:
                    self._send_json({"error": str(exc), "results": []}, status=502)
                return

            if path == "/api/routes":
                os.makedirs(ROUTES_DIR, exist_ok=True)
                items = []
                for fn in sorted(os.listdir(ROUTES_DIR)):
                    fp = os.path.join(ROUTES_DIR, fn)
                    if fn.endswith(".json"):
                        try:
                            with open(fp, "r", encoding="utf-8") as f:
                                meta = json.load(f)
                            items.append(
                                {
                                    "filename": fn,
                                    "name": meta.get("name", fn),
                                    "distance_km": round(meta.get("total_distance_m", 0) / 1000.0, 2),
                                    "ascent_m": round(meta.get("total_ascent_m", 0), 0),
                                }
                            )
                        except Exception:
                            pass
                    elif fn.lower().endswith(".gpx"):
                        items.append(
                            {
                                "filename": fn,
                                "name": os.path.splitext(fn)[0] + " (GPX)",
                                "distance_km": "GPX",
                                "ascent_m": "-",
                            }
                        )
                self._send_json({"routes": items})
                return

            if path == "/api/activities":
                self._send_json(controller.list_local_activities())
                return

            if path == "/api/activities/download":
                fn = os.path.basename((qs.get("file") or [""])[0].strip())
                fp = os.path.join(ACTIVITIES_DIR, fn)
                if not fn or fn.startswith(".") or not fn.lower().endswith(".fit") or not os.path.isfile(fp):
                    self._send_json({"ok": False, "error": "FIT file not found"}, status=404)
                    return
                try:
                    with open(fp, "rb") as f:
                        data = f.read()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f'attachment; filename="{fn}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=500)
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:
            if not self._check_local_origin(require_json=True):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, status=400)
                return

            try:
                if path == "/api/route/p2p":
                    wps_raw = body.get("waypoints") or []
                    if len(wps_raw) < 2:
                        self._send_json({"ok": False, "error": "Select at least 2 points (A and B)"}, status=400)
                        return
                    wps = [(float(p[0]), float(p[1])) for p in wps_raw]
                    if body.get("round_trip"):
                        wps = wps + list(reversed(wps[:-1]))
                    profile = str(body.get("profile") or "fastbike")
                    raw = fetch_cycling_route(wps, profile=profile)
                    name = str(body.get("name") or "").strip()
                    model = build_route_model(raw, name=name or "Custom Route", mode="p2p")
                    if not name:
                        model.name = f"Route ({model.total_distance_m/1000:.1f} km)"
                    controller.set_route(model)
                    self._send_json({"ok": True, "route": model.to_client_dict()})
                    return

                if path == "/api/route/distance":
                    lat = float(body["lat"])
                    lon = float(body["lon"])
                    target_km = float(body.get("target_km", 15.0))
                    style = str(body.get("style") or "loop")
                    profile = str(body.get("profile") or "fastbike")
                    seed = body.get("seed")
                    model = generate_route_by_distance(
                        lat, lon, target_km, style=style, seed=seed, profile=profile
                    )
                    controller.set_route(model)
                    self._send_json({"ok": True, "route": model.to_client_dict()})
                    return

                if path == "/api/route/gpx":
                    gpx_text = str(body.get("gpx") or "")
                    if not gpx_text.strip():
                        self._send_json({"ok": False, "error": "Empty GPX content"}, status=400)
                        return
                    raw_fn = os.path.basename(str(body.get("filename") or "imported.gpx"))
                    fallback = os.path.splitext(raw_fn)[0] or "Imported GPX"
                    model = parse_gpx_to_route(gpx_text, fallback_name=fallback)
                    controller.set_route(model)
                    saved_fn = None
                    if body.get("save", True):
                        os.makedirs(ROUTES_DIR, exist_ok=True)
                        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in model.name)[:40]
                        saved_fn = f"{safe}_{int(time.time())}.json"
                        with open(os.path.join(ROUTES_DIR, saved_fn), "w", encoding="utf-8") as f:
                            json.dump(model.to_client_dict(), f)
                    self._send_json({"ok": True, "route": model.to_client_dict(), "saved_filename": saved_fn})
                    return

                if path == "/api/route/clear":
                    self._send_json(controller.clear_route())
                    return

                if path == "/api/route/demo":
                    lat = float(body.get("lat", 46.2530))
                    lon = float(body.get("lon", 20.1414))
                    km = float(body.get("target_km", 8.0))
                    model = generate_offline_demo_route(lat, lon, km)
                    controller.set_route(model)
                    self._send_json({"ok": True, "route": model.to_client_dict()})
                    return

                if path == "/api/routes/save":
                    os.makedirs(ROUTES_DIR, exist_ok=True)
                    custom_name = str(body.get("name") or "").strip()
                    with controller.lock:
                        if not controller.route:
                            self._send_json({"ok": False, "error": "No route loaded"}, status=400)
                            return
                        if custom_name:
                            controller.route.name = custom_name[:60]
                        data = controller.route.to_client_dict()
                    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in data["name"])[:40] or "route"
                    fn = f"{safe}_{int(time.time())}.json"
                    with open(os.path.join(ROUTES_DIR, fn), "w", encoding="utf-8") as f:
                        json.dump(data, f)
                    self._send_json({"ok": True, "filename": fn, "name": data["name"]})
                    return

                if path == "/api/routes/rename":
                    fn = os.path.basename(str(body.get("filename") or ""))
                    new_name = str(body.get("name") or "").strip()[:60]
                    fp = os.path.join(ROUTES_DIR, fn)
                    if not fn or not os.path.isfile(fp):
                        self._send_json({"ok": False, "error": "Route file not found"}, status=404)
                        return
                    if not new_name:
                        self._send_json({"ok": False, "error": "Name cannot be empty"}, status=400)
                        return
                    if fn.endswith(".json"):
                        with open(fp, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        data["name"] = new_name
                        with open(fp, "w", encoding="utf-8") as f:
                            json.dump(data, f)
                    elif fn.lower().endswith(".gpx"):
                        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in new_name).strip()[:50] or "route"
                        new_fp = os.path.join(ROUTES_DIR, f"{safe}.gpx")
                        if new_fp != fp:
                            os.replace(fp, new_fp)
                    self._send_json({"ok": True, "name": new_name})
                    return

                if path == "/api/routes/delete":
                    fn = os.path.basename(str(body.get("filename") or ""))
                    fp = os.path.join(ROUTES_DIR, fn)
                    if not fn or not os.path.isfile(fp):
                        self._send_json({"ok": False, "error": "Route file not found"}, status=404)
                        return
                    os.remove(fp)
                    self._send_json({"ok": True})
                    return

                if path == "/api/routes/load":
                    fn = os.path.basename(str(body.get("filename") or ""))
                    fp = os.path.join(ROUTES_DIR, fn)
                    if not os.path.isfile(fp):
                        self._send_json({"ok": False, "error": "Route file not found"}, status=404)
                        return
                    if fn.lower().endswith(".gpx"):
                        with open(fp, "r", encoding="utf-8", errors="replace") as f:
                            model = parse_gpx_to_route(f.read(), fallback_name=os.path.splitext(fn)[0])
                    else:
                        with open(fp, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        raw = [(float(c[1]), float(c[0]), float(c[2])) for c in data["coordinates"]]
                        model = build_route_model(raw, name=data.get("name", fn), mode=data.get("mode", "saved"))
                    controller.set_route(model)
                    self._send_json({"ok": True, "route": model.to_client_dict()})
                    return

                if path == "/api/mode":
                    self._send_json(controller.set_activity_mode(str(body.get("mode") or "")))
                    return

                if path == "/api/bike/submode":
                    self._send_json(controller.set_bike_submode(str(body.get("submode") or "route")))
                    return

                if path == "/api/workout/generate":
                    raw_kcal = body.get("target_kcal")
                    t_kcal = int(raw_kcal) if raw_kcal not in (None, "", 0, "0") else None
                    self._send_json(
                        controller.generate_workout(
                            duration_min=int(body.get("duration_min") or 40),
                            intensity=str(body.get("intensity") or "moderate"),
                            target_kcal=t_kcal,
                            style=str(body.get("style") or "classic"),
                        )
                    )
                    return

                if path == "/api/workout/skip":
                    self._send_json(controller.skip_workout_step())
                    return

                if path == "/api/walk/speed":
                    self._send_json(
                        controller.set_walk_speed(
                            delta=body.get("delta"), speed_kmh=body.get("speed_kmh")
                        )
                    )
                    return

                if path == "/api/walk/incline":
                    self._send_json(
                        controller.set_walk_incline(
                            delta=body.get("delta"), incline_pct=body.get("incline_pct")
                        )
                    )
                    return

                if path == "/api/walk/sport":
                    self._send_json(controller.set_walk_sport(str(body.get("sport") or "walking")))
                    return

                if path == "/api/row/level":
                    self._send_json(
                        controller.set_row_level(delta=body.get("delta"), level=body.get("level"))
                    )
                    return

                if path == "/api/row/submode":
                    self._send_json(controller.set_row_submode(str(body.get("submode") or "free")))
                    return

                if path == "/api/row/workout/generate":
                    raw_kcal = body.get("target_kcal")
                    t_kcal = int(raw_kcal) if raw_kcal not in (None, "", 0, "0") else None
                    self._send_json(
                        controller.generate_row_workout(
                            duration_min=int(body.get("duration_min") or 25),
                            intensity=str(body.get("intensity") or "moderate"),
                            target_kcal=t_kcal,
                            style=str(body.get("style") or "classic"),
                        )
                    )
                    return

                if path == "/api/row/workout/skip":
                    self._send_json(controller.skip_row_workout_step())
                    return

                if path == "/api/ride/start":
                    self._send_json(controller.start_or_resume())
                    return

                if path == "/api/ride/pause":
                    self._send_json(controller.pause())
                    return

                if path == "/api/ride/lap":
                    self._send_json(controller.manual_lap())
                    return

                if path == "/api/ride/stop":
                    upload = bool(body.get("upload", True))
                    self._send_json(controller.stop_and_save(upload_to_garmin=upload))
                    return

                if path == "/api/ride/discard":
                    self._send_json(controller.discard_workout())
                    return

                if path == "/api/resistance/offset":
                    delta = int(body.get("delta", 0))
                    reset = bool(body.get("reset", False))
                    self._send_json(controller.adjust_resistance_offset(delta, reset=reset))
                    return

                if path == "/api/settings":
                    self._send_json(controller.update_settings(body))
                    return

                if path == "/api/ble/scan":
                    controller.ble.trigger_scan()
                    self._send_json({"ok": True})
                    return

                if path == "/api/ble/connect":
                    role = str(body.get("role") or "")
                    dev_path = str(body.get("path") or "")
                    if role == "bike" and dev_path:
                        controller.save_preferred_ble_device("bike", dev_path)
                        controller.ble.connect_bike(dev_path)
                        self._send_json({"ok": True, "settings": controller.settings})
                        return
                    if role == "hr" and dev_path:
                        controller.save_preferred_ble_device("hr", dev_path)
                        controller.ble.connect_hr(dev_path)
                        self._send_json({"ok": True, "settings": controller.settings})
                        return
                    self._send_json({"ok": False, "error": "Invalid role or path"}, status=400)
                    return

                if path == "/api/ble/clear-preferred":
                    role = str(body.get("role") or "bike")
                    self._send_json(controller.clear_preferred_ble_device(role))
                    return

                if path == "/api/sim/toggle":
                    with controller.lock:
                        controller.simulation_mode = not controller.simulation_mode
                        if controller.simulation_mode:
                            controller.bike_name = "Simulated Bike"
                            controller.bike_status = "Simulation Mode"
                            controller.hr_name = "Simulated Venu 4"
                            controller.hr_status = "Simulation Mode"
                        else:
                            controller.bike_status = "Scanning for Bike / Trainer..."
                            controller.hr_status = "Scanning for Garmin Venu 4..."
                            controller.ble.trigger_scan()
                    self._send_json({"ok": True, "simulation_mode": controller.simulation_mode})
                    return

                if path == "/api/garmin/upload":
                    if not controller.last_fit_path:
                        self._send_json({"ok": False, "message": "No saved FIT file yet"})
                        return
                    self._send_json(
                        controller.upload_activity_file(os.path.basename(controller.last_fit_path))
                    )
                    return

                if path == "/api/activities/upload":
                    fn = str(body.get("filename") or "")
                    self._send_json(controller.upload_activity_file(fn))
                    return

                if path == "/api/activities/sync-all":
                    include_untracked = bool(body.get("include_untracked", False))
                    self._send_json(controller.sync_all_unsynced(include_untracked=include_untracked))
                    return

                self._send_json({"ok": False, "error": "Unknown endpoint"}, status=404)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=500)

    return RouteRideHandler


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description="RouteRide — Minimal 3D Auto-Resistance Cycling App -> Garmin Connect"
    )
    parser.add_argument("--port", type=int, default=8765, help="Local HTTP port (default: 8765)")
    parser.add_argument("--debug", action="store_true", help="Show emulation/debug controls in UI")
    parser.add_argument("--simulate", action="store_true", help="Run with simulated bike + Garmin Venu 4 HR (implies --debug)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser window")
    parser.add_argument("--garmin-login", action="store_true", help="Log in to Garmin Connect and exit")
    parser.add_argument("--weight", type=float, default=None, help="Rider weight in kg")
    parser.add_argument("--ftp", type=int, default=None, help="Rider FTP in watts")
    args = parser.parse_args()

    if args.garmin_login:
        return interactive_cli_login(DEFAULT_TOKEN_DIR)

    controller = RideController(simulation_mode=args.simulate, debug_mode=args.debug)
    if args.weight is not None:
        controller.update_settings({"weight_kg": args.weight})
    if args.ftp is not None:
        controller.update_settings({"ftp_watts": args.ftp})

    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(controller))
    url = f"http://127.0.0.1:{args.port}"
    print(f"RouteRide running at {url}  ({'SIMULATION' if args.simulate else 'LIVE BLE'})")
    print(f"Garmin Connect: {controller.garmin_status}")
    print("Press Ctrl+C to stop.")

    def _open_browser_quietly() -> None:
        try:
            subprocess.Popen(
                ["xdg-open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            webbrowser.open(url)

    if not args.no_browser:
        threading.Timer(0.6, _open_browser_quietly).start()

    def _handle_sig(_sig, _frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _handle_sig)

    try:
        server.serve_forever()
    finally:
        controller.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
