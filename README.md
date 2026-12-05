# AnythingToGarmin (3-in-1 Indoor Cycling, Walk & Row -> Garmin Connect)

A lightweight, phone-free Linux desktop web app (`./route_ride/run_route_ride.sh`) that connects directly over Bluetooth (BlueZ D-Bus) to your **fitness equipment** and **Garmin Venu 4 - 45mm** heart rate broadcast, records full 1 Hz telemetry into binary **Garmin `.fit`** files ([`fit_encoder.py`](fit_encoder.py)), and uploads directly to **Garmin Connect** ([`garmin_sync.py`](garmin_sync.py)) — with zero extra pip or npm dependencies.

---

## 3 Built-In Modes

1. **`Bike` (Decathlon Domyos Bike 900 / FTMS Indoor Bike)**
   - **3D Chase Map** (MapLibre GL JS + 3D terrain + sky horizon + persistent mouse-wheel zoom + fullscreen `F`).
   - **Route Builder**: Point-to-Point (`A → B` with clickable/draggable pins), **By Distance** (Loop / Out & Back), **GPX Import**, and local route save/rename/delete (`route_ride/routes/`).
   - **Auto-Resistance (`1–32`, flat `18`, `50%` Difficulty)**: Follows real road elevation grades with `±0.85` level hysteresis and a `4 s` motor cooldown, plus instant keyboard offset (`↑`/`↓`, `+`/`-`, `0` reset).
   - **Newtonian Cycling Physics**: Realistic flat, climb, and piecewise-damped descent speeds (up to `65 km/h` on steep mountain drops), upcoming 500 m slope radar, FTP ETA, Power (`Z1–Z7`) & HR (`Z1–Z5`) zone badges, and full GPS + cycling `.fit` export.

2. **`Walk` (FTMS Treadmill / Walking Pad — Clean No-Map Dashboard)**
   - Live Speed, Pace `/km`, Incline `%`, Distance, Elapsed & Active Time, height-calibrated Steps & Cadence (`spm`), Calories, Power, and Garmin HR + Zone.
   - Direct FTMS controls: Speed (`±0.1` / `±0.5 km/h`), Incline (`±0.5%`), Start / Pause / Stop & Garmin (`Virtual Walk` `.fit`), plus automatic belt stop on exit.

3. **`Row` (Decathlon Domyos Rower 900 — Clean No-Map Dashboard)**
   - Supports FTMS (`0x2AD1`) and Domyos proprietary UART (`0xF0 0xBC`) with auto-start on handle pull (`≥ 4 spm`) and strictly **read-only** live resistance readout from the rower console.
   - Live `/500m` split (current / avg / best), Power + Zone, Stroke Rate (`spm`), Strokes & `m/stroke`, projected `2k`/`5k` times, Elapsed & Active Time, Work (`kJ`), Calories, Garmin HR + Zone, and `Indoor Rowing` `.fit` export.

---

## Quick Start

### 1. One-Time Garmin Connect Login
```bash
./route_ride/run_route_ride.sh --garmin-login
```
*(Tokens are stored in `~/.config/anything_to_garmin/tokens/` and auto-refresh transparently.)*

### 2. Enable Heart Rate Broadcast on Garmin Venu 4
On your **Garmin Venu 4**: **Settings → Sensors & Accessories → Wrist Heart Rate → Broadcast Heart Rate → On**.

### 3. Launch the App
```bash
./route_ride/run_route_ride.sh
```
Optional flags:
```bash
./route_ride/run_route_ride.sh --debug       # Show simulation & demo route controls
./route_ride/run_route_ride.sh --simulate    # Run with simulated equipment & HR
./route_ride/run_route_ride.sh --port 8765   # Custom local port
```

---

## Keyboard Shortcuts
| Key | Action |
| :--- | :--- |
| **`Space`** | Start / Pause workout |
| **`↑` / `↓`** or **`+` / `-`** | Bike: resistance offset `±1` · Walk: speed `±0.1 km/h` |
| **`0`** | Bike: reset resistance offset to `0` |
| **`[` / `]`** | Walk: speed `±0.5 km/h` |
| **`←` / `→`** | Walk: incline `±0.5%` |
| **`C`** | Bike: cycle camera (`3D Chase` / `2D Follow` / `Free Map`) |
| **`F`** | Toggle fullscreen |
| **`Tab`** | Toggle Setup drawer |

---

## Reliability
- **Offline-Safe**: Rides, BLE control, GPS/elevation tracking, Walk/Row dashboards, and local `.fit` saving (`./activities/`) run 100% locally without internet.
- **Crash Recovery**: Atomic 60-second `.fit` checkpoints (`activities/.autosave_route_ride.fit`) plus automatic save on `Ctrl+C` / `SIGTERM` / `SIGHUP`.
