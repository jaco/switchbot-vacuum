"""Binary sensor entities for SwitchBot Vacuum."""
from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .combo_api import combo_problem_status
from .combo_private import combo_error_type
from .const import DEVICE_TYPE_K10_COMBO, DOMAIN, ERROR_CODES, NON_ERROR_STATUS_CODES, WORK_STATUS_FAULT
from .coordinator import SwitchBotS10Coordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensor entities."""
    coordinator: SwitchBotS10Coordinator = hass.data[DOMAIN][entry.entry_id]
    if entry.data.get("device_type") == DEVICE_TYPE_K10_COMBO:
        async_add_entities([SwitchBotComboProblem(coordinator)])
        return
    async_add_entities([SwitchBotVacuumProblem(coordinator)])


class SwitchBotVacuumProblem(
    CoordinatorEntity[SwitchBotS10Coordinator], BinarySensorEntity
):
    """Binary sensor that is ON when the vacuum has any error."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_mac}_problem"
        self._attr_name = "Problem"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_mac)},
        )

    @property
    def is_on(self) -> bool:
        """Return True if there is an active error."""
        error_code = self.coordinator.data.get("error_code", 0)
        work_status = self.coordinator.data.get("work_status", 0)
        return error_code not in NON_ERROR_STATUS_CODES or work_status == WORK_STATUS_FAULT

    @property
    def extra_state_attributes(self) -> dict[str, str | int]:
        """Return error details."""
        error_code = self.coordinator.data.get("error_code", 0)
        error_type = ERROR_CODES.get(error_code, f"error_{error_code}")
        return {
            "error_code": error_code,
            "error_type": error_type,
        }

class SwitchBotComboProblem(CoordinatorEntity[SwitchBotS10Coordinator], BinarySensorEntity):
    """Report the Combo's active errors."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_mac}_problem"
        self._attr_name = "Problem"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, coordinator.device_mac)})

    @property
    def available(self) -> bool:
        """Avoid reporting a healthy state when status is unavailable."""
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        """Use the private error list, with public status as a fallback."""
        codes = self.coordinator.data.get("combo_error_codes")
        public_problem = combo_problem_status(self.coordinator.data.get("combo_working_status"))
        if codes is not None:
            return bool(codes) or public_problem is True
        return public_problem

    @property
    def extra_state_attributes(self) -> dict:
        """Expose the reported error codes and names."""
        codes = self.coordinator.data.get("combo_error_codes")
        return {
            "error_codes": codes,
            "error_types": [combo_error_type(code) for code in codes] if codes is not None else None,
        }
