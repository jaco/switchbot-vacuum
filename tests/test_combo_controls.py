"""Tests for Combo commands delegated to SwitchBot Cloud."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.vacuum import VacuumEntityFeature
from homeassistant.exceptions import HomeAssistantError

from custom_components.switchbot_vacuum.const import DEVICE_TYPE_K10_COMBO
from custom_components.switchbot_vacuum.vacuum import SwitchBotS10Vacuum


@pytest.fixture
def combo():
    """Create a Combo entity without a running cloud integration."""
    coordinator = MagicMock()
    coordinator.device_mac = "AABBCCDDEEFF"
    coordinator.device_name = "Combo"
    coordinator.entry.data = {"device_type": DEVICE_TYPE_K10_COMBO}
    coordinator.data = {"work_status": 3}
    return SwitchBotS10Vacuum(coordinator)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "service"),
    [
        ("async_start", "start"),
        ("async_pause", "pause"),
        ("async_return_to_base", "return_to_base"),
    ],
)
async def test_combo_commands(combo, method, service):
    """Route each command through the matching cloud entity."""
    with patch.object(combo, "_async_combo_service", new_callable=AsyncMock) as call:
        await getattr(combo, method)()
        call.assert_awaited_once_with(service)


@pytest.mark.asyncio
async def test_combo_fan_speed(combo):
    """Validate the speed before delegating."""
    with patch.object(combo, "_async_combo_service", new_callable=AsyncMock) as call:
        await combo.async_set_fan_speed("strong")
        call.assert_awaited_once_with("set_fan_speed", fan_speed="strong")
        with pytest.raises(HomeAssistantError):
            await combo.async_set_fan_speed("invalid")


@pytest.mark.asyncio
async def test_combo_without_cloud(combo):
    """Never send a command when the cloud entity is missing."""
    with patch.object(combo, "_combo_cloud_entity", return_value=None):
        assert combo.supported_features == VacuumEntityFeature.STATE
        with pytest.raises(HomeAssistantError):
            await combo.async_start()


@pytest.mark.asyncio
async def test_combo_room_commands_rejected(combo):
    """Never fall back to a whole-home command for a room request."""
    with pytest.raises(HomeAssistantError):
        await combo.async_clean_rooms(["Kitchen"])

