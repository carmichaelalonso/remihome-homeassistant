"""The Remica Home integration."""
from __future__ import annotations

import logging
from typing import Any
import urllib.parse

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, CONF_URL, Platform

CONF_HOME_ID = "home_id"
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

DOMAIN = "remica"
PLATFORMS: list[Platform] = [Platform.CLIMATE, Platform.SENSOR]

_LOGGER = logging.getLogger(__name__)

class RemicaAPI:
    """Remica API client."""

    def __init__(self, url: str, username: str, password: str, home_id: str) -> None:
        """Initialize the API client."""
        self._url = url.rstrip("/")  # Remove trailing slash if present
        self._username = username
        self._password = password
        self._home_id = home_id
        self._session = aiohttp.ClientSession()
        self._devices = {}

    async def authenticate(self) -> None:
        """Authenticate with the Remica API."""
        login_data = {
            "username": self._username,
            "password": self._password,
            "login": "Accede"
        }
        
        # First login request
        async with self._session.post(
            f"{self._url}/proxy/login",
            headers={
                "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "content-type": "application/x-www-form-urlencoded",
            },
            data=urllib.parse.urlencode(login_data),
            allow_redirects=False,
        ) as response:
            if response.status != 302:
                raise InvalidAuth("Login failed")
            
            # The cookie is automatically handled by the session

        # Follow the redirect to complete authentication
        async with self._session.get(
            f"{self._url}/",
            headers={
                "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        ) as response:
            if response.status != 200:
                raise InvalidAuth("Failed to complete authentication")

    async def get_devices(self) -> list[dict[str, Any]]:
        """Get list of devices."""
        async with self._session.get(
            f"{self._url}/{self._home_id}/RemicaHome/devices",
            headers={"accept": "application/json;charset=utf8"},
        ) as response:
            if response.status == 401:
                # Try to re-authenticate
                await self.authenticate()
                return await self.get_devices()
            return await response.json()

    async def get_device_status(self, device_code: str) -> dict[str, Any]:
        """Get device status."""
        async with self._session.get(
            f"{self._url}/{self._home_id}/RemicaHome/devices/{device_code}/status",
            headers={"accept": "application/json;charset=utf8"},
        ) as response:
            if response.status == 401:
                # Try to re-authenticate
                await self.authenticate()
                return await self.get_device_status(device_code)
            data = await response.json()
            return {item["name"]: item["value"] for item in data}

    async def get_device_energy_data(self, device_code: str) -> dict[str, Any] | None:
        """Get device energy data if available."""
        # Try different possible endpoints for energy data
        base = f"{self._url}/{self._home_id}/RemicaHome/devices/{device_code}"
        endpoints = [
            f"{base}/energy",
            f"{base}/consumption",
            f"{base}/power",
            f"{base}/statistics",
        ]
        
        for endpoint in endpoints:
            try:
                async with self._session.get(
                    endpoint,
                    headers={"accept": "application/json;charset=utf8"},
                ) as response:
                    if response.status == 200:
                        data = await response.json()
                        _LOGGER.debug(f"Found energy data at {endpoint}: {data}")
                        return data
                    elif response.status == 401:
                        await self.authenticate()
                        return await self.get_device_energy_data(device_code)
            except Exception as e:
                _LOGGER.debug(f"Energy endpoint {endpoint} failed: {e}")
                continue
        
        return None

    async def set_device_state(self, device_code: str, state: list[dict[str, Any]]) -> None:
        """Set device state."""
        async with self._session.put(
            f"{self._url}/{self._home_id}/RemicaHome/devices/{device_code}/status",
            headers={
                "accept": "application/json;charset=utf8",
                "content-type": "application/json",
            },
            json=state,
        ) as response:
            if response.status == 401:
                # Try to re-authenticate
                await self.authenticate()
                await self.set_device_state(device_code, state)
            elif response.status != 200:
                raise ApiError(f"Failed to set device state: {response.status}")

    async def close(self) -> None:
        """Close the session."""
        await self._session.close()

class InvalidAuth(Exception):
    """Error to indicate there is invalid auth."""

class ApiError(Exception):
    """Error to indicate API call failed."""

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Remica Home from a config entry."""
    api = RemicaAPI(
        entry.data[CONF_URL],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        entry.data[CONF_HOME_ID],
    )

    try:
        await api.authenticate()
    except InvalidAuth as err:
        await api.close()
        raise ConfigEntryNotReady("Invalid authentication") from err
    except Exception as err:
        await api.close()
        raise ConfigEntryNotReady from err

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = api
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        api = hass.data[DOMAIN].pop(entry.entry_id)
        await api.close()

    return unload_ok 