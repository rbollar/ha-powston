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

from .conftest import INVERTER, PARAMS, SITE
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


async def test_diagnostics_before_setup_succeeds(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={}, unique_id="42")
    entry.add_to_hass(hass)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["loaded"] is False
    assert ENTRY_DATA["api_key"] not in json.dumps(result)
