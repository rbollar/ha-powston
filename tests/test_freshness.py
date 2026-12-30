"""Stale, partial and racing data must not pass for current data."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
import voluptuous as vol

from custom_components.powston.api import PowstonApiError
from custom_components.powston.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import INVERTER, PRICE
from .test_init import ENTRY_DATA

pytestmark = pytest.mark.usefixtures("mock_mqtt")

BUY_PRICE = "sensor.powston_demo_site_buy_price"
SOC = "sensor.powston_logger1000_{}_battery_state_of_charge"


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_mqtt_during_rest_poll_wins(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    runtime = (await _setup(hass)).runtime_data.runtime

    async def slow(_inverter_id: int) -> dict:
        runtime.handle_mqtt_inverter(10001, {"battery_soc": 55.0})
        return {"battery_soc": 80.0}

    mock_api.get_runtime_params.side_effect = slow
    await runtime.async_refresh()
    assert runtime.data.inverters[10001]["battery_soc"] == 55.0
    assert runtime.data.inverters[10001]["_source"] == "mqtt"


async def test_quiet_inverter_is_polled_while_another_publishes(
    hass: HomeAssistant, mock_api: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    mock_api.get_inverters.return_value = [INVERTER, {**INVERTER, "id": 10002}]
    runtime = (await _setup(hass)).runtime_data.runtime
    mock_api.get_runtime_params.reset_mock()

    # Messages every 20 s must not keep postponing the 60 s poll.
    for _ in range(6):
        freezer.tick(timedelta(seconds=20))
        runtime.handle_mqtt_inverter(10001, {"battery_soc": 55.0})
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    polled = {call.args[0] for call in mock_api.get_runtime_params.call_args_list}
    assert polled == {10002}


async def test_failing_quiet_inverter_goes_unavailable_alone(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_api.get_inverters.return_value = [INVERTER, {**INVERTER, "id": 10002}]
    runtime = (await _setup(hass)).runtime_data.runtime
    mock_api.get_runtime_params.side_effect = PowstonApiError(400, "nope")
    for _ in range(2):
        freezer.tick(timedelta(minutes=8))
        runtime.handle_mqtt_inverter(10001, {"battery_soc": 55.0})
        await runtime.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SOC.format(10001)).state == "55.0"
    assert hass.states.get(SOC.format(10002)).state == "unavailable"
    assert caplog.text.count("No live data for Powston inverter 10002") == 1


async def test_old_price_expires_and_recovers(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    params = (await _setup(hass)).runtime_data.params
    mock_api.get_my_price.side_effect = PowstonApiError(400, "no price")

    async def poll(minutes: int) -> str:
        freezer.tick(timedelta(minutes=minutes))
        await params.async_refresh()
        await hass.async_block_till_done()
        return hass.states.get(BUY_PRICE).state

    assert await poll(5) == "35.09"
    assert await poll(5) == "35.09"
    assert await poll(5) == "unavailable"
    assert await poll(5) == "unavailable"
    assert caplog.text.count("Powston price is unavailable") == 1

    mock_api.get_my_price.side_effect = None
    mock_api.get_my_price.return_value = PRICE
    assert await poll(5) == "35.09"


async def test_mqtt_site_sensors_start_enabled(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = await _setup(hass)
    live = [
        e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if "grid_cost" in e.unique_id or "aemo_price" in e.unique_id
    ]
    assert len(live) == 6
    assert not [e.entity_id for e in live if e.disabled]


async def test_unknown_scheduled_changes_are_not_zero(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    mock_api.get_scheduled_changes.side_effect = PowstonApiError(400, "nope")
    await _setup(hass)
    assert hass.states.get("sensor.powston_demo_scheduled_changes").state == "unavailable"


async def test_manual_action_rejects_unknown_fields(
    hass: HomeAssistant, mock_api: AsyncMock
) -> None:
    await _setup(hass)
    call = {"entity_id": "select.powston_logger1000_10001_manual_action", "mode": "charge"}
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "set_manual_action", {**call, "bogus": 1}, blocking=True
        )
    mock_api.set_manual_action.assert_not_called()
    await hass.services.async_call(DOMAIN, "set_manual_action", call, blocking=True)
    mock_api.set_manual_action.assert_called_once()
