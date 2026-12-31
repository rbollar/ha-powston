"""Diagnostics for Powston (secrets and personal details redacted)."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant

from .const import CONF_MQTT_PREFIX, CONF_MQTT_USER
from .data import PowstonConfigEntry

# Whole keys to hide that the word rule below doesn't catch.
TO_REDACT = {
    CONF_MQTT_PREFIX,
    CONF_MQTT_USER,
    "mqtt_username",
    "username",
    "notes",
    "location",
    "vendor_keys",
    "user_code",
    "paused_reason",
    "weather_data",
    "history_buy_prices",
    "history_sell_prices",
    "history_rrp",
    "history_interval_time",
}

# Powston's payloads gain fields without notice, so hide any key containing one of these
# words ("problem_email", "amber_site_id", "vendorUuid") instead of listing each one.
REDACT_WORDS = {
    "address",
    "email",
    "emails",
    "id",
    "ids",
    "ip",
    "key",
    "latitude",
    "longitude",
    "mac",
    "mobile",
    "name",
    "nmi",
    "password",
    "phone",
    "postcode",
    "secret",
    "serial",
    "token",
    "url",
    "uuid",
}

# Hardware model, not personal, and useful in a bug report.
KEEP = {"product_name"}

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_EMAIL = re.compile(r"[^\s@<>\"',;:()]+@[^\s@<>\"',;:()]+\.[A-Za-z]{2,}")


def _is_private(key: Any) -> bool:
    if not isinstance(key, str) or key in KEEP:
        return False
    words = _CAMEL.sub("_", key).lower().replace("-", "_").split("_")
    return key in TO_REDACT or not REDACT_WORDS.isdisjoint(words)


def _redact(value: Any, labels: dict[str, str]) -> Any:
    """Copy ``value`` without identifiers.

    ``labels`` maps each inverter id to a stand-in, for ids used as dictionary keys or
    quoted in text. Empty values stay, because "not set" is worth knowing.
    """
    if isinstance(value, dict):
        return {
            labels.get(str(key), key): REDACTED
            if _is_private(key) and item not in (None, "")
            else _redact(item, labels)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, labels) for item in value]
    if isinstance(value, str):
        value = _EMAIL.sub(REDACTED, value)
        for inverter_id, label in labels.items():
            value = re.sub(rf"(?<!\d){re.escape(inverter_id)}(?!\d)", label, value)
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PowstonConfigEntry
) -> dict[str, Any]:
    # Unset until setup succeeds, which is when a download is most useful.
    data = getattr(entry, "runtime_data", None)
    labels = (
        {str(inverter_id): f"inverter_{n}" for n, inverter_id in enumerate(data.inverters, 1)}
        if data
        else {}
    )
    entry_info = {
        "data": _redact(dict(entry.data), labels),
        "options": _redact(dict(entry.options), labels),
    }
    if data is None:
        return {"entry": entry_info, "loaded": False}
    params = data.params.data
    return {
        "entry": entry_info,
        "site": _redact(data.site, labels),
        "inverters": _redact(data.inverters, labels),
        "mqtt": {
            "enabled": data.mqtt is not None,
            "connected": data.runtime.mqtt_connected,
            "prefix": REDACTED if data.mqtt_prefix else None,
            "last_message": data.runtime.mqtt_last.isoformat() if data.runtime.mqtt_last else None,
            "topic_count": len(data.mqtt.topics) if data.mqtt else 0,
        },
        "runtime": {
            "last_update_success": data.runtime.last_update_success,
            "inverters": _redact(data.runtime.data.inverters, labels),
            "site": _redact(data.runtime.data.site, labels),
        },
        "params": {
            "last_update_success": data.params.last_update_success,
            "inverters": _redact(params.inverters, labels) if params else None,
            "manual": _redact(params.manual, labels) if params else None,
            "codes": _redact(params.codes, labels) if params else None,
            "price": _redact(params.price, labels) if params else None,
            "stats": _redact(params.stats, labels) if params else None,
        },
    }
