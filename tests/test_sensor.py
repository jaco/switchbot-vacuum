"""Tests for the SwitchBot Vacuum room sensor entities."""
from __future__ import annotations

from unittest.mock import MagicMock
from types import SimpleNamespace

import pytest

from custom_components.switchbot_vacuum.sensor import (
    SwitchBotRoomSensor,
    SwitchBotVacuumBattery,
    async_setup_entry,
)
from custom_components.switchbot_vacuum.const import DOMAIN, SUPPORTED_DEVICE_TYPES


@pytest.fixture
def mock_coordinator():
    """Create a mock coordinator with rooms."""
    coord = MagicMock()
    coord.data = {
        "rooms": {"ROOM_001": "Table", "ROOM_013": "Kitchen"},
    }
    coord.device_mac = "AABBCCDDEEFF"
    coord.device_name = "S10"
    return coord


@pytest.mark.parametrize("battery", [0, 42, 100, None])
def test_battery_sensor(mock_coordinator, battery):
    """Report the coordinator's battery value through a dedicated sensor."""
    mock_coordinator.data["battery"] = battery
    sensor = SwitchBotVacuumBattery(mock_coordinator)
    assert sensor.native_value == battery
    assert sensor.unique_id == "AABBCCDDEEFF_battery"
    assert sensor.device_class == "battery"


@pytest.mark.asyncio
@pytest.mark.parametrize("device_type", sorted(SUPPORTED_DEVICE_TYPES))
async def test_battery_created_for_each_supported_model(mock_coordinator, device_type):
    """Every supported model receives a dedicated battery sensor."""
    mock_coordinator.data["battery"] = 42
    entry = SimpleNamespace(entry_id="test", data={"device_type": device_type})
    hass = SimpleNamespace(data={DOMAIN: {"test": mock_coordinator}})
    add_entities = MagicMock()
    await async_setup_entry(hass, entry, add_entities)
    entities = add_entities.call_args_list[0].args[0]
    batteries = [entity for entity in entities if isinstance(entity, SwitchBotVacuumBattery)]
    assert len(batteries) == 1
    assert batteries[0].native_value == 42
    assert batteries[0].device_class == "battery"


class TestRoomSensor:
    """Test room sensor entity."""

    def test_sensor_name(self, mock_coordinator):
        """Test sensor name is room name."""
        sensor = SwitchBotRoomSensor(mock_coordinator, "ROOM_013", "Kitchen")
        assert sensor.name == "Kitchen"

    def test_sensor_unique_id(self, mock_coordinator):
        """Test unique_id includes device mac and room id."""
        sensor = SwitchBotRoomSensor(mock_coordinator, "ROOM_013", "Kitchen")
        assert sensor.unique_id == "AABBCCDDEEFF_room_ROOM_013"

    def test_native_value_is_room_name(self, mock_coordinator):
        """Test native value returns current room name."""
        sensor = SwitchBotRoomSensor(mock_coordinator, "ROOM_013", "Kitchen")
        assert sensor.native_value == "Kitchen"

    def test_native_value_updates_on_rename(self, mock_coordinator):
        """Test native value reflects renamed room."""
        sensor = SwitchBotRoomSensor(mock_coordinator, "ROOM_013", "Kitchen")
        mock_coordinator.data["rooms"]["ROOM_013"] = "Kuchnia"
        assert sensor.native_value == "Kuchnia"

    def test_extra_attributes_has_room_id(self, mock_coordinator):
        """Test extra attributes contain room_id."""
        sensor = SwitchBotRoomSensor(mock_coordinator, "ROOM_001", "Table")
        assert sensor.extra_state_attributes["room_id"] == "ROOM_001"

    def test_icon(self, mock_coordinator):
        """Test sensor icon."""
        sensor = SwitchBotRoomSensor(mock_coordinator, "ROOM_001", "Table")
        assert sensor.icon == "mdi:floor-plan"
