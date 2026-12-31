"""Diagnostics must not expose account identifiers or free text."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.powston.const import (
    CONF_MQTT_ENABLED,
    CONF_MQTT_PREFIX,
    DOMAIN,
)
from custom_components.powston.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant

from .conftest import INVERTER, PARAMS, RUNTIME, SITE
from .test_init import ENTRY_DATA

LOGIN = "zqlogin"
SITE_NAME = "Zq House"
NOTE = "zq private note"
SCRIPT = "Zq private script"


async def test_diagnostics_redact_identifiers(
    hass: HomeAssistant, mock_api: AsyncMock, mock_mqtt: AsyncMock
) -> None:
    site = {**SITE, "name": SITE_NAME, "display_name": SITE_NAME, "mqtt_user": LOGIN}
    mock_api.get_site.return_value = site
    mock_api.get_sites.return_value = [site]
    mock_api.get_inverters.return_value = [{**INVERTER, "name": SITE_NAME}]
    mock_api.get_manual_actions.return_value = [{"id": 1, "mode": "charge", "notes": NOTE}]
    mock_api.get_user_codes.return_value = [{"id": 3001, "name": SCRIPT, "enabled": True}]
    mock_api.get_inverter_params.return_value = {**PARAMS, "user_code_name": SCRIPT}
    mock_mqtt.topics = [f"{LOGIN}/powston/+/state"]
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**ENTRY_DATA, "site_name": SITE_NAME, "mqtt_user": LOGIN},
        options={CONF_MQTT_ENABLED: True, CONF_MQTT_PREFIX: LOGIN},
        unique_id="42",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry), default=str)
    for secret in (LOGIN, SITE_NAME, NOTE, SCRIPT, "secret", ENTRY_DATA["api_key"]):
        assert secret not in text, secret


async def test_diagnostics_redact_real_field_names(
    hass: HomeAssistant, mock_api: AsyncMock, mock_mqtt: AsyncMock
) -> None:
    """Fields a real 0.5.0 download left readable (2026-12-31), with made-up values."""
    ids = {
        key: 770000 + n
        for n, key in enumerate(
            (
                "amber_site_id",
                "pvoutput_site_id",
                "owner_user_id",
                "vendor_id",
                "vendor_uuid",
                "charger_id",
                "ev_connector_id",
                "primary_utility_meter_id",
                "utility_meter_record_id",
                "installer_id",
                "user_code_id",
                "_runtime_data_id",
                "somethingNewId",
            )
        )
    }
    inverter_id, site_id = 990001, 880001
    common = {**ids, "site_id": site_id, "inverter_id": inverter_id}
    email = "zq.person@example.com"
    site = {**SITE, **common, "id": site_id, "primary_inverter_id": inverter_id}
    mock_api.get_site.return_value = site
    mock_api.get_sites.return_value = [site]
    mock_api.get_inverters.return_value = [{**INVERTER, **common, "id": inverter_id}]
    mock_api.get_runtime_params.return_value = {**RUNTIME, **common}
    mock_api.get_inverter_params.return_value = {
        **PARAMS,
        **common,
        "reason": f"inverter {inverter_id} held, ask {email}",
        "fallback_strategy": common,
        "inverter_statistics": {**common, "totals": common},
    }
    mock_api.get_site_statistics.return_value = {**common, "weekly": [common], "yesterday": common}
    mock_api.get_user_codes.return_value = [
        {**common, "id": 770099, "name": "x", "enabled": True, "problem_email": email}
    ]
    entry = MockConfigEntry(
        domain=DOMAIN, data={**ENTRY_DATA, "site_id": site_id}, unique_id=str(site_id)
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result, default=str)
    for secret in (email, "7700", str(inverter_id), str(site_id), INVERTER["serial_number"]):
        assert secret not in text, secret
    # Still useful in a bug report.
    assert result["inverters"]["inverter_1"]["product_name"] == "Logger1000"
    assert result["runtime"]["inverters"]["inverter_1"]["battery_soc"] == 80.3
    assert result["params"]["inverters"]["inverter_1"]["action"] == "export"
    assert result["params"]["inverters"]["inverter_1"]["reason"].startswith("inverter inverter_1")
    assert result["params"]["codes"]["inverter_1"][0]["enabled"] is True


async def test_diagnostics_site_id_in_key_names(
    hass: HomeAssistant, mock_api: AsyncMock, mock_mqtt: AsyncMock
) -> None:
    """A real 0.5.1 download had the site id inside key names (2026-12-31)."""
    mock_api.get_inverter_params.return_value = {
        **PARAMS,
        "mqtt_data": {"contracts": {"site_42_sell_kw": 1.5}, "note": "zq owner text"},
        "trading": {"site_42_sell_kw": 1.5, "inverter_10001_kw": 2, "site_420_kw": 3},
        "schedule": {"41": "auto", "42": "export"},
        "info": "Site 42 at 42%, site_id=42",
        "site_link": "https://example.com/?site=42",
    }
    mock_api.get_site.return_value = {**SITE, "install_cost": 98765}
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id="42")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result, default=str)
    for secret in ("site_42_", "10001", "zq owner text", "98765", "site=42"):
        assert secret not in text, secret
    params = result["params"]["inverters"]["inverter_1"]
    assert params["trading"] == {
        "site_X_sell_kw": 1.5,
        "inverter_inverter_1_kw": 2,
        "site_420_kw": 3,
    }
    # Interval numbers and percentages that happen to match stay readable.
    assert params["schedule"] == {"41": "auto", "42": "export"}
    assert params["info"] == "Site X at 42%, site_id=X"


async def test_diagnostics_before_setup_succeeds(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
    entry.add_to_hass(hass)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["loaded"] is False
    assert ENTRY_DATA["api_key"] not in json.dumps(result)
