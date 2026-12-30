"""Diagnostics for Powston (secrets and personal details redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_API_KEY,
    CONF_MQTT_PASSWORD,
    CONF_MQTT_PREFIX,
    CONF_MQTT_USER,
    CONF_SITE_NAME,
)
from .data import PowstonConfigEntry

TO_REDACT = {
    CONF_API_KEY,
    CONF_MQTT_PASSWORD,
    CONF_MQTT_PREFIX,
    CONF_MQTT_USER,
    CONF_SITE_NAME,
    "mqtt_password",
    "mqtt_username",
    "username",
    "email",
    "name",
    "display_name",
    "notes",
    "address",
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
    "user_code_name",
    "paused_reason",
    "weather_data",
    "history_buy_prices",
    "history_sell_prices",
    "history_rrp",
    "history_interval_time",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PowstonConfigEntry
) -> dict[str, Any]:
    entry_info = {
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
    }
    # Unset until setup succeeds, which is when a download is most useful.
    data = getattr(entry, "runtime_data", None)
    if data is None:
        return {"entry": entry_info, "loaded": False}
    params = data.params.data
    return {
        "entry": entry_info,
        "site": async_redact_data(data.site, TO_REDACT),
        "inverters": async_redact_data(data.inverters, TO_REDACT),
        "mqtt": {
            "enabled": data.mqtt is not None,
            "connected": data.runtime.mqtt_connected,
            "prefix": REDACTED if data.mqtt_prefix else None,
            "last_message": data.runtime.mqtt_last.isoformat() if data.runtime.mqtt_last else None,
            "topic_count": len(data.mqtt.topics) if data.mqtt else 0,
        },
        "runtime": {
            "last_update_success": data.runtime.last_update_success,
            "inverters": async_redact_data(data.runtime.data.inverters, TO_REDACT),
            "site": async_redact_data(data.runtime.data.site, TO_REDACT),
        },
        "params": {
            "last_update_success": data.params.last_update_success,
            "inverters": async_redact_data(params.inverters, TO_REDACT) if params else None,
            "manual": async_redact_data(params.manual, TO_REDACT) if params else None,
            "codes": async_redact_data(params.codes, TO_REDACT) if params else None,
            "price": async_redact_data(params.price, TO_REDACT) if params else None,
            "stats": async_redact_data(params.stats, TO_REDACT) if params else None,
        },
    }
