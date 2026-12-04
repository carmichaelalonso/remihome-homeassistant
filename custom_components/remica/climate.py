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


def _season_mode(season: str | None) -> HVACMode:
    """Map Remica's climatisation_mode to the HVAC mode used for "manual on".

    Remica switches the whole home between "winter" (heating) and "summer"
    (cooling). The thermostat itself only knows on/off, so the season decides
    whether "on" means heat or cool.
    """
    return HVACMode.COOL if season == "summer" else HVACMode.HEAT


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
        data = await self._api.get_device_status(self._device_id)
        # Thermostats report the home's season; the fancoil does not. Keep the
        # last value on the API object so the fancoil can use it.
        if data.get("climatisation_mode"):
            self._api.season = data["climatisation_mode"]
        return data

    @property
    def season(self) -> str:
        """Return the home's season ("winter" or "summer")."""
        return getattr(self._api, "season", "winter")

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
    - HEAT / COOL: System on with manual control (mode: manual). Remica's
      season decides which one is offered: HEAT in winter, COOL in summer.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "remica_thermostat"
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _enable_turn_on_off_backwards_compatibility = False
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
    def _manual_mode(self) -> HVACMode:
        """HEAT in winter, COOL in summer."""
        season = self.coordinator.data.get("climatisation_mode") or self.coordinator.season
        return _season_mode(season)

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Offer only the manual mode that matches the season."""
        return [HVACMode.OFF, self._manual_mode, HVACMode.AUTO]

    @property
    def hvac_mode(self) -> HVACMode:
        """Return hvac operation mode.

        - OFF: state is off
        - AUTO: state is on and mode is auto (scheduled)
        - HEAT / COOL: state is on and mode is manual (by season)
        """
        if self.coordinator.data.get("state") == "off":
            return HVACMode.OFF

        if self.coordinator.data.get("mode") == "auto":
            return HVACMode.AUTO
        return self._manual_mode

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
        - HEAT / COOL: Turn on with manual control
        """
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.set_hvac_state("off", "manual")
        elif hvac_mode == HVACMode.AUTO:
            await self.coordinator.set_hvac_state("on", "auto")
        else:  # HEAT or COOL (manual on)
            await self.coordinator.set_hvac_state("on", "manual")

        await self.coordinator.async_request_refresh()

    async def async_turn_on(self) -> None:
        """Turn on with manual control, whatever the season."""
        await self.coordinator.set_hvac_state("on", "manual")
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self) -> None:
        """Turn the thermostat off."""
        await self.coordinator.set_hvac_state("off", "manual")
        await self.coordinator.async_request_refresh()


class RemicaFancoil(CoordinatorEntity, ClimateEntity):
    """Representation of the Remica fancoil (the actual air handler).

    Since Remica 2.x the fancoil has no "state" or "mode" property. Its only
    control is "speed": "0" is off, "auto"/"1"/"2"/"3" are on. The setpoint is
    read-only. So:

    - OFF: speed is "0"
    - HEAT / COOL: speed is not "0" (HEAT in winter, COOL in summer)
    - fan mode: auto/low/medium/high sets the speed and turns the fancoil on
    """

    _attr_has_entity_name = True
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_fan_modes = FAN_MODES
    _attr_supported_features = (
        ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(self, coordinator: RemicaDataCoordinator, device: dict) -> None:
        """Initialize the fancoil device."""
        super().__init__(coordinator)
        self._device_code = device["code"]
        self._attr_unique_id = f"remica_fancoil_{device['code']}"
        self._attr_name = device.get("name", f"Remica Fancoil {device['code']}")
        # Speed to go back to when the fancoil is turned on again.
        self._last_speed = "auto"

    @property
    def _speed(self) -> str:
        """Return the selected speed ("0" when off or unknown)."""
        data = self.coordinator.data
        # Older gateways had an explicit state; honour it when present.
        if data.get("state") == "off":
            return "0"
        speed = data.get("speed")
        return "0" if speed is None else str(speed).lower()

    @property
    def _on_mode(self) -> HVACMode:
        """HEAT in winter, COOL in summer."""
        return _season_mode(self.coordinator.season)

    @property
    def current_temperature(self) -> float | None:
        """Return the current temperature."""
        if self.coordinator.data.get("temperature"):
            return float(self.coordinator.data["temperature"])
        return None

    @property
    def target_temperature(self) -> float | None:
        """Return the (read-only) setpoint, if the gateway reports one."""
        if self.coordinator.data.get("setpoint"):
            return float(self.coordinator.data["setpoint"])
        return None

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Off, or on in the mode that matches the season."""
        return [HVACMode.OFF, self._on_mode]

    @property
    def hvac_mode(self) -> HVACMode:
        """Return the current HVAC mode."""
        if self._speed in ("0", "off", ""):
            return HVACMode.OFF
        return self._on_mode

    @property
    def hvac_action(self) -> HVACAction:
        """Return whether the fancoil is actively moving air."""
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF

        # `output` is the speed the fan runs at now ("0" when idle).
        output = str(self.coordinator.data.get("output", "")).lower()
        if output in ("", "0", "off", "disabled", "none"):
            return HVACAction.IDLE
        if self._on_mode == HVACMode.COOL:
            return HVACAction.COOLING
        return HVACAction.HEATING

    @property
    def fan_mode(self) -> str | None:
        """Return the selected fan speed as a Home Assistant label."""
        return FAN_SPEED_TO_HA.get(self._speed)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the raw Remica fields."""
        data = self.coordinator.data
        return {
            "speed": data.get("speed"),
            "output": data.get("output"),
            "workload": data.get("workload"),
            "climatisation_mode": self.coordinator.season,
        }

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan speed. This also turns the fancoil on."""
        speed = FAN_HA_TO_SPEED.get(fan_mode)
        if speed is None:
            return
        self._last_speed = speed
        await self.coordinator.set_fan_speed(speed)
        await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target hvac mode."""
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        else:
            await self.async_turn_on()

    async def async_turn_on(self) -> None:
        """Turn the fancoil on at the last used speed."""
        await self.coordinator.set_fan_speed(self._last_speed)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self) -> None:
        """Turn the fancoil off (speed 0)."""
        if self._speed not in ("0", "off", ""):
            self._last_speed = self._speed
        await self.coordinator.set_fan_speed("0")
        await self.coordinator.async_request_refresh()
