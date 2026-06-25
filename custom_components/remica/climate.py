"""Platform for Remica Home climate integration."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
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

# Fancoil fan-speed mapping between the API ("auto"/"1"/"2"/"3") and the
# Home Assistant fan_mode labels exposed to the user.
FAN_SPEED_TO_HA = {"auto": "auto", "1": "low", "2": "medium", "3": "high"}
FAN_HA_TO_SPEED = {v: k for k, v in FAN_SPEED_TO_HA.items()}
FAN_MODES = list(FAN_SPEED_TO_HA.values())


def _model(device: dict) -> str | None:
    """Return the device model, if any."""
    return device.get("type", {}).get("model")


def is_thermostat(device: dict) -> bool:
    """Check if device is a thermostat."""
    return _model(device) == "thermostat" and not device.get("hidden", False)


def is_fancoil(device: dict) -> bool:
    """Check if device is a fancoil (sequential controller)."""
    return _model(device) == "sequential" and not device.get("hidden", False)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Remica Home climate platform."""
    api: RemicaAPI = hass.data[DOMAIN][entry.entry_id]

    devices = await api.get_devices()
    thermostats = [d for d in devices if is_thermostat(d)]
    fancoils = [d for d in devices if is_fancoil(d)]

    _LOGGER.debug(
        "Found %d thermostats and %d fancoils out of %d devices",
        len(thermostats),
        len(fancoils),
        len(devices),
    )

    entities: list[ClimateEntity] = []
    for device in thermostats:
        coordinator = RemicaDataCoordinator(hass, api, device["code"])
        await coordinator.async_config_entry_first_refresh()
        entities.append(RemicaClimate(coordinator, device))

    for device in fancoils:
        coordinator = RemicaDataCoordinator(hass, api, device["code"])
        await coordinator.async_config_entry_first_refresh()
        entities.append(RemicaFancoil(coordinator, device))

    async_add_entities(entities, True)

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

    async def set_fan_speed(self, speed: str) -> None:
        """Set the fancoil fan speed (API value: auto/1/2/3)."""
        payload = [
            {"name": "speed", "value": speed}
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
    def current_humidity(self) -> float | None:
        """Return the current humidity reported by the thermostat."""
        if self.coordinator.data.get("humidity"):
            return float(self.coordinator.data["humidity"])
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose extra Remica fields that don't map to standard attributes."""
        data = self.coordinator.data
        return {
            "running_state": data.get("running_state"),
            "interruption_cause": data.get("interruption_cause"),
            "climatisation_mode": data.get("climatisation_mode"),
            "floor_temperature": data.get("temperature_floor"),
        }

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
    def hvac_action(self) -> HVACAction:
        """Return the current HVAC action (heating/cooling/idle)."""
        data = self.coordinator.data

        if data.get("state") == "off":
            return HVACAction.OFF

        # running_state is the most reliable signal that the unit is actively
        # calling for heating/cooling; fall back to output for older firmware.
        active = data.get("running_state") or data.get("output")
        if active == "on":
            if data.get("climatisation_mode") == "summer":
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


class RemicaFancoil(CoordinatorEntity, ClimateEntity):
    """Representation of the Remica fancoil (the actual air handler).

    The fancoil delivers the heating/cooling for the whole home. Unlike the
    zone thermostats it exposes a fan speed (auto/low/medium/high), so it is
    modelled as a climate entity with both target temperature and fan control.

    HVAC Modes mirror the thermostat convention:
    - OFF: state is off
    - AUTO: state on, mode auto (follows schedule)
    - HEAT: state on, mode manual (manual on; heat vs cool is seasonal)
    """

    _attr_has_entity_name = True
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    _attr_fan_modes = FAN_MODES
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
    )
    _attr_min_temp = 10
    _attr_max_temp = 30
    _attr_target_temperature_step = 0.5

    def __init__(self, coordinator: RemicaDataCoordinator, device: dict) -> None:
        """Initialize the fancoil device."""
        super().__init__(coordinator)
        self._device_code = device["code"]
        self._attr_unique_id = f"remica_fancoil_{device['code']}"
        self._attr_name = device.get("name", f"Remica Fancoil {device['code']}")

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
        """Return the current HVAC mode."""
        if self.coordinator.data.get("state") == "off":
            return HVACMode.OFF
        if self.coordinator.data.get("mode") == "auto":
            return HVACMode.AUTO
        return HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction:
        """Return whether the fancoil is actively moving air."""
        data = self.coordinator.data
        if data.get("state") == "off":
            return HVACAction.OFF

        # `output` reflects the actual running speed (0/disabled when idle).
        output = str(data.get("output", "")).lower()
        running = output not in ("", "0", "off", "disabled") or (
            data.get("running_state") == "on"
        )
        if running:
            return HVACAction.FAN
        return HVACAction.IDLE

    @property
    def fan_mode(self) -> str | None:
        """Return the selected fan speed as a Home Assistant label."""
        speed = self.coordinator.data.get("speed")
        if speed is None:
            return None
        return FAN_SPEED_TO_HA.get(str(speed))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return
        await self.coordinator.set_temperature(temperature)
        await self.coordinator.async_request_refresh()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan speed."""
        speed = FAN_HA_TO_SPEED.get(fan_mode)
        if speed is None:
            return
        await self.coordinator.set_fan_speed(speed)
        await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target hvac mode."""
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.set_hvac_state("off", "manual")
        elif hvac_mode == HVACMode.AUTO:
            await self.coordinator.set_hvac_state("on", "auto")
        else:  # HEAT (manual on)
            await self.coordinator.set_hvac_state("on", "manual")
        await self.coordinator.async_request_refresh()