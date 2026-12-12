from __future__ import annotations

from datetime import datetime

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change

from .api import SpotloApi
from .const import CONF_API_KEY, CONF_URL
from .coordinator import SpotloConfigEntry, SpotloCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: SpotloConfigEntry) -> bool:
    api = SpotloApi(async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_API_KEY])
    coordinator = SpotloCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    async def refresh(_: datetime) -> None:
        # Entities first, so a slow server cannot delay the end of a selling window.
        coordinator.async_update_listeners()
        await coordinator.async_refresh()

    # Sensors switch interval from memory on the quarter hour.
    entry.async_on_unload(async_track_time_change(hass, refresh, minute=(0, 15, 30, 45), second=5))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SpotloConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
