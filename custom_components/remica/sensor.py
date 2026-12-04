"""Platform for Remica Home sensor integration."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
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

# Estimated electrical draw of the fancoil *unit* by running speed, in watts.
# This is only used as a fallback when the gateway's Energy Management module
# subscription is not active (the module exposes real metered data). These are
# the fan/controller draw of a typical residential fancoil - adjust to match
# your unit's spec plate. They do NOT include any shared central plant.
FANCOIL_POWER_BY_SPEED = {
    "1": 40,   # low
    "2": 70,   # medium
    "3": 110,  # high
}
FANCOIL_POWER_DEFAULT = 70  # running but speed unknown -> assume medium

# Tariff used for the estimated cost attribute (EUR/kWh).
#
# Derived from the Remica client-portal invoices (gruporemica.es): a linear fit
# of total vs metered kWh across the consumption bills gives a marginal rate of
# ~0.13 EUR/kWh on top of a ~24 EUR/month fixed standing charge.
#
# NOTE: Remica meters *thermal* energy (district heating/cooling delivered),
# which is what this rate prices. The runtime-based estimate in this file
# approximates the fancoil's own electrical draw - a different, much smaller
# quantity - so the cost attribute is only a rough indicator, not your bill.
ELECTRICITY_RATE_PER_KWH = 0.13


def _model(device: dict) -> str | None:
    return device.get("type", {}).get("model")


def is_room_sensor(device: dict) -> bool:
    """Battery-powered Zigbee temperature/humidity sensor."""
    return _model(device) == "tt001zav20" and not device.get("hidden", False)


def is_fancoil(device: dict) -> bool:
    """The fancoil air handler (sequential controller)."""
    return _model(device) == "sequential" and not device.get("hidden", False)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Remica Home sensor platform."""
    api: RemicaAPI = hass.data[DOMAIN][entry.entry_id]

    devices = await api.get_devices()
    room_sensors = [d for d in devices if is_room_sensor(d)]
    fancoils = [d for d in devices if is_fancoil(d)]

    _LOGGER.debug(
        "Found %d room sensors and %d fancoils for sensors",
        len(room_sensors),
        len(fancoils),
    )

    sensors: list[SensorEntity] = []

    # Room temperature/humidity/battery sensors.
    for device in room_sensors:
        coordinator = RemicaStatusCoordinator(hass, api, device["code"])
        await coordinator.async_config_entry_first_refresh()
        sensors.extend(
            [
                RemicaRoomSensor(coordinator, device, "temperature"),
                RemicaRoomSensor(coordinator, device, "humidity"),
                RemicaRoomSensor(coordinator, device, "battery"),
            ]
        )

    # Energy sensors derived from the fancoil (the actual consumer).
    for device in fancoils:
        coordinator = RemicaEnergyCoordinator(hass, api, device["code"])
        await coordinator.async_config_entry_first_refresh()
        sensors.extend(
            [
                RemicaEnergySensor(coordinator, device, "energy"),
                RemicaEnergySensor(coordinator, device, "power"),
                RemicaEnergySensor(coordinator, device, "runtime_today"),
                RemicaEnergySensor(coordinator, device, "runtime_total"),
            ]
        )

    async_add_entities(sensors, True)


class RemicaStatusCoordinator(DataUpdateCoordinator):
    """Coordinator that simply mirrors a device's status."""

    def __init__(self, hass: HomeAssistant, api: RemicaAPI, device_id: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_status_{device_id}",
            update_interval=timedelta(minutes=5),
        )
        self._api = api
        self._device_id = device_id

    async def _async_update_data(self) -> dict[str, Any]:
        return await self._api.get_device_status(self._device_id)


class RemicaRoomSensor(CoordinatorEntity, SensorEntity):
    """A temperature/humidity/battery reading from a Remica room sensor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: RemicaStatusCoordinator,
        device: dict,
        sensor_type: str,
    ) -> None:
        super().__init__(coordinator)
        self._sensor_type = sensor_type
        name = device.get("name", "Remica")
        self._attr_unique_id = f"remica_{sensor_type}_{device['code']}"

        if sensor_type == "temperature":
            self._attr_name = f"{name} Temperature"
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        elif sensor_type == "humidity":
            self._attr_name = f"{name} Humidity"
            self._attr_device_class = SensorDeviceClass.HUMIDITY
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = PERCENTAGE
        elif sensor_type == "battery":
            self._attr_name = f"{name} Battery"
            self._attr_device_class = SensorDeviceClass.BATTERY
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = PERCENTAGE

    @property
    def available(self) -> bool:
        """Mark unavailable when the sensor reports itself offline."""
        if not super().available:
            return False
        availability = self.coordinator.data.get("availability")
        return availability != "offline"

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.data.get(self._sensor_type)
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None


class RemicaEnergyCoordinator(DataUpdateCoordinator):
    """Fetch fancoil status and estimate (or read) energy consumption."""

    def __init__(self, hass: HomeAssistant, api: RemicaAPI, device_id: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_energy_{device_id}",
            update_interval=timedelta(minutes=5),
        )
        self._api = api
        self._device_id = device_id
        self._last_update = None
        self._total_energy = 0.0
        self._daily_energy = 0.0
        self._daily_runtime = 0.0
        self._total_runtime = 0.0
        self._last_reset_date = dt_util.now().date()

    @staticmethod
    def _estimate_power(device_data: dict) -> float:
        """Estimate the fancoil's current power draw (watts) from its speed."""
        # Remica 2.x fancoils have no "state" property; only an explicit "off"
        # from an older gateway means the unit is off.
        if device_data.get("state") == "off":
            return 0.0

        # `output` reflects the actual running speed; 0/disabled means idle.
        output = str(device_data.get("output", "")).lower()
        if output in ("", "0", "off", "disabled"):
            return 0.0
        return FANCOIL_POWER_BY_SPEED.get(output, FANCOIL_POWER_DEFAULT)

    async def _async_update_data(self) -> dict[str, Any]:
        device_data = await self._api.get_device_status(self._device_id)

        # Prefer real metered data if the Energy Management module is active.
        real_energy = await self._api.get_energy_summary(period="today")

        now = dt_util.now()
        today = now.date()
        if today != self._last_reset_date:
            self._daily_energy = 0.0
            self._daily_runtime = 0.0
            self._last_reset_date = today

        current_power = self._estimate_power(device_data)

        # Integrate power/runtime over the elapsed interval.
        if self._last_update is not None:
            hours = (now - self._last_update).total_seconds() / 3600
            if current_power > 0:
                energy = (current_power / 1000) * hours  # kWh
                self._total_energy += energy
                self._daily_energy += energy
                self._total_runtime += hours
                self._daily_runtime += hours
        self._last_update = now

        result: dict[str, Any] = {
            **device_data,
            "current_power_w": current_power,
            "daily_energy_kwh": round(self._daily_energy, 3),
            "total_energy_kwh": round(self._total_energy, 3),
            "daily_runtime_hours": round(self._daily_runtime, 2),
            "total_runtime_hours": round(self._total_runtime, 2),
            "energy_source": "estimate",
        }

        # Overlay real metered values when available.
        if real_energy:
            energy_value = (
                real_energy.get("energy")
                or real_energy.get("consumption")
                or real_energy.get("value")
            )
            if energy_value is not None:
                try:
                    result["daily_energy_kwh"] = round(float(energy_value), 3)
                    result["energy_source"] = "metered"
                except (TypeError, ValueError):
                    pass
            result["energy_raw"] = real_energy

        return result


class RemicaEnergySensor(CoordinatorEntity, SensorEntity):
    """Representation of a Remica energy sensor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: RemicaEnergyCoordinator,
        device: dict,
        sensor_type: str,
    ) -> None:
        super().__init__(coordinator)
        self._sensor_type = sensor_type
        name = device.get("name", "Remica")
        self._attr_unique_id = f"remica_{sensor_type}_{device['code']}"

        if sensor_type == "energy":
            self._attr_name = f"{name} Daily Energy"
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_icon = "mdi:lightning-bolt"
        elif sensor_type == "power":
            self._attr_name = f"{name} Power"
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
            self._attr_icon = "mdi:flash"
        elif sensor_type == "runtime_today":
            self._attr_name = f"{name} Runtime Today"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfTime.HOURS
            self._attr_icon = "mdi:timer"
        elif sensor_type == "runtime_total":
            self._attr_name = f"{name} Total Runtime"
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_native_unit_of_measurement = UnitOfTime.HOURS
            self._attr_icon = "mdi:timer-outline"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if self._sensor_type == "energy":
            return data.get("daily_energy_kwh")
        if self._sensor_type == "power":
            return data.get("current_power_w")
        if self._sensor_type == "runtime_today":
            return data.get("daily_runtime_hours")
        if self._sensor_type == "runtime_total":
            return data.get("total_runtime_hours")
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._sensor_type != "energy":
            return None
        data = self.coordinator.data
        daily = data.get("daily_energy_kwh", 0) or 0
        return {
            "total_energy_kwh": data.get("total_energy_kwh"),
            "estimated_cost_today": round(daily * ELECTRICITY_RATE_PER_KWH, 2),
            "energy_source": data.get("energy_source"),
        }
