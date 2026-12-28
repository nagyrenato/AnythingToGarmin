# AnythingToGarmin

A **Linux desktop** and **native Android** indoor workout app that bridges Bluetooth fitness equipment (**Bike**, **Treadmill / Walk**, and **Rower**) and a **Garmin watch heart rate broadcast** directly into **Garmin Connect** — with realistic physics, personalized physiology, binary Garmin **FIT v2.0** files, and zero subscription or cloud middlemen.

---

## What It Does

Many indoor trainers, walking pads, and rowers (such as Decathlon Domyos machines and generic FTMS equipment) either don't sync to Garmin Connect at all or strip out power, GPS elevation, cadence, and Training Effect. **AnythingToGarmin** connects to both your **fitness machine** and your **heart rate sensor** simultaneously over BLE, computes live metrics, writes native `.fit` files stamped with your Garmin watch device metadata (e.g., Garmin Venu 4), and uploads them directly to Garmin Connect.

### 3 Workout Modes (Linux & Android)

1. **`Bike` (Domyos Bike 900 / FTMS Indoor Bike)**
   - **2D Map & Route Builder** (MapLibre): Point-to-Point (`A → B`), By Distance (`Loop` / `Out & Back`), GPX import, saved routes, and clean **2D Follow** / **Free Map** camera modes (open point-to-point routes smoothly turn around instead of teleporting).
   - **Auto-Resistance (`1–32`)**: Follows road grade with `0.6×` downhill damping, crest-safe `±0.85` level hysteresis against the last sent level, and a `4 s` motor cooldown, plus instant manual offset (`±1`).
   - **Newtonian Cycling Physics & Adaptive ETA**: Realistic flat, climb, and damped-descent speeds, synced 500 m upcoming slope radar, and **auto-calibrated route ETA** learned from your recent cycling `.fit` files (blended live mid-ride).
   - **Pro Telemetry**: Toggleable `3s` / `10s` / `1s` power smoothing, `W/kg`, live **NP / IF / TSS**, Power (`Z1–Z7`) & HR (`Z1–Z5`) zone badges, and full GPS + cycling `.fit` export.

2. **`Walk` (FTMS Treadmill / Walking Pad)**
   - Direct FTMS controls for speed (`±0.1` / `±0.5 km/h`), incline (`±0.5%`), Start/Pause, and automatic belt stop on workout stop or exit.
   - Tracks native treadmill console distance & step deltas when available (falling back smoothly to speed/height integration), live scrolling HR / Speed / Incline chart, and exports `Virtual Walk` / `Virtual Run` `.fit`.

3. **`Row` (Domyos Rower 900 / FTMS Rower)**
   - Supports FTMS (`0x2AD1`) and Domyos proprietary UART (`0xF0 0xBC`) with strictly **read-only** resistance readout from the rower console.
   - Live `/500m` split (current / avg / best), Power + Zone, Stroke Rate (`spm`), native console distance & stroke delta tracking, `m/stroke`, projected `2k` / `5k` times, live scrolling HR / Power / Split chart, and `Indoor Rowing` `.fit` export.

### Shared Core Features
- **Personalized Physiology**: Editable `weight`, `height`, `age`, and `sex` driving Mifflin-St Jeor BMR and Keytel (2005) male/female HR calorie equations across Bike, Walk, and Row.
- **Hands-Free Automation**: Configurable **Auto-Start** and **Auto-Pause** (with customizable delay), plus **per-mode saved BLE devices** (`Bike`, `Treadmill`, `Rower`, `HR`) for automatic reconnection.
- **Finish Workout Choices**: Pressing **Stop** opens a dialog to **Save & Upload to Garmin**, **Save Locally Only** (no upload), **Discard Workout** (no `.fit` written), or **Cancel**.
- **Local Activity History & Sync Queue**: Browse all local `.fit` files, filter by mode or unsynced status, retry failed uploads individually or in batch, and (on Android) export/share `.fit` files via the system share sheet.
- **Screen Wake-Lock & Crash Recovery**:
  - **Linux**: Browser Screen Wake Lock + desktop D-Bus screen inhibitor, 60-second `fsync` atomic `.fit` checkpoints (`activities/.autosave_route_ride.fit`), and auto-save on `Ctrl+C` / `SIGTERM` / `SIGHUP`.
  - **Android**: Foreground `connectedDevice` service with notification controls, `PARTIAL_WAKE_LOCK` + `FLAG_KEEP_SCREEN_ON`, **30-second `fsync` atomic checkpoints**, and an **Interrupted Workout Found** prompt on relaunch that lets you **Resume seamlessly into a single `.fit` file**, Save to History, or Discard.

---

## Quick Start

### Prerequisites
- Enable **Heart Rate Broadcast** on your Garmin watch (e.g., Garmin Venu 4: **Settings → Sensors & Accessories → Wrist Heart Rate → Broadcast Heart Rate → On**), or use any standard BLE Heart Rate (`0x180D`) strap.

### Option A: Linux Desktop (`route_ride/`)
Zero extra pip or npm packages needed (uses Python 3 stdlib + system BlueZ D-Bus / `python3-dbus` / `python3-gi`).

```bash
# 1. One-time Garmin Connect login (stores auto-refreshing OAuth tokens in ~/.config/anything_to_garmin/tokens/)
./route_ride/run_route_ride.sh --garmin-login

# 2. Launch the local web cockpit
./route_ride/run_route_ride.sh
```

Optional Linux flags:
```bash
./route_ride/run_route_ride.sh --debug       # Show simulation & demo route controls
./route_ride/run_route_ride.sh --simulate    # Run with simulated equipment & HR
./route_ride/run_route_ride.sh --port 8765   # Custom local port
```

**Linux Keyboard Shortcuts**

| Key | Action |
| :--- | :--- |
| **`Space`** | Start / Pause workout |
| **`↑` / `↓`** or **`+` / `-`** | Bike: resistance offset `±1` · Walk: speed `±0.1 km/h` |
| **`0`** | Bike: reset resistance offset to `0` |
| **`[` / `]`** | Walk: speed `±0.5 km/h` |
| **`←` / `→`** | Walk: incline `±0.5%` |
| **`C`** | Bike: toggle camera (`2D Follow` / `Free Map`) |
| **`F`** | Toggle fullscreen |
| **`Tab`** | Toggle Setup drawer |

### Option B: Native Android (`android/`)
Native **Kotlin + Jetpack Compose + MapLibre Native** app designed for landscape phone/tablet mounting (tuned for **Pixel 9 Pro XL** in `sensorLandscape`), with **Volume Up / Volume Down** hardware keys mapped to Bike resistance (`±1`) and Walk speed (`±0.1 km/h`).

```bash
# Run Python-to-Kotlin golden parity tests and build debug APK
./android/build_android.sh testDebugUnitTest assembleDebug

# Install onto a connected phone (with USB Debugging enabled)
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

*Note: On Android, sign into Garmin Connect (including MFA) directly inside **Setup → Devices & Fit**.*

---

## Limitations & Known Constraints

### Hardware & Bluetooth
- **BLE Only (No ANT+)**: Connects strictly over Bluetooth Low Energy (`FTMS 0x1826`, `CPS 0x1818`, `HRS 0x180D`, and Decathlon/Domyos proprietary UART `0x49535343` / `0xFFF0`). ANT+-only sensors and machines without Bluetooth are not supported.
- **Vendor-Specific BLE Quirks**: Tested primarily around **Decathlon Domyos Bike 900**, **Domyos Rower 900**, **FTMS treadmills**, and **Garmin Venu 4**. Other FTMS bikes/treadmills/rowers generally work out of the box, but non-standard proprietary protocols (e.g., iFIT-locked NordicTrack/ProForm consoles, Peloton, or encrypted BLE consoles) are not supported.
- **Rower Resistance Is Strictly Read-Only**: The app intentionally never sends resistance commands to the rower; resistance is adjusted on the rower console and read passively.
- **Linux Requires BlueZ D-Bus**: The desktop app relies on Linux BlueZ (`org.bluez` over D-Bus) and does not run natively on Windows or macOS.

### Garmin Connect Sync
- **Unofficial Garmin Connect API**: Direct uploads use Garmin's OAuth1/OAuth2 SSO endpoints (no official public Garmin upload API exists for personal apps). If Garmin changes its login flow or Cloudflare WAF challenges the Android OkHttp sign-in client, direct login may fail until updated — local `.fit` saving and manual upload/sharing always continue to work as a fallback.
- **Garmin Watch Metrics**: `.fit` files include your watch's device profile so Garmin Connect calculates Training Effect and Training Load, but proprietary Firstbeat metrics computed exclusively on-watch (e.g., Body Battery, HRV Status, Recovery Time updates) still depend on wearing the watch itself.

### Android-Specific Notes
- **Landscape-First UI**: The Android app is locked to `sensorLandscape` and sized for wide phone screens (e.g., Pixel 9 Pro XL) mounted on a bike/treadmill; portrait layout is not supported.
- **Background Exit Behavior**: Because a foreground service keeps BLE and recording alive across screen-off/app-switch, pressing **Home** or **Back** leaves the BLE service ready in the background. To fully close the app when idle, stop any active workout and swipe it away from **Recents**.
- **Separate History / ETA Calibration**: Android stores its `.fit` files locally on the phone (`filesDir/activities/`) and does not automatically sync history with the Linux machine. Auto-calibrated cycling ETA starts from your FTP default until you log cycling rides on the phone.
- **No Simulation Mode on Android**: Simulation mode is intentionally Linux-only (`--simulate`); the Android build always talks to real BLE hardware.

### Map, Routing & Safety
- **2D Map Only**: Both versions use a lightweight 2D vector map (`OpenFreeMap Liberty`) — there is no 3D terrain mesh, satellite imagery toggle, or multiplayer virtual world.
- **Online Routing & Geocoding**: Recording, BLE control, and riding already-saved/imported GPX routes work 100% offline, but creating new `A → B` or distance routes, searching locations, and loading map tiles require internet access (BRouter / OSRM / Open-Meteo / Nominatim / OpenFreeMap).
- **Treadmill Physical Safety**: While the app automatically sends an FTMS Stop command on stop or graceful exit, a sudden phone/PC freeze or Bluetooth drop prevents remote commands from reaching the belt. **Always use the treadmill's physical safety clip and Stop button.**
- **Checkpoint Window**: Crash checkpoints flush every **30 s** on Android (`fsync`) and **60 s** on Linux (`fsync`), meaning a sudden power loss or hard freeze can still lose up to 30–60 seconds of the very end of a workout.
