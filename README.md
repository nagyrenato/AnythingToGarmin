# AnythingToGarmin

A **Linux desktop** and **native Android** app designed for the **Decathlon Domyos Bike 900** and **Decathlon Domyos Rower 900** (along with FTMS treadmills and walking pads). It bridges your Bluetooth equipment and a **Garmin watch HR broadcast** directly to **Garmin Connect**, recording native binary **FIT v2.0** files with zero subscriptions or cloud middlemen.

![Bike Mode](docs/screenshots/bike_mode.png)

| Walk Mode (FTMS Treadmill) | Row Mode (Domyos Rower 900) |
| :---: | :---: |
| ![Walk Mode](docs/screenshots/walk_mode.png) | ![Row Mode](docs/screenshots/row_mode.png) |

---

## Features

- **Bike:** 2D MapLibre route builder (`A → B`, By Distance, GPX import), crest-safe auto-resistance (`1-32`, `0.6×` downhill damping, `4 s` cooldown), Newtonian physics, synced 500 m slope radar, auto-calibrated ETA from past `.fit` rides, `3s/10s/1s` power, live **NP / IF / TSS**, and GPS cycling `.fit` export.
- **Walk:** FTMS speed (`±0.1`/`±0.5 km/h`) & incline (`±0.5%`) control, native console distance/step deltas, live HR/Speed/Incline chart, auto belt-stop on exit, and `Virtual Walk` / `Virtual Run` `.fit` export.
- **Row:** FTMS (`0x2AD1`) & Domyos UART (`0xF0 0xBC`) support with read-only resistance readout, `/500m` splits, `2k`/`5k` projections, native distance/stroke deltas, live HR/Power/Split chart, and `Indoor Rowing` `.fit` export.
- **Physiology & Reliability:** Editable `weight/height/age/sex` (Keytel 2005 HR calories + Mifflin-St Jeor BMR), per-mode saved BLE devices, Auto-Start/Auto-Pause, Finish modal (**Upload / Save Locally / Discard**), local History & Sync Queue, wake-lock, and `fsync` crash checkpoints (with **30 s seamless single-`.fit` resume** on Android).

---

## Quick Start

Enable **Broadcast Heart Rate** on your Garmin watch (e.g. Venu 4: *Settings → Sensors & Accessories → Wrist Heart Rate → Broadcast Heart Rate → On*), or use any BLE Heart Rate (`0x180D`) strap.

### Linux Desktop (`route_ride/`)
Uses Python 3 stdlib + system BlueZ D-Bus (no extra pip/npm packages):
```bash
./route_ride/run_route_ride.sh --garmin-login   # One-time Garmin Connect OAuth login
./route_ride/run_route_ride.sh                  # Launch local web UI (--simulate / --debug / --port)
```
**Shortcuts:** `Space` Start/Pause · `↑`/`↓` Bike resistance `±1` / Walk speed `±0.1` · `0` Reset offset · `[`/`]` Walk speed `±0.5` · `←`/`→` Incline `±0.5%` · `C` 2D Follow / Free Map · `F` Fullscreen · `Tab` Setup drawer.

### Native Android (`android/`)
Kotlin + Jetpack Compose + MapLibre Native, tuned for landscape phone mounting (Pixel 9 Pro XL) with **Volume Up/Down** mapped to Bike resistance (`±1`) and Walk speed (`±0.1 km/h`):
```bash
./android/build_android.sh testDebugUnitTest assembleDebug
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```
*(Sign into Garmin Connect, including MFA, inside **Setup → Devices & Fit**.)*

---

## Limitations & Safety Notes

- **BLE Only (No ANT+)**: Supports `FTMS (0x1826)`, `CPS (0x1818)`, `HRS (0x180D)`, and Domyos UART (`0x49535343` / `0xFFF0`). Tested primarily on Domyos Bike 900, Domyos Rower 900, FTMS treadmills, and Garmin Venu 4; locked proprietary ecosystems (e.g. iFIT, Peloton) are not supported.
- **Rower Resistance Is Read-Only**: The app never sends resistance commands to rowers; adjust resistance on the console.
- **Linux BlueZ Dependency**: Desktop version requires Linux BlueZ D-Bus (no native Windows/macOS BLE support).
- **Unofficial Garmin Connect Sync**: Uses Garmin OAuth1/OAuth2 SSO endpoints. If Garmin alters login or Cloudflare blocks initial sign-in, local `.fit` saving and manual upload/sharing always work as fallback. On-watch-only Firstbeat metrics (Body Battery, HRV Status) still require wearing the watch.
- **Android Specifics**: Locked to landscape (`sensorLandscape`), no simulation mode, local `.fit` history/ETA is separate from Linux, and the foreground BLE service stays ready on Home/Back (stop workout and swipe away from **Recents** to fully exit).
- **2D Map & Connectivity**: Lightweight 2D map only (no 3D terrain or satellite view). Saved/GPX rides run 100% offline, while building new routes, geocoding, and loading map tiles require internet.
- **Treadmill Safety & Crash Window**: Always use the treadmill's physical safety clip and Stop button, since a frozen phone/PC or BLE drop prevents remote stop commands. Hard crashes can still lose up to **30 s** (Android) or **60 s** (Linux) since the last `fsync` checkpoint.
