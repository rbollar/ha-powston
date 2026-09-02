"""Diagnostics for Powston (secrets and personal details redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_API_KEY, CONF_MQTT_PASSWORD
from .data import PowstonConfigEntry

TO_REDACT = {
    CONF_API_KEY,
    CONF_MQTT_PASSWORD,
    "mqtt_password",
    "amber_key",
    "localvolts_key",
    "flowpower_key",
    "pvoutput_api_key",
    "nmi",
    "nmi_verified",
    "lv_nmi",
    "cb_nmi",
    "owner_email",
    "owner_name",
    "support_email",
    "support_phone",
    "location",
    "latitude",
    "longitude",
    "postcode",
    "ip_address",
    "vendor_keys",
    "vendor_key",
    "chargebee_subscription_id",
    "serial_number",
    "user_code",
    "weather_data",
    "history_buy_prices",
    "history_sell_prices",
    "history_rrp",
    "history_interval_time",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PowstonConfigEntry
) -> dict[str, Any]:
    data = entry.runtime_data
    params = data.params.data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "site": async_redact_data(data.site, TO_REDACT),
        "inverters": async_redact_data(data.inverters, TO_REDACT),
        "mqtt": {
            "enabled": data.mqtt is not None,
            "connected": data.runtime.mqtt_connected,
            "prefix": data.mqtt_prefix,
            "last_message": data.runtime.mqtt_last.isoformat() if data.runtime.mqtt_last else None,
            "topics": data.mqtt.topics if data.mqtt else [],
        },
        "runtime": {
            "last_update_success": data.runtime.last_update_success,
            "inverters": async_redact_data(data.runtime.data.inverters, TO_REDACT),
            "site": data.runtime.data.site,
        },
        "params": {
            "last_update_success": data.params.last_update_success,
            "inverters": async_redact_data(params.inverters, TO_REDACT) if params else None,
            "manual": params.manual if params else None,
            "codes": params.codes if params else None,
            "price": params.price if params else None,
            "stats": async_redact_data(params.stats, TO_REDACT) if params else None,
        },
    }
