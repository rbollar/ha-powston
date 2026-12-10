"""Domain services: manual actions, tuning, scheduled changes, and MQTT data publishing."""

from __future__ import annotations

import json
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)

from .api import PowstonError
from .const import (
    ATTR_ACKNOWLEDGE,
    ATTR_CHANGE_ID,
    ATTR_END,
    ATTR_EXPORT_LIMIT,
    ATTR_INVERTER_ID,
    ATTR_KEY,
    ATTR_KIND,
    ATTR_MINUTES,
    ATTR_MODE,
    ATTR_NOTES,
    ATTR_PARAMS,
    ATTR_PAYLOAD,
    ATTR_PREVIEW,
    ATTR_REASON,
    ATTR_RETAIN,
    ATTR_START,
    DOMAIN,
    SERVICE_CANCEL_SCHEDULED_CHANGE,
    SERVICE_PUBLISH_MQTT_DATA,
    SERVICE_SCHEDULE_CHANGE,
    SERVICE_SET_MANUAL_ACTION,
    SERVICE_UPDATE_TUNING,
)
from .data import PowstonConfigEntry, PowstonData
from .mqtt import PowstonMqttNotConnected
from .tuning import (
    BY_API_KEY,
    BY_FIELD,
    TUNING_KEYS,
    TuningKey,
    auto_tuned_in_effect,
    not_in_effect_message,
    only_explicit,
    plan_changes,
)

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
        vol.Optional(ATTR_EXPORT_LIMIT): cv.boolean,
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
        vol.Optional(ATTR_ACKNOWLEDGE, default=False): cv.boolean,
    },
    extra=vol.ALLOW_EXTRA,
)


def _tuning_validator(key: TuningKey) -> Any:
    if key.options:
        return vol.In(key.options)
    coerce = vol.Coerce(float) if key.is_float else vol.Coerce(int)
    return vol.All(coerce, vol.Range(min=key.minimum, max=key.maximum))


_TUNING_SCHEMA = vol.Schema(
    {
        **{vol.Optional(k.field): _tuning_validator(k) for k in TUNING_KEYS},
        vol.Optional(ATTR_REASON): vol.All(cv.string, vol.Length(max=1000)),
        vol.Optional(ATTR_PREVIEW, default=False): cv.boolean,
        vol.Optional(ATTR_ACKNOWLEDGE, default=False): cv.boolean,
    },
    extra=vol.ALLOW_EXTRA,
)

_CANCEL_SCHEMA = vol.Schema(
    {vol.Required(ATTR_CHANGE_ID): vol.Coerce(int)},
    extra=vol.ALLOW_EXTRA,
)

_TARGET_KEYS = ("device_id", "entity_id", "area_id", "label_id", "floor_id")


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


async def _fresh_tuning(data: PowstonData, *, in_effect: bool) -> dict[str, Any]:
    """Read current tuning values now: the step checks must not use a stale cache.

    Where tuning is in effect, a key the PowstonAutoTuned script doesn't set is
    reported as a schema default, so it becomes unknown and the step rule refuses it.
    """
    try:
        current = await data.api.get_training_parameters(data.site_id)
        if not in_effect:
            return current
        scripts = []
        for inverter_id in data.inverters:
            code = await data.api.get_tuning_user_code(inverter_id)
            if code.get("enabled"):
                scripts.append(str(code.get("user_code") or ""))
        return only_explicit(current, scripts)
    except PowstonError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="tuning_failed",
            translation_placeholders={"error": str(err)},
        ) from err


async def _fresh_codes(data: PowstonData) -> list[dict[str, Any]]:
    """Read the inverters' scripts now, to know whether tuning would take effect."""
    codes: list[dict[str, Any]] = []
    try:
        for inverter_id in data.inverters:
            codes.extend(await data.api.get_user_codes(inverter_id))
    except PowstonError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="tuning_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    return codes


def _raise_if_not_in_effect(codes: list[dict[str, Any]]) -> None:
    if not auto_tuned_in_effect(codes):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="tuning_not_in_effect",
            translation_placeholders={"reason": not_in_effect_message(codes)},
        )


def _raise_if_refused(errors: list[str]) -> None:
    if errors:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="tuning_refused",
            translation_placeholders={"reasons": " ".join(errors)},
        )


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register services once per Home Assistant instance."""

    async def handle_manual(call: ServiceCall) -> None:
        params = {k: v for k, v in call.data.items() if k not in _TARGET_KEYS}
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
        body = {k: v for k, v in call.data.items() if k not in _TARGET_KEYS}
        params = body.get(ATTR_PARAMS)
        for data in _site_targets(hass, call):
            if body.get(ATTR_KIND) == "tuning" and isinstance(params, dict):
                # Scheduled tuning changes get the same step and guide checks as
                # update_tuning. Keys this integration doesn't know pass through to
                # Powston's own validation.
                known = {k: v for k, v in params.items() if k in BY_API_KEY}
                if known:
                    _raise_if_not_in_effect(await _fresh_codes(data))
                    current = await _fresh_tuning(data, in_effect=True)
                    plan = plan_changes(
                        current, known, acknowledge_low_export=body[ATTR_ACKNOWLEDGE]
                    )
                    _raise_if_refused(plan.errors)
            try:
                await data.api.post_scheduled_change(data.site_id, body)
            except PowstonError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="schedule_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            await data.params.async_request_refresh()

    async def handle_update_tuning(call: ServiceCall) -> ServiceResponse:
        allowed = set(BY_FIELD) | {ATTR_REASON, ATTR_PREVIEW, ATTR_ACKNOWLEDGE}
        unknown = sorted(k for k in call.data if k not in allowed and k not in _TARGET_KEYS)
        if unknown:
            # Refuse rather than drop: a typo, or a Powston-style key such as
            # DEFAULT_EXPORT, must not be ignored while the other fields apply.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="tuning_unknown_fields",
                translation_placeholders={"fields": ", ".join(unknown)},
            )
        requested = {
            BY_FIELD[field].api_key: value
            for field, value in call.data.items()
            if field in BY_FIELD
        }
        if not requested:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="tuning_nothing_requested"
            )
        preview = call.data[ATTR_PREVIEW]

        # Check every targeted site before writing to any of them.
        planned = []
        for data in _site_targets(hass, call):
            if "GRID_MEASURE" in requested and not any(
                "DEYE" in str(inv.get("manufacturer", "")).upper()
                for inv in data.inverters.values()
            ):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="tuning_grid_measure_deye"
                )
            codes = await _fresh_codes(data)
            in_effect = auto_tuned_in_effect(codes)
            if not preview:
                _raise_if_not_in_effect(codes)
            current = await _fresh_tuning(data, in_effect=in_effect)
            plan = plan_changes(
                current, requested, acknowledge_low_export=call.data[ATTR_ACKNOWLEDGE]
            )
            warnings = [] if in_effect else [not_in_effect_message(codes)]
            if in_effect:
                # Off PowstonAutoTuned the "current" values are defaults, so step
                # refusals there would be noise; the warning says why nothing applies.
                _raise_if_refused(plan.errors)
            planned.append((data, plan, in_effect, warnings))

        results: list[dict[str, Any]] = []
        for data, plan, in_effect, warnings in planned:
            applied = False
            if plan.changes and not preview:
                body = plan.body
                body["reason"] = call.data.get(ATTR_REASON) or "Home Assistant"
                try:
                    await data.api.post_training_parameters(data.site_id, body)
                except PowstonError as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="tuning_failed",
                        translation_placeholders={"error": str(err)},
                    ) from err
                applied = True
                await data.params.async_request_refresh()
            results.append(
                {
                    "site_id": data.site_id,
                    "applied": applied,
                    "in_effect": in_effect,
                    "changes": plan.changes,
                    "unchanged": plan.unchanged,
                    "refusals": [] if in_effect else plan.errors,
                    "warnings": warnings,
                }
            )
        return {"preview": preview, "sites": results}

    async def handle_cancel(call: ServiceCall) -> None:
        change_id = call.data[ATTR_CHANGE_ID]
        for data in _site_targets(hass, call):
            try:
                await data.api.delete_scheduled_change(data.site_id, change_id)
            except PowstonError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="cancel_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            await data.params.async_request_refresh()

    hass.services.async_register(DOMAIN, SERVICE_SET_MANUAL_ACTION, handle_manual, _MANUAL_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PUBLISH_MQTT_DATA, handle_publish, _PUBLISH_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SCHEDULE_CHANGE, handle_schedule, _SCHEDULE_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_TUNING,
        handle_update_tuning,
        _TUNING_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CANCEL_SCHEDULED_CHANGE, handle_cancel, _CANCEL_SCHEMA
    )
