"""Diagnostics for Powston (secrets and personal details redacted)."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant

from .const import CONF_MQTT_PREFIX, CONF_MQTT_USER, CONF_SITE_ID
from .data import PowstonConfigEntry

# Whole keys to hide that the word rule below doesn't catch.
TO_REDACT = {
    CONF_MQTT_PREFIX,
    CONF_MQTT_USER,
    "mqtt_username",
    "username",
    "notes",
    "location",
    "install_cost",
    # Whatever the owner's own system publishes, so it can hold anything.
    "mqtt_data",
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
    "note",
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


def _clean_text(text: str, labels: dict[str, str]) -> str:
    text = _EMAIL.sub(REDACTED, text)
    for found, label in labels.items():
        text = re.sub(found, label, text, flags=re.IGNORECASE)
    return text


def _clean_key(key: Any, labels: dict[str, str]) -> Any:
    cleaned = _clean_text(str(key), labels)
    return key if cleaned == str(key) else cleaned


def _labels(site_id: Any, inverter_ids: list[Any]) -> dict[str, str]:
    """Patterns for ids quoted in text or key names, and what to show instead."""
    labels = {
        rf"(?<!\d){re.escape(str(inverter_id))}(?!\d)": f"inverter_{n}"
        for n, inverter_id in enumerate(inverter_ids, 1)
    }
    if site_id is not None:
        # Site ids can be short, so only next to "site": a bare 42 may be a percentage.
        labels[rf"(site(?:[ _-]?id)?[^a-z0-9]{{0,3}}){re.escape(str(site_id))}(?!\d)"] = r"\1X"
    return labels


def _redact(value: Any, labels: dict[str, str]) -> Any:
    """Copy ``value`` without identifiers.

    Empty values stay, because "not set" is worth knowing.
    """
    if isinstance(value, dict):
        return {
            _clean_key(key, labels): REDACTED
            if _is_private(key) and item not in (None, "")
            else _redact(item, labels)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, labels) for item in value]
    if isinstance(value, str):
        return _clean_text(value, labels)
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PowstonConfigEntry
) -> dict[str, Any]:
    # Unset until setup succeeds, which is when a download is most useful.
    data = getattr(entry, "runtime_data", None)
    labels = _labels(entry.data.get(CONF_SITE_ID), list(data.inverters) if data else [])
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
