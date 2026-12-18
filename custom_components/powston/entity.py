"""Base entity and device helpers."""

from __future__ import annotations

from typing import Any

from awesomeversion import AwesomeVersion

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import APP_URL, DOMAIN
from .data import PowstonData

# Home Assistant 2026.8 added via_device_id and deprecated via_device (removed in
# 2027.8). Older versions only understand via_device.
_HAS_VIA_DEVICE_ID = AwesomeVersion(HA_VERSION) >= AwesomeVersion("2026.8.0")


def site_device_fields(data: PowstonData) -> dict[str, Any]:
    """Site device fields as plain keyword arguments for the device registry."""
    return {
        "identifiers": {(DOMAIN, f"site_{data.site_id}")},
        "name": f"Powston {data.site_name}",
        "manufacturer": "Powston",
        "model": "Site",
        "configuration_url": APP_URL,
    }


def site_device_info(data: PowstonData) -> DeviceInfo:
    return DeviceInfo(**site_device_fields(data))


def _via_site(data: PowstonData) -> dict[str, Any]:
    if _HAS_VIA_DEVICE_ID and data.site_device_id:
        return {"via_device_id": data.site_device_id}
    return {"via_device": (DOMAIN, f"site_{data.site_id}")}


def inverter_device_info(data: PowstonData, inverter_id: int) -> DeviceInfo:
    inverter = data.inverters.get(inverter_id, {})
    product = inverter.get("product_name") or "Inverter"
    manufacturer = inverter.get("manufacturer")
    model = f"{manufacturer} {product}".strip() if manufacturer else product
    return DeviceInfo(
        identifiers={(DOMAIN, f"inverter_{inverter_id}")},
        name=f"Powston {product} {inverter_id}",
        manufacturer="Powston",
        model=model,
        serial_number=inverter.get("serial_number"),
        sw_version=str(inverter.get("ai_model_name") or "") or None,
        configuration_url=f"{APP_URL}/inverter/{inverter_id}",
        **_via_site(data),
    )


class PowstonEntity[CoordT: DataUpdateCoordinator[Any]](CoordinatorEntity[CoordT]):
    """Common unique-id and device wiring.

    Unique ids deliberately differ from Powston's own MQTT-discovery scheme
    (``powston_<inverter>_<key>``) so both can coexist during migration.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CoordT,
        data: PowstonData,
        description: EntityDescription,
        inverter_id: int | None,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.data = data
        self.inverter_id = inverter_id
        scope = f"inv{inverter_id}" if inverter_id is not None else "site"
        self._attr_unique_id = f"{DOMAIN}_{data.site_id}_{scope}_{description.key}"
        self._attr_device_info = (
            inverter_device_info(data, inverter_id)
            if inverter_id is not None
            else site_device_info(data)
        )
