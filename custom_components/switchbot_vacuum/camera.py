"""Saved map camera for the SwitchBot K10+ Pro Combo."""
from __future__ import annotations

from homeassistant.components.camera import Camera
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SwitchBotS10Coordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the Combo map camera."""
    async_add_entities([SwitchBotComboMap(hass.data[DOMAIN][entry.entry_id])])


class SwitchBotComboMap(CoordinatorEntity[SwitchBotS10Coordinator], Camera):
    """Display the latest saved map rendered in Home Assistant."""

    _attr_name = "Map"

    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        """Initialise the map camera."""
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self.content_type = "image/png"
        self._attr_unique_id = f"{coordinator.device_mac}_map"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, coordinator.device_mac)})

    @property
    def available(self) -> bool:
        """Report availability once a map has been rendered."""
        return super().available and self.coordinator.combo_map_image is not None

    @property
    def extra_state_attributes(self) -> dict:
        """Describe the displayed route without exposing coordinates."""
        return {
            "map_id": self.coordinator._combo_map_id,
            "route": self.coordinator.combo_map_route,
            "robot_position_available": self.coordinator._combo_pose is not None,
        }

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return the saved map image."""
        return self.coordinator.combo_map_image
