"""Platform for Remica Home valve/relay (coil) switches.

The Remica modbus controller exposes the individual zone valves, the fancoil
speed relays and the system master as "coil" devices. They are hidden in the
Remica UI unless advanced mode is enabled, but the gateway always returns them
via /devices?includeHidden=true.

Exposing them as Home Assistant switches makes manual, per-zone control
possible (e.g. open the bedroom valve so the running fancoil actually delivers
to it). Driving these directly bypasses Remica's own zone logic, so they are
intended for deliberate automation - see the README.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from . import DOMAIN, RemicaAPI

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=30)


def is_coil(device: dict) -> bool:
    """Check if device is a controllable coil (valve / relay)."""
    return device.get("type", {}).get("model") == "coil"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Remica Home valve switches."""
    api: RemicaAPI = hass.data[DOMAIN][entry.entry_id]

    devices = await api.get_devices()
    coils = [d for d in devices if is_coil(d)]

    _LOGGER.debug("Found %d coil/valve devices", len(coils))

    switches: list[SwitchEntity] = []
    for device in coils:
        coordinator = RemicaCoilCoordinator(hass, api, device["code"])
        try:
            await coordinator.async_config_entry_first_refresh()
        except Exception as err:  # pylint: disable=broad-except
            # Don't let one unreadable coil abort the whole platform.
            _LOGGER.warning(
                "Skipping valve %s: initial refresh failed: %s",
                device.get("name", device["code"]),
                err,
            )
            continue
        switches.append(RemicaValveSwitch(coordinator, device))

    async_add_entities(switches, True)


class RemicaCoilCoordinator(DataUpdateCoordinator):
    """Coordinator for a single coil/valve device."""

    def __init__(self, hass: HomeAssistant, api: RemicaAPI, device_id: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_coil_{device_id}",
            update_interval=SCAN_INTERVAL,
        )
        self._api = api
        self._device_id = device_id

    async def _async_update_data(self) -> dict[str, Any]:
        return await self._api.get_device_status(self._device_id)

    async def set_state(self, on: bool) -> None:
        """Open/close the valve (turn the relay on/off)."""
        payload = [{"name": "state", "value": "on" if on else "off"}]
        await self._api.set_device_state(self._device_id, payload)


class RemicaValveSwitch(CoordinatorEntity, SwitchEntity):
    """A Remica zone valve / relay exposed as a switch."""

    _attr_has_entity_name = True
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator: RemicaCoilCoordinator, device: dict) -> None:
        super().__init__(coordinator)
        self._device_code = device["code"]
        self._attr_unique_id = f"remica_valve_{device['code']}"
        self._attr_name = device.get("name", f"Remica Valve {device['code']}")
        # Valves get a valve icon; fancoil speed relays a fan icon.
        name = (self._attr_name or "").lower()
        if "fancoil" in name and name.startswith("v"):
            self._attr_icon = "mdi:fan"
        else:
            self._attr_icon = "mdi:pipe-valve"

    @property
    def is_on(self) -> bool | None:
        state = self.coordinator.data.get("state")
        if state is None:
            return None
        return state == "on"

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        return self.coordinator.data.get("availability") != "offline"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.set_state(True)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.set_state(False)
        await self.coordinator.async_request_refresh()
