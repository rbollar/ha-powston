"""Tuning writes, scheduled-change cancel and the export-limit flag."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.powston.api import PowstonApi, PowstonAuthError
from custom_components.powston.const import DOMAIN
from custom_components.powston.tuning import plan_changes, script_warnings
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .conftest import PARAMS, TUNING
from .test_init import ENTRY_DATA

# ---- the rules on their own ------------------------------------------------------


def test_soc_step_limit() -> None:
    ok = plan_changes({"min_soc": 5}, {"min_soc": 10}, acknowledge_low_export=False)
    assert ok.errors == []
    assert ok.changes == [{"parameter": "min_soc", "from": 5, "to": 10}]

    too_far = plan_changes({"min_soc": 5}, {"min_soc": 11}, acknowledge_low_export=False)
    assert too_far.changes == []
    assert "more than 5 points" in too_far.errors[0]
    assert "next: 10" in too_far.errors[0]

    down = plan_changes(
        {"BATTERY_SOC_NEEDED": 80}, {"BATTERY_SOC_NEEDED": 70}, acknowledge_low_export=False
    )
    assert "next: 75" in down.errors[0]


def test_soc_unknown_current_is_refused() -> None:
    plan = plan_changes({"max_soc": None}, {"max_soc": 95}, acknowledge_low_export=False)
    assert plan.changes == []
    assert "doesn't report a current value" in plan.errors[0]


def test_ev_export_limit_only_limited_when_lowered() -> None:
    up = plan_changes(
        {"EV_EXPORT_LIMIT": 50}, {"EV_EXPORT_LIMIT": 90}, acknowledge_low_export=False
    )
    assert up.errors == []
    down = plan_changes(
        {"EV_EXPORT_LIMIT": 50}, {"EV_EXPORT_LIMIT": 40}, acknowledge_low_export=False
    )
    assert "more than 5 points" in down.errors[0]


def test_export_guide_decrease_needs_acknowledgment() -> None:
    plan = plan_changes({"DEFAULT_EXPORT": 9}, {"DEFAULT_EXPORT": 8}, acknowledge_low_export=False)
    assert "acknowledge_below_advised_guide" in plan.errors[0]
    acked = plan_changes({"DEFAULT_EXPORT": 9}, {"DEFAULT_EXPORT": 8}, acknowledge_low_export=True)
    assert acked.errors == []
    raised = plan_changes(
        {"DEFAULT_EXPORT": 9}, {"DEFAULT_EXPORT": 30}, acknowledge_low_export=False
    )
    assert raised.errors == []


def test_unchanged_and_unknown_keys() -> None:
    plan = plan_changes(
        {"min_soc": 5, "IMPORT_FACTOR": 38},
        {"min_soc": 5.0, "IMPORT_FACTOR": 40, "regex_pattern": ".*"},
        acknowledge_low_export=False,
    )
    assert plan.unchanged == ["min_soc"]
    assert plan.body == {"IMPORT_FACTOR": 40}
    assert "regex_pattern" in plan.errors[0]


def test_script_warning() -> None:
    assert script_warnings(["PowstonAutoTuned"]) == []
    assert "Orchestrator" in script_warnings(["Orchestrator", None])[0]


# ---- through Home Assistant -------------------------------------------------------


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="65")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_preview_writes_nothing(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    await _setup(hass)
    response = await hass.services.async_call(
        DOMAIN,
        "update_tuning",
        {"min_soc": 8, "preview": True},
        blocking=True,
        return_response=True,
    )
    mock_api.post_training_parameters.assert_not_awaited()
    site = response["sites"][0]
    assert response["preview"] is True
    assert site["applied"] is False
    assert site["changes"] == [{"parameter": "min_soc", "from": 5, "to": 8}]
    assert site["warnings"] == []


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_applies_only_changed_keys(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    await _setup(hass)
    response = await hass.services.async_call(
        DOMAIN,
        "update_tuning",
        {"min_soc": 10, "always_import_soc": 20, "reason": "test"},
        blocking=True,
        return_response=True,
    )
    mock_api.post_training_parameters.assert_awaited_once_with(
        65, {"min_soc": 10, "reason": "test"}
    )
    assert response["sites"][0]["applied"] is True
    assert response["sites"][0]["unchanged"] == ["ALWAYS_IMPORT_SOC"]


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_checks_fresh_values(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    """The step check reads Powston now, not the coordinator's cached copy."""
    await _setup(hass)
    mock_api.get_training_parameters.return_value = {**TUNING, "min_soc": 20}
    with pytest.raises(ServiceValidationError, match="more than 5 points"):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"min_soc": 10}, blocking=True, return_response=True
        )
    mock_api.post_training_parameters.assert_not_awaited()


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_refusals_and_range(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass)
    with pytest.raises(ServiceValidationError, match="acknowledge_below_advised_guide"):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"default_export": 5}, blocking=True, return_response=True
        )
    # Out of range is caught by the service schema before anything runs.
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"min_soc": 150}, blocking=True, return_response=True
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"reason": "nothing"}, blocking=True, return_response=True
        )
    mock_api.post_training_parameters.assert_not_awaited()


async def test_update_tuning_warns_about_custom_script(
    hass: HomeAssistant, mock_api: AsyncMock, mock_mqtt: AsyncMock
) -> None:
    mock_api.get_inverter_params.return_value = {**PARAMS, "user_code_name": "Orchestrator"}
    await _setup(hass)
    response = await hass.services.async_call(
        DOMAIN,
        "update_tuning",
        {"min_soc": 6, "preview": True},
        blocking=True,
        return_response=True,
    )
    assert "Orchestrator" in response["sites"][0]["warnings"][0]


@pytest.mark.usefixtures("mock_mqtt")
async def test_schedule_tuning_change_is_checked(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass)
    with pytest.raises(ServiceValidationError, match="more than 5 points"):
        await hass.services.async_call(
            DOMAIN,
            "schedule_change",
            {
                "kind": "tuning",
                "effective_at": "2026-12-10T09:00:00",
                "params": {"min_soc": 30},
            },
            blocking=True,
        )
    mock_api.post_scheduled_change.assert_not_awaited()

    # Keys this integration doesn't know (here a P2P window) go to Powston unchecked.
    await hass.services.async_call(
        DOMAIN,
        "schedule_change",
        {
            "kind": "tuning",
            "effective_at": "2026-12-10T09:00:00",
            "params": {"min_soc": 9, "P2P_EXPORT_POWER": 3000},
        },
        blocking=True,
    )
    mock_api.post_scheduled_change.assert_awaited_once()


@pytest.mark.usefixtures("mock_mqtt")
async def test_cancel_and_sensors(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass)
    scheduled = hass.states.get("sensor.powston_bollar_scheduled_changes")
    assert scheduled.state == "1"
    assert scheduled.attributes["changes"][0]["id"] == 501
    assert hass.states.get("sensor.powston_bollar_tuning_minimum_soc").state == "5"
    # No current value at setup: created disabled.
    assert hass.states.get("sensor.powston_bollar_tuning_maximum_soc") is None

    await hass.services.async_call(
        DOMAIN, "cancel_scheduled_change", {"change_id": 501}, blocking=True
    )
    mock_api.delete_scheduled_change.assert_awaited_once_with(65, 501)


@pytest.mark.usefixtures("mock_mqtt")
async def test_manual_action_export_limit(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    await _setup(hass)
    await hass.services.async_call(
        DOMAIN, "set_manual_action", {"mode": "export", "export_limit": True}, blocking=True
    )
    _, kwargs = mock_api.set_manual_action.call_args
    assert kwargs["export_limit"] is True


async def test_api_sends_export_limit_only_when_set() -> None:
    api = PowstonApi(AsyncMock(), "key")
    api._request = AsyncMock(return_value={})
    await api.set_manual_action(1, "export")
    assert "exportLimit" not in api._request.call_args.kwargs["json"]
    await api.set_manual_action(1, "export", export_limit=False)
    assert api._request.call_args.kwargs["json"]["exportLimit"] is False


async def test_api_scheduled_changes_shapes() -> None:
    api = PowstonApi(AsyncMock(), "key")
    api._request = AsyncMock(return_value={"scheduled_changes": [{"id": 1}, "junk"]})
    assert await api.get_scheduled_changes(65) == [{"id": 1}]
    api._request = AsyncMock(return_value=[{"id": 2}])
    assert await api.get_scheduled_changes(65) == [{"id": 2}]


@pytest.mark.usefixtures("mock_mqtt")
async def test_tuning_refusal_does_not_force_reauth(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    """A 403 on the tuning or scheduled-changes reads must not break the entry."""
    mock_api.get_training_parameters.side_effect = PowstonAuthError("Forbidden (403)")
    mock_api.get_scheduled_changes.side_effect = PowstonAuthError("Forbidden (403)")
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.powston_logger1000_73009_battery_state_of_charge") is not None
    assert hass.states.get("sensor.powston_bollar_scheduled_changes").state == "0"


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_rejects_unknown_fields(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    await _setup(hass)
    with pytest.raises(ServiceValidationError, match="Unknown tuning fields: DEFAULT_EXPORT"):
        await hass.services.async_call(
            DOMAIN,
            "update_tuning",
            {"min_soc": 6, "DEFAULT_EXPORT": 5},
            blocking=True,
            return_response=True,
        )
    with pytest.raises(ServiceValidationError, match="Deye"):
        await hass.services.async_call(
            DOMAIN,
            "update_tuning",
            {"grid_measure": "ZERO_EXPORT_TO_CT"},
            blocking=True,
            return_response=True,
        )
    mock_api.post_training_parameters.assert_not_awaited()
