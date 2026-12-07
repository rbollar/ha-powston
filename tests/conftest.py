"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest

SITE = {
    "id": 65,
    "name": "bollar",
    "display_name": None,
    "state": "QLD",
    "mqtt_user": "bollar",
    "mqtt_password": "secret",
    "ha_publish": True,
}
USER = {"id": 31, "name": "Rick", "mqtt_user": "restricted_user", "mqtt_password": "x"}
INVERTER = {
    "id": 73009,
    "site_id": 65,
    "product_name": "Logger1000",
    "manufacturer": "SUNGROW",
    "serial_number": "A2480803493",
    "battery_capacity": 203760,
}
RUNTIME = {
    "battery_soc": 80.3,
    "battery_power": 29980.0,
    "grid_power": 26000.0,
    "house_power": 3210.0,
    "solar_power": 0.0,
    "battery_charge": 163619.28,
    "battery_capacity": 203760,
    "last_inverter_time": "2026-09-02T08:02:00+00:00",
    "telemetry_stale": False,
}
PARAMS = {
    "inverter_id": 73009,
    "action": "export",
    "reason": "✅ default→auto | ✅ P91: sell@8.3c",
    "info": "OK | export @ 8.8c | SOC 84%",
    "suggested_action": "observe_only",
    "user_code_name": "PowstonAutoTuned",
    "subscription_status": "active",
    "APP_VERSION": "a9b10ff7",
    "telemetry_stale": False,
    "telemetry_stale_hold": True,
    "price_stale": False,
    "powston_managed": True,
    "is_daytime": False,
    "read_only": False,
    "buy_forecast": [35.5, 34.2],
    "sell_forecast": [8.7, 8.1],
    "sunrise": "2026-09-03T05:59:27+10:00",
    "cloud_cover": 2,
}
PRICE = {
    "date": "2026-09-02T18:05:00+10:00",
    "rrp": 83.73,
    "general_tariff": 35.09,
    "feed_in_tariff": 8.37,
    "forecasts": [],
}
STATS = {"yesterday": {"total_energy_imported": 32.2, "row_num": 70, "total_ranked": 312}}
CODES = [
    {"id": 2328, "name": "Orchestrator", "enabled": True},
    {"id": 2331, "name": "Force export", "enabled": False},
]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom_components."""
    yield


@pytest.fixture
def mock_api() -> Generator[AsyncMock]:
    """Patch PowstonApi everywhere it is constructed."""
    api = AsyncMock()
    api.get_user.return_value = USER
    api.get_sites.return_value = [SITE]
    api.get_site.return_value = SITE
    api.get_inverters.return_value = [INVERTER]
    api.get_runtime_params.return_value = RUNTIME
    api.get_inverter_params.return_value = PARAMS
    api.get_my_price.return_value = PRICE
    api.get_site_statistics.return_value = STATS
    api.get_manual_actions.return_value = []
    api.get_user_codes.return_value = CODES
    api.set_manual_action.return_value = {}
    api.enable_code.return_value = {}
    api.disable_code.return_value = {}
    with (
        patch("custom_components.powston.PowstonApi", return_value=api),
        patch("custom_components.powston.config_flow.PowstonApi", return_value=api),
    ):
        yield api


@pytest.fixture
def mock_mqtt() -> Generator[AsyncMock]:
    """Do not open a real MQTT connection in tests."""
    with patch("custom_components.powston.PowstonMqtt") as cls:
        instance = cls.return_value
        instance.async_start = AsyncMock()
        instance.async_stop = AsyncMock()
        instance.async_publish = AsyncMock()
        instance.topics = ["bollar/powston/+/state"]
        yield instance
