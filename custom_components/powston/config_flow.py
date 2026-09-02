"""Config flow for Powston."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    PowstonApi,
    PowstonAuthError,
    PowstonConnectionError,
    PowstonError,
    PowstonSubscriptionError,
    normalize_api_key,
)
from .const import (
    CONF_API_KEY,
    CONF_MANUAL_MINUTES,
    CONF_MQTT_ENABLED,
    CONF_MQTT_HOST,
    CONF_MQTT_PASSWORD,
    CONF_MQTT_PORT,
    CONF_MQTT_PREFIX,
    CONF_MQTT_TLS,
    CONF_MQTT_USER,
    CONF_NEM_STATE,
    CONF_PARAMS_INTERVAL,
    CONF_SITE_ID,
    CONF_SITE_NAME,
    DEFAULT_MANUAL_MINUTES,
    DEFAULT_MQTT_HOST,
    DEFAULT_MQTT_PORT,
    DEFAULT_MQTT_TLS,
    DEFAULT_PARAMS_INTERVAL,
    DOMAIN,
    MIN_PARAMS_INTERVAL,
)
from .data import PowstonConfigEntry

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


def _site_label(site: dict[str, Any]) -> str:
    name = site.get("display_name") or site.get("name") or "Site"
    return f"{name} (#{site.get('id')})"


class PowstonConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the UI setup: API key, then site selection."""

    VERSION = 1

    def __init__(self) -> None:
        self._api_key: str | None = None
        self._user: dict[str, Any] = {}
        self._sites: list[dict[str, Any]] = []

    async def _async_validate(self, raw_key: str) -> dict[str, str]:
        """Validate the key; on success populate self._user/_sites."""
        key = normalize_api_key(raw_key)
        if not key:
            return {"base": "invalid_auth"}
        api = PowstonApi(async_get_clientsession(self.hass), key)
        try:
            self._user = await api.get_user()
            self._sites = await api.get_sites()
        except PowstonAuthError:
            return {"base": "invalid_auth"}
        except PowstonSubscriptionError:
            return {"base": "subscription_inactive"}
        except PowstonConnectionError:
            return {"base": "cannot_connect"}
        except PowstonError:
            _LOGGER.exception("Unexpected Powston API error")
            return {"base": "unknown"}
        self._api_key = key
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_validate(user_input[CONF_API_KEY])
            if not errors:
                if not self._sites:
                    errors = {"base": "no_sites"}
                elif len(self._sites) == 1:
                    return await self._async_create(self._sites[0])
                else:
                    return await self.async_step_site()
        return self.async_show_form(step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors)

    async def async_step_site(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            chosen = next(
                (s for s in self._sites if str(s.get("id")) == user_input[CONF_SITE_ID]),
                None,
            )
            if chosen is not None:
                return await self._async_create(chosen)
        options = [
            SelectOptionDict(value=str(site["id"]), label=_site_label(site))
            for site in self._sites
            if site.get("id") is not None
        ]
        return self.async_show_form(
            step_id="site",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SITE_ID): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
        )

    async def _async_create(self, site: dict[str, Any]) -> ConfigFlowResult:
        site_id = int(site["id"])
        await self.async_set_unique_id(str(site_id))
        self._abort_if_unique_id_configured()

        mqtt_user = site.get("mqtt_user") or self._user.get("mqtt_user")
        mqtt_password = site.get("mqtt_password") or self._user.get("mqtt_password")
        site_name = site.get("display_name") or site.get("name") or str(site_id)

        data = {
            CONF_API_KEY: self._api_key,
            CONF_SITE_ID: site_id,
            CONF_SITE_NAME: site_name,
            CONF_NEM_STATE: site.get("state"),
            CONF_MQTT_USER: mqtt_user,
            CONF_MQTT_PASSWORD: mqtt_password,
        }
        options = {
            CONF_MQTT_ENABLED: bool(mqtt_user and mqtt_password),
            CONF_MQTT_HOST: DEFAULT_MQTT_HOST,
            CONF_MQTT_PORT: DEFAULT_MQTT_PORT,
            CONF_MQTT_TLS: DEFAULT_MQTT_TLS,
            CONF_MQTT_PREFIX: mqtt_user or "",
            CONF_PARAMS_INTERVAL: DEFAULT_PARAMS_INTERVAL,
            CONF_MANUAL_MINUTES: DEFAULT_MANUAL_MINUTES,
        }
        return self.async_create_entry(title=f"Powston {site_name}", data=data, options=options)

    # ---- reauth -------------------------------------------------------------

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_validate(user_input[CONF_API_KEY])
            if not errors:
                entry = self._get_reauth_entry()
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: self._api_key}
                )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: PowstonConfigEntry) -> PowstonOptionsFlow:
        return PowstonOptionsFlow()


class PowstonOptionsFlow(OptionsFlow):
    """MQTT transport and polling options."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            user_input[CONF_MQTT_PORT] = int(user_input[CONF_MQTT_PORT])
            user_input[CONF_PARAMS_INTERVAL] = int(user_input[CONF_PARAMS_INTERVAL])
            user_input[CONF_MANUAL_MINUTES] = int(user_input[CONF_MANUAL_MINUTES])
            return self.async_create_entry(data=user_input)

        opts = self.config_entry.options
        default_prefix = opts.get(CONF_MQTT_PREFIX) or self.config_entry.data.get(
            CONF_MQTT_USER, ""
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_MQTT_ENABLED, default=opts.get(CONF_MQTT_ENABLED, True)
                ): BooleanSelector(),
                vol.Required(
                    CONF_MQTT_HOST, default=opts.get(CONF_MQTT_HOST, DEFAULT_MQTT_HOST)
                ): TextSelector(),
                vol.Required(
                    CONF_MQTT_PORT, default=opts.get(CONF_MQTT_PORT, DEFAULT_MQTT_PORT)
                ): NumberSelector(
                    NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_MQTT_TLS, default=opts.get(CONF_MQTT_TLS, DEFAULT_MQTT_TLS)
                ): BooleanSelector(),
                vol.Required(CONF_MQTT_PREFIX, default=default_prefix): TextSelector(),
                vol.Required(
                    CONF_PARAMS_INTERVAL,
                    default=opts.get(CONF_PARAMS_INTERVAL, DEFAULT_PARAMS_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_PARAMS_INTERVAL,
                        max=3600,
                        step=30,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_MANUAL_MINUTES,
                    default=opts.get(CONF_MANUAL_MINUTES, DEFAULT_MANUAL_MINUTES),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=1, max=1440, unit_of_measurement="min", mode=NumberSelectorMode.BOX
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
