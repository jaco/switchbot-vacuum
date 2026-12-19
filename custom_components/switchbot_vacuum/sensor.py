"""Sensor entities for SwitchBot Vacuum rooms."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEVICE_TYPE_K10, DEVICE_TYPE_K10PRO, DEVICE_TYPE_K10_COMBO, DOMAIN, ERROR_CODES, WORK_STATUS_FAULT
from .coordinator import SwitchBotS10Coordinator
from .combo_private import combo_error_type

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CleanSummaryDescription(SensorEntityDescription):
    """Description for clean summary sensor."""
    summary_key: str = ""
    scale: float = 1.0


CLEAN_SUMMARY_SENSORS: list[CleanSummaryDescription] = [
    CleanSummaryDescription(
        key="clean_area",
        summary_key="clean_area",
        name="Clean Area",
        native_unit_of_measurement="m²",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:floor-plan",
        scale=1.0,
    ),
    CleanSummaryDescription(
        key="total_area",
        summary_key="total_area",
        name="Total Area",
        native_unit_of_measurement="m²",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:floor-plan",
        scale=1.0,
    ),
    CleanSummaryDescription(
        key="clean_time",
        summary_key="clean_time_ms",
        name="Clean Time",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        scale=0.001,
    ),
    CleanSummaryDescription(
        key="duration",
        summary_key="duration",
        name="Session Duration",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        scale=0.001,
    ),
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up room sensor entities."""
    coordinator: SwitchBotS10Coordinator = hass.data[DOMAIN][entry.entry_id]
    device_type = entry.data.get("device_type", "")

    entities: list[SensorEntity] = [SwitchBotVacuumBattery(coordinator)]
    if device_type == DEVICE_TYPE_K10_COMBO:
        entities.append(SwitchBotComboError(coordinator))
    else:
        entities.append(SwitchBotVacuumError(coordinator))

    if device_type not in (DEVICE_TYPE_K10, DEVICE_TYPE_K10PRO, DEVICE_TYPE_K10_COMBO):
        entities.extend(
            SwitchBotCleanSummarySensor(coordinator, desc)
            for desc in CLEAN_SUMMARY_SENSORS
        )

    async_add_entities(entities)

    known_room_ids: set[str] = set()

    @callback
    def _async_add_new_rooms() -> None:
        """Add sensor entities for newly discovered rooms."""
        rooms = coordinator.data.get("rooms", {})
        new_entities = []
        for room_id, room_name in rooms.items():
            if room_id not in known_room_ids:
                known_room_ids.add(room_id)
                new_entities.append(
                    SwitchBotRoomSensor(coordinator, room_id, room_name)
                )
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_rooms()
    coordinator.async_add_listener(_async_add_new_rooms)


class SwitchBotVacuumBattery(
    CoordinatorEntity[SwitchBotS10Coordinator], SensorEntity
):
    """Battery level reported by the vacuum."""

    _attr_has_entity_name = True
    _attr_name = "Battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_mac}_battery"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_mac)},
        )

    @property
    def native_value(self) -> int | None:
        """Return the reported battery percentage."""
        return self.coordinator.data.get("battery")


class SwitchBotRoomSensor(CoordinatorEntity[SwitchBotS10Coordinator], SensorEntity):
    """Sensor representing a room known to the vacuum."""

    def __init__(
        self,
        coordinator: SwitchBotS10Coordinator,
        room_id: str,
        room_name: str,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._room_id = room_id
        self._attr_unique_id = f"{coordinator.device_mac}_room_{room_id}"
        self._attr_name = room_name
        self._attr_icon = "mdi:floor-plan"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_mac)},
        )

    @property
    def available(self) -> bool:
        """Mark a removed room unavailable."""
        return super().available and self._room_id in self.coordinator.data.get("rooms", {})

    @property
    def native_value(self) -> str:
        """Return room name (updates if renamed in app)."""
        rooms = self.coordinator.data.get("rooms", {})
        return rooms.get(self._room_id, self._room_id)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Return room ID as attribute."""
        return {"room_id": self._room_id}


class SwitchBotCleanSummarySensor(CoordinatorEntity[SwitchBotS10Coordinator], SensorEntity):
    """Sensor for S10 clean summary metrics."""

    entity_description: CleanSummaryDescription

    def __init__(
        self,
        coordinator: SwitchBotS10Coordinator,
        description: CleanSummaryDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.device_mac}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_mac)},
        )

    @property
    def native_value(self) -> float | None:
        """Return the sensor value."""
        summary = self.coordinator.data.get("clean_summary", {})
        if not isinstance(summary, dict):
            return None
        raw = summary.get(self.entity_description.summary_key)
        if raw is None:
            return None
        return round(raw * self.entity_description.scale, 1)


class SwitchBotComboError(CoordinatorEntity[SwitchBotS10Coordinator], SensorEntity):
    """Report errors from the Combo's private status response."""

    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_mac}_error"
        self._attr_name = "Error"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, coordinator.device_mac)})

    @property
    def available(self) -> bool:
        """Mark the sensor unavailable when the error list is missing."""
        return super().available and self.coordinator.data.get("combo_error_codes") is not None

    @property
    def native_value(self) -> str | None:
        """Report the first active error."""
        codes = self.coordinator.data.get("combo_error_codes")
        if codes is None:
            return None
        return combo_error_type(codes[0]) if codes else "none"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose every reported code for automations."""
        codes = self.coordinator.data.get("combo_error_codes")
        return {
            "error_codes": codes,
            "error_types": [combo_error_type(code) for code in codes] if codes is not None else None,
            "work_status": self.coordinator.data.get("work_status"),
        }


class SwitchBotVacuumError(CoordinatorEntity[SwitchBotS10Coordinator], SensorEntity):
    """Sensor showing current error type as state for automations."""

    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_mac}_error"
        self._attr_name = "Error"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_mac)},
        )

    @property
    def native_value(self) -> str:
        """Return error type string for automation triggers."""
        error_code = self.coordinator.data.get("error_code", 0)
        work_status = self.coordinator.data.get("work_status", 0)
        if error_code == 0 and work_status == WORK_STATUS_FAULT:
            return "fault"
        return _resolve_error(error_code)

    @property
    def extra_state_attributes(self) -> dict[str, str | int]:
        """Return raw error code for advanced automations."""
        error_code = self.coordinator.data.get("error_code", 0)
        return {
            "error_code": error_code,
            "error_description": ERROR_CODES.get(
                error_code, f"Unknown error {error_code}"
            ),
            "work_status": self.coordinator.data.get("work_status", 0),
        }


def _resolve_error(error_code: int) -> str:
    """Map error code to string, logging unknown codes."""
    if error_code in ERROR_CODES:
        return ERROR_CODES[error_code]
    _LOGGER.warning(
        "Unknown SwitchBot vacuum error code %d — please report this",
        error_code,
    )
    return f"error_{error_code}"


