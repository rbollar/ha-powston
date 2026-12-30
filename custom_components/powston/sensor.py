"""Sensors for Powston inverters and sites."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfReactivePower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .data import PowstonConfigEntry, PowstonData
from .entity import PowstonEntity

CENTS_PER_KWH = "¢/kWh"
DOLLARS_PER_MWH = "$/MWh"

Source = Literal["runtime", "params", "site_live", "price", "stats", "tuning", "scheduled"]


@dataclass(frozen=True, kw_only=True)
class PowstonSensorDescription(SensorEntityDescription):
    """Sensor description with a data source and optional extractor."""

    source: Source = "runtime"
    site_level: bool = False
    value_fn: Callable[[dict[str, Any]], Any] | None = None
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # Optional sensors are created disabled when the source has no value at setup.
    optional: bool = False


def _get(key: str) -> Callable[[dict[str, Any]], Any]:
    return lambda d: d.get(key)


def _nested(*keys: str) -> Callable[[dict[str, Any]], Any]:
    def getter(d: dict[str, Any]) -> Any:
        cur: Any = d
        for key in keys:
            if not isinstance(cur, dict):
                return None
            cur = cur.get(key)
        return cur

    return getter


def _first(key: str) -> Callable[[dict[str, Any]], Any]:
    def getter(d: dict[str, Any]) -> Any:
        value = d.get(key)
        if isinstance(value, list) and value:
            return value[0]
        return None

    return getter


def _list_attr(key: str, name: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    return lambda d: {name: d.get(key)} if isinstance(d.get(key), list) else {}


def _power(key: str, name: str, **kw: Any) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        **kw,
    )


def _energy_daily(key: str, name: str) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
        optional=True,
    )


def _voltage(key: str, name: str) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        optional=True,
    )


def _current(key: str, name: str) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        optional=True,
    )


def _price(key: str, name: str, **kw: Any) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=key,
        name=name,
        native_unit_of_measurement=CENTS_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:cash",
        **kw,
    )


def _text(key: str, name: str, **kw: Any) -> PowstonSensorDescription:
    return PowstonSensorDescription(key=key, name=name, **kw)


def _timestamp(key: str, name: str, **kw: Any) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=key, name=name, device_class=SensorDeviceClass.TIMESTAMP, **kw
    )


INVERTER_RUNTIME_SENSORS: tuple[PowstonSensorDescription, ...] = (
    PowstonSensorDescription(
        key="battery_soc",
        name="Battery state of charge",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    _power("battery_power", "Battery power"),
    _power("grid_power", "Grid power"),
    _power("house_power", "House power"),
    _power("solar_power", "Solar power"),
    PowstonSensorDescription(
        key="battery_charge",
        name="Battery energy",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    PowstonSensorDescription(
        key="battery_capacity",
        name="Battery capacity",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
    ),
    _text(
        "action",
        "Action",
        icon="mdi:state-machine",
        attrs_fn=lambda d: {
            "reason": d.get("reason"),
            "last_action": d.get("last_action"),
            "action_method": d.get("action_method"),
            "solar": d.get("solar"),
            "action_pattern": d.get("action_pattern"),
            "source": d.get("_source"),
            "received": d.get("_received"),
        },
    ),
    _text("reason", "Reason", icon="mdi:comment-text-outline"),
    _text(
        "last_action", "Last action", icon="mdi:history", entity_category=EntityCategory.DIAGNOSTIC
    ),
    _text("solar", "Solar mode", icon="mdi:solar-power", optional=True),
    _price("buy_price", "Buy price"),
    _price("sell_price", "Sell price"),
    PowstonSensorDescription(
        key="rrp",
        name="Spot price",
        native_unit_of_measurement=DOLLARS_PER_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-line",
        attrs_fn=_list_attr("forecast", "forecast"),
    ),
    _price(
        "general_tariff", "General tariff", entity_category=EntityCategory.DIAGNOSTIC, optional=True
    ),
    _price(
        "feed_in_tariff", "Feed-in tariff", entity_category=EntityCategory.DIAGNOSTIC, optional=True
    ),
    _timestamp(
        "last_inverter_time", "Last inverter update", entity_category=EntityCategory.DIAGNOSTIC
    ),
    _power(
        "feed_in_power_limitation",
        "Feed-in power limit",
        optional=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _power("optimal_charging", "Charging power limit", entity_category=EntityCategory.DIAGNOSTIC),
    _power(
        "optimal_discharging", "Discharging power limit", entity_category=EntityCategory.DIAGNOSTIC
    ),
    _power("max_ppv_power", "Maximum PV power", entity_category=EntityCategory.DIAGNOSTIC),
    _energy_daily("daily_import_energy", "Daily grid import"),
    _energy_daily("daily_export_energy", "Daily grid export"),
    _energy_daily("daily_charge_energy", "Daily battery charge"),
    _energy_daily("daily_discharge_energy", "Daily battery discharge"),
    _energy_daily("daily_solar_energy", "Daily solar energy"),
    _energy_daily("e_day", "Daily inverter energy"),
    _energy_daily("e_load_day", "Daily load energy"),
    _energy_daily("e_total", "Total inverter energy"),
    _energy_daily("total_solar_energy", "Total solar energy"),
    _energy_daily("e_feed_total", "Total grid export"),
    _energy_daily("e_load_total", "Total load energy"),
    _voltage("battery_voltage", "Battery voltage"),
    _current("battery_current", "Battery current"),
    PowstonSensorDescription(
        key="battery_temperature",
        name="Battery temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        optional=True,
    ),
    PowstonSensorDescription(
        key="battery_soh",
        name="Battery state of health",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:battery-heart-variant",
        suggested_display_precision=1,
        optional=True,
    ),
    _text(
        "battery_mode_label",
        "Battery mode",
        optional=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _text("work_mode_label", "Work mode", optional=True, entity_category=EntityCategory.DIAGNOSTIC),
    _voltage("grid_voltage", "Grid voltage"),
    _voltage("grid_voltage_B", "Grid voltage B"),
    _voltage("grid_voltage_C", "Grid voltage C"),
    _current("grid_current", "Grid current"),
    _current("grid_current_B", "Grid current B"),
    _current("grid_current_C", "Grid current C"),
    _power("grid_power_A", "Grid power A", optional=True),
    _power("grid_power_B", "Grid power B", optional=True),
    _power("grid_power_C", "Grid power C", optional=True),
    PowstonSensorDescription(
        key="grid_frequency",
        name="Grid frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        optional=True,
    ),
    PowstonSensorDescription(
        key="power_factor",
        name="Power factor",
        device_class=SensorDeviceClass.POWER_FACTOR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        optional=True,
    ),
    PowstonSensorDescription(
        key="reactive_power",
        name="Reactive power",
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        device_class=SensorDeviceClass.REACTIVE_POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        optional=True,
    ),
    _power("solar_power_1", "Solar power string 1", optional=True),
    _power("solar_power_2", "Solar power string 2", optional=True),
    _power("solar_power_3", "Solar power string 3", optional=True),
    _voltage("solar_voltage_1", "Solar voltage string 1"),
    _voltage("solar_voltage_2", "Solar voltage string 2"),
    _voltage("solar_voltage_3", "Solar voltage string 3"),
    _current("solar_current_1", "Solar current string 1"),
    _current("solar_current_2", "Solar current string 2"),
    _current("solar_current_3", "Solar current string 3"),
)

INVERTER_PARAMS_SENSORS: tuple[PowstonSensorDescription, ...] = (
    _text(
        "decision_reason",
        "Decision reason",
        source="params",
        icon="mdi:head-lightbulb-outline",
        value_fn=_get("reason"),
        attrs_fn=lambda d: {
            "user_reason": d.get("user_reason"),
            "winning_action": d.get("winning_action"),
            "winning_priority": d.get("winning_prio"),
            "suggested_action": d.get("suggested_action"),
            "info": d.get("info"),
            "interval_time": d.get("interval_time"),
        },
    ),
    _text(
        "status_info",
        "Status",
        source="params",
        icon="mdi:information-outline",
        value_fn=_get("info"),
    ),
    _text("suggested_action", "Suggested action", source="params", icon="mdi:lightbulb-on-outline"),
    _text(
        "user_code_name",
        "Decision script",
        source="params",
        icon="mdi:script-text-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _text(
        "subscription_status",
        "Subscription",
        source="params",
        icon="mdi:card-account-details-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _text(
        "active_retailer",
        "Retailer",
        source="params",
        icon="mdi:store-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        optional=True,
    ),
    _text(
        "app_version",
        "Powston version",
        source="params",
        value_fn=_get("APP_VERSION"),
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    PowstonSensorDescription(
        key="cloud_cover",
        name="Cloud cover",
        source="params",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:weather-cloudy",
        optional=True,
    ),
    _timestamp("sunrise", "Sunrise", source="params", optional=True),
    _timestamp("sunset", "Sunset", source="params", optional=True),
    _timestamp(
        "last_telemetry_time",
        "Last telemetry",
        source="params",
        entity_category=EntityCategory.DIAGNOSTIC,
        optional=True,
    ),
    PowstonSensorDescription(
        key="price_age_minutes",
        name="Price age",
        source="params",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        optional=True,
    ),
    _power("grid_cap_w", "Grid charge limit", source="params", optional=True),
    PowstonSensorDescription(
        key="night_reserve",
        name="Night reserve",
        source="params",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:weather-night",
        suggested_display_precision=1,
        optional=True,
    ),
    PowstonSensorDescription(
        key="soc_surplus",
        name="State of charge surplus",
        source="params",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:battery-plus-variant",
        suggested_display_precision=1,
        optional=True,
    ),
    _price(
        "buy_forecast",
        "Buy price forecast",
        source="params",
        value_fn=_first("buy_forecast"),
        attrs_fn=_list_attr("buy_forecast", "hourly"),
        optional=True,
    ),
    _price(
        "sell_forecast",
        "Sell price forecast",
        source="params",
        value_fn=_first("sell_forecast"),
        attrs_fn=_list_attr("sell_forecast", "hourly"),
        optional=True,
    ),
)

# Not optional: MQTT is still connecting when these are created, so "no value yet"
# would leave them disabled on every new install.
SITE_LIVE_SENSORS: tuple[PowstonSensorDescription, ...] = tuple(
    [
        PowstonSensorDescription(
            key="aemo_price",
            name="AEMO spot price",
            source="site_live",
            site_level=True,
            native_unit_of_measurement=DOLLARS_PER_MWH,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=2,
            icon="mdi:transmission-tower",
        )
    ]
    + [
        _price(
            f"grid_cost_{hours}_hour_tariff",
            f"Cheapest {hours} hour price",
            source="site_live",
            site_level=True,
            attrs_fn=(
                lambda d, hours=hours: {"confidence": d.get(f"grid_cost_{hours}_hour_confidence")}
            ),
        )
        for hours in range(1, 6)
    ]
)

SITE_PRICE_SENSORS: tuple[PowstonSensorDescription, ...] = (
    _price(
        "site_buy_price",
        "Site buy price",
        source="price",
        site_level=True,
        value_fn=_get("general_tariff"),
        attrs_fn=lambda d: {
            "interval": d.get("date"),
            "network": d.get("network"),
            "tariff": d.get("tariff"),
            "forecasts": d.get("forecasts"),
        },
    ),
    _price(
        "site_sell_price",
        "Site sell price",
        source="price",
        site_level=True,
        value_fn=_get("feed_in_tariff"),
        attrs_fn=lambda d: {"interval": d.get("date"), "forecasts": d.get("forecasts")},
    ),
    PowstonSensorDescription(
        key="site_rrp",
        name="Site spot price",
        source="price",
        site_level=True,
        native_unit_of_measurement=DOLLARS_PER_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-line",
        value_fn=_get("rrp"),
    ),
)

SITE_STATS_SENSORS: tuple[PowstonSensorDescription, ...] = (
    PowstonSensorDescription(
        key="yesterday_import",
        name="Yesterday grid import",
        source="stats",
        site_level=True,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=1,
        value_fn=_nested("yesterday", "total_energy_imported"),
        optional=True,
    ),
    PowstonSensorDescription(
        key="yesterday_export",
        name="Yesterday grid export",
        source="stats",
        site_level=True,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=1,
        value_fn=_nested("yesterday", "total_energy_exported"),
        optional=True,
    ),
    PowstonSensorDescription(
        key="yesterday_consumption",
        name="Yesterday consumption",
        source="stats",
        site_level=True,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=1,
        value_fn=_nested("yesterday", "total_energy_consumption"),
        optional=True,
    ),
    PowstonSensorDescription(
        key="yesterday_rank",
        name="Yesterday fleet rank",
        source="stats",
        site_level=True,
        icon="mdi:podium",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_nested("yesterday", "row_num"),
        attrs_fn=lambda d: {"total_ranked": _nested("yesterday", "total_ranked")(d)},
        optional=True,
    ),
    PowstonSensorDescription(
        key="weekly_rank",
        name="Weekly fleet rank",
        source="stats",
        site_level=True,
        icon="mdi:podium-gold",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_nested("weekly", "row_num"),
        attrs_fn=lambda d: {"total_ranked": _nested("weekly", "total_ranked")(d)},
        optional=True,
    ),
)


def _tuning(key: str, name: str, unit: str | None, **kw: Any) -> PowstonSensorDescription:
    return PowstonSensorDescription(
        key=f"tuning_{key.lower()}",
        name=name,
        source="tuning",
        site_level=True,
        native_unit_of_measurement=unit,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:tune-variant",
        value_fn=_get(key),
        optional=True,
        **kw,
    )


# Read-only on purpose: changes go through powston.update_tuning, which enforces
# Powston's step limits. A number entity would let one slider drag skip them.
SITE_TUNING_SENSORS: tuple[PowstonSensorDescription, ...] = (
    _tuning("min_soc", "Tuning minimum SoC", PERCENTAGE),
    _tuning("max_soc", "Tuning maximum SoC", PERCENTAGE),
    _tuning("BATTERY_SOC_NEEDED", "Tuning overnight SoC needed", PERCENTAGE),
    _tuning("BATTERY_SOC_AC", "Tuning AC overnight SoC", PERCENTAGE),
    _tuning("ALWAYS_IMPORT_SOC", "Tuning always-import SoC", PERCENTAGE),
    _tuning("DEFAULT_EXPORT", "Tuning export price guide", CENTS_PER_KWH),
    _tuning("MIN_EXPORT_MARGIN", "Tuning export margin", CENTS_PER_KWH),
    _tuning("IMPORT_FACTOR", "Tuning import factor", None),
    _tuning("EV_CHARGE_KWH", "Tuning EV energy per day", UnitOfEnergy.KILO_WATT_HOUR),
)

SITE_SCHEDULED_SENSORS: tuple[PowstonSensorDescription, ...] = (
    PowstonSensorDescription(
        key="scheduled_changes",
        name="Scheduled changes",
        source="scheduled",
        site_level=True,
        icon="mdi:calendar-clock",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.get("changes", [])),
        # The item shape isn't published, so pass the items through as Powston sends them.
        attrs_fn=lambda d: {"changes": d.get("changes", [])},
    ),
)


def _source_dict(
    data: PowstonData, description: PowstonSensorDescription, inverter_id: int | None
) -> dict[str, Any] | None:
    if description.source == "runtime":
        return data.runtime.data.inverters.get(inverter_id) if inverter_id is not None else None
    if description.source == "site_live":
        return data.runtime.data.site
    params = data.params.data
    if params is None:
        return None
    if description.source == "params":
        return params.inverters.get(inverter_id) if inverter_id is not None else None
    if description.source == "price":
        return params.price
    if description.source == "stats":
        return params.stats
    if description.source == "tuning":
        # Off the PowstonAutoTuned script, Powston returns defaults nothing uses.
        return params.tuning if params.tuning_in_effect else None
    if description.source == "scheduled":
        return None if params.scheduled is None else {"changes": params.scheduled}
    return None


def _extract(description: PowstonSensorDescription, source: dict[str, Any]) -> Any:
    if description.value_fn is not None:
        return description.value_fn(source)
    return source.get(description.key)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowstonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    entities: list[PowstonSensor] = []

    def add(description: PowstonSensorDescription, inverter_id: int | None) -> None:
        coordinator: DataUpdateCoordinator[Any] = (
            data.runtime if description.source in ("runtime", "site_live") else data.params
        )
        source = _source_dict(data, description, inverter_id)
        initial = _extract(description, source) if source else None
        enabled = not (description.optional and initial is None)
        entities.append(PowstonSensor(coordinator, data, description, inverter_id, enabled))

    for inverter_id in data.inverters:
        for description in INVERTER_RUNTIME_SENSORS + INVERTER_PARAMS_SENSORS:
            add(description, inverter_id)
    for description in (
        SITE_PRICE_SENSORS + SITE_STATS_SENSORS + SITE_TUNING_SENSORS + SITE_SCHEDULED_SENSORS
    ):
        add(description, None)
    if data.mqtt is not None:
        for description in SITE_LIVE_SENSORS:
            add(description, None)

    async_add_entities(entities)


class PowstonSensor(PowstonEntity[DataUpdateCoordinator[Any]], SensorEntity):
    """A single value out of one of the coordinator payloads."""

    entity_description: PowstonSensorDescription

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        data: PowstonData,
        description: PowstonSensorDescription,
        inverter_id: int | None,
        enabled_default: bool,
    ) -> None:
        super().__init__(coordinator, data, description, inverter_id)
        self._attr_entity_registry_enabled_default = enabled_default

    def _source(self) -> dict[str, Any] | None:
        return _source_dict(self.data, self.entity_description, self.inverter_id)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        source = self._source()
        return bool(source) and _extract(self.entity_description, source) is not None

    @property
    def native_value(self) -> Any:
        source = self._source()
        if not source:
            return None
        value = _extract(self.entity_description, source)
        if value is None:
            return None
        if self.entity_description.device_class == SensorDeviceClass.TIMESTAMP:
            return _to_datetime(value)
        if isinstance(value, (list, dict)):
            value = str(value)
        if isinstance(value, str):
            return value[:255]
        return value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs_fn = self.entity_description.attrs_fn
        source = self._source()
        if attrs_fn is None or not source:
            return None
        return {k: v for k, v in attrs_fn(source).items() if v is not None}


def _to_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt_util.UTC)
    if isinstance(value, (int, float)):
        return dt_util.utc_from_timestamp(float(value))
    if isinstance(value, str):
        parsed = dt_util.parse_datetime(value)
        if parsed is None:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_util.UTC)
    return None
