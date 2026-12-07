"""Config flow and setup tests."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.powston.api import PowstonAuthError
from custom_components.powston.const import (
    CONF_API_KEY,
    CONF_MQTT_ENABLED,
    CONF_MQTT_PASSWORD,
    CONF_MQTT_USER,
    CONF_SITE_ID,
    DOMAIN,
)
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import PARAMS, RUNTIME

ENTRY_DATA = {
    CONF_API_KEY: "abc",
    CONF_SITE_ID: 65,
    "site_name": "bollar",
    "nem_state": "QLD",
    CONF_MQTT_USER: "bollar",
    CONF_MQTT_PASSWORD: "secret",
}


async def test_config_flow_single_site(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "Bearer abc"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Powston bollar"
    assert result["data"][CONF_API_KEY] == "abc"
    assert result["data"][CONF_SITE_ID] == 65
    assert result["data"][CONF_MQTT_USER] == "bollar"
    assert result["options"][CONF_MQTT_ENABLED] is True


async def test_config_flow_invalid_auth(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    mock_api.get_user.side_effect = PowstonAuthError("nope")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_config_flow_multiple_sites(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    mock_api.get_sites.return_value = [
        {"id": 1, "name": "ian", "mqtt_user": "ian", "mqtt_password": "p"},
        {"id": 65, "name": "bollar", "mqtt_user": "bollar", "mqtt_password": "s"},
    ]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "abc"}
    )
    assert result["step_id"] == "site"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SITE_ID: "65"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SITE_ID] == 65


@pytest.mark.usefixtures("mock_mqtt")
async def test_setup_creates_entities(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, options={CONF_MQTT_ENABLED: True}, unique_id="65"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    soc = hass.states.get("sensor.powston_logger1000_73009_battery_state_of_charge")
    assert soc is not None
    assert soc.state == "80.3"
    assert hass.states.get("sensor.powston_logger1000_73009_decision_reason").state.startswith("✅")
    assert hass.states.get("binary_sensor.powston_logger1000_73009_telemetry_stale").state == "off"
    assert (
        hass.states.get("binary_sensor.powston_logger1000_73009_telemetry_stale_hold").state == "on"
    )
    assert hass.states.get("sensor.powston_bollar_site_buy_price").state == "35.09"
    assert hass.states.get("select.powston_logger1000_73009_manual_action").state == "unknown"
    assert hass.states.get("switch.powston_logger1000_73009_script_orchestrator").state == "on"
    assert hass.states.get("binary_sensor.powston_bollar_mqtt_connected").state == "off"

    # Optional sensors with no value at setup are created disabled.
    assert hass.states.get("sensor.powston_logger1000_73009_battery_voltage") is None

    # MQTT push updates the runtime coordinator immediately.
    runtime = entry.runtime_data.runtime
    runtime.handle_mqtt_inverter(73009, {**RUNTIME, "battery_soc": 55.0})
    await hass.async_block_till_done()
    assert (
        hass.states.get("sensor.powston_logger1000_73009_battery_state_of_charge").state == "55.0"
    )
    assert runtime.mqtt_fresh

    runtime.handle_mqtt_status(True)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.powston_bollar_mqtt_connected").state == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("mock_mqtt")
async def test_select_and_switch_call_api(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="65")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.powston_logger1000_73009_manual_action", "option": "export"},
        blocking=True,
    )
    mock_api.set_manual_action.assert_awaited_once()
    args, kwargs = mock_api.set_manual_action.call_args
    assert args == (73009, "export")
    assert kwargs["minutes"] == 60

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.powston_logger1000_73009_script_orchestrator"},
        blocking=True,
    )
    mock_api.disable_code.assert_awaited_once_with(2328)

    await hass.services.async_call(
        DOMAIN,
        "set_manual_action",
        {"mode": "import", "minutes": 30, "max_soc": 90},
        blocking=True,
    )
    args, kwargs = mock_api.set_manual_action.call_args
    assert args == (73009, "import")
    assert kwargs["minutes"] == 30
    assert kwargs["max_soc"] == 90


@pytest.mark.usefixtures("mock_mqtt")
async def test_rest_fallback_when_mqtt_quiet(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="65")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data.runtime
    calls_before = mock_api.get_runtime_params.await_count

    # No MQTT yet -> refresh polls REST.
    await runtime.async_refresh()
    assert mock_api.get_runtime_params.await_count == calls_before + 1

    # Fresh MQTT -> refresh skips REST.
    runtime.handle_mqtt_inverter(73009, RUNTIME)
    await runtime.async_refresh()
    assert mock_api.get_runtime_params.await_count == calls_before + 1


@pytest.mark.usefixtures("mock_mqtt")
async def test_telemetry_stale_hold_absent_is_off(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    """Powston drops telemetry_stale_hold when the hold clears; absent must read off, not unavailable."""
    mock_api.get_inverter_params.return_value = {
        k: v for k, v in PARAMS.items() if k != "telemetry_stale_hold"
    }
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, options={CONF_MQTT_ENABLED: True}, unique_id="65"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.powston_logger1000_73009_telemetry_stale_hold")
    assert state is not None
    assert state.state == "off"
