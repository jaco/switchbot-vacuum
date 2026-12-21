"""Regression tests for Combo Start without optional public API credentials.

Version: 1.0; Status: Testing; Date: 2026-12-21
Criticality: Robot movement; Domain: SwitchBot Vacuum
Dependencies: Home Assistant, pytest; Purpose: Guard native Start and resume.
Change Log: Cover feature advertising, fresh settings and command failures.
Future: Physical HA Start and resume verification.
"""
import json
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.vacuum import VacuumEntityFeature
from homeassistant.exceptions import HomeAssistantError

from custom_components.switchbot_vacuum.const import DEVICE_TYPE_K10_COMBO, DEVICE_TYPE_S10
from custom_components.switchbot_vacuum.coordinator import SwitchBotS10Coordinator
from custom_components.switchbot_vacuum.vacuum import SwitchBotS10Vacuum

MODE = {"type": "mop", "fan_level": 4, "times": 2, "water_level": 1, "extra": "retain"}


@pytest.fixture
def combo():
    entry = MagicMock()
    entry.data = {"device_type": DEVICE_TYPE_K10_COMBO, "device_mac": "TEST"}
    entry.options = {}
    with patch("homeassistant.helpers.frame.report_usage"):
        coord = SwitchBotS10Coordinator(MagicMock(), entry)
    coord.data = {"work_status": 9, "clean_mode": {"type": "sweep", "fan_level": 1}}
    coord._ensure_token = AsyncMock()
    coord.async_get_k10_status = AsyncMock(return_value={"status": {
        "online_status": "online", "workStatus": 3, "errorList": []}})
    coord.async_get_properties = AsyncMock(return_value={1053: deepcopy(MODE)})
    coord.async_send_command = AsyncMock(return_value={"resultCode": 100})
    coord.async_request_refresh = AsyncMock()
    return coord


def test_start_advertised_without_public_credentials(combo):
    entity = SwitchBotS10Vacuum(combo)
    assert not combo.combo_controls_configured
    assert entity.supported_features & VacuumEntityFeature.START
    assert entity.supported_features & VacuumEntityFeature.PAUSE
    assert entity.supported_features & VacuumEntityFeature.RETURN_HOME
    assert entity.supported_features & VacuumEntityFeature.FAN_SPEED


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [1, 2, 3, 21])
async def test_start_preserves_fresh_mode_without_public_api(combo, status):
    combo.async_get_k10_status.return_value["status"]["workStatus"] = status
    await SwitchBotS10Vacuum(combo).async_start()
    combo.async_get_properties.assert_awaited_once_with([1053])
    combo.async_send_command.assert_awaited_once_with(1001, {
        "0": "clean_all", "1": {"force_order": False, "mode": MODE}})
    assert combo.async_get_properties.return_value[1053] == MODE
    combo.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_paused_start_resumes_without_replacing_settings(combo):
    combo.async_get_k10_status.return_value = {"status": json.dumps({
        "online_status": "online", "workStatus": 11, "errorList": []})}
    await SwitchBotS10Vacuum(combo).async_start()
    combo.async_get_properties.assert_not_awaited()
    combo.async_send_command.assert_awaited_once_with(1009, {"0": "resume"})


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [
    {"online_status": "offline"}, {"workStatus": 9}, {"workStatus": 15},
    {"workStatus": 99}, {"workStatus": True}, {"errorList": [2009]}, {"errorList": None},
])
async def test_invalid_or_busy_state_never_sends_start(combo, changes):
    combo.async_get_k10_status.return_value["status"].update(changes)
    with pytest.raises(HomeAssistantError):
        await combo.async_combo_start()
    combo.async_send_command.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [
    {"type": "custom"}, {"fan_level": True}, {"fan_level": 5}, {"times": 0}, {"times": True},
])
async def test_unrecognised_settings_never_start_with_defaults(combo, changes):
    combo.async_get_properties.return_value[1053].update(changes)
    with pytest.raises(HomeAssistantError):
        await combo.async_combo_start()
    combo.async_send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_string_mode_and_empty_settings(combo):
    combo.async_get_properties.return_value = {1053: json.dumps(MODE)}
    await combo.async_combo_start()
    combo.async_send_command.assert_awaited_once()
    combo.async_send_command.reset_mock()
    combo.async_get_properties.return_value = {}
    with pytest.raises(HomeAssistantError):
        await combo.async_combo_start()
    combo.async_send_command.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [{"resultCode": 161}, None])
async def test_rejected_start_is_never_retried(combo, result):
    combo.async_send_command.return_value = result
    with pytest.raises(HomeAssistantError, match="not confirmed"):
        await combo.async_combo_start()
    assert combo.async_send_command.await_count == 1


@pytest.mark.asyncio
async def test_ambiguous_start_timeout_is_never_retried(combo):
    combo.async_send_command.side_effect = TimeoutError("private credential text")
    with pytest.raises(HomeAssistantError, match="check robot state") as error:
        await combo.async_combo_start()
    assert "private credential" not in str(error.value)
    assert combo.async_send_command.await_count == 1


@pytest.mark.asyncio
async def test_wrong_model_is_rejected(combo):
    combo.entry.data["device_type"] = DEVICE_TYPE_S10
    with pytest.raises(HomeAssistantError, match="only available"):
        await combo.async_combo_start()
    combo.async_send_command.assert_not_awaited()
