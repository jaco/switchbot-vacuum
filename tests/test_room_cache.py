"""Room cache restoration and safe refresh tests."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.switchbot_vacuum.const import (
    CONF_CACHED_ROOMS, DEVICE_TYPE_K10, DEVICE_TYPE_K10PRO,
    DEVICE_TYPE_K10_COMBO, DEVICE_TYPE_S10,
)
from custom_components.switchbot_vacuum.coordinator import SwitchBotS10Coordinator


@pytest.mark.parametrize("model", [DEVICE_TYPE_S10, DEVICE_TYPE_K10, DEVICE_TYPE_K10PRO, DEVICE_TYPE_K10_COMBO])
@patch("homeassistant.helpers.frame.report_usage")
def test_rooms_survive_restart_and_failed_discovery(_frame, model):
    hass = MagicMock()
    entry = MagicMock()
    entry.data = {"device_type": model, "device_mac": "AABBCCDDEEFF"}
    entry.options = {"other_option": "retained"}
    coordinator = SwitchBotS10Coordinator(hass, entry)
    rooms = {"ROOM_001": "Kitchen"} if model == DEVICE_TYPE_S10 else {"room1": "Kitchen"}
    coordinator._set_rooms(rooms)
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, options={"other_option": "retained", CONF_CACHED_ROOMS: rooms}
    )
    entry.options = hass.config_entries.async_update_entry.call_args.kwargs["options"]
    restored = SwitchBotS10Coordinator(hass, entry)
    assert restored._rooms == rooms
    restored._set_rooms({})  # An unsuccessful or empty discovery must not erase the cache.
    assert restored._rooms == rooms
    hass.config_entries.async_update_entry.assert_called_once()
    restored._set_rooms({key: "Renamed" for key in rooms})
    assert restored._rooms != rooms


@patch("homeassistant.helpers.frame.report_usage")
def test_invalid_cache_is_ignored(_frame):
    entry = MagicMock()
    entry.options = {CONF_CACHED_ROOMS: {"bad": "Bad", "ROOM_001": None}}
    assert SwitchBotS10Coordinator(MagicMock(), entry)._rooms == {}


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_failed_background_refresh_keeps_rooms(_frame):
    entry = MagicMock()
    entry.options = {CONF_CACHED_ROOMS: {"ROOM_001": "Kitchen"}}
    coordinator = SwitchBotS10Coordinator(MagicMock(), entry)
    coordinator.async_refresh_rooms = AsyncMock(side_effect=TimeoutError)
    await coordinator._background_room_refresh()
    assert coordinator._rooms == {"ROOM_001": "Kitchen"}
