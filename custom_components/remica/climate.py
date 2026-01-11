"""Platform for Remica Home climate integration."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_TEMPERATURE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

# Poll every 30 seconds to catch schedule changes
SCAN_INTERVAL = timedelta(seconds=30)

from . import DOMAIN, RemicaAPI

_LOGGER = logging.getLogger(__name__)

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
    """Set up the Remica Home climate platform."""
    api: RemicaAPI = hass.data[DOMAIN][entry.entry_id]
    
    # Get list of devices and filter for thermostats only
    devices = await api.get_devices()
    thermostats = [d for d in devices if is_thermostat(d)]
    
    _LOGGER.debug("Found %d thermostats out of %d devices", len(thermostats), len(devices))
    
    coordinators = []
    for device in thermostats:
        coordinator = RemicaDataCoordinator(hass, api, device["code"])
        await coordinator.async_config_entry_first_refresh()
        coordinators.append(coordinator)
    
    async_add_entities(
        [RemicaClimate(coordinator, device) for coordinator, device in zip(coordinators, thermostats)],
        True,
    )

class RemicaDataCoordinator(DataUpdateCoordinator):
    """Class to manage fetching Remica data."""

    def __init__(self, hass: HomeAssistant, api: RemicaAPI, device_id: str) -> None:
        """Initialize the data coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{device_id}",
            update_interval=SCAN_INTERVAL,
        )
        self._api = api
        self._device_id = device_id

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from API endpoint."""
        return await self._api.get_device_status(self._device_id)

    async def set_hvac_state(self, state: str, mode: str = "manual") -> None:
        """Set the HVAC state."""
        payload = [
            {"name": "state", "value": state},
            {"name": "mode", "value": mode}
        ]
        await self._api.set_device_state(self._device_id, payload)

    async def set_temperature(self, temperature: float) -> None:
        """Set the target temperature."""
        payload = [
            {"name": "setpoint", "value": str(temperature)}
        ]
        await self._api.set_device_state(self._device_id, payload)

class RemicaClimate(CoordinatorEntity, ClimateEntity):
    """Representation of a Remica climate device.
    
    HVAC Modes:
    - OFF: System is off
    - AUTO: System on with automatic scheduling (mode: auto)
    - HEAT: System on with manual control (mode: manual)
    
    Note: Heating vs cooling is determined automatically by date/season.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "remica_thermostat"
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
    )
    _attr_min_temp = 7
    _attr_max_temp = 32

    def __init__(self, coordinator: RemicaDataCoordinator, device: dict) -> None:
        """Initialize the climate device."""
        super().__init__(coordinator)
        self._device_code = device["code"]
        self._attr_unique_id = f"remica_climate_{device['code']}"
        self._attr_name = device.get("name", f"Remica Climate {device['code']}")

    @property
    def current_temperature(self) -> float | None:
        """Return the current temperature."""
        if self.coordinator.data.get("temperature"):
            return float(self.coordinator.data["temperature"])
        return None

    @property
    def target_temperature(self) -> float | None:
        """Return the temperature we try to reach."""
        if self.coordinator.data.get("setpoint"):
            return float(self.coordinator.data["setpoint"])
        return None

    @property
    def hvac_mode(self) -> HVACMode:
        """Return hvac operation mode.
        
        - OFF: state is off
        - AUTO: state is on and mode is auto (scheduled)
        - HEAT: state is on and mode is manual
        """
        if self.coordinator.data.get("state") == "off":
            return HVACMode.OFF
        
        if self.coordinator.data.get("mode") == "auto":
            return HVACMode.AUTO
        return HVACMode.HEAT

    @property
    def hvac_action(self):
        """Return the current HVAC action (heating/cooling/idle)."""
        from homeassistant.components.climate import HVACAction
        
        if self.coordinator.data.get("state") == "off":
            return HVACAction.OFF
        
        # Check if actively heating/cooling based on output
        if self.coordinator.data.get("output") == "on":
            if self.coordinator.data.get("climatisation_mode") == "summer":
                return HVACAction.COOLING
            return HVACAction.HEATING
        
        return HVACAction.IDLE

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return

        await self.coordinator.set_temperature(temperature)
        await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target hvac mode.
        
        - OFF: Turn off the thermostat
        - AUTO: Turn on with automatic scheduling
        - HEAT: Turn on with manual control
        """
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.set_hvac_state("off", "manual")
        elif hvac_mode == HVACMode.AUTO:
            await self.coordinator.set_hvac_state("on", "auto")
        else:  # HEAT (manual on)
            await self.coordinator.set_hvac_state("on", "manual")
        
        await self.coordinator.async_request_refresh() 