"""Domain services: manual actions, scheduled changes, and MQTT data publishing."""

from __future__ import annotations

import json
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)

from .api import PowstonError
from .const import (
    ATTR_END,
    ATTR_INVERTER_ID,
    ATTR_KEY,
    ATTR_KIND,
    ATTR_MINUTES,
    ATTR_MODE,
    ATTR_NOTES,
    ATTR_PARAMS,
    ATTR_PAYLOAD,
    ATTR_REASON,
    ATTR_RETAIN,
    ATTR_START,
    DOMAIN,
    SERVICE_PUBLISH_MQTT_DATA,
    SERVICE_SCHEDULE_CHANGE,
    SERVICE_SET_MANUAL_ACTION,
)
from .data import PowstonConfigEntry, PowstonData
from .mqtt import PowstonMqttNotConnected

_LOGGER = logging.getLogger(__name__)

_MANUAL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_MODE): cv.string,
        vol.Optional(ATTR_MINUTES, default=60): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional(ATTR_NOTES, default="Home Assistant"): cv.string,
        vol.Optional("min_soc"): vol.Coerce(float),
        vol.Optional("max_soc"): vol.Coerce(float),
        vol.Optional("min_buy_price"): vol.Coerce(float),
        vol.Optional("max_buy_price"): vol.Coerce(float),
        vol.Optional("min_sell_price"): vol.Coerce(float),
        vol.Optional("max_sell_price"): vol.Coerce(float),
        vol.Optional("action_params"): dict,
    },
    extra=vol.ALLOW_EXTRA,
)

_PUBLISH_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_KEY): cv.string,
        vol.Required(ATTR_PAYLOAD): vol.Any(dict, list, cv.string),
        vol.Optional(ATTR_RETAIN, default=True): cv.boolean,
    },
    extra=vol.ALLOW_EXTRA,
)

_SCHEDULE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_KIND): cv.string,
        vol.Optional(ATTR_INVERTER_ID): vol.Coerce(int),
        vol.Optional(ATTR_MODE): cv.string,
        vol.Optional(ATTR_START): cv.string,
        vol.Optional(ATTR_END): cv.string,
        vol.Optional("effective_at"): cv.string,
        vol.Optional(ATTR_PARAMS): dict,
        vol.Optional(ATTR_REASON): cv.string,
        vol.Optional(ATTR_NOTES): cv.string,
        vol.Optional("acknowledge_below_advised_guide", default=False): cv.boolean,
    },
    extra=vol.ALLOW_EXTRA,
)


def _loaded_entries(hass: HomeAssistant) -> list[PowstonConfigEntry]:
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


def _resolve_targets(
    hass: HomeAssistant, call: ServiceCall
) -> list[tuple[PowstonData, int | None]]:
    """Map the call's device/entity targets to (entry data, inverter id or None for site)."""
    device_ids = set(_as_list(call.data.get(ATTR_DEVICE_ID)))
    ent_reg = er.async_get(hass)
    for entity_id in _as_list(call.data.get(ATTR_ENTITY_ID)):
        entity = ent_reg.async_get(entity_id)
        if entity is not None and entity.device_id:
            device_ids.add(entity.device_id)
    registry = dr.async_get(hass)
    entries = {entry.entry_id: entry for entry in _loaded_entries(hass)}
    targets: list[tuple[PowstonData, int | None]] = []
    for device_id in device_ids:
        device = registry.async_get(device_id)
        if device is None:
            continue
        entry = next((entries[eid] for eid in device.config_entries if eid in entries), None)
        if entry is None:
            continue
        for domain, ident in device.identifiers:
            if domain != DOMAIN:
                continue
            if ident.startswith("inverter_"):
                targets.append((entry.runtime_data, int(ident.removeprefix("inverter_"))))
            elif ident.startswith("site_"):
                targets.append((entry.runtime_data, None))
    if not targets:
        if len(entries) == 1 and not device_ids:
            targets.append((next(iter(entries.values())).runtime_data, None))
        else:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_target")
    return targets


def _inverter_targets(hass: HomeAssistant, call: ServiceCall) -> list[tuple[PowstonData, int]]:
    out: list[tuple[PowstonData, int]] = []
    for data, inverter_id in _resolve_targets(hass, call):
        if inverter_id is not None:
            out.append((data, inverter_id))
        else:
            out.extend((data, iid) for iid in data.inverters)
    return out


def _site_targets(hass: HomeAssistant, call: ServiceCall) -> list[PowstonData]:
    seen: dict[int, PowstonData] = {}
    for data, _ in _resolve_targets(hass, call):
        seen[data.site_id] = data
    return list(seen.values())


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register services once per Home Assistant instance."""

    async def handle_manual(call: ServiceCall) -> None:
        params = {
            k: v
            for k, v in call.data.items()
            if k not in ("device_id", "entity_id", "area_id", "label_id", "floor_id")
        }
        mode = params.pop(ATTR_MODE)
        for data, inverter_id in _inverter_targets(hass, call):
            try:
                await data.api.set_manual_action(inverter_id, mode, **params)
            except PowstonError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="manual_action_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            await data.params.async_request_refresh()

    async def handle_publish(call: ServiceCall) -> None:
        key = call.data[ATTR_KEY].strip("/")
        payload = call.data[ATTR_PAYLOAD]
        text = payload if isinstance(payload, str) else json.dumps(payload)
        for data in _site_targets(hass, call):
            if data.mqtt is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="mqtt_not_enabled"
                )
            topic = f"{data.mqtt_prefix}/mqtt_data/{key}"
            try:
                await data.mqtt.async_publish(topic, text, retain=call.data[ATTR_RETAIN])
            except PowstonMqttNotConnected as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="mqtt_not_connected"
                ) from err

    async def handle_schedule(call: ServiceCall) -> None:
        body = {
            k: v
            for k, v in call.data.items()
            if k not in ("device_id", "entity_id", "area_id", "label_id", "floor_id")
        }
        for data in _site_targets(hass, call):
            try:
                await data.api.post_scheduled_change(data.site_id, body)
            except PowstonError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="schedule_failed",
                    translation_placeholders={"error": str(err)},
                ) from err

    hass.services.async_register(DOMAIN, SERVICE_SET_MANUAL_ACTION, handle_manual, _MANUAL_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PUBLISH_MQTT_DATA, handle_publish, _PUBLISH_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SCHEDULE_CHANGE, handle_schedule, _SCHEDULE_SCHEMA)
