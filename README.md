# ☢ Environmental Logger - Desktop Companion

[![Version](https://img.shields.io/badge/version-1.1.0-blue)]()
[![Python](https://img.shields.io/badge/python-3.10+-green)]()
[![License](https://img.shields.io/badge/license-MIT-lightgrey)]()

A desktop companion application that connects to an [ESP32 Environmental Logger](https://github.com/DonZalmrol/Environmental-Logger-with-ESP32) over WiFi, displaying live sensor data, real-time charts, and automatic CSV logging.

## Features

- **Live Dashboard** — Real-time metric cards with colour-coded thresholds
- **Rolling Charts** — Up to 10 minutes of live data using pyqtgraph
- **CSV Logging** — Automatic daily-rotating log files
- **History Viewer** — Load and visualise previously recorded CSV logs with summary statistics
- **Settings** — Multiple ESP32 IP management, configurable poll interval, auto-connect
- **Portable** — Run directly with Python or build to a standalone `.exe`

---

## Connection Architecture

```mermaid
sequenceDiagram
    participant App as Desktop App (PySide6)
    participant Timer as QTimer (Poll Interval)
    participant Poller as Poller (QThread)
    participant ESP as ESP32 Device

    App->>Timer: Start timer (1–60s interval)
    Timer->>App: timeout signal
    App->>Poller: Start background thread
    Poller->>ESP: HTTP GET http://<IP>/json
    ESP-->>Poller: JSON response (sensor data)
    Poller-->>App: data_ready signal (dict)
    App->>App: Update dashboard cards
    App->>App: Update live charts
    App->>App: Write to CSV log
    Note over Timer,App: Repeats every poll interval
```

```mermaid
flowchart LR
    subgraph Local Network
        ESP32[ESP32 Logger<br/>WiFi HTTP Server]
    end
    subgraph Desktop
        App[Environmental Logger App]
        CSV[(Daily CSV Logs<br/>Documents/EnvironmentalLogger/)]
    end

    ESP32 -- "GET /json<br/>(configurable timeout)" --> App
    App -- "Parse & display" --> App
    App -- "Auto-log" --> CSV
```

---

## Requirements

| Package | Version | Purpose |
|---------|---------|---------|
| Python | ≥ 3.10 | Runtime |
| PySide6 | ≥ 6.7 | Qt GUI framework |
| pyqtgraph | ≥ 0.13 | Real-time chart rendering |
| requests | ≥ 2.31 | HTTP polling to ESP32 |

---

## Installation & Running

### Option A: Run directly (Python required)

```bash
pip install -r requirements.txt
python env_logger.py
```

Or double-click `run.bat` on Windows — it auto-installs dependencies and launches without a console window.

### Option B: Build standalone `.exe`

```bash
build.bat
```

Output: `dist\EnvironmentalLogger.exe`

### Option C: Create Windows installer

1. Run `build.bat` to produce the `.exe`
2. Compile `installer.iss` with [Inno Setup](https://jrsoftware.org/isinfo.php)

---

## Configuration

Settings are accessed via **File → Settings** (Ctrl+,) or the toolbar.

| Setting | Default | Description |
|---------|---------|-------------|
| ESP32 IP Address | `192.168.1.100` | IP of the ESP32 device on local network |
| Poll Interval | 1 s | How often to request data (1, 2, 5, 10, 30, 60 s) |
| Connection Timeout | 4 s | Max wait time per HTTP request (1–30 s) |
| Auto-connect | Off | Automatically connect on app startup |

Multiple IP addresses can be saved and switched between from the toolbar dropdown.

---

## JSON Endpoint

The app polls `http://<ESP32_IP>/json` and expects a JSON object with the following fields:

### Radiation Sensors

| JSON Key | Type | Unit | Description |
|----------|------|------|-------------|
| `outputSieverts` | float | µSv/h | Calculated dose rate |
| `totalcpm` | int | counts/min | Combined CPM from both tubes |
| `cpm1` | int | counts/min | Tube 1 CPM |
| `cpm2` | int | counts/min | Tube 2 CPM |
| `tube1` | int | counts/sec | Tube 1 CPS |
| `tube2` | int | counts/sec | Tube 2 CPS |
| `tubeVoltage` | float | V | High voltage across Geiger tubes |
| `cpmGaugeFullScale` | int | counts/min | Full scale value for gauge display |
| `estimatedHvDrivePct` | float | % | Estimated HV drive percentage |

### Air Quality Sensors

| JSON Key | Type | Unit | Description |
|----------|------|------|-------------|
| `iaq` | float | 0–500 | Indoor Air Quality index |
| `iaqAccuracy` | int | 0–3 | IAQ calibration state |
| `co2` | float | ppm | CO₂ concentration |
| `voc` | float | Ω | Volatile organic compounds resistance |
| `hcho` | float | ppm | Formaldehyde concentration |
| `pm01` | int | µg/m³ | Particulate matter ≤ 1.0 µm |
| `pm25` | int | µg/m³ | Particulate matter ≤ 2.5 µm |
| `pm10` | int | µg/m³ | Particulate matter ≤ 10 µm |

### Environmental Sensors

| JSON Key | Type | Unit | Description |
|----------|------|------|-------------|
| `temperature` | float | °C | Ambient temperature |
| `pressure` | float | hPa | Atmospheric pressure |
| `humidity` | float | % RH | Relative humidity |
| `luminosity` | int | lux | Ambient light level |

### Device Status

| JSON Key | Type | Unit | Description |
|----------|------|------|-------------|
| `freeHeapBytes` | int | bytes | Available heap memory |
| `cpuLoadCore0Pct` | float | % | CPU core 0 utilisation |
| `cpuLoadCore1Pct` | float | % | CPU core 1 utilisation |
| `wifiRssiDbm` | int | dBm | WiFi signal strength |
| `wifiConnected` | bool | — | WiFi connection state |
| `uptimeSeconds` | int | s | Device uptime |
| `cycle` | int | — | Current measurement cycle (of 60) |
| `unixTime` | int | epoch | Unix timestamp from device |
| `stationName` | string | — | Device name (shown in test connection) |
| `firmwareVersion` | string | — | ESP32 firmware version |

---

## IAQ Accuracy States

| Value | Label | Meaning |
|-------|-------|---------|
| 0 | Stabilizing | Sensor is warming up |
| 1 | Uncertain | Reading available but low confidence |
| 2 | Calibrating | Sensor is calibrating against known reference |
| 3 | Calibrated | Full accuracy achieved |

---

## Colour Thresholds

### Radiation Dose (µSv/h)

| Range | Colour | Severity |
|-------|--------|----------|
| < 0.1 | 🟢 Green | Normal background |
| 0.1 – 0.5 | 🟡 Yellow | Elevated |
| 0.5 – 1.0 | 🟠 Orange | High |
| ≥ 1.0 | 🔴 Red | Very high |

### Indoor Air Quality (IAQ)

| Range | Colour | Quality |
|-------|--------|---------|
| 0 – 50 | 🟢 Green | Excellent |
| 51 – 100 | 🟢 Light green | Good |
| 101 – 150 | 🟡 Yellow | Moderate |
| 151 – 200 | 🟠 Orange | Poor |
| 201 – 300 | 🔴 Red | Unhealthy |
| > 300 | 🟣 Purple | Hazardous |

---

## CSV Log Format

Logs are saved automatically to `Documents/EnvironmentalLogger/` with daily rotation (`env_log_YYYY-MM-DD.csv`).

| Column | Description | Format |
|--------|-------------|--------|
| `timestamp` | Local date/time | `YYYY-MM-DD HH:MM:SS` |
| `epoch` | Unix timestamp from device | integer |
| `cpm` | Combined CPM | integer |
| `cpm1` | Tube 1 CPM | integer |
| `cpm2` | Tube 2 CPM | integer |
| `dose_usv` | Dose rate | float (6 decimals) |
| `tube1_cps` | Tube 1 counts/sec | integer |
| `tube2_cps` | Tube 2 counts/sec | integer |
| `tube_hv` | Tube high voltage | float (1 decimal) |
| `temperature` | Temperature °C | float (2 decimals) |
| `pressure_hpa` | Pressure hPa | float (2 decimals) |
| `humidity` | Relative humidity % | float (2 decimals) |
| `iaq` | IAQ index | float (1 decimal) |
| `iaq_accuracy` | IAQ calibration state (0–3) | integer |
| `co2_ppm` | CO₂ ppm | float (1 decimal) |
| `voc_ohm` | VOC resistance Ω | float (1 decimal) |
| `hcho_ppm` | Formaldehyde ppm | float (4 decimals) |
| `pm01` | PM 1.0 µg/m³ | integer |
| `pm25` | PM 2.5 µg/m³ | integer |
| `pm10` | PM 10 µg/m³ | integer |
| `luminosity` | Ambient light lux | integer |
| `free_heap_bytes` | Free heap memory | integer |
| `cpu0_pct` | CPU core 0 load % | float (1 decimal) |
| `cpu1_pct` | CPU core 1 load % | float (1 decimal) |
| `wifi_rssi` | WiFi signal dBm | integer |

---

## Project Structure

| File | Purpose |
|------|---------|
| `env_logger.py` | Main application source |
| `requirements.txt` | Python dependencies |
| `run.bat` | One-click launcher (installs deps + runs) |
| `build.bat` | PyInstaller build script |
| `installer.iss` | Inno Setup installer script |
| `make_icon.py` | Generates `icon.ico` from code |
| `icon.ico` | Application icon (256×256) |

---

## Live Charts

The Charts tab displays 5 rolling plots (up to 600 data points = 10 min at 1s polling):

| Chart | Series |
|-------|--------|
| Dose µSv/h | Dose rate |
| CPM | Combined, Tube 1, Tube 2 |
| Temp / Humidity / Pressure÷10 | Temperature °C, Humidity %, Pressure÷10 |
| IAQ & CO₂÷10 | IAQ index, CO₂÷10 |
| Particulate Matter | PM1.0, PM2.5, PM10 |

---

## Links

- **App Repository:** https://github.com/DonZalmrol/Environmental-Logger-App
- **Hardware Repository:** https://github.com/DonZalmrol/Environmental-Logger-with-ESP32
- **Author:** [Don Zalmrol](https://www.don-zalmrol.be)
