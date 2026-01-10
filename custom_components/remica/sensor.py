"""Platform for Remica Home sensor integration."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util import dt as dt_util

from . import DOMAIN, RemicaAPI

_LOGGER = logging.getLogger(__name__)

# Estimated power consumption for HVAC systems (watts)
# These are typical values - you can adjust based on your system specifications
HVAC_POWER_CONSUMPTION = {
    "heating": 2000,  # 2kW for heating
    "cooling": 1500,  # 1.5kW for cooling
}

def is_thermostat(device: dict) -> bool:
    """Check if device is a thermostat."""
    device_type = device.get("type", {})
    return (
        device_type.get("model") == "thermostat" 
        and not device.get("hidden", False)
    )

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Remica Home sensor platform."""
    api: RemicaAPI = hass.data[DOMAIN][entry.entry_id]
    
    # Get list of devices and filter for thermostats only
    devices = await api.get_devices()
    thermostats = [d for d in devices if is_thermostat(d)]
    
    _LOGGER.debug("Found %d thermostats for energy sensors", len(thermostats))
    
    sensors = []
    for device in thermostats:
        coordinator = RemicaEnergyCoordinator(hass, api, device["code"])
        await coordinator.async_config_entry_first_refresh()
        
        # Create energy sensors for each device
        sensors.extend([
            RemicaEnergySensor(coordinator, device, "energy"),
            RemicaEnergySensor(coordinator, device, "power"),
            RemicaEnergySensor(coordinator, device, "runtime_today"),
            RemicaEnergySensor(coordinator, device, "runtime_total"),
        ])
    
    async_add_entities(sensors, True)

class RemicaEnergyCoordinator(DataUpdateCoordinator):
    """Class to manage fetching Remica energy data."""

    def __init__(self, hass: HomeAssistant, api: RemicaAPI, device_id: str) -> None:
        """Initialize the energy coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_energy_{device_id}",
            update_interval=timedelta(minutes=5),  # Update every 5 minutes
        )
        self._api = api
        self._device_id = device_id
        self._last_state = None
        self._last_update = None
        self._total_energy = 0.0
        self._daily_energy = 0.0
        self._daily_runtime = 0.0
        self._total_runtime = 0.0
        self._last_reset_date = dt_util.now().date()

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from API endpoint."""
        # Get device status
        device_data = await self._api.get_device_status(self._device_id)
        
        # Try to get energy data from API
        energy_data = await self._api.get_device_energy_data(self._device_id)
        
        current_time = dt_util.now()
        current_date = current_time.date()
        
        # Reset daily counters if it's a new day
        if current_date != self._last_reset_date:
            self._daily_energy = 0.0
            self._daily_runtime = 0.0
            self._last_reset_date = current_date
        
        # Calculate energy consumption based on device state
        if self._last_update is not None:
            time_diff = (current_time - self._last_update).total_seconds() / 3600  # hours
            
            current_state = device_data.get("state", "off")
            current_output = device_data.get("output", "off")
            climatisation_mode = device_data.get("climatisation_mode", "summer")
            
            # Determine if system is actively running
            is_running = (current_state == "on" and current_output == "on")
            
            if is_running and self._last_state == "running":
                # System has been running - calculate energy consumption
                if climatisation_mode == "summer":
                    power_consumption = HVAC_POWER_CONSUMPTION["cooling"]
                else:
                    power_consumption = HVAC_POWER_CONSUMPTION["heating"]
                
                energy_consumed = (power_consumption / 1000) * time_diff  # kWh
                self._total_energy += energy_consumed
                self._daily_energy += energy_consumed
                self._total_runtime += time_diff
                self._daily_runtime += time_diff
            
            self._last_state = "running" if is_running else "idle"
        else:
            # First run
            current_state = device_data.get("state", "off")
            current_output = device_data.get("output", "off")
            self._last_state = "running" if (current_state == "on" and current_output == "on") else "idle"
        
        self._last_update = current_time
        
        # Combine all data
        result = {
            **device_data,
            "total_energy_kwh": round(self._total_energy, 3),
            "daily_energy_kwh": round(self._daily_energy, 3),
            "current_power_w": self._get_current_power(device_data),
            "daily_runtime_hours": round(self._daily_runtime, 2),
            "total_runtime_hours": round(self._total_runtime, 2),
        }
        
        # Add API energy data if available
        if energy_data:
            result.update(energy_data)
        
        return result

    def _get_current_power(self, device_data: dict) -> float:
        """Get current power consumption."""
        current_state = device_data.get("state", "off")
        current_output = device_data.get("output", "off")
        climatisation_mode = device_data.get("climatisation_mode", "summer")
        
        if current_state == "on" and current_output == "on":
            if climatisation_mode == "summer":
                return HVAC_POWER_CONSUMPTION["cooling"]
            else:
                return HVAC_POWER_CONSUMPTION["heating"]
        return 0.0

class RemicaEnergySensor(CoordinatorEntity, SensorEntity):
    """Representation of a Remica energy sensor."""

    def __init__(self, coordinator: RemicaEnergyCoordinator, device: dict, sensor_type: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._device = device
        self._sensor_type = sensor_type
        self._attr_unique_id = f"remica_{sensor_type}_{device['code']}"
        
        if sensor_type == "energy":
            self._attr_name = f"{device.get('name', 'Remica')} Daily Energy"
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_icon = "mdi:lightning-bolt"
        elif sensor_type == "power":
            self._attr_name = f"{device.get('name', 'Remica')} Power"
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
            self._attr_icon = "mdi:flash"
        elif sensor_type == "runtime_today":
            self._attr_name = f"{device.get('name', 'Remica')} Runtime Today"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfTime.HOURS
            self._attr_icon = "mdi:timer"
        elif sensor_type == "runtime_total":
            self._attr_name = f"{device.get('name', 'Remica')} Total Runtime"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfTime.HOURS
            self._attr_icon = "mdi:timer-outline"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        if self._sensor_type == "energy":
            return self.coordinator.data.get("daily_energy_kwh")
        elif self._sensor_type == "power":
            return self.coordinator.data.get("current_power_w")
        elif self._sensor_type == "runtime_today":
            return self.coordinator.data.get("daily_runtime_hours")
        elif self._sensor_type == "runtime_total":
            return self.coordinator.data.get("total_runtime_hours")
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional state attributes."""
        if self._sensor_type == "energy":
            return {
                "total_energy_kwh": self.coordinator.data.get("total_energy_kwh"),
                "estimated_cost_today": self._calculate_daily_cost(),
                "hvac_mode": self.coordinator.data.get("climatisation_mode"),
            }
        return None

    def _calculate_daily_cost(self) -> float | None:
        """Calculate estimated daily cost based on energy consumption."""
        # You can customize this rate based on your electricity tariff
        ELECTRICITY_RATE_PER_KWH = 0.25  # €0.25 per kWh - adjust for your rate
        
        daily_energy = self.coordinator.data.get("daily_energy_kwh", 0)
        return round(daily_energy * ELECTRICITY_RATE_PER_KWH, 2) 