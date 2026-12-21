"""Vacuum entity for SwitchBot Vacuum."""
from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.components.vacuum import (
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CMD_CHANGE_MODE,
    CMD_CLEAN,
    CMD_CONTROL,
    CMD_GO_CHARGE,
    DEVICE_TYPE_K10,
    DEVICE_TYPE_K10PRO,
    DEVICE_TYPE_K10_COMBO,
    DEVICE_TYPE_S10,
    DEVICE_TYPE_TO_MODEL,
    DOMAIN,
    FAN_SPEED_LIST,
    FAN_SPEEDS,
    K10_FAN_LEVEL_TO_SPEED,
    K10_FAN_SPEED_LIST,
    K10_FAN_SPEEDS,
    K10_WORK_STATUS_CHARGING,
    K10_WORK_STATUS_CLEANING,
    K10_WORK_STATUS_CLEANING_2,
    K10_WORK_STATUS_CLEANING_3,
    K10_WORK_STATUS_COLLECTING_DUST,
    K10_WORK_STATUS_DOCKED,
    K10_WORK_STATUS_GO_CHARGE,
    K10_WORK_STATUS_PAUSED,
    K10_WORK_STATUS_STANDBY,
)
from .combo_api import ComboApiError
from .combo_settings import COMBO_SUCTION
from .combo_private import room_clean_parameters
from .coordinator import SwitchBotS10Coordinator
from .k10_api import K10ProtocolError

_LOGGER = logging.getLogger(__name__)

# K10+ native WorkingStatus values -> HA activity
K10_STATUS_TO_ACTIVITY = {
    K10_WORK_STATUS_STANDBY: VacuumActivity.IDLE,            # 0  fallback
    K10_WORK_STATUS_CLEANING: VacuumActivity.CLEANING,       # 1  DefaultClean
    K10_WORK_STATUS_CLEANING_2: VacuumActivity.CLEANING,     # 2  cleaning variant
    K10_WORK_STATUS_CLEANING_3: VacuumActivity.CLEANING,     # 3  cleaning variant
    K10_WORK_STATUS_PAUSED: VacuumActivity.PAUSED,           # 4
    K10_WORK_STATUS_GO_CHARGE: VacuumActivity.RETURNING,     # 5  isGoCharging
    K10_WORK_STATUS_CHARGING: VacuumActivity.DOCKED,         # 6  isCharging
    K10_WORK_STATUS_DOCKED: VacuumActivity.DOCKED,           # 7  isDocking
    K10_WORK_STATUS_COLLECTING_DUST: VacuumActivity.DOCKED,  # 11 isCollectingDust
}

# S10 native work_status values -> HA activity (confirmed from real API + APK SweeperUtil.smali)
S10_STATUS_TO_ACTIVITY = {
    2: VacuumActivity.DOCKED,    # charging ✓
    3: VacuumActivity.DOCKED,    # charge done
    4: VacuumActivity.CLEANING,  # launching
    5: VacuumActivity.CLEANING,  # wetting mop
    6: VacuumActivity.CLEANING,  # exploring / room mapping
    7: VacuumActivity.RETURNING, # relocating ✓ (brief during return)
    8: VacuumActivity.CLEANING,  # sweeping+mopping
    9: VacuumActivity.CLEANING,  # sweeping ✓
    10: VacuumActivity.CLEANING, # mopping
    11: VacuumActivity.PAUSED,   # paused ✓
    12: VacuumActivity.CLEANING, # escaping trap
    13: VacuumActivity.ERROR,    # fault
    14: VacuumActivity.RETURNING,# backing to mop wash station
    15: VacuumActivity.RETURNING,# backing to charge ✓
    16: VacuumActivity.DOCKED,   # deeply washing mop
    17: VacuumActivity.DOCKED,   # collecting sewage
    18: VacuumActivity.DOCKED,   # filling clean water
    19: VacuumActivity.RETURNING,# collecting dust at base ✓ (before charging)
    20: VacuumActivity.DOCKED,   # drying mop ✓
    21: VacuumActivity.IDLE,     # sleeping
    23: VacuumActivity.CLEANING, # remote control
    25: VacuumActivity.RETURNING,# backing to dock for shutdown
}

FAN_LEVEL_TO_SPEED = {v: k for k, v in FAN_SPEEDS.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up vacuum entity."""
    coordinator: SwitchBotS10Coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([SwitchBotS10Vacuum(coordinator)])

    platform = entity_platform.async_get_current_platform()

    platform.async_register_entity_service(
        "clean_rooms",
        {
            vol.Required("rooms"): vol.All([str], vol.Length(min=1)),
            vol.Optional("mode"): vol.In(
                ["sweep", "mop", "sweep_mop"]
            ),
            vol.Optional("fan_level"): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=4)
            ),
            vol.Optional("water_level"): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=3)
            ),
            vol.Optional("times", default=1): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=2)
            ),
            vol.Optional("force_order", default=True): bool,
        },
        "async_clean_rooms",
    )
    platform.async_register_entity_service(
        "clean_zone",
        {
            vol.Required("map_id"): str,
            **{vol.Required(key): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
               for key in ("left", "top", "right", "bottom")},
            vol.Optional("mode", default="sweep"): vol.In(["sweep", "mop"]),
            vol.Optional("fan_level", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
            vol.Optional("times", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=2)),
        },
        "async_clean_zone",
    )

    platform.async_register_entity_service(
        "add_dark_carpet",
        {vol.Required("map_id"): str,
         **{vol.Required(key): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
            for key in ("left", "top", "right", "bottom")}},
        "async_add_dark_carpet",
    )
    platform.async_register_entity_service(
        "update_dark_carpet",
        {vol.Required("map_id"): str, vol.Required("marker_id"): str,
         **{vol.Required(key): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
            for key in ("left", "top", "right", "bottom")}},
        "async_update_dark_carpet",
    )
    platform.async_register_entity_service(
        "add_light_carpet",
        {vol.Required("map_id"): str,
         **{vol.Required(key): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
            for key in ("left", "top", "right", "bottom")}},
        "async_add_light_carpet",
    )
    platform.async_register_entity_service(
        "update_light_carpet",
        {vol.Required("map_id"): str, vol.Required("marker_id"): str,
         **{vol.Required(key): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
            for key in ("left", "top", "right", "bottom")}},
        "async_update_light_carpet",
    )
    platform.async_register_entity_service(
        "remove_carpet", {vol.Required("map_id"): str, vol.Required("marker_id"): str},
        "async_remove_carpet",
    )
    platform.async_register_entity_service(
        "list_carpet_areas", {vol.Required("map_id"): str}, "async_list_carpet_areas",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        "carpet_editor_data", {}, "async_carpet_editor_data",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        "save_carpet_edit",
        {
            vol.Required("map_id"): str,
            vol.Required("revision"): str,
            vol.Required("operation"): vol.In(["add", "update", "remove"]),
            vol.Optional("marker_id"): str,
            vol.Optional("carpet_type"): vol.In(["light", "dark"]),
            **{vol.Optional(key): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
               for key in ("left", "top", "right", "bottom")},
        },
        "async_save_carpet_edit",
    )

    platform.async_register_entity_service(
        "clean_combo",
        {
            vol.Required("mode"): vol.In(["sweep", "mop"]),
            vol.Required("fan_level"): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
            vol.Required("times", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=2639999)),
        },
        "async_clean_combo",
    )
    platform.async_register_entity_service(
        "list_combo_scenes", {}, "async_list_combo_scenes",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        "run_combo_scene", {vol.Required("scene_id"): str}, "async_run_combo_scene",
    )
    platform.async_register_entity_service(
        "set_combo_parameters",
        {
            vol.Required("fan_level"): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
            vol.Required("times", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=2639999)),
        },
        "async_set_combo_parameters",
    )
    platform.async_register_entity_service(
        "set_combo_volume",
        {vol.Required("volume"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100))},
        "async_set_combo_volume",
    )

    platform.async_register_entity_service(
        "force_refresh",
        {},
        "async_force_refresh",
    )


class SwitchBotS10Vacuum(CoordinatorEntity[SwitchBotS10Coordinator], StateVacuumEntity):
    """SwitchBot Vacuum vacuum entity."""

    _attr_supported_features = (
        VacuumEntityFeature.STATE
        | VacuumEntityFeature.START
        | VacuumEntityFeature.STOP
        | VacuumEntityFeature.PAUSE
        | VacuumEntityFeature.RETURN_HOME
        | VacuumEntityFeature.FAN_SPEED
        | VacuumEntityFeature.SEND_COMMAND
    )
    def __init__(self, coordinator: SwitchBotS10Coordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_mac}_vacuum"
        self._attr_name = coordinator.device_name or "SwitchBot Vacuum"
        device_type = coordinator.entry.data.get("device_type", DEVICE_TYPE_S10)
        self._is_k10 = device_type == DEVICE_TYPE_K10
        self._attr_fan_speed_list = K10_FAN_SPEED_LIST if self._is_k10 else FAN_SPEED_LIST
        self._is_k10_pro = device_type == DEVICE_TYPE_K10PRO
        self._is_combo = device_type == DEVICE_TYPE_K10_COMBO
        if self._is_combo:
            self._attr_supported_features = (
                VacuumEntityFeature.STATE | VacuumEntityFeature.START
                | VacuumEntityFeature.PAUSE | VacuumEntityFeature.RETURN_HOME
                | VacuumEntityFeature.FAN_SPEED
            )
            self._attr_fan_speed_list = K10_FAN_SPEED_LIST
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_mac)},
            name=coordinator.device_name or "SwitchBot Vacuum",
            manufacturer="SwitchBot",
            model=DEVICE_TYPE_TO_MODEL.get(device_type, device_type),
            sw_version=coordinator.data.get("firmware", ""),
        )

    async def _async_combo_command(self, command: str, parameter: Any = "default") -> None:
        """Use this integration's own SwitchBot API client."""
        try:
            await self.coordinator.async_combo_command(command, parameter)
        except ComboApiError as exc:
            raise HomeAssistantError(str(exc)) from None

    @property
    def activity(self) -> VacuumActivity | None:
        """Return current activity."""
        status = self.coordinator.data.get("work_status", 0)
        if self._is_combo:
            if self.coordinator.data.get("combo_error_codes"):
                return VacuumActivity.ERROR
            public_status = self.coordinator.data.get("combo_working_status")
            if public_status:
                return {
                    "StandBy": VacuumActivity.IDLE,
                    "Clearing": VacuumActivity.CLEANING,
                    "Paused": VacuumActivity.PAUSED,
                    "GotoChargeBase": VacuumActivity.RETURNING,
                    "Charging": VacuumActivity.DOCKED,
                    "ChargeDone": VacuumActivity.DOCKED,
                    "Dormant": VacuumActivity.IDLE,
                    "InTrouble": VacuumActivity.ERROR,
                    "InRemoteControl": VacuumActivity.CLEANING,
                    "InDustCollecting": VacuumActivity.DOCKED,
                }.get(public_status)
            # Observed while charging (2), charge complete (3), sweeping (9)
            # paused (11), and returning to the dock (15).
            return {2: VacuumActivity.DOCKED, 3: VacuumActivity.DOCKED,
                    9: VacuumActivity.CLEANING, 11: VacuumActivity.PAUSED,
                    15: VacuumActivity.RETURNING}.get(status)
        if self._is_k10 or self._is_k10_pro:
            activity = K10_STATUS_TO_ACTIVITY.get(status)
        else:
            activity = S10_STATUS_TO_ACTIVITY.get(status)
        if activity is None:
            _LOGGER.debug("Unknown work_status=%s for %s", status, self.coordinator.device_mac)
        return activity

    @property
    def fan_speed(self) -> str | None:
        """Return current fan speed."""
        if self._is_combo:
            mode = self.coordinator.data.get("clean_mode", {})
            level = mode.get("fan_level") if isinstance(mode, dict) else None
            return next((name.lower() for name, value in COMBO_SUCTION.items()
                         if type(level) is int and level == value), None)
        mode = self.coordinator.data.get("clean_mode", {})
        if self._is_k10 or self._is_k10_pro:
            level = mode.get("fan_level", 0) if isinstance(mode, dict) else 0
            return K10_FAN_LEVEL_TO_SPEED.get(level, "quiet")
        level = mode.get("fan_level", 1) if isinstance(mode, dict) else 1
        return FAN_LEVEL_TO_SPEED.get(level, "quiet")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        mode = self.coordinator.data.get("clean_mode", {})
        summary = self.coordinator.data.get("clean_summary", {})
        attrs: dict[str, Any] = {}
        if self._is_combo:
            return {
                "work_status": self.coordinator.data.get("work_status"),
                "working_status": self.coordinator.data.get("combo_working_status"),
                "task_type": self.coordinator.data.get("combo_task_type"),
                "online_status": self.coordinator.data.get("combo_online_status"),
            }

        if isinstance(mode, dict):
            attrs["times"] = mode.get("times", 1)
        if self._is_k10 and isinstance(mode, dict):
            attrs["clean_type"] = mode.get("type")
            attrs["mopping_pad_installed"] = self.coordinator.data.get("mopping_pad_installed")
        if not self._is_k10 and not self._is_k10_pro and isinstance(mode, dict):
            attrs["water_level"] = mode.get("water_level", 1)
            attrs["clean_type"] = mode.get("type", "sweep_mop")

        if not self._is_k10 and not self._is_k10_pro and isinstance(summary, dict):
            attrs["last_clean_area"] = summary.get("clean_area", 0)
            attrs["last_clean_time"] = summary.get("clean_time", 0)

        attrs["work_status"] = self.coordinator.data.get("work_status", 0)
        attrs["rooms"] = self.coordinator.data.get("rooms", {})
        return attrs

    def _optimistic_update(self, work_status: int) -> None:
        """Immediately set expected status optimistically."""
        new_data = dict(self.coordinator.data)
        new_data["work_status"] = work_status
        self.coordinator.async_set_updated_data(new_data)

    async def async_clean_combo(self, mode: str, fan_level: int, times: int) -> None:
        """Start Combo cleaning with an explicit mode and settings."""
        if not self._is_combo:
            raise HomeAssistantError("This action is only available for the Combo")
        await self._async_combo_command("startClean", {
            "action": mode, "param": {"fanLevel": fan_level, "times": times},
        })

    async def async_list_combo_scenes(self) -> dict[str, Any]:
        """Return the account's manual SwitchBot scenes."""
        if not self._is_combo:
            raise HomeAssistantError("This action is only available for the Combo")
        try:
            return {"scenes": await self.coordinator.async_combo_scenes()}
        except ComboApiError as exc:
            raise HomeAssistantError(str(exc)) from None

    async def async_run_combo_scene(self, scene_id: str) -> None:
        """Run a manual SwitchBot scene, including all its configured actions."""
        if not self._is_combo:
            raise HomeAssistantError("This action is only available for the Combo")
        try:
            await self.coordinator.async_execute_combo_scene(scene_id)
        except ComboApiError as exc:
            raise HomeAssistantError(str(exc)) from None

    async def async_set_combo_parameters(self, fan_level: int, times: int) -> None:
        """Change the Combo's cleaning parameters without starting a clean."""
        if not self._is_combo:
            raise HomeAssistantError("This action is only available for the Combo")
        await self._async_combo_command("changeParam", {"fanLevel": fan_level, "times": times})

    async def async_set_combo_volume(self, volume: int) -> None:
        """Set the Combo's speaker volume."""
        if not self._is_combo:
            raise HomeAssistantError("This action is only available for the Combo")
        await self._async_combo_command("setVolume", str(volume))

    async def async_start(self) -> None:
        """Start cleaning."""
        if self._is_combo:
            await self.coordinator.async_combo_start()
            return
        if self._is_k10 or self._is_k10_pro:
            await self.coordinator.async_send_action(
                "StartDefaultClean", {"CleanTimes": 1}
            )
            self._optimistic_update(K10_WORK_STATUS_CLEANING)
        else:
            mode = self.coordinator.data.get("clean_mode", {})
            if not isinstance(mode, dict):
                mode = {}
            await self.coordinator.async_send_command(CMD_CLEAN, {
                "0": "clean_all",
                "1": {
                    "force_order": False,
                    "mode": {
                        "fan_level": mode.get("fan_level", 1),
                        "times": mode.get("times", 1),
                        "type": mode.get("type", "sweep_mop"),
                        "water_level": mode.get("water_level", 1),
                    },
                },
            })
            self._optimistic_update(9)  # sweeping

    async def async_stop(self, **kwargs: Any) -> None:
        """Stop cleaning."""
        if self._is_combo:
            raise HomeAssistantError("Combo controls are not yet supported")
        if self._is_k10 or self._is_k10_pro:
            await self.coordinator.async_send_action("PauseRobot")
            self._optimistic_update(K10_WORK_STATUS_PAUSED)
        else:
            await self.coordinator.async_send_command(CMD_CONTROL, {"0": "stop"})
            self._optimistic_update(11)  # paused

    async def async_pause(self) -> None:
        """Pause cleaning."""
        if self._is_combo:
            await self.coordinator.async_combo_private_command(1009, {"0": "pause"})
            return
        if self._is_k10 or self._is_k10_pro:
            await self.coordinator.async_send_action("PauseRobot")
            self._optimistic_update(K10_WORK_STATUS_PAUSED)
        else:
            await self.coordinator.async_send_command(CMD_CONTROL, {"0": "pause"})
            self._optimistic_update(11)  # paused

    async def async_return_to_base(self, **kwargs: Any) -> None:
        """Return to charging base."""
        if self._is_combo:
            await self.coordinator.async_combo_private_command(1022, {})
            return
        if self._is_k10 or self._is_k10_pro:
            await self.coordinator.async_send_action("ReturnChargeBase")
            self._optimistic_update(K10_WORK_STATUS_GO_CHARGE)
        else:
            await self.coordinator.async_send_command(CMD_GO_CHARGE, {})
            self._optimistic_update(15)  # backing to charge

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        """Set fan speed."""
        if self._is_combo:
            levels = {name.lower(): value for name, value in COMBO_SUCTION.items()}
            if fan_speed not in levels:
                raise HomeAssistantError("Unsupported Combo fan speed")
            await self.coordinator.async_combo_set_settings({"fan_level": levels[fan_speed]})
            return
        if self._is_k10:
            if fan_speed not in K10_FAN_SPEEDS:
                raise HomeAssistantError("Unsupported K10+ fan speed")
            await self.coordinator.async_k10_control("suction", K10_FAN_SPEEDS[fan_speed])
            return
        if self._is_k10_pro:
            level = K10_FAN_SPEEDS.get(fan_speed, 0)
            await self.coordinator.async_send_info({"SuctionPowLevel": level})
        else:
            level = FAN_SPEEDS.get(fan_speed, 1)
            mode = self.coordinator.data.get("clean_mode", {})
            if not isinstance(mode, dict):
                mode = {}
            await self.coordinator.async_send_command(CMD_CHANGE_MODE, {
                "0": {
                    "fan_level": level,
                    "times": mode.get("times", 1),
                    "type": mode.get("type", "sweep_mop"),
                    "water_level": mode.get("water_level", 1),
                },
            })
        await self.coordinator.async_request_refresh()

    async def async_send_command(
        self, command: str, params: dict[str, Any] | list[Any] | None = None, **kwargs: Any
    ) -> None:
        """Send a raw command."""
        if self._is_combo:
            raise HomeAssistantError("Combo controls are not yet supported")
        if params and isinstance(params, dict):
            func_id = params.get("function_id", CMD_CLEAN)
            cmd_params = params.get("params", {})
            await self.coordinator.async_send_command(func_id, cmd_params)

    async def async_add_dark_carpet(
        self, map_id: str, left: float, top: float, right: float, bottom: float,
    ) -> None:
        """Add a persistent Dark carpet rectangle to the selected map."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        await self.coordinator.async_edit_combo_carpet(map_id, bounds=(left, top, right, bottom))

    async def async_update_dark_carpet(
        self, map_id: str, marker_id: str, left: float, top: float, right: float, bottom: float,
    ) -> None:
        """Move or resize one existing Dark carpet rectangle."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        await self.coordinator.async_edit_combo_carpet(
            map_id, update_id=marker_id, bounds=(left, top, right, bottom)
        )

    async def async_add_light_carpet(
        self, map_id: str, left: float, top: float, right: float, bottom: float,
    ) -> None:
        """Add a Light carpet rectangle to the selected map."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        await self.coordinator.async_edit_combo_carpet(
            map_id, carpet_type="light", bounds=(left, top, right, bottom)
        )

    async def async_update_light_carpet(
        self, map_id: str, marker_id: str, left: float, top: float, right: float, bottom: float,
    ) -> None:
        """Move or resize one existing Light carpet rectangle."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        await self.coordinator.async_edit_combo_carpet(
            map_id, carpet_type="light", update_id=marker_id, bounds=(left, top, right, bottom)
        )

    async def async_remove_carpet(self, map_id: str, marker_id: str) -> None:
        """Remove one persistent carpet marker."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        await self.coordinator.async_edit_combo_carpet(map_id, remove_id=marker_id)

    async def async_carpet_editor_data(self) -> dict[str, Any]:
        """Return the current clean map and editable carpet rectangles."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        return await self.coordinator.async_combo_editor_data()

    async def async_save_carpet_edit(
        self, map_id: str, revision: str, operation: str, marker_id: str | None = None,
        carpet_type: str | None = None, **coordinates: float,
    ) -> None:
        """Save one explicitly selected edit against the loaded map revision."""
        if not self._is_combo or not revision:
            raise HomeAssistantError("A Combo and map revision are required")
        keys = ("left", "top", "right", "bottom")
        if operation == "remove":
            if not marker_id or coordinates:
                raise HomeAssistantError("Removal requires only a marker ID")
            await self.coordinator.async_edit_combo_carpet(
                map_id, remove_id=marker_id, expected_revision=revision
            )
            return
        if (operation not in ("add", "update") or carpet_type not in ("light", "dark")
                or set(coordinates) != set(keys)
                or (operation == "update" and not marker_id)
                or (operation == "add" and marker_id is not None)):
            raise HomeAssistantError("Invalid carpet edit")
        await self.coordinator.async_edit_combo_carpet(
            map_id, update_id=marker_id, carpet_type=carpet_type,
            bounds=tuple(coordinates[key] for key in keys), expected_revision=revision,
        )

    async def async_list_carpet_areas(self, map_id: str) -> dict[str, Any]:
        """List carpet markers on the selected map."""
        if not self._is_combo:
            raise HomeAssistantError("This action requires a Combo")
        return {"carpets": await self.coordinator.async_list_combo_carpet_areas(map_id)}

    async def async_clean_zone(
        self, map_id: str, left: float, top: float, right: float, bottom: float,
        mode: str = "sweep", fan_level: int = 1, times: int = 1,
    ) -> None:
        """Clean one rectangle expressed as percentages of the map image."""
        if not self._is_combo:
            raise HomeAssistantError("Zone cleaning is available for the Combo only")
        await self.coordinator.async_clean_combo_zone(
            map_id, left, top, right, bottom, mode, fan_level, times
        )

    async def async_clean_rooms(
        self,
        rooms: list[str],
        mode: str | None = None,
        fan_level: int | None = None,
        water_level: int | None = None,
        times: int = 1,
        force_order: bool = True,
    ) -> None:
        """Clean specific rooms. Accepts room IDs or names."""
        if self._is_combo:
            if water_level is not None or mode not in (None, "sweep", "mop"):
                raise HomeAssistantError("Combo supports sweep or mop without a water-level override")
            room_map = self.coordinator.rooms
            resolved: list[str] = []
            for room in rooms:
                matches = [
                    room_id for room_id, name in room_map.items()
                    if room == room_id or room.casefold() == name.casefold()
                ]
                if len(matches) != 1:
                    raise HomeAssistantError(f"Room is unknown or ambiguous: {room}")
                if matches[0] not in resolved:
                    resolved.append(matches[0])
            try:
                params = room_clean_parameters(resolved, mode or "sweep", fan_level or 1, times, force_order)
            except ValueError as exc:
                raise HomeAssistantError(str(exc)) from None
            await self.coordinator.async_combo_private_command(CMD_CLEAN, params)
            return
        if self._is_k10:
            if water_level is not None or mode not in (None, "sweep", "mop"):
                raise HomeAssistantError(
                    "K10+ supports sweep or mop and fan_level 1–4; "
                    "water_level and simultaneous sweep_mop are not supported"
                )
            await self._async_clean_k10_rooms(rooms, times, force_order, mode, fan_level)
            return
        if self._is_k10_pro:
            raise HomeAssistantError("Room cleaning is not supported for this model")
        room_map = self.coordinator.data.get("rooms", {})
        resolved = []
        for room in rooms:
            matches = [
                room_id for room_id, name in room_map.items()
                if room == room_id or room.casefold() == name.casefold()
            ]
            if len(matches) != 1:
                raise HomeAssistantError(f"Room is unknown or ambiguous: {room}")
            if matches[0] not in resolved:
                resolved.append(matches[0])
        if not resolved:
            raise HomeAssistantError("Select at least one room")

        room_mode = {
            "fan_level": fan_level if fan_level is not None else 1,
            "times": times,
            "type": mode if mode is not None else "sweep_mop",
            "water_level": water_level if water_level is not None else 1,
        }
        room_list = [{"room_id": r, "mode": dict(room_mode)} for r in resolved]
        await self.coordinator.async_send_command(CMD_CLEAN, {
            "0": "clean_rooms",
            "1": {
                "force_order": force_order,
                "mode": room_mode,
                "rooms": room_list,
            },
        })
        await self.coordinator.async_request_refresh()

    async def async_force_refresh(self) -> None:
        """Force refresh status and room data."""
        await self.coordinator.async_refresh_rooms()
        await self.coordinator.async_refresh()

    async def _async_clean_k10_rooms(
        self, rooms: list[str], times: int = 1, force_order: bool = True,
        mode: str | None = None, fan_level: int | None = None,
    ) -> None:
        """Clean selected K10+ rooms after the robot confirms the request."""
        try:
            await self.coordinator.async_clean_k10_rooms(rooms, times, force_order, mode, fan_level)
        except K10ProtocolError as exc:
            raise HomeAssistantError(str(exc)) from None
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            # Do not expose signed storage URLs from lower-level network errors.
            raise HomeAssistantError(
                f"K10 room operation failed ({type(exc).__name__}); "
                "check robot state before retrying"
            ) from None
        self._optimistic_update(K10_WORK_STATUS_CLEANING)
        # The immediate cloud read can still report the pre-start docked state.
        # Let the existing periodic coordinator poll observe the published status.
