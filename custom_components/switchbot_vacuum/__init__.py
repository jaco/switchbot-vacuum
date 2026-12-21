"""The SwitchBot Vacuum integration."""
from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant

from .const import DEVICE_TYPE_K10_COMBO, DOMAIN
from .coordinator import SwitchBotS10Coordinator

PLATFORMS: list[Platform] = [Platform.VACUUM, Platform.SENSOR, Platform.BINARY_SENSOR,
                             Platform.BUTTON, Platform.SELECT]

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Serve the optional dashboard card without registering a dashboard resource."""
    await hass.http.async_register_static_paths([
        StaticPathConfig(
            "/switchbot_vacuum_static", str(Path(__file__).parent / "frontend"), False
        )
    ])
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up SwitchBot Vacuum from a config entry."""
    coordinator = SwitchBotS10Coordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    if entry.data.get("device_type") == DEVICE_TYPE_K10_COMBO:
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, coordinator.async_stop_combo_routes)
        )
    platforms = [Platform.VACUUM, Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CAMERA, Platform.SELECT] if entry.data.get("device_type") == DEVICE_TYPE_K10_COMBO else PLATFORMS
    await hass.config_entries.async_forward_entry_setups(entry, platforms)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    platforms = [Platform.VACUUM, Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CAMERA, Platform.SELECT] if entry.data.get("device_type") == DEVICE_TYPE_K10_COMBO else PLATFORMS
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, platforms):
        coordinator = hass.data[DOMAIN][entry.entry_id]
        if entry.data.get("device_type") == DEVICE_TYPE_K10_COMBO:
            await coordinator.async_stop_combo_routes()
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
