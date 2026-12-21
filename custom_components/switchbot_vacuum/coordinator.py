"""Data update coordinator for SwitchBot Vacuum."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import time
import uuid
import zipfile
from contextlib import suppress
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .combo_api import ComboApi, ComboApiError, CONF_API_TOKEN, CONF_API_SECRET
from .combo_settings import combo_mode
from .combo_editor import (
    StaleEditorError, check_editor_revision, download_editor_data, verify_editor_markers,
)
from .combo_map import rectangle_to_world, render_combo_map
from .combo_map_edit import (
    MarkerUpdateError, download_carpet_areas, download_marker_context, marker_map_location, prepare_carpet_edit,
    send_marker_update,
)
from .combo_private import (
    combo_error_codes, current_map_resource, download_combo_map, download_combo_report,
    zone_clean_parameters,
)
from .combo_routes import latest_combo_report, valid_poses
from .k10_api import CLEAN_MODES, WONDER, K10Api, K10ProtocolError, room_names

from .const import (
    API_AUTH_HOST,
    API_TIMEOUT,
    APP_VERSION,
    CLIENT_ID,
    CONF_CACHED_ROOMS,
    CONF_DEVICE_MAC,
    CONF_PASSWORD,
    CONF_PRODUCT_KEY,
    CONF_USERNAME,
    DEVICE_TYPE_K10,
    DEVICE_TYPE_K10PRO,
    DEVICE_TYPE_K10_COMBO,
    SUPPORTED_DEVICE_TYPES,
    DOMAIN,
    K10_WORK_STATUS_STANDBY,
    PROP_AWS_CREDS,
    PROP_BATTERY,
    PROP_CLEAN_MODE,
    PROP_CLEAN_SUMMARY,
    PROP_ERROR_CODE,
    PROP_FIRMWARE,
    PROP_MAP_INFO,
    PROP_ONLINE,
    PROP_ROOM_PLANS,
    PROP_S3_BUCKET,
    PROP_WORK_STATUS,
    K10PRO_PROP_ONLINE,
    K10PRO_PROP_BATTERY,
    K10PRO_PROP_SUCTION_POW_LEVEL,
    K10PRO_PROP_WORK_STATUS,
    K10PRO_PROP_DUST_COLECT_FREQUENCY,
    K10PRO_PROP_CHILD_LOCK,
    K10PRO_PROP_DUST_COLECT_TIME,
    K10PRO_PROP_AUTO_RESTART,
    S3_REGION,
    TOKEN_REFRESH_SECONDS,
    UPDATE_INTERVAL_SECONDS,
)
_LOGGER = logging.getLogger(__name__)

STATUS_PROPS = [PROP_ONLINE, PROP_BATTERY, PROP_WORK_STATUS, PROP_ERROR_CODE,
                PROP_CLEAN_MODE, PROP_CLEAN_SUMMARY, PROP_FIRMWARE]
K10PRO_STATUS_PROPS = [
    K10PRO_PROP_ONLINE,
    K10PRO_PROP_BATTERY,
    K10PRO_PROP_SUCTION_POW_LEVEL,
    K10PRO_PROP_WORK_STATUS,
    K10PRO_PROP_DUST_COLECT_FREQUENCY,
    K10PRO_PROP_CHILD_LOCK,
    K10PRO_PROP_DUST_COLECT_TIME,
    K10PRO_PROP_AUTO_RESTART,
]


def _status_code_for_log(value: Any) -> int | str:
    """Keep numeric error codes without exposing other cloud response data."""
    return value if type(value) is int else "unknown"


class SwitchBotS10Coordinator(DataUpdateCoordinator):
    """Manage fetching data from SwitchBot Vacuum API."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize."""
        self.entry = entry
        self.access_token: str | None = None
        self.bot_region: str | None = None
        self.wonderlab_endpoint: str | None = None
        self.device_mac: str | None = None
        self.device_name: str | None = None
        self.user_id: str | None = None
        self._uuid: str = str(uuid.uuid4())
        self._token_expiry: float = 0
        cached = entry.options.get(CONF_CACHED_ROOMS, {})
        self._rooms: dict[str, str] = self._validated_rooms(cached)
        self._last_room_refresh: float = 0
        self._k10_api: K10Api | None = None
        self._k10_group_id: str | None = None
        self._combo_status: dict[str, Any] = {}
        self._combo_status_time: float = float('-inf')
        self._combo_room_refresh_running = False
        self._combo_room_lock = asyncio.Lock()
        self._combo_start_lock = asyncio.Lock()
        self._combo_map_edit_lock = asyncio.Lock()
        self.combo_map_image: bytes | None = None
        self.combo_map_route = "none"
        self._combo_frame: bytes | None = None
        self._combo_map_id: str | None = None
        self._combo_track: list = []
        self._combo_pose: list | None = None
        self._combo_task_id: str | None = None
        self._combo_track_index = 0
        self._combo_monitor_open = False
        self._combo_route_task: asyncio.Task | None = None
        self._combo_routes_stopping = False
        self._combo_report_time = float("-inf")
        self._combo_live_end = float("-inf")
        self._combo_last_report_id: str | None = None
        self._combo_pose_time = float("-inf")

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )

    @staticmethod
    def _validated_rooms(value: Any) -> dict[str, str]:
        """Accept only room identifiers and names from the stored entry."""
        if not isinstance(value, dict):
            return {}
        return {
            key: name for key, name in value.items()
            if isinstance(key, str) and re.fullmatch(r"(?:ROOM_|room)[A-Za-z0-9_-]+", key)
            and isinstance(name, str) and 0 < len(name) <= 128
        }

    def _set_rooms(self, rooms: dict[str, str]) -> None:
        """Persist successful discovery without replacing a cache on a failed read."""
        rooms = self._validated_rooms(rooms)
        if not rooms:
            return
        self._rooms = rooms
        if self.entry.options.get(CONF_CACHED_ROOMS) != rooms:
            self.hass.config_entries.async_update_entry(
                self.entry, options={**self.entry.options, CONF_CACHED_ROOMS: rooms}
            )

    def _is_k10(self) -> bool:
        """Return True if device is K10+."""
        return self.entry.data.get("device_type") == DEVICE_TYPE_K10

    def _is_k10_pro(self) -> bool:
        """Return True if device is K10+."""
        return self.entry.data.get("device_type") == DEVICE_TYPE_K10PRO

    def _is_k10_combo(self) -> bool:
        """Return whether this is the read-only Combo model."""
        return self.entry.data.get("device_type") == DEVICE_TYPE_K10_COMBO

    def _headers(self, auth: str | None = None) -> dict[str, str]:
        """Build common request headers."""
        return {
            "authorization": auth if auth is not None else (self.access_token or ""),
            "uuid": self._uuid,
            "requestid": str(uuid.uuid4()),
            "appversion": APP_VERSION,
            "content-type": "application/json; charset=UTF-8",
        }

    async def async_login(self) -> None:
        """Authenticate with SwitchBot API."""
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{API_AUTH_HOST}/account/api/v1/user/login",
                headers=self._headers(auth=""),
                json={
                    "clientId": CLIENT_ID,
                    "deviceInfo": {
                        "deviceId": self._uuid,
                        "deviceName": "Home Assistant",
                        "model": "Home Assistant",
                    },
                    "grantType": "password",
                    "password": self.entry.data[CONF_PASSWORD],
                    "username": self.entry.data[CONF_USERNAME],
                    "verifyCode": "",
                },
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                data = await resp.json()
                body = data.get("body", {})
                token = body.get("access_token")
                if not token:
                    raise ConfigEntryAuthFailed(
                        f"Login failed: {data.get('message', data.get('statusCode', 'unknown'))}"
                    )
                self.access_token = token
                self._token_expiry = time.time() + TOKEN_REFRESH_SECONDS
            async with session.post(
                f"{API_AUTH_HOST}/account/api/v1/user/userinfo",
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                data = await resp.json()
                body = data.get("body", {})
                self.bot_region = body.get("botRegion")
                if not self.bot_region:
                    raise ConfigEntryAuthFailed(
                        f"Get UserInfo failed: {data.get('message', data.get('statusCode', 'unknown'))}"
                    )
            async with session.post(
                f"{API_AUTH_HOST}/admin/admin/api/v1/botregion/endpoint",
                headers=self._headers(),
                json={
                    "botRegion": self.bot_region,
                },
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                data = await resp.json()
                body = data.get("data", [])
                self.wonderlab_endpoint = next(
                    (v["host"] for v in body if v["name"] == "wonderlabs"), None
                )
                if not self.wonderlab_endpoint:
                    raise ConfigEntryAuthFailed(
                        f"Get Endpoints failed: {data.get('message', data.get('resultCode', 'unknown'))}"
                    )

    async def async_discover_devices(self) -> list[dict[str, Any]]:
        """Find all supported vacuum devices in the account."""
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.wonderlab_endpoint}/wonder/device/v3/getdevice",
                headers=self._headers(),
                json={"required_type": "All"},
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                data = await resp.json()
                devices = []
                for device in data.get("body", {}).get("Items", []):
                    device_type = device.get("device_detail", {}).get("device_type")
                    if device_type in SUPPORTED_DEVICE_TYPES:
                        devices.append({
                            "device_mac": device["device_mac"],
                            "device_name": device.get("device_name", "SwitchBot Vacuum"),
                            "device_type": device_type,
                            "product_key": device.get("product_key", ""),
                            "user_id": device.get("userID"),
                            "group_id": device.get("groupID"),
                        })
                return devices

    def set_device(self, device_mac: str, device_name: str, user_id: str | None = None) -> None:
        """Set the target device after config flow discovery."""
        self.device_mac = device_mac
        self.device_name = device_name
        self.user_id = user_id

    async def async_get_properties(self, property_ids: list[int]) -> dict[int, Any]:
        """Fetch device properties from shadow API (S10 only)."""
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.wonderlab_endpoint}/device/device/v1/shadow/getByIDs",
                headers=self._headers(),
                json={"deviceID": self.device_mac, "propertyIDs": property_ids},
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                data = await resp.json()
                if data.get("resultCode") != 100:
                    code = _status_code_for_log(data.get("resultCode"))
                    raise UpdateFailed(f"Property fetch failed (resultCode {code})")
                result = {}
                for pid_str, prop in (data.get("data") or {}).items():
                    result[int(pid_str)] = prop.get("value")
                return result

    async def async_send_command(
        self, function_id: int, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Send a command to the device via invokeFunc (S10 only)."""
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.wonderlab_endpoint}/command/cmd/api/v1/func/invoke",
                headers=self._headers(),
                json={
                    "deviceID": self.device_mac,
                    "functionID": function_id,
                    "params": params,
                    "notify": {
                        "type": "mqtt",
                        "url": f"v1_1/{self._uuid}/APP_HA_{self._uuid}/funcResp",
                    },
                    "optSrc": "app",
                    "timeout": 65535,
                },
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                return await resp.json()

    async def _get_product_key(self) -> str:
        """Return product_key from config entry or re-discover it."""
        key = self.entry.data.get(CONF_PRODUCT_KEY, "")
        if key:
            return key
        _LOGGER.info("product_key missing from config, re-discovering devices")
        devices = await self.async_discover_devices()
        for device in devices:
            if device["device_mac"] == self.device_mac:
                key = device.get("product_key", "")
                if key:
                    _LOGGER.info("Found product_key for %s: %s", self.device_mac, key)
                break
        return key

    @property
    def combo_controls_configured(self) -> bool:
        """Return whether this entry has public API credentials."""
        return bool(self.entry.options.get(CONF_API_TOKEN) and self.entry.options.get(CONF_API_SECRET))

    def _combo_api(self) -> ComboApi:
        """Create a client for this entry without another HA integration."""
        return ComboApi(
            async_get_clientsession(self.hass), self.device_mac or "",
            self.entry.options.get(CONF_API_TOKEN, ""), self.entry.options.get(CONF_API_SECRET, ""),
        )

    async def async_combo_command(self, command: str, parameter: Any = "default") -> None:
        """Send a documented Combo command once."""
        if not self._is_k10_combo() or not self.combo_controls_configured:
            raise HomeAssistantError("Configure Combo API credentials in the integration options")
        await self._combo_api().command(command, parameter)
        self._combo_status_time = float('-inf')
        await self.async_request_refresh()

    async def async_combo_scenes(self) -> list[dict[str, str]]:
        """List manual scenes using the configured public API credentials."""
        if not self._is_k10_combo() or not self.combo_controls_configured:
            raise HomeAssistantError("Configure Combo API credentials in the integration options")
        return await self._combo_api().scenes()

    async def async_execute_combo_scene(self, scene_id: str) -> None:
        """Execute a manual scene once. It may include other devices."""
        if not self._is_k10_combo() or not self.combo_controls_configured:
            raise HomeAssistantError("Configure Combo API credentials in the integration options")
        await self._combo_api().execute_scene(scene_id)
        self._combo_status_time = float("-inf")
        await self.async_request_refresh()

    async def async_combo_start(self) -> None:
        """Start or resume the Combo using fresh account status and settings."""
        if not self._is_k10_combo():
            raise HomeAssistantError("This action is only available for the Combo")
        async with self._combo_start_lock:
            try:
                await self._ensure_token()
                response = await self.async_get_k10_status()
                status = response.get("status")
                if isinstance(status, str):
                    status = json.loads(status)
                if not isinstance(status, dict):
                    raise ValueError("Missing status")
                if status.get("online_status") != "online":
                    raise HomeAssistantError("The Combo is offline")
                errors = combo_error_codes(status.get("errorList"))
                if errors is None or errors:
                    raise HomeAssistantError("Check the Combo's reported errors before starting")
                work_status = status.get("workStatus")
                if type(work_status) is not int:
                    raise ValueError("Missing work status")
                if work_status == 11:
                    function_id, params = 1009, {"0": "resume"}
                elif work_status in (1, 2, 3, 21):
                    props = await self.async_get_properties([PROP_CLEAN_MODE])
                    mode = props.get(PROP_CLEAN_MODE)
                    if isinstance(mode, str):
                        mode = json.loads(mode)
                    mode = combo_mode(mode, {})
                    function_id, params = 1001, {
                        "0": "clean_all", "1": {"force_order": False, "mode": dict(mode)},
                    }
                else:
                    raise HomeAssistantError("The Combo is busy; check its state before starting")
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError,
                    UpdateFailed) as exc:
                raise HomeAssistantError(
                    f"Cannot prepare Combo start ({type(exc).__name__})"
                ) from None
            await self.async_combo_private_command(function_id, params)

    async def async_combo_set_settings(self, changes: dict) -> None:
        """Set suction or passes without starting; verify the entire mode."""
        if not self._is_k10_combo():
            raise HomeAssistantError("This action is only available for the Combo")
        async with self._combo_start_lock:
            try:
                await self._ensure_token()
                props = await self.async_get_properties([PROP_CLEAN_MODE])
                current = props.get(PROP_CLEAN_MODE)
                if isinstance(current, str):
                    current = json.loads(current)
                proposed = combo_mode(current, changes)
                if proposed != current:
                    await self.async_combo_private_command(1043, {"0": proposed})
                    for attempt in range(3):
                        if attempt:
                            await asyncio.sleep(1)
                        check = await self.async_get_properties([PROP_CLEAN_MODE])
                        value = check.get(PROP_CLEAN_MODE)
                        if isinstance(value, str):
                            value = json.loads(value)
                        if combo_mode(value, {}) == proposed:
                            break
                    else:
                        raise HomeAssistantError(
                            "Combo settings were sent but could not be verified. Check the app before retrying"
                        )
                if self.data is not None:
                    self.async_set_updated_data({**self.data, "clean_mode": proposed})
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError,
                    UpdateFailed) as exc:
                raise HomeAssistantError(
                    f"Cannot verify Combo settings ({type(exc).__name__}); check the app before retrying"
                ) from None

    async def async_combo_private_command(self, function_id: int, params: dict[str, Any]) -> None:
        """Send a captured Combo command once using the account connection."""
        if not self._is_k10_combo():
            raise HomeAssistantError("This action is only available for the Combo")
        try:
            await self._ensure_token()
            result = await self.async_send_command(function_id, params)
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            raise HomeAssistantError(
                f"Combo command failed ({type(exc).__name__}); check robot state before retrying"
            ) from None
        if not isinstance(result, dict) or result.get("resultCode") != 100:
            raise HomeAssistantError("Combo command was not confirmed; check robot state before retrying")
        await self.async_request_refresh()

    async def async_clean_combo_zone(
        self, map_id: str, left: float, top: float, right: float, bottom: float,
        mode: str, fan_level: int, times: int,
    ) -> None:
        """Clean one rectangle on the selected, still-current Combo map."""
        if not self._is_k10_combo() or not self._combo_frame or not self._combo_map_id:
            raise HomeAssistantError("The Combo map is unavailable")
        if map_id != self._combo_map_id:
            raise HomeAssistantError("The selected map has changed. Refresh the map first")
        try:
            polygon = rectangle_to_world(self._combo_frame, left, top, right, bottom)
            params = zone_clean_parameters(polygon, mode, fan_level, times)
            await self._ensure_token()
            shadow = await self.async_get_properties([1055])
            info = shadow.get(1055)
            if isinstance(info, str):
                info = json.loads(info)
            if not isinstance(info, dict) or info.get("mapID") != map_id:
                raise HomeAssistantError("The robot's current map has changed. Refresh the map first")
        except (ValueError, KeyError, TypeError, aiohttp.ClientError, TimeoutError, UpdateFailed) as exc:
            raise HomeAssistantError(f"Cannot prepare Combo zone ({type(exc).__name__})") from None
        await self.async_combo_private_command(1001, params)

    async def async_list_combo_carpet_areas(self, map_id: str) -> list[dict[str, Any]]:
        """Read carpet IDs from the selected current map."""
        if not self._is_k10_combo():
            raise HomeAssistantError("This action requires a Combo")
        try:
            await self._ensure_token()
            maps = await self._combo_route_request("sweeper/v1/map/listMapv2", expected=100)
            location = marker_map_location(maps, map_id)
            policy = await self._combo_route_request("sweeper/v1/task/getPolicy", expected=100)
            region = policy.get("awsRegion") or S3_REGION
            if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d+", region):
                raise ValueError("Invalid storage region")
            return await self.hass.async_add_executor_job(
                download_carpet_areas, location[0], location[1], region, policy, map_id
            )
        except Exception as exc:
            raise HomeAssistantError(f"Cannot read carpet areas ({type(exc).__name__})") from None

    async def async_combo_editor_data(self) -> dict[str, Any]:
        """Read the current map and editable rectangles for the dashboard card."""
        if not self._is_k10_combo() or not self._combo_map_id:
            raise HomeAssistantError("A current Combo map is required")
        try:
            map_id = self._combo_map_id
            await self._ensure_token()
            maps = await self._combo_route_request("sweeper/v1/map/listMapv2", expected=100)
            location = marker_map_location(maps, map_id)
            policy = await self._combo_route_request("sweeper/v1/task/getPolicy", expected=100)
            region = policy.get("awsRegion") or S3_REGION
            if not isinstance(region, str) or not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d+", region):
                raise ValueError("Invalid storage region")
            result = await self.hass.async_add_executor_job(
                download_editor_data, location[0], location[1], region, policy, map_id
            )
            return result
        except Exception as exc:
            raise HomeAssistantError(f"Cannot read editor map ({type(exc).__name__})") from None

    async def async_edit_combo_carpet(
        self, map_id: str, *, remove_id: str | None = None, update_id: str | None = None,
        carpet_type: str = "dark",
        bounds: tuple[float, float, float, float] | None = None,
        expected_revision: str | None = None,
    ) -> None:
        """Edit a persistent carpet marker on the current docked Combo."""
        if not self._is_k10_combo() or not self.device_mac:
            raise HomeAssistantError("This service requires a K10+ Pro Combo")
        async with self._combo_map_edit_lock:
            try:
                await self._ensure_token()
                shadow = await self.async_get_properties([1010, 1055])
                info = shadow.get(1055)
                if isinstance(info, str):
                    info = json.loads(info)
                if shadow.get(1010) not in (2, 3) or not isinstance(info, dict) or info.get("mapID") != map_id:
                    raise ValueError("The robot must be docked on the selected map")
                maps = await self._combo_route_request("sweeper/v1/map/listMapv2", expected=100)
                location = marker_map_location(maps, map_id)
                policy = await self._combo_route_request("sweeper/v1/task/getPolicy", expected=100)
                region = policy.get("awsRegion") or S3_REGION
                if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d+", region):
                    raise ValueError("Invalid map storage region")
                archive, snapshot = await self.hass.async_add_executor_job(
                    download_marker_context, location[0], location[1], location[2], region, policy, map_id
                )
                if expected_revision is not None:
                    await self.hass.async_add_executor_job(
                        check_editor_revision, archive, map_id, expected_revision,
                        remove_id or update_id, carpet_type, remove_id is not None
                    )
                markers = await self.hass.async_add_executor_job(
                    lambda: prepare_carpet_edit(archive, map_id, remove_id=remove_id, update_id=update_id, bounds=bounds, carpet_type=carpet_type)
                )
                latest = await self._combo_route_request("sweeper/v1/map/listMapv2", expected=100)
                if marker_map_location(latest, map_id) != location:
                    raise ValueError("Map changed while preparing the edit")
            except StaleEditorError as exc:
                raise HomeAssistantError(str(exc)) from None
            except Exception as exc:
                raise HomeAssistantError(f"Cannot prepare carpet edit ({type(exc).__name__})") from None
            try:
                await send_marker_update(
                    self._combo_route_request, async_get_clientsession(self.hass), markers,
                    device_id=self.device_mac, map_id=map_id, snapshot=snapshot,
                )
            except MarkerUpdateError as exc:
                raise HomeAssistantError(
                    f"Carpet update may have succeeded ({exc}). Check the SwitchBot app before retrying"
                ) from None
            except Exception:
                raise HomeAssistantError(
                    "Carpet update may have succeeded. Check the SwitchBot app before retrying"
                ) from None
            if expected_revision is not None:
                marker_id = remove_id or update_id or markers["data"][-1]["id"]
                verified = False
                # Cloud map publication can lag the upload. Retry reads only.
                for delay in (0, 2, 5):
                    if delay:
                        await asyncio.sleep(delay)
                    try:
                        maps = await self._combo_route_request("sweeper/v1/map/listMapv2", expected=100)
                        saved = marker_map_location(maps, map_id)
                        verified = await self.hass.async_add_executor_job(
                            verify_editor_markers, saved[0], saved[1], region, policy,
                            map_id, markers, marker_id,
                        )
                        if verified:
                            break
                    except Exception as exc:
                        _LOGGER.debug("Carpet verification read failed (%s)", type(exc).__name__)
                if not verified:
                    raise HomeAssistantError(
                        "Save was sent but could not be verified. Check the SwitchBot app before retrying"
                    ) from None
            self._last_room_refresh = float("-inf")
            await self.async_request_refresh()

    async def async_send_action(
        self, identifier: str, input_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Send a command to K10+ via setAction."""
        product_key = await self._get_product_key()
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.wonderlab_endpoint}/wonder/sweeper360/v1/device/setAction",
                headers=self._headers(),
                json={
                    "productKey": product_key,
                    "deviceName": self.device_mac,
                    "identifier": identifier,
                    "input": input_data or {},
                },
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                return await resp.json()

    async def async_send_info(self, items: dict[str, Any]) -> dict[str, Any]:
        """Set K10+ device properties via setInfo endpoint."""
        product_key = await self._get_product_key()
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.wonderlab_endpoint}/wonder/sweeper360/v1/device/setInfo",
                headers=self._headers(),
                json={
                    "productKey": product_key,
                    "deviceName": self.device_mac,
                    "items": items,
                },
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as resp:
                return await resp.json()

    async def async_get_k10_status(self) -> dict[str, Any]:
        """Fetch real-time K10+ status via getstatus endpoint."""
        session = async_get_clientsession(self.hass)
        async with session.post(
            f"{self.wonderlab_endpoint}/wonder/devicestatus/v1/getstatus",
            headers=self._headers(),
            json={"items": [self.device_mac]},
            timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
        ) as resp:
            data = await resp.json()
            if data.get("statusCode") != 100:
                code = _status_code_for_log(data.get("statusCode"))
                raise UpdateFailed(f"K10+ getstatus failed (statusCode {code})")
            items = data.get("body", {}).get("items", [])
            if not items:
                raise UpdateFailed("K10+ getstatus returned no items")
            return items[0]

    async def _authorize_k10_api(self, session: aiohttp.ClientSession) -> K10Api:
        """Resolve the selected device's family and delegated Qihoo session."""
        await self._ensure_token()
        if not self._is_k10() or not self.device_mac:
            raise K10ProtocolError("Select a K10+ device before using K10 room support")
        if not self._k10_group_id:
            devices = await self.async_discover_devices()
            selected = next((d for d in devices if d["device_mac"] == self.device_mac), None)
            if not selected or not selected.get("group_id"):
                raise K10ProtocolError("The selected K10+ has no family identifier")
            self._k10_group_id = selected["group_id"]
        if self._k10_api is None:
            self._k10_api = K10Api(
                self.device_mac, await self._get_product_key(), self._uuid.replace("-", "")
            )
        if not self.access_token or not self.wonderlab_endpoint:
            raise K10ProtocolError("SwitchBot account session is unavailable")
        await self._k10_api.authorize(
            session, self.wonderlab_endpoint, self.access_token, self._k10_group_id
        )
        return self._k10_api

    async def async_clean_k10_rooms(
        self, rooms: list[str], times: int, force_order: bool,
        mode: str | None = None, fan_level: int | None = None,
    ) -> None:
        """Start only validated rooms, preserving their configured suction."""
        session = async_get_clientsession(self.hass)
        api = await self._authorize_k10_api(session)
        await api.clean_rooms(session, rooms, times, force_order, mode=mode, fan_level=fan_level)

    async def async_k10_control(self, command: str, value: str | int | None = None) -> None:
        """Execute a supported K10+ control without leaking signed network URLs."""
        if command not in ("mode", "suction", "empty_dustbin"):
            raise HomeAssistantError("Unknown K10+ control")
        try:
            session = async_get_clientsession(self.hass)
            api = await self._authorize_k10_api(session)
            if command == "mode":
                await api.set_mode(session, value)
            elif command == "suction":
                await api.set_suction(session, value)
            else:
                await api.empty_dustbin(session)
        except K10ProtocolError as exc:
            raise HomeAssistantError(str(exc)) from None
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            raise HomeAssistantError(
                f"K10+ control failed ({type(exc).__name__}); check robot state before retrying"
            ) from None
        await self.async_request_refresh()

    async def async_refresh_k10_rooms(self) -> None:
        """Read K10+ map rooms; retain schedule discovery for K10+ Pro."""
        if self._is_k10():
            try:
                session = async_get_clientsession(self.hass)
                api = await self._authorize_k10_api(session)
                map_data, _ = await api.get_map(session)
                self._set_rooms({
                    f"room{room_id}": name for room_id, name in room_names(map_data).items()
                })
                self._last_room_refresh = time.time()
            except (
                aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, K10ProtocolError
            ) as exc:
                # Network exceptions may contain a signed map URL; log only the type.
                _LOGGER.warning("K10+ map refresh failed (%s)", type(exc).__name__)
            return
        try:
            resp = await self.async_send_action("GetCleanPolicyList")
            if resp.get("statusCode") != 100:
                _LOGGER.warning(
                    "GetCleanPolicyList failed (statusCode %s)",
                    _status_code_for_log(resp.get("statusCode")),
                )
                return

            result = json.loads(resp["body"]["result"])
            policy = json.loads(result["CleanPolicyList"])

            room_ids: set[int] = set()
            for entry in policy.get("value", []):
                for rid in entry.get("smartAreaIds", []):
                    room_ids.add(rid)

            if room_ids:
                self._set_rooms({f"room{rid}": f"room{rid}" for rid in sorted(room_ids)})
                self._last_room_refresh = time.time()
                _LOGGER.info("Loaded %d K10+ rooms: %s", len(self._rooms), list(self._rooms))
        except Exception as exc:
            _LOGGER.warning("Failed to refresh K10+ rooms: %s", exc)

    def _extract_rooms_from_room_plans(self, room_plans: Any) -> dict[str, str]:
        """Try to extract room names from PROP_ROOM_PLANS property."""
        rooms: dict[str, str] = {}
        if not room_plans:
            return rooms
        plans = room_plans if isinstance(room_plans, list) else []
        if isinstance(room_plans, dict):
            plans = room_plans.get("data", room_plans.get("rooms", []))
        for room in plans:
            if not isinstance(room, dict):
                continue
            room_id = str(room.get("id", room.get("roomId", "")))
            name = room.get("name", room.get("roomName", room_id))
            if room_id.startswith("ROOM_"):
                rooms[room_id] = name
        return rooms

    async def async_refresh_combo_rooms(self) -> None:
        """Download the current Combo map and read its room labels."""
        async with self._combo_room_lock:
            try:
                await self._ensure_token()
                session = async_get_clientsession(self.hass)
                base = (self.wonderlab_endpoint or "").rstrip("/")
                if not base:
                    raise ValueError("Missing region endpoint")
                async with session.post(
                    f"{base}/sweeper/v1/map/listMapv2", headers=self._headers(),
                    json={"deviceID": self.device_mac}, timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                ) as response:
                    response.raise_for_status()
                    maps = await response.json()
                if maps.get("resultCode") != 100:
                    raise ValueError("Map list rejected")
                location = current_map_resource(maps.get("data") or {})
                if location is None:
                    self.combo_map_image = None
                    self._combo_frame = None
                    self._combo_map_id = None
                    self._combo_track = []
                    self._combo_pose = None
                    self.combo_map_route = "none"
                    self._last_room_refresh = time.time()
                    return
                bucket, resource = location
                async with session.post(
                    f"{base}/sweeper/v1/task/getPolicy", headers=self._headers(),
                    json={"deviceID": self.device_mac}, timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                ) as response:
                    response.raise_for_status()
                    policy = await response.json()
                if policy.get("resultCode") != 100:
                    raise ValueError("Storage policy rejected")
                creds = policy["data"]
                region = creds.get("awsRegion") or S3_REGION
                if not isinstance(region, str) or not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d+", region):
                    raise ValueError("Invalid storage region")
                rooms, image, frame, map_id = await self.hass.async_add_executor_job(
                    download_combo_map, bucket, resource, region, creds
                )
                self._set_rooms(rooms)
                if map_id != self._combo_map_id:
                    self._combo_track = []
                    self._combo_pose = None
                    self._combo_task_id = None
                    self._combo_last_report_id = None
                    self._combo_report_time = float("-inf")
                    self.combo_map_route = "none"
                self._combo_frame, self._combo_map_id = frame, map_id
                self.combo_map_image = image
                self._last_room_refresh = time.time()
            except Exception as exc:
                # Signed storage URLs and credentials must never appear in logs.
                self._last_room_refresh = time.time() - 86400 + 300
                _LOGGER.warning("Combo map refresh failed (%s)", type(exc).__name__)

    async def _combo_route_request(
        self, path: str, payload: dict | None = None, expected: int = 200
    ) -> Any:
        """Call the Combo account endpoint without logging response data."""
        base = (self.wonderlab_endpoint or "").rstrip("/")
        if not base or not self.device_mac:
            raise ValueError("Missing Combo connection")
        session = async_get_clientsession(self.hass)
        async with session.post(
            f"{base}/{path}", headers=self._headers(),
            json={"deviceID": self.device_mac, **(payload or {})},
            timeout=aiohttp.ClientTimeout(total=API_TIMEOUT), allow_redirects=False,
        ) as response:
            response.raise_for_status()
            result = await response.json()
        if not isinstance(result, dict) or result.get("resultCode") != expected:
            raise ValueError("Combo route request rejected")
        return result.get("data")

    async def _close_combo_monitor(self) -> None:
        """Release the account's live monitor when it is no longer needed."""
        if self._combo_monitor_open:
            self._combo_monitor_open = False
            try:
                await self._combo_route_request("sweeper/v1/task/monitor/close")
            except (aiohttp.ClientError, TimeoutError, ValueError):
                _LOGGER.debug("Combo monitor close failed")

    async def async_stop_combo_routes(self, event: Any = None) -> None:
        """Stop the route task and release the monitor on shutdown or unload."""
        self._combo_routes_stopping = True
        task = self._combo_route_task
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await self._close_combo_monitor()

    async def _render_combo_route(self, frame: bytes) -> None:
        """Render off the event loop and discard results for an obsolete map."""
        image = await self.hass.async_add_executor_job(
            render_combo_map, frame, list(self._combo_track), self._combo_pose
        )
        if self._combo_frame is frame:
            self.combo_map_image = image
            self.async_update_listeners()

    async def _refresh_combo_route(self, work_status: Any) -> None:
        """Read live poses while cleaning and the latest report while docked."""
        try:
            await self._ensure_token()
            frame, map_id = self._combo_frame, self._combo_map_id
            active = work_status in (8, 9, 10)
            if not active:
                await self._close_combo_monitor()
                if self.combo_map_route == "live":
                    self.combo_map_route = "current_clean"
                if self._combo_pose is not None:
                    self._combo_pose = None
                    if frame:
                        await self._render_combo_route(frame)
                if work_status not in (2, 3) or not frame or not map_id:
                    return
                if time.monotonic() - self._combo_report_time < 300:
                    return
                self._combo_report_time = time.monotonic()
                data = await self._combo_route_request("sweeper/v1/taskRecord/list", {"page": 0})
                record = latest_combo_report(data)
                if not record:
                    return
                if (self._combo_task_id and record["taskID"] != self._combo_task_id
                        and time.monotonic() - self._combo_live_end < 300):
                    # The cloud may publish the report shortly after docking.
                    self._combo_report_time = time.monotonic() - 270
                    return
                if record["taskID"] == self._combo_last_report_id:
                    return
                resource = record["data"]["resource"]
                if not resource or "://" in resource or ".." in resource.split("/"):
                    raise ValueError("Invalid report resource")
                maps = await self._combo_route_request("sweeper/v1/map/listMapv2", expected=100)
                location = current_map_resource(maps or {})
                policy = await self._combo_route_request("sweeper/v1/task/getPolicy", expected=100)
                region = policy.get("awsRegion") or S3_REGION
                if not location or not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d+", region):
                    raise ValueError("Invalid report storage")
                points = await self.hass.async_add_executor_job(
                    download_combo_report, location[0], resource, region, policy, map_id
                )
                if points and self._combo_frame is frame:
                    self._combo_track = points
                    self._combo_last_report_id = record["taskID"]
                    self.combo_map_route = "last_clean"
                    await self._render_combo_route(frame)
                return
            self._combo_live_end = time.monotonic()
            if not frame or not map_id:
                return
            shadow = await self.async_get_properties([1010, 1032, 1055])
            task, map_info = shadow.get(1032), shadow.get(1055)
            if isinstance(task, str):
                task = json.loads(task)
            if isinstance(map_info, str):
                map_info = json.loads(map_info)
            if (not isinstance(task, dict) or not isinstance(map_info, dict)
                    or map_info.get("mapID") != map_id or shadow.get(1010) not in (8, 9, 10)):
                await self._close_combo_monitor()
                return
            task_id = task.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return
            if task_id != self._combo_task_id:
                self._combo_task_id = task_id
                self._combo_report_time = float("-inf")
                self._combo_track = []
                self._combo_track_index = 0
                self._combo_pose = None
                self.combo_map_route = "none"
            if not self._combo_monitor_open:
                await self._combo_route_request("sweeper/v1/task/monitor/open")
                self._combo_monitor_open = True
            start = self._combo_track_index
            data = await self._combo_route_request("sweeper/v1/task/trackPose", {
                "taskID": task_id, "startIndex": start, "endIndex": start + 10000,
            })
            if not isinstance(data, dict) or self._combo_frame is not frame:
                return
            points = valid_poses(data.get("data"))
            if points:
                if self._combo_track and self._combo_track[-1] == points[0]:
                    points = points[1:]
                self._combo_track = (self._combo_track + points)[-100_000:]
                if self._combo_track:
                    self._combo_pose = self._combo_track[-1]
                    self._combo_pose_time = time.monotonic()
                    self.combo_map_route = "live"
                    await self._render_combo_route(frame)
            elif self._combo_pose is not None and time.monotonic() - self._combo_pose_time > 45:
                self._combo_pose = None
                await self._render_combo_route(frame)
            end = data.get("endIndex")
            if type(end) is int and end >= start:
                self._combo_track_index = end
        except Exception as exc:
            _LOGGER.debug("Combo route unavailable (%s)", type(exc).__name__)
            if self._combo_pose is not None:
                self._combo_pose = None
                if self._combo_frame:
                    await self._render_combo_route(self._combo_frame)

    def _schedule_combo_route(self, work_status: Any) -> None:
        """Keep one route request in flight and poll faster during cleaning."""
        if self._combo_routes_stopping:
            return
        active = work_status in (8, 9, 10)
        self.update_interval = timedelta(seconds=15 if active else UPDATE_INTERVAL_SECONDS)
        if self._combo_route_task is None or self._combo_route_task.done():
            self._combo_route_task = self.hass.async_create_task(self._refresh_combo_route(work_status))

    async def async_refresh_rooms(self) -> None:
        """Refresh rooms — branches per device type."""
        if self._is_k10_combo():
            await self.async_refresh_combo_rooms()
            return
        if self._is_k10() or self._is_k10_pro():
            await self.async_refresh_k10_rooms()
            return

        # S10: download map from S3
        try:
            props = await self.async_get_properties(
                [PROP_MAP_INFO, PROP_AWS_CREDS, PROP_S3_BUCKET, PROP_ROOM_PLANS]
            )
        except UpdateFailed:
            _LOGGER.warning("Failed to fetch map properties for room refresh")
            return

        room_plans = props.get(PROP_ROOM_PLANS)
        rooms_from_plans = self._extract_rooms_from_room_plans(room_plans)
        if rooms_from_plans:
            self._set_rooms(rooms_from_plans)
            self._last_room_refresh = time.time()
            _LOGGER.info("Loaded %d rooms from room plans property", len(rooms_from_plans))
            return

        creds = props.get(PROP_AWS_CREDS)
        map_info = props.get(PROP_MAP_INFO)
        bucket = props.get(PROP_S3_BUCKET, "prod-eu-sweeper-origin")

        if not creds or not isinstance(creds, dict):
            _LOGGER.warning("No AWS credentials in property %s", PROP_AWS_CREDS)
            return

        if creds.get("expiration", 0) < time.time():
            _LOGGER.debug("AWS credentials expired, skipping S3 map download")
            return

        resource = None
        if isinstance(map_info, dict):
            resource = map_info.get("resource")

        if not resource:
            _LOGGER.warning("No map resource path found")
            return

        try:
            import aiobotocore.session
            boto_session = aiobotocore.session.get_session()
            async with boto_session.create_client(
                "s3",
                region_name=S3_REGION,
                aws_access_key_id=creds["accessKeyId"],
                aws_secret_access_key=creds["secretAccessKey"],
                aws_session_token=creds["sessionToken"],
            ) as s3:
                resp = await s3.get_object(Bucket=bucket, Key=resource)
                zip_bytes = await resp["Body"].read()
        except Exception as exc:
            _LOGGER.warning("Failed to download map from S3: %s", exc)
            return

        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                if "labels.json" in zf.namelist():
                    labels = json.loads(zf.read("labels.json"))
                    rooms = {}
                    for room in labels.get("data", []):
                        room_id = room.get("id", "")
                        name = room.get("name", room_id)
                        if room_id.startswith("ROOM_"):
                            rooms[room_id] = name
                    self._set_rooms(rooms)
                    self._last_room_refresh = time.time()
                    _LOGGER.info("Loaded %d rooms from map", len(rooms))
        except Exception as exc:
            _LOGGER.warning("Failed to parse map zip: %s", exc)

    async def _background_room_refresh(self) -> None:
        """Refresh rooms in the background so it doesn't block coordinator updates."""
        try:
            await self.async_refresh_rooms()
            if self.data is not None and (self._rooms or self._is_k10_combo()):
                self.async_set_updated_data(self.data | {"rooms": self._rooms})
                if self._is_k10_combo():
                    self._schedule_combo_route(self.data.get("work_status"))
        except Exception:
            _LOGGER.debug("Background room refresh failed", exc_info=True)
        finally:
            if self._is_k10_combo():
                self._combo_room_refresh_running = False

    @property
    def rooms(self) -> dict[str, str]:
        """Return room ID to name mapping."""
        return self._rooms

    async def _ensure_token(self) -> None:
        """Refresh token if needed."""
        if not self.access_token or time.time() >= self._token_expiry:
            await self.async_login()

    async def _async_update_data_k10(self) -> dict[str, Any]:
        """Fetch real-time status data from K10+ via getstatus."""
        status = await self.async_get_k10_status()

        if time.time() - self._last_room_refresh > 86400:
            self.hass.async_create_task(self._background_room_refresh())

        properties = {}
        if self.wonderlab_endpoint and self.wonderlab_endpoint.rstrip("/") == WONDER:
            try:
                session = async_get_clientsession(self.hass)
                api = await self._authorize_k10_api(session)
                properties = await api.get_properties(session)
            except (
                aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, K10ProtocolError
            ) as exc:
                _LOGGER.debug("K10+ control properties unavailable (%s)", type(exc).__name__)
        mode = next((name for name, value in CLEAN_MODES.items()
                     if value == properties.get("MopModeSwitching")), None)

        return {
            "online": status.get("online_status") == "online",
            "battery": status.get("BatteryLevel", 0),
            "work_status": status.get("WorkingStatus", K10_WORK_STATUS_STANDBY),
            "error_code": 0,
            "clean_mode": {
                "fan_level": properties.get("SuctionPowLevel", status.get("SuctionPowLevel", 1)),
                "type": mode,
                "times": 1,
                "water_level": 1,
            },
            "k10_controls_available": bool(properties),
            "mopping_pad_installed": properties.get("MoppingPadInstalled"),
            "clean_summary": {},
            "firmware": "",
            "rooms": self._rooms,
        }

    async def _async_update_data_combo(self) -> dict[str, Any]:
        """Read the Combo's nested status without assuming a command protocol."""
        response = await self.async_get_k10_status()
        if time.time() - self._last_room_refresh > 86400 and not self._combo_room_refresh_running:
            self._combo_room_refresh_running = True
            self.hass.async_create_task(self._background_room_refresh())
        status = response.get("status")
        if isinstance(status, str):
            try:
                status = json.loads(status)
            except ValueError as exc:
                raise UpdateFailed("Invalid Combo status") from exc
        if not isinstance(status, dict):
            raise UpdateFailed("Missing Combo status")
        battery = status.get("BatteryLevel")
        try:
            battery = int(battery) if battery is not None else None
        except (TypeError, ValueError):
            battery = None
        if battery is not None and not 0 <= battery <= 100:
            battery = None
        if self.combo_controls_configured and time.monotonic() - self._combo_status_time > 90:
            try:
                self._combo_status = await self._combo_api().status()
            except ComboApiError as exc:
                self._combo_status = {}
                _LOGGER.debug("Combo public status unavailable: %s", exc)
            self._combo_status_time = time.monotonic()
        public_status = self._combo_status
        errors = combo_error_codes(status.get("errorList"))
        mode = {}
        try:
            props = await self.async_get_properties([PROP_CLEAN_MODE])
            value = props.get(PROP_CLEAN_MODE)
            if isinstance(value, str):
                value = json.loads(value)
            mode = combo_mode(value, {})
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError,
                UpdateFailed) as exc:
            _LOGGER.debug("Combo cleaning settings unavailable (%s)", type(exc).__name__)
        self._schedule_combo_route(status.get("workStatus"))
        return {
            "online": status.get("online_status") == "online",
            "battery": battery,
            "work_status": status.get("workStatus"),
            "combo_error_codes": errors,
            "combo_working_status": public_status.get("workingStatus"),
            "combo_task_type": public_status.get("taskType") if public_status.get("taskType") in (
                "standBy", "explore", "cleanAll", "cleanArea", "cleanRoom",
                "backToCharge", "collectDust", "remoteControl", "cleanWithExplorer",
            ) else None,
            "combo_online_status": public_status.get("onlineStatus") if public_status.get("onlineStatus") in (
                "online", "offline",
            ) else None,
            "clean_mode": mode,
            "clean_summary": {},
            "rooms": self._rooms,
            "firmware": "",
        }

    async def _async_update_data_k10_pro(self) -> dict[str, Any]:
        """Fetch real-time status data from K10+ Pro via getstatus."""

        if time.time() - self._last_room_refresh > 86400:
            self.hass.async_create_task(self._background_room_refresh())

        props = await self.async_get_properties(K10PRO_STATUS_PROPS)

        return {
            "online": props.get(K10PRO_PROP_ONLINE, 1) == 1,
            "battery": props.get(K10PRO_PROP_BATTERY, 0),
            "work_status": props.get(K10PRO_PROP_WORK_STATUS, 0),
            "error_code": 0,
            "clean_mode": {
                "fan_level": props.get(K10PRO_PROP_SUCTION_POW_LEVEL, 1),
                "type": "sweep",
                "times": 1,
                "water_level": 1,
            },
            "clean_summary": {},
            "firmware": "",
            "rooms": self._rooms,
        }

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch status data from device."""
        await self._ensure_token()

        if not self.device_mac:
            self.device_mac = self.entry.data.get(CONF_DEVICE_MAC)

        if self._is_k10_combo():
            return await self._async_update_data_combo()
        if self._is_k10():
            return await self._async_update_data_k10()

        if self._is_k10_pro():
            return await self._async_update_data_k10_pro()

        props = await self.async_get_properties(STATUS_PROPS)

        if time.time() - self._last_room_refresh > 86400:
            self.hass.async_create_task(self._background_room_refresh())

        return {
            "online": props.get(PROP_ONLINE, False),
            "battery": props.get(PROP_BATTERY, 0),
            "work_status": props.get(PROP_WORK_STATUS, 1),
            "error_code": props.get(PROP_ERROR_CODE, 0),
            "clean_mode": props.get(PROP_CLEAN_MODE, {}),
            "clean_summary": props.get(PROP_CLEAN_SUMMARY, {}),
            "firmware": props.get(PROP_FIRMWARE, ""),
            "rooms": self._rooms,
        }
