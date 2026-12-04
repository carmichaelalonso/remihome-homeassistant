# Remica Home Integration for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

A Home Assistant custom integration for [Remica Home](https://www.remihome.es/) heating/cooling systems.

## Features

- **Climate Control**: Expose Remica thermostats as Home Assistant climate entities
- **HVAC Modes**:
  - **Off**: System is off
  - **Auto**: Follows Remica's programmed schedule
  - **Heat** or **Cool**: Manual on. Remica's season decides which one is
    shown: Heat in winter, Cool in summer
- **Fancoil Control**: The fancoil air handler is exposed as its own climate
  entity with fan speed (auto/low/medium/high). Its only control in Remica 2.x
  is the speed, so "off" is speed 0 and the setpoint is read-only
- **Room Sensors**: Battery-powered Zigbee temperature/humidity sensors are
  exposed as temperature, humidity, and battery sensors
- **Real-time Status**: Shows current temperature, humidity, setpoint, and whether the system is actively heating/cooling
- **Energy Sensors**: Estimate power, energy, and runtime from the fancoil's
  running speed; uses real metered data automatically when the gateway's Energy
  Management module subscription is active (see note below)
- **HomeKit Compatible**: Devices can be exposed to Apple HomeKit via Home Assistant's HomeKit bridge
- **Auto-polling**: Updates every 30 seconds to catch schedule changes

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click the three dots menu → **Custom repositories**
3. Add `https://github.com/carmichaelalonso/remihome-homeassistant` with category **Integration**
4. Search for "Remica Home" and install
5. Restart Home Assistant

### Manual Installation

1. Copy the `custom_components/remica` folder to your Home Assistant's `config/custom_components/` directory
2. Restart Home Assistant

## Configuration

1. Go to **Settings → Devices & Services**
2. Click **+ Add Integration**
3. Search for **Remica Home**
4. Enter your Remica gateway details:
   - **URL**: Remica proxy URL (default: `https://proxy.remihome.es`)
   - **Home ID**: Your Remica home ID (found in the URL when logged into the web interface)
   - **Username**: Your Remica account username
   - **Password**: Your Remica account password

### Finding your Home ID

1. Log into [proxy.remihome.es](https://proxy.remihome.es)
2. Look at the URL - it will contain your home ID (e.g., `https://proxy.remihome.es/12345/RemicaHome/...`)
3. The number (`12345` in this example) is your Home ID

## Supported Devices

- Remica virtual thermostats (model: `thermostat`) → climate entities
- Fancoil air handler (model: `sequential`) → climate entity with fan speed
- Zigbee room sensors (model: `tt001zav20`) → temperature/humidity/battery sensors
- Energy monitoring sensors (estimated from fancoil runtime, or real metered
  data when the Energy Management module subscription is active)

## A note on energy tracking

Remica's gateway can report real, metered consumption via its **Energy
Management module** (`/energyManagement/summary`), but only when that paid
module subscription is active. If it isn't, the gateway returns *"Energy
Management module subscription is not active"* and this integration falls back
to **estimating** energy from the fancoil's running speed.

The estimate is intentionally simple: each fan speed maps to an assumed wattage
(`FANCOIL_POWER_BY_SPEED` in `sensor.py`) which is integrated over runtime.
Adjust those values to match your unit's spec plate. For accurate figures,
either activate the Energy Management module or feed a third-party meter (e.g. a
clamp on the fancoil circuit) directly into Home Assistant's Energy dashboard.

## How It Works

This integration connects to the Remica Home cloud API to:
- Discover your thermostats
- Read current temperature and setpoint
- Control HVAC mode (off/auto/manual)
- Set target temperature
- Monitor heating/cooling status

The integration polls every 30 seconds to keep the state in sync, which is especially important when using Remica's scheduled/auto mode.

## Requirements

- Home Assistant 2024.1.0 or newer
- A Remica Home account with at least one thermostat configured

## License

MIT - See [LICENSE](LICENSE) for details.
