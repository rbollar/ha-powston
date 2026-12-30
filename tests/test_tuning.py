"""Tuning writes, scheduled-change cancel and the export-limit flag."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.powston.api import PowstonApi, PowstonAuthError, PowstonRefusedError
from custom_components.powston.const import DOMAIN
from custom_components.powston.tuning import (
    auto_tuned_in_effect,
    explicit_keys,
    not_in_effect_message,
    only_explicit,
    plan_changes,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .conftest import CODES, TUNING
from .test_init import ENTRY_DATA

# Powston's own name for the copy it tunes, enabled, with the user's script off.
AUTO_TUNED_CODES = [
    {"id": 3002, "name": "PowstonAutoTuned: Custom", "enabled": True},
    {"id": 3001, "name": "Custom", "enabled": False},
]


@pytest.fixture(autouse=True)
def _auto_tuned(mock_api: AsyncMock) -> None:
    """Most tests run on a site where tuning takes effect."""
    mock_api.get_user_codes.return_value = AUTO_TUNED_CODES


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
    assert "app.powston.com" in plan.errors[0]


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


def test_auto_tuned_in_effect() -> None:
    assert auto_tuned_in_effect(AUTO_TUNED_CODES)
    assert not auto_tuned_in_effect(CODES)
    # Present but disabled, as on a site running its own script.
    assert not auto_tuned_in_effect(
        [{"name": "PowstonAutoTuned: Custom", "enabled": False}, *CODES]
    )
    assert "enabled: Custom" in not_in_effect_message(CODES)


# ---- through Home Assistant -------------------------------------------------------


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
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
    assert site["in_effect"] is True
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
        42, {"min_soc": 10, "reason": "test"}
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


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_refused_off_auto_tuned(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    """On a site running its own script, writes are refused and preview explains why."""
    mock_api.get_user_codes.return_value = CODES
    await _setup(hass)
    with pytest.raises(ServiceValidationError, match="isn't the enabled script"):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"min_soc": 6}, blocking=True, return_response=True
        )
    mock_api.post_training_parameters.assert_not_awaited()

    # Preview still answers. Step limits against defaults are reported, not raised.
    response = await hass.services.async_call(
        DOMAIN,
        "update_tuning",
        {"min_soc": 30, "preview": True},
        blocking=True,
        return_response=True,
    )
    site = response["sites"][0]
    assert site["in_effect"] is False
    assert site["applied"] is False
    assert "Custom" in site["warnings"][0]
    assert "more than 5 points" in site["refusals"][0]

    with pytest.raises(ServiceValidationError, match="isn't the enabled script"):
        await hass.services.async_call(
            DOMAIN,
            "schedule_change",
            {"kind": "tuning", "effective_at": "2026-12-10T09:00:00", "params": {"min_soc": 6}},
            blocking=True,
        )
    mock_api.post_scheduled_change.assert_not_awaited()


@pytest.mark.usefixtures("mock_mqtt")
async def test_tuning_sensors_off_auto_tuned(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    """Defaults from a script that isn't running aren't shown as tuning values."""
    mock_api.get_user_codes.return_value = CODES
    await _setup(hass)
    # No value at setup: created disabled, so no state.
    assert hass.states.get("sensor.powston_demo_tuning_minimum_soc") is None
    assert hass.states.get("sensor.powston_demo_scheduled_changes").state == "1"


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
    scheduled = hass.states.get("sensor.powston_demo_scheduled_changes")
    assert scheduled.state == "1"
    assert scheduled.attributes["changes"][0]["id"] == 501
    assert hass.states.get("sensor.powston_demo_tuning_minimum_soc").state == "5"
    # No current value at setup: created disabled.
    assert hass.states.get("sensor.powston_demo_tuning_maximum_soc") is None

    await hass.services.async_call(
        DOMAIN, "cancel_scheduled_change", {"change_id": 501}, blocking=True
    )
    mock_api.delete_scheduled_change.assert_awaited_once_with(42, 501)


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
    assert await api.get_scheduled_changes(42) == [{"id": 1}]
    api._request = AsyncMock(return_value=[{"id": 2}])
    assert await api.get_scheduled_changes(42) == [{"id": 2}]


@pytest.mark.usefixtures("mock_mqtt")
async def test_tuning_refusal_does_not_force_reauth(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    """A 403 on the tuning or scheduled-changes reads must not break the entry."""
    mock_api.get_training_parameters.side_effect = PowstonAuthError("Forbidden (403)")
    mock_api.get_scheduled_changes.side_effect = PowstonAuthError("Forbidden (403)")
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.powston_logger1000_10001_battery_state_of_charge") is not None
    # Refused means unknown, not "nothing scheduled".
    assert hass.states.get("sensor.powston_demo_scheduled_changes").state == "unavailable"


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


async def test_api_status_false_is_a_refusal() -> None:
    """Powston's 200 with status false (live, 2026-12-10) must not count as applied."""
    api = PowstonApi(AsyncMock(), "key")
    api._request = AsyncMock(
        return_value={
            "status": False,
            "report": "No enabled tunable user code for this site; no variables were written.",
            "problems": [],
        }
    )
    with pytest.raises(PowstonRefusedError, match="no variables were written"):
        await api.post_training_parameters(42, {"IMPORT_FACTOR": 20})
    api._request = AsyncMock(return_value={"status": True, "report": "ok"})
    assert await api.post_training_parameters(42, {"IMPORT_FACTOR": 20}) == {
        "status": True,
        "report": "ok",
    }


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_reports_powston_refusal(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    await _setup(hass)
    mock_api.post_training_parameters.side_effect = PowstonRefusedError("no variables were written")
    with pytest.raises(HomeAssistantError, match="no variables were written"):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"min_soc": 6}, blocking=True, return_response=True
        )


def test_only_keys_the_script_sets_count() -> None:
    script = "min_soc = 10  # floor\n    BATTERY_SOC_NEEDED=9\nif DEFAULT_EXPORT == 3:\n    pass\n"
    assert explicit_keys(script) == {"min_soc", "BATTERY_SOC_NEEDED"}
    current = {"min_soc": 10, "BATTERY_SOC_NEEDED": 9, "DEFAULT_EXPORT": 20}
    assert only_explicit(current, [script]) == {
        "min_soc": 10,
        "BATTERY_SOC_NEEDED": 9,
        "DEFAULT_EXPORT": None,
    }


@pytest.mark.usefixtures("mock_mqtt")
async def test_update_tuning_refuses_key_the_script_does_not_set(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    """Powston reports a schema default for an unset key; don't step from it."""
    await _setup(hass)
    mock_api.get_tuning_user_code.return_value = {"enabled": True, "user_code": "c_rating = 5\n"}
    with pytest.raises(ServiceValidationError, match=r"app\.powston\.com"):
        await hass.services.async_call(
            DOMAIN, "update_tuning", {"min_soc": 6}, blocking=True, return_response=True
        )
    mock_api.post_training_parameters.assert_not_awaited()
