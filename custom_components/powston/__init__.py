"""The Powston integration.

MQTT first, REST fallback: live inverter data arrives over Powston's MQTT broker
using the site's issued credentials; the REST API fills in decision context,
prices and control, and takes over live data if MQTT goes quiet.
"""

from __future__ import annotations

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import (
    PowstonApi,
    PowstonAuthError,
    PowstonError,
    PowstonSubscriptionError,
)
from .const import (
    CONF_API_KEY,
    CONF_MANUAL_MINUTES,
    CONF_MQTT_ENABLED,
    CONF_MQTT_HOST,
    CONF_MQTT_PASSWORD,
    CONF_MQTT_PORT,
    CONF_MQTT_PREFIX,
    CONF_MQTT_USER,
    CONF_NEM_STATE,
    CONF_PARAMS_INTERVAL,
    CONF_SITE_ID,
    CONF_SITE_NAME,
    DEFAULT_MANUAL_MINUTES,
    DEFAULT_MQTT_HOST,
    DEFAULT_MQTT_PORT,
    DEFAULT_PARAMS_INTERVAL,
    DOMAIN,
)
from .coordinator import (
    PowstonParamsCoordinator,
    PowstonRuntimeCoordinator,
    clear_subscription_issue,
    raise_subscription_issue,
)
from .data import PowstonConfigEntry, PowstonData
from .entity import site_device_fields
from .mqtt import PowstonMqtt
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

__all__ = ["CONF_MANUAL_MINUTES", "DEFAULT_MANUAL_MINUTES", "DOMAIN"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register domain services."""
    async_setup_services(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: PowstonConfigEntry) -> bool:
    """Bring older entries up to date."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # MQTT is always encrypted now: drop the switch, and leave the plaintext port.
        options = {k: v for k, v in entry.options.items() if k != "mqtt_tls"}
        if options.get(CONF_MQTT_PORT) == 1883:
            options[CONF_MQTT_PORT] = DEFAULT_MQTT_PORT
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PowstonConfigEntry) -> bool:
    """Set up a Powston site."""
    api = PowstonApi(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    site_id = int(entry.data[CONF_SITE_ID])
    site_name = entry.data.get(CONF_SITE_NAME) or str(site_id)

    try:
        site = await api.get_site(site_id)
        inverter_list = await api.get_inverters(site_id)
    except PowstonAuthError as err:
        raise ConfigEntryAuthFailed from err
    except PowstonSubscriptionError as err:
        raise_subscription_issue(hass, entry, site_name)
        raise ConfigEntryNotReady(f"Powston subscription inactive: {err}") from err
    except PowstonError as err:
        raise ConfigEntryNotReady(f"Cannot reach Powston: {err}") from err
    clear_subscription_issue(hass, entry)

    inverters = {int(inv["id"]): inv for inv in inverter_list if isinstance(inv.get("id"), int)}
    if not inverters:
        raise ConfigEntryNotReady(f"Powston site {site_id} has no inverters")
    inverter_ids = sorted(inverters)

    options = entry.options
    params_interval = int(options.get(CONF_PARAMS_INTERVAL, DEFAULT_PARAMS_INTERVAL))

    params = PowstonParamsCoordinator(
        hass, entry, api, site_id, site_name, inverter_ids, params_interval
    )
    runtime = PowstonRuntimeCoordinator(hass, entry, api, inverter_ids)
    await params.async_config_entry_first_refresh()
    await runtime.async_config_entry_first_refresh()

    mqtt_user = entry.data.get(CONF_MQTT_USER)
    mqtt_password = entry.data.get(CONF_MQTT_PASSWORD)
    prefix = str(options.get(CONF_MQTT_PREFIX) or mqtt_user or "").strip("/")
    mqtt: PowstonMqtt | None = None
    if options.get(CONF_MQTT_ENABLED, True) and mqtt_user and mqtt_password and prefix:
        mqtt = PowstonMqtt(
            hass,
            host=str(options.get(CONF_MQTT_HOST) or DEFAULT_MQTT_HOST),
            port=int(options.get(CONF_MQTT_PORT) or DEFAULT_MQTT_PORT),
            username=mqtt_user,
            password=mqtt_password,
            prefix=prefix,
            nem_state=entry.data.get(CONF_NEM_STATE) or site.get("state"),
            client_id=f"ha-powston-{site_id}-{entry.entry_id[:8]}",
            on_inverter=runtime.handle_mqtt_inverter,
            on_site_value=runtime.handle_mqtt_site_value,
            on_status=runtime.handle_mqtt_status,
        )
        await mqtt.async_start()
    else:
        _LOGGER.info(
            "Powston site %s: MQTT disabled or no MQTT credentials; using REST polling only",
            site_id,
        )

    entry.runtime_data = PowstonData(
        api=api,
        site_id=site_id,
        site_name=site_name,
        site=site if isinstance(site, dict) else {},
        inverters=inverters,
        runtime=runtime,
        params=params,
        mqtt=mqtt,
        mqtt_prefix=prefix,
    )

    # Register the site device first so inverter devices can name it as their via
    # device. Pass plain keyword arguments: unpacking a DeviceInfo is deprecated.
    site_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **site_device_fields(entry.runtime_data)
    )
    entry.runtime_data.site_device_id = site_device.id

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: PowstonConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: PowstonConfigEntry) -> bool:
    """Unload a Powston site."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and entry.runtime_data.mqtt is not None:
        await entry.runtime_data.mqtt.async_stop()
    return unloaded
