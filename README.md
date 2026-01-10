# Remica Home Integration for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

A Home Assistant custom integration for Remica Home heating/cooling systems.

## Features

- **Climate Control**: Expose Remica thermostats as Home Assistant climate entities
- **Sensors**: Monitor temperature and energy consumption data
- **HomeKit Compatible**: Devices can be exposed to Apple HomeKit via Home Assistant's HomeKit bridge

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click the three dots menu → **Custom repositories**
3. Add this repository URL with category **Integration**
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
   - **URL**: Your Remica gateway address (e.g., `http://192.168.1.100`)
   - **Username**: Your Remica account username
   - **Password**: Your Remica account password

## Supported Devices

- Remica heating/cooling thermostats
- Energy monitoring sensors

## Requirements

- Home Assistant 2024.1.0 or newer
- Network access to your Remica gateway

## License

MIT

