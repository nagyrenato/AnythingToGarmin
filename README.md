# AnythingToGarmin (FTMS Treadmill, Domyos Rower 900 & MyWhoosh -> Garmin Venu 4 Sync)

Connects your fitness equipment and virtual platforms to **Garmin Connect** stamped with your **Garmin Venu 4 - 45mm** (`product_id=4643`, `serial=3618122150`):
1. **Any FTMS (`0x1826`) Treadmill / Walking Pad** via [`treadmill_bridge.py`](treadmill_bridge.py) (`./run_treadmill.sh`)
2. **Decathlon Domyos Rower 900** (or any FTMS `0x1826` / `0x2AD1` Rower) via [`rower_bridge.py`](rower_bridge.py) (`./run_rower.sh`)
3. **MyWhoosh Virtual Cycling Rides** via [`mywhoosh_sync.py`](mywhoosh_sync.py) (`./run_mywhoosh.sh`)
4. **Garmin Venu 4 - 45mm** (or any BLE `0x180D` Heart Rate Watch/Strap) for live heart rate

All three tools provide a real-time 80-column terminal dashboard, mouse-wheel / keyboard control, native binary **Garmin `.fit`** encoding/repair ([`fit_encoder.py`](fit_encoder.py)) stamped with your **Garmin Venu 4 - 45mm** device metadata (`product_id=4643`), and automatic upload to **Garmin Connect** ([`garmin_sync.py`](garmin_sync.py)).

---

## Key Features

- **Zero External Dependencies**: Uses system **Python 3.12**, **BlueZ D-Bus API**, **GLib**, `requests`, and `oauthlib` (built into Ubuntu/Pop!_OS).
- **Selectable Equipment & Heart Rate Watch**:
  - Automatically discovers your treadmill/rower and **Garmin Venu 4 - 45mm** (`0x180D` Heart Rate broadcast).
  - Press **`[t]`** / **`[r]`** or **`[h]`** at any time to switch BLE devices on the fly; preferences are saved in `~/.config/anything_to_garmin/`.
- **Physiological Calorie & Step/Stroke Calibration (`188 cm` / `85 kg`)**:
  - Combines mechanical power/speed with Keytel HR-based expenditure and Mifflin-St Jeor BMR instead of trusting uncalibrated console calorie counters.
  - Treadmill step counting uses height-calibrated stride length (`188 cm`, calibrated to match outdoor Garmin Venu 4 walks).
- **Native Garmin `.FIT` Encoder, MyWhoosh FIT Fixer & Auto-Sync**:
  - Encodes and repairs 1 Hz records, laps, session summaries, and stamps **Garmin Venu 4 - 45mm** device info (`manufacturer=1`, `garmin_product=4643`, `serial=3618122150`), saving to `./activities/` and syncing automatically to Garmin Connect (which also forwards to Strava if linked).

---

## 1. Initial Setup (One-Time)

### A. Log In to Garmin Connect
```bash
./run_treadmill.sh --garmin-login
```
*(Or press **`[l]`** inside any dashboard to authenticate and store your OAuth tokens in `~/.config/anything_to_garmin/tokens/`.)*

### B. Enable Heart Rate Broadcast on Garmin Venu 4
1. On your **Garmin Venu 4**, open **Settings** → **Sensors & Accessories** → **Wrist Heart Rate** → **Broadcast Heart Rate** → **On**.
2. Both `run_treadmill.sh` and `run_rower.sh` will automatically detect and connect to `Venu 4 - 45mm`.

---

## 2. MyWhoosh Virtual Cycling Sync (`./run_mywhoosh.sh`)

Directly connects to the **MyWhoosh Cloud API** (`services.mywhoosh.com` / `service14.mywhoosh.com`) or repairs local MyWhoosh `.fit` files, fixing MyWhoosh's `.fit` quirks and stamping your **Garmin Venu 4 - 45mm** so Garmin Connect computes **Training Effect, Training Load, Recovery Time, and Cycling VO2 Max**:
- **Stamps Device Identity**: Sets `file_id` (`mesg 0`) and injects/updates primary `device_info` (`mesg 23`, `device_index=0`, `source_type=5`) as **Garmin Venu 4 - 45mm** (`manufacturer=1`, `product=4643`, `serial=3618122150`, `software_version=1832`).
- **Strips Bogus Temperatures**: Removes MyWhoosh's fake temperature channel (`field 13`) from all 1 Hz `record` messages.
- **Fixes Missing Session & Lap Averages**: Computes and populates missing `avg_power`, `max_power`, `normalized_power` (30s rolling NP), `total_work` (Joules), `avg_heart_rate`, `max_heart_rate`, `avg_cadence`, `max_cadence`, `avg_speed`, `max_speed`, and `calories`.

### Start MyWhoosh Sync Dashboard or CLI
```bash
./run_mywhoosh.sh --login    # One-time MyWhoosh login (saves token in ~/.config/anything_to_garmin/)
./run_mywhoosh.sh            # Open interactive 80-col TUI ride browser & sync tool
```
- **Headless / CLI Modes**:
  ```bash
  ./run_mywhoosh.sh --last              # Sync ONLY the single most recent MyWhoosh ride
  ./run_mywhoosh.sh --last --force      # Force re-sync the most recent ride even if already synced
  ./run_mywhoosh.sh --sync              # Fetch, fix (as Venu 4 - 45mm), and upload all unsynced rides
  ./run_mywhoosh.sh --sync --days 14    # Sync unsynced rides from the last 14 days
  ./run_mywhoosh.sh --watch             # Auto-watch daemon: polls MyWhoosh & auto-syncs rides when you finish
  ./run_mywhoosh.sh --fit-file ride.fit # Fix a local MyWhoosh .fit file, stamp Venu 4, and upload to Garmin
  ./run_mywhoosh.sh --inspect ride.fit  # Inspect file_id, device_info, session, and record stats of a .fit file
  ```

### MyWhoosh TUI Controls
| Input | Action |
| :--- | :--- |
| **`n`** | **Sync Last Ride Only** (downloads, fixes, stamps as **Garmin Venu 4 - 45mm**, and uploads the newest ride) |
| **`a`** / **`s`** | **Sync All Unsynced Rides** (chronological order, stamped as **Garmin Venu 4 - 45mm**) |
| **`Enter`** / **`Space`** | **Sync Selected Ride** |
| **`f`** | **Force Re-Sync Selected Ride** |
| **Mouse Wheel** / **`↑`/`↓`** / **`j`/`k`** / **`1`–`9`** | Select ride in list |
| **`r`** | **Refresh Ride List** from MyWhoosh Cloud |
| **`w`** | Toggle **Auto-Watch Mode** (polls MyWhoosh every 2 min and auto-syncs new rides) |
| **`m`** | Log in / switch **MyWhoosh** account |
| **`l`** | Log in to **Garmin Connect** |
| **`q`** | Quit |

---

## 3. Domyos Rower 900 (`./run_rower.sh`)

Supports **Decathlon Domyos Rower 900** (both standard **FTMS `0x1826` / `0x2AD1` Rower Data** and **Domyos proprietary `0xF0 0xBC` / `0xF0 0xAD` UART** protocols) with 15 motorized resistance levels and encodes **Indoor Rowing (`sport=15, sub_sport=14`)** `.fit` files.

### Start Indoor Rowing Session
```bash
./run_rower.sh
```
- **Auto-Start**: Automatically starts recording as soon as you pull the handle (`>= 4 spm`), or press **`Space`** / **`w`**.
- **Optional CLI Flags**:
  ```bash
  ./run_rower.sh --simulate                        # Test with simulated Domyos Rower 900 + Venu 4 HR
  ./run_rower.sh --rower "DOMYOS" --hr "VENU 4"    # Filter preferred BLE device names/MACs
  ./run_rower.sh --weight-kg 85 --height-cm 188    # User weight & height for calorie/W/kg math
  ./run_rower.sh --max-level 15 --protocol auto    # Resistance range (1-15) & protocol (auto|ftms|uart|both)
  ```

### Indoor Rowing Metrics Tracked & Encoded to `.FIT`
- **Pace & Splits**: Instantaneous `/500m` split, session average `/500m` split, best `/500m` split, boat speed (`m/s` & `km/h`), total distance (`m`), and live projected `2000m` & `5000m` finish times.
- **Stroke Dynamics**: Instantaneous stroke rate (`spm`), average & max stroke rate (`spm`), total strokes, distance per stroke (`m/stroke`), and stroke cycle duration (`s/stroke`).
- **Power, Work & Resistance**: Motorized resistance level (`1–15`), estimated drag factor (`~85–185`), instantaneous power (`W`), `W/kg`, 30s rolling power, average/max power (`W`), work per stroke (`J/stroke`), and cumulative mechanical work (`kJ` / `J`).
- **Heart Rate & Calories**: Live HR (`bpm`), RR interval (`ms`), training HR zone (`Z1–Z5`), total calories (`kcal`), and burn rate (`kcal/hr`).

### Rower Keyboard & Mouse Controls
| Input | Action |
| :--- | :--- |
| **`Space`** / **`w`** | **Start / Pause Rowing Session** |
| **`p`** | **Pause Rowing Session** |
| **`x`** / **`f`** | **Stop, Save Indoor Rowing `.FIT` & Sync to Garmin Connect** |
| **Mouse Wheel UP/DOWN** / **`↑`/`↓`** / **`-`/`+`** / **`j`/`k`** | Adjust **Motorized Resistance Level** (`±1`, range `1–15`) |
| **`1`–`9`**, **`0`** | Direct preset **Resistance Levels `1–10`** |
| **`r`** / **`t`** | Open **Rower BLE Device Selector** |
| **`h`** | Open **Heart Rate Monitor Selector** (**Garmin Venu 4**) |
| **`l`** | Log in to **Garmin Connect** |
| **`g`** | Manually upload/retry last saved `.fit` file |
| **`s`** | Toggle **Simulation Mode** on/off |
| **`q`** | Cleanly stop (auto-saving active session), disconnect BLE devices, and quit |

---

## 4. FTMS Treadmill / Walking Pad (`./run_treadmill.sh`)

Connects to any **FTMS (`0x1826` / `0x2ACD`) Treadmill**, controls belt speed & incline, and records **Virtual Walk (`sport=1, sub_sport=58`)** (or Virtual Run) `.fit` activities.

### Start Treadmill Session
```bash
./run_treadmill.sh
```
- **Optional CLI Flags**:
  ```bash
  ./run_treadmill.sh --simulate                        # Test with simulated FTMS Treadmill & Venu 4
  ./run_treadmill.sh --treadmill "FS-" --hr "VENU 4"   # Filter preferred BLE device names/MACs
  ./run_treadmill.sh --weight 85 --height 188          # User weight (kg) and height (cm)
  ./run_treadmill.sh --sport walking                   # Sport mode: walking (default) or running
  ./run_treadmill.sh --upload-fit activities/walk_YYYYMMDD_HHMMSS.fit
  ```

### Treadmill Keyboard & Mouse Controls
| Input | Action |
| :--- | :--- |
| **`Space`** / **`w`** | **Start / Resume Walk** (FTMS `0x00` + `0x07` and 1 Hz `.fit` recording) |
| **`p`** | **Pause Walk** (FTMS `0x08 0x02`) |
| **`x`** / **`f`** | **Stop, Save `.FIT` & Sync to Garmin Connect** (FTMS `0x08 0x01`) |
| **Mouse Wheel UP/DOWN** / **`↑`/`↓`** / **`k`/`j`** | Adjust **Target Speed** (`±0.1 km/h`, FTMS `0x02`) |
| **`[`** / **`]`** | Adjust **Target Speed** in larger steps (`±0.5 km/h`) |
| **`←`/`→`** / **`-`/`+`** | Adjust **Target Incline** (`±0.5 %`, FTMS `0x03`) |
| **`t`** | Open **Treadmill Device Selector** |
| **`h`** | Open **Heart Rate Monitor Selector** (**Garmin Venu 4**) |
| **`l`** | Log in to **Garmin Connect** |
| **`g`** | Manually upload/retry last saved `.fit` file |
| **`m`** | Toggle FIT Activity Sport between **`WALKING`** and **`RUNNING`** |
| **`s`** | Toggle **Simulation Mode** on/off |
| **`q`** | Cleanly stop, disconnect BLE devices, and quit |
