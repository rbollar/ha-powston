"""Config flow and setup tests."""

from __future__ import annotations

import asyncio
import ssl
from typing import Any
from unittest.mock import AsyncMock, patch

import aiomqtt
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
from custom_components.powston.mqtt import PowstonMqtt
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from .conftest import PARAMS, RUNTIME

ENTRY_DATA = {
    CONF_API_KEY: "abc",
    CONF_SITE_ID: 42,
    "site_name": "demo",
    "nem_state": "QLD",
    CONF_MQTT_USER: "demo",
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
    assert result["title"] == "Powston demo"
    assert result["data"][CONF_API_KEY] == "abc"
    assert result["data"][CONF_SITE_ID] == 42
    assert result["data"][CONF_MQTT_USER] == "demo"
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
        {"id": 1, "name": "other", "mqtt_user": "other", "mqtt_password": "p"},
        {"id": 42, "name": "demo", "mqtt_user": "demo", "mqtt_password": "s"},
    ]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "abc"}
    )
    assert result["step_id"] == "site"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SITE_ID: "42"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SITE_ID] == 42


@pytest.mark.usefixtures("mock_mqtt")
async def test_setup_creates_entities(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, options={CONF_MQTT_ENABLED: True}, unique_id="42"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    soc = hass.states.get("sensor.powston_logger1000_10001_battery_state_of_charge")
    assert soc is not None
    assert soc.state == "80.3"
    assert hass.states.get("sensor.powston_logger1000_10001_decision_reason").state.startswith("✅")
    assert hass.states.get("binary_sensor.powston_logger1000_10001_telemetry_stale").state == "off"
    assert (
        hass.states.get("binary_sensor.powston_logger1000_10001_telemetry_stale_hold").state == "on"
    )
    assert hass.states.get("sensor.powston_demo_site_buy_price").state == "35.09"
    assert hass.states.get("select.powston_logger1000_10001_manual_action").state == "unknown"
    assert hass.states.get("switch.powston_logger1000_10001_script_custom").state == "on"
    assert hass.states.get("binary_sensor.powston_demo_mqtt_connected").state == "off"

    # Optional sensors with no value at setup are created disabled.
    assert hass.states.get("sensor.powston_logger1000_10001_battery_voltage") is None

    # MQTT push updates the runtime coordinator immediately.
    runtime = entry.runtime_data.runtime
    runtime.handle_mqtt_inverter(10001, {**RUNTIME, "battery_soc": 55.0})
    await hass.async_block_till_done()
    assert (
        hass.states.get("sensor.powston_logger1000_10001_battery_state_of_charge").state == "55.0"
    )
    assert runtime.mqtt_fresh(10001)

    runtime.handle_mqtt_status(True)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.powston_demo_mqtt_connected").state == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("mock_mqtt")
async def test_select_and_switch_call_api(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.powston_logger1000_10001_manual_action", "option": "export"},
        blocking=True,
    )
    mock_api.set_manual_action.assert_awaited_once()
    args, kwargs = mock_api.set_manual_action.call_args
    assert args == (10001, "export")
    assert kwargs["minutes"] == 60

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.powston_logger1000_10001_script_custom"},
        blocking=True,
    )
    mock_api.disable_code.assert_awaited_once_with(3001)

    await hass.services.async_call(
        DOMAIN,
        "set_manual_action",
        {"mode": "import", "minutes": 30, "max_soc": 90},
        blocking=True,
    )
    args, kwargs = mock_api.set_manual_action.call_args
    assert args == (10001, "import")
    assert kwargs["minutes"] == 30
    assert kwargs["max_soc"] == 90


@pytest.mark.usefixtures("mock_mqtt")
async def test_rest_fallback_when_mqtt_quiet(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data.runtime
    calls_before = mock_api.get_runtime_params.await_count

    # No MQTT yet -> refresh polls REST.
    await runtime.async_refresh()
    assert mock_api.get_runtime_params.await_count == calls_before + 1

    # Fresh MQTT -> refresh skips REST.
    runtime.handle_mqtt_inverter(10001, RUNTIME)
    await runtime.async_refresh()
    assert mock_api.get_runtime_params.await_count == calls_before + 1


@pytest.mark.usefixtures("mock_mqtt")
async def test_telemetry_stale_hold_absent_is_off(hass: HomeAssistant, mock_api: AsyncMock) -> None:
    """Powston drops telemetry_stale_hold when the hold clears; absent must read off, not unavailable."""
    mock_api.get_inverter_params.return_value = {
        k: v for k, v in PARAMS.items() if k != "telemetry_stale_hold"
    }
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, options={CONF_MQTT_ENABLED: True}, unique_id="42"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.powston_logger1000_10001_telemetry_stale_hold")
    assert state is not None
    assert state.state == "off"


@pytest.mark.usefixtures("mock_mqtt")
async def test_inverter_device_is_linked_to_site_device(
    hass: HomeAssistant, mock_api: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    dev_reg = dr.async_get(hass)
    site = dev_reg.async_get_device_by_identifier((DOMAIN, "site_42"), entry.entry_id)
    inverter = dev_reg.async_get_device_by_identifier((DOMAIN, "inverter_10001"), entry.entry_id)
    assert site is not None
    assert inverter is not None
    assert entry.runtime_data.site_device_id == site.id
    assert inverter.via_device_id == site.id
    # Neither the deprecated via_device nor DeviceInfo unpacking is reported.
    assert "via_device" not in caplog.text
    assert "as_dict()" not in caplog.text

    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("saved_port", "port"), [(1883, 8883), (8883, 8883), (9999, 9999)])
async def test_plaintext_mqtt_options_are_migrated(
    hass: HomeAssistant,
    mock_api: AsyncMock,
    mock_mqtt: AsyncMock,
    saved_port: int,
    port: int,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=ENTRY_DATA,
        options={"mqtt_tls": False, "mqtt_port": saved_port, "manual_minutes": 30},
        unique_id="42",
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert dict(entry.options) == {"mqtt_port": port, "manual_minutes": 30}
    assert entry.minor_version == 2


async def test_mqtt_connects_with_verified_tls(hass: HomeAssistant) -> None:
    client = PowstonMqtt(
        hass,
        host="mqtt.example",
        port=8883,
        username="demo",
        password="secret",
        prefix="demo",
        nem_state=None,
        client_id="test",
        on_inverter=lambda *_: None,
        on_site_value=lambda *_: None,
        on_status=lambda *_: None,
    )
    called = asyncio.Event()

    def connect(**kwargs: Any) -> None:
        called.set()
        raise aiomqtt.MqttError("stop here")

    with patch("custom_components.powston.mqtt.aiomqtt.Client", side_effect=connect) as cls:
        await client.async_start()
        async with asyncio.timeout(5):
            await called.wait()
        await client.async_stop()
    context = cls.call_args.kwargs["tls_context"]
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname
