"""Combo device-page controls preserve the app's other cleaning settings.

Version: 1.0; Status: Testing; Date: 2026-12-21
Criticality: Robot settings; Domain: SwitchBot Vacuum
Dependencies: pytest, Home Assistant; Purpose: Validate global settings only.
Change Log: Add selector, polling and preservation tests; Future: HA hardware checks.
"""
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import Platform
from homeassistant.exceptions import HomeAssistantError

from custom_components.switchbot_vacuum import async_setup_entry, async_unload_entry
from custom_components.switchbot_vacuum.combo_settings import COMBO_PASSES, COMBO_SUCTION
from custom_components.switchbot_vacuum.select import SwitchBotComboSetting, async_setup_entry as setup_select
from custom_components.switchbot_vacuum.vacuum import SwitchBotS10Vacuum
from tests.test_combo_start import MODE, combo  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [{"fan_level": 2}, {"times": 1}])
async def test_setting_changes_only_one_field_without_cleaning(combo, changes):
    proposed = {**MODE, **changes}
    combo.async_get_properties.side_effect = [{1053: deepcopy(MODE)}, {1053: proposed}]
    await combo.async_combo_set_settings(changes)
    combo.async_send_command.assert_awaited_once_with(1043, {"0": proposed})
    assert combo.data["clean_mode"] == proposed


@pytest.mark.asyncio
async def test_unchanged_setting_sends_no_command(combo):
    await combo.async_combo_set_settings({"times": 2})
    combo.async_send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_delayed_readback_retries_reads_only(combo):
    proposed = {**MODE, "times": 1}
    combo.async_get_properties.side_effect = [{1053: MODE}, {1053: MODE}, {1053: proposed}]
    with patch("custom_components.switchbot_vacuum.coordinator.asyncio.sleep", new_callable=AsyncMock):
        await combo.async_combo_set_settings({"times": 1})
    assert combo.async_send_command.await_count == 1
    assert combo.async_get_properties.await_count == 3


@pytest.mark.asyncio
async def test_unverified_settings_never_resend_write(combo):
    with patch("custom_components.switchbot_vacuum.coordinator.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(HomeAssistantError, match="could not be verified"):
            await combo.async_combo_set_settings({"times": 1})
    assert combo.async_send_command.await_count == 1
    assert combo.async_get_properties.await_count == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [{"type": "mop"}, {"fan_level": True}, {"times": 3}])
async def test_invalid_changes_are_rejected_before_write(combo, changes):
    with pytest.raises(HomeAssistantError):
        await combo.async_combo_set_settings(changes)
    combo.async_send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_fan_speed_keeps_passes(combo):
    combo.async_combo_set_settings = AsyncMock()
    entity = SwitchBotS10Vacuum(combo)
    await entity.async_set_fan_speed("standard")
    combo.async_combo_set_settings.assert_awaited_once_with({"fan_level": 2})
    combo.data["clean_mode"] = dict(MODE)
    assert entity.fan_speed == "max"


@pytest.mark.asyncio
async def test_device_page_registers_both_selectors(combo):
    hass = MagicMock()
    hass.data = {"switchbot_vacuum": {combo.entry.entry_id: combo}}
    add = MagicMock()
    await setup_select(hass, combo.entry, add)
    entities = add.call_args.args[0]
    assert [e.name for e in entities] == ["Suction", "Cleaning passes"]
    assert entities[0].options == ["Quiet", "Standard", "Strong", "Max"]
    assert entities[1].options == ["1", "2"]
    assert len({e.unique_id for e in entities}) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("field,name,choices,option,expected", [
    ("fan_level", "Suction", COMBO_SUCTION, "Strong", 3),
    ("times", "Cleaning passes", COMBO_PASSES, "1", 1),
])
async def test_selectors_show_readback_and_call_only_setting(combo, field, name, choices, option, expected):
    combo.data["clean_mode"] = dict(MODE)
    combo.async_combo_set_settings = AsyncMock()
    entity = SwitchBotComboSetting(combo, field, name, choices)
    assert entity.current_option == ("Max" if field == "fan_level" else "2")
    await entity.async_select_option(option)
    combo.async_combo_set_settings.assert_awaited_once_with({field: expected})
    combo.data["clean_mode"][field] = True
    assert entity.current_option is None


@pytest.mark.asyncio
async def test_poll_reads_mode_without_assuming_defaults(combo):
    combo._last_room_refresh = float("inf")
    combo._schedule_combo_route = MagicMock()
    data = await combo._async_update_data_combo()
    assert data["clean_mode"] == MODE
    combo.async_get_properties.side_effect = ValueError("private server details")
    data = await combo._async_update_data_combo()
    assert data["clean_mode"] == {}
    assert data["work_status"] == 3


@pytest.mark.asyncio
async def test_combo_forwards_and_unloads_select_platform(combo):
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    combo.async_config_entry_first_refresh = AsyncMock()
    combo.async_stop_combo_routes = AsyncMock()
    with patch("custom_components.switchbot_vacuum.SwitchBotS10Coordinator", return_value=combo):
        await async_setup_entry(hass, combo.entry)
    platforms = hass.config_entries.async_forward_entry_setups.call_args.args[1]
    assert Platform.SELECT in platforms
    assert await async_unload_entry(hass, combo.entry)
    assert hass.config_entries.async_unload_platforms.call_args.args[1] == platforms
