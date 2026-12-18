"""Runtime data container shared by the platforms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry

from .api import PowstonApi
from .coordinator import PowstonParamsCoordinator, PowstonRuntimeCoordinator
from .mqtt import PowstonMqtt


@dataclass
class PowstonData:
    """Everything a platform needs, stored on ``entry.runtime_data``."""

    api: PowstonApi
    site_id: int
    site_name: str
    site: dict[str, Any]
    inverters: dict[int, dict[str, Any]]
    runtime: PowstonRuntimeCoordinator
    params: PowstonParamsCoordinator
    mqtt: PowstonMqtt | None
    mqtt_prefix: str
    site_device_id: str | None = None


type PowstonConfigEntry = ConfigEntry[PowstonData]
