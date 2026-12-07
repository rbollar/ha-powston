"""Binary sensors for Powston."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .data import PowstonConfigEntry, PowstonData
from .entity import PowstonEntity


@dataclass(frozen=True, kw_only=True)
class PowstonBinarySensorDescription(BinarySensorEntityDescription):
    """Binary sensor fed from inverter params (REST) or site live data."""

    source: str = "params"
    value_fn: Callable[[dict[str, Any]], bool | None] | None = None
    optional: bool = False


def _flag(key: str) -> Callable[[dict[str, Any]], bool | None]:
    def getter(d: dict[str, Any]) -> bool | None:
        value = d.get(key)
        return bool(value) if value is not None else None

    return getter


def _flag_absent_false(key: str) -> Callable[[dict[str, Any]], bool]:
    """For flags Powston only sends while they are set (it drops the key rather than sending false)."""

    def getter(d: dict[str, Any]) -> bool:
        return bool(d.get(key))

    return getter


INVERTER_BINARY_SENSORS: tuple[PowstonBinarySensorDescription, ...] = (
    PowstonBinarySensorDescription(
        key="telemetry_stale",
        name="Telemetry stale",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("telemetry_stale"),
    ),
    # Powston's acted-on flag: while it is true the platform holds `auto` ahead of the user's decision
    # script ("Stale telemetry: logger fallback aggregate incomplete … [powston:stale-telemetry]").
    # Distinct from `telemetry_stale`, which stays false through these holds. Powston drops the key when the
    # hold clears (true -> absent, 2026-09-18), so absent means off, not unavailable.
    PowstonBinarySensorDescription(
        key="telemetry_stale_hold",
        name="Telemetry stale hold",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag_absent_false("telemetry_stale_hold"),
    ),
    PowstonBinarySensorDescription(
        key="price_stale",
        name="Price stale",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("price_stale"),
    ),
    PowstonBinarySensorDescription(
        key="sched_stale",
        name="Schedule stale",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("sched_stale"),
        optional=True,
    ),
    PowstonBinarySensorDescription(
        key="powston_managed",
        name="Powston managed",
        icon="mdi:robot",
        value_fn=_flag("powston_managed"),
    ),
    PowstonBinarySensorDescription(
        key="is_daytime",
        name="Daytime",
        device_class=BinarySensorDeviceClass.LIGHT,
        value_fn=_flag("is_daytime"),
    ),
    PowstonBinarySensorDescription(
        key="is_peak_period",
        name="Peak period",
        icon="mdi:clock-alert-outline",
        value_fn=_flag("is_peak_period"),
        optional=True,
    ),
    PowstonBinarySensorDescription(
        key="subscription_active",
        name="Subscription active",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:card-account-details-outline",
        value_fn=lambda d: (
            d.get("subscription_status") == "active"
            if d.get("subscription_status") is not None
            else None
        ),
    ),
    PowstonBinarySensorDescription(
        key="read_only",
        name="Read only",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:lock-outline",
        value_fn=_flag("read_only"),
    ),
)

SITE_BINARY_SENSORS: tuple[PowstonBinarySensorDescription, ...] = (
    PowstonBinarySensorDescription(
        key="mqtt_connected",
        name="MQTT connected",
        source="site_live",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: bool(d.get("_mqtt_connected", False)),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowstonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    entities: list[PowstonBinarySensor] = []
    params = data.params.data
    for inverter_id in data.inverters:
        source = params.inverters.get(inverter_id, {}) if params else {}
        for description in INVERTER_BINARY_SENSORS:
            initial = description.value_fn(source) if description.value_fn else None
            enabled = not (description.optional and initial is None)
            entities.append(
                PowstonBinarySensor(data.params, data, description, inverter_id, enabled)
            )
    if data.mqtt is not None:
        for description in SITE_BINARY_SENSORS:
            entities.append(PowstonBinarySensor(data.runtime, data, description, None, True))
    async_add_entities(entities)


class PowstonBinarySensor(PowstonEntity[DataUpdateCoordinator[Any]], BinarySensorEntity):
    """Boolean flag from a coordinator payload."""

    entity_description: PowstonBinarySensorDescription

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        data: PowstonData,
        description: PowstonBinarySensorDescription,
        inverter_id: int | None,
        enabled_default: bool,
    ) -> None:
        super().__init__(coordinator, data, description, inverter_id)
        self._attr_entity_registry_enabled_default = enabled_default

    def _source(self) -> dict[str, Any] | None:
        if self.entity_description.source == "site_live":
            return self.data.runtime.data.site
        params = self.data.params.data
        if params is None or self.inverter_id is None:
            return None
        return params.inverters.get(self.inverter_id)

    def _value(self) -> bool | None:
        source = self._source()
        if source is None or self.entity_description.value_fn is None:
            return None
        return self.entity_description.value_fn(source)

    @property
    def available(self) -> bool:
        if self.entity_description.source == "site_live":
            return True
        return super().available and self._value() is not None

    @property
    def is_on(self) -> bool | None:
        return self._value()
