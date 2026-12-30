"""Data coordinators: MQTT-fed runtime data with REST fallback, plus slow REST params."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    PowstonApi,
    PowstonAuthError,
    PowstonError,
    PowstonSubscriptionError,
)
from .const import (
    APP_URL,
    DOMAIN,
    ISSUE_SUBSCRIPTION,
    MAX_DATA_AGE_SECONDS,
    MQTT_STALE_SECONDS,
    RUNTIME_POLL_SECONDS,
)
from .tuning import auto_tuned_in_effect

_LOGGER = logging.getLogger(__name__)


@dataclass
class RuntimeData:
    """Fast-moving data: one dict per inverter plus site-level live values."""

    inverters: dict[int, dict[str, Any]] = field(default_factory=dict)
    site: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParamsData:
    """Slow-moving data fetched over REST."""

    inverters: dict[int, dict[str, Any]] = field(default_factory=dict)
    manual: dict[int, dict[str, Any] | None] = field(default_factory=dict)
    codes: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    price: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    tuning: dict[str, Any] = field(default_factory=dict)
    # None until Powston has answered once: unknown, not "nothing scheduled".
    scheduled: list[dict[str, Any]] | None = None

    @property
    def tuning_in_effect(self) -> bool:
        """Whether the tuning values belong to the script that's running."""
        return auto_tuned_in_effect(code for codes in self.codes.values() for code in codes)


def _issue_id(entry: ConfigEntry) -> str:
    return f"{ISSUE_SUBSCRIPTION}_{entry.entry_id}"


def raise_subscription_issue(hass: HomeAssistant, entry: ConfigEntry, site_name: str) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry),
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=ISSUE_SUBSCRIPTION,
        translation_placeholders={"site": site_name},
        learn_more_url=APP_URL,
    )


def clear_subscription_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))


class PowstonRuntimeCoordinator(DataUpdateCoordinator[RuntimeData]):
    """Holds live inverter data.

    MQTT pushes land via ``handle_mqtt_inverter``; the scheduled update only
    calls the REST ``runtime_params`` endpoint when MQTT has gone quiet.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: PowstonApi,
        inverter_ids: list[int],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} runtime",
            update_interval=timedelta(seconds=RUNTIME_POLL_SECONDS),
        )
        self.api = api
        self.inverter_ids = inverter_ids
        self.mqtt_connected = False
        # Per inverter: one that keeps publishing must not hide another going quiet.
        self._mqtt_last: dict[int, datetime] = {}
        self._last_received: dict[int, datetime] = {}
        self._rest_failing: set[int] = set()
        self.data = RuntimeData()

    @property
    def mqtt_last(self) -> datetime | None:
        """When any inverter last published."""
        return max(self._mqtt_last.values(), default=None)

    def mqtt_fresh(self, inverter_id: int) -> bool:
        last = self._mqtt_last.get(inverter_id)
        return last is not None and (dt_util.utcnow() - last).total_seconds() < MQTT_STALE_SECONDS

    async def _async_update_data(self) -> RuntimeData:
        quiet = [i for i in self.inverter_ids if not self.mqtt_fresh(i)]
        if not quiet:
            return self.data

        mqtt_before = dict(self._mqtt_last)
        fetched: dict[int, dict[str, Any]] = {}
        failures: list[str] = []
        for inverter_id in quiet:
            try:
                runtime = await self.api.get_runtime_params(inverter_id)
            except PowstonAuthError as err:
                raise ConfigEntryAuthFailed from err
            except PowstonError as err:
                failures.append(f"{inverter_id}: {err}")
                if inverter_id not in self._rest_failing:
                    self._rest_failing.add(inverter_id)
                    _LOGGER.warning("No live data for Powston inverter %s: %s", inverter_id, err)
                continue
            if inverter_id in self._rest_failing:
                self._rest_failing.discard(inverter_id)
                _LOGGER.info("Live data for Powston inverter %s is back", inverter_id)
            if isinstance(runtime, dict):
                fetched[inverter_id] = runtime

        # Merge onto the current data, which MQTT may have changed during the calls above.
        # No awaits from here on.
        now = dt_util.utcnow()
        inverters = dict(self.data.inverters)
        for inverter_id, runtime in fetched.items():
            if self._mqtt_last.get(inverter_id) != mqtt_before.get(inverter_id):
                continue  # MQTT spoke during the poll, and is newer
            self._last_received[inverter_id] = now
            inverters[inverter_id] = {
                **inverters.get(inverter_id, {}),
                **runtime,
                "_source": "rest",
                "_received": now.isoformat(),
            }
        for inverter_id in quiet:
            received = self._last_received.get(inverter_id)
            if received and (now - received).total_seconds() >= MAX_DATA_AGE_SECONDS:
                inverters.pop(inverter_id, None)
        data = RuntimeData(inverters=inverters, site=dict(self.data.site))
        if len(failures) == len(self.inverter_ids) and not any(
            self.mqtt_fresh(i) for i in self.inverter_ids
        ):
            self.data = data
            raise UpdateFailed(f"REST fallback failed: {'; '.join(failures)}")
        return data

    @callback
    def _push(self, data: RuntimeData) -> None:
        """Publish MQTT data without touching the poll timer.

        ``async_set_updated_data`` restarts the timer, so steady messages from one
        inverter would keep postponing the REST fallback for another.
        """
        self.data = data
        self.async_update_listeners()

    @callback
    def handle_mqtt_inverter(self, inverter_id: int, payload: dict[str, Any]) -> None:
        if inverter_id not in self.inverter_ids:
            return
        now = dt_util.utcnow()
        self._mqtt_last[inverter_id] = self._last_received[inverter_id] = now
        inverters = dict(self.data.inverters)
        inverters[inverter_id] = {
            **inverters.get(inverter_id, {}),
            **payload,
            "_source": "mqtt",
            "_received": now.isoformat(),
        }
        self.last_update_success = True
        self._push(RuntimeData(inverters=inverters, site=dict(self.data.site)))

    @callback
    def handle_mqtt_site_value(self, key: str, raw: str) -> None:
        value: Any = raw.strip()
        with contextlib.suppress(ValueError):
            value = float(value)
        site = dict(self.data.site)
        if site.get(key) == value:
            return
        site[key] = value
        self.last_update_success = True
        self._push(RuntimeData(inverters=dict(self.data.inverters), site=site))

    @callback
    def handle_mqtt_status(self, connected: bool) -> None:
        self.mqtt_connected = connected
        site = dict(self.data.site)
        site["_mqtt_connected"] = connected
        self._push(RuntimeData(inverters=dict(self.data.inverters), site=site))


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


def active_manual_action(actions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the manual action currently in force, if any."""
    now = dt_util.utcnow()
    candidates = []
    for action in actions:
        end = _parse_dt(action.get("end_time"))
        start = _parse_dt(action.get("start_time"))
        if end is None or end <= now:
            continue
        if start is not None and start > now:
            continue
        candidates.append((end, action))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


class PowstonParamsCoordinator(DataUpdateCoordinator[ParamsData]):
    """Slow REST poll for decision context, prices, statistics and control state."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: PowstonApi,
        site_id: int,
        site_name: str,
        inverter_ids: list[int],
        interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} params",
            update_interval=timedelta(seconds=interval),
        )
        self.api = api
        self.site_id = site_id
        self.site_name = site_name
        self.inverter_ids = inverter_ids
        self._entry = entry
        self._last_good: dict[str, datetime] = {}
        self._expired: set[str] = set()

    def _mark_good(self, what: str) -> None:
        self._last_good[what] = dt_util.utcnow()
        if what in self._expired:
            self._expired.discard(what)
            _LOGGER.info("Powston %s is back", what)

    def _too_old(self, what: str, err: PowstonError) -> bool:
        """Whether the last good value is too old to keep showing. Warns once."""
        assert self.update_interval is not None
        # Always ride out one failed poll, however long the refresh interval is.
        limit = max(MAX_DATA_AGE_SECONDS, 2 * self.update_interval.total_seconds())
        last = self._last_good.get(what)
        if last is not None and (dt_util.utcnow() - last).total_seconds() < limit:
            return False
        if what not in self._expired:
            self._expired.add(what)
            _LOGGER.warning("Powston %s is unavailable: %s", what, err)
        return True

    async def _async_update_data(self) -> ParamsData:
        prev = self.data or ParamsData()
        fetched = 0
        errors: list[str] = []

        async def safe(coro, default, expires: str | None = None):
            # ``expires`` names data that automations act on, so a long failure makes
            # it unavailable instead of repeating the last value forever.
            nonlocal fetched
            try:
                result = await coro
            except (PowstonAuthError, PowstonSubscriptionError):
                raise
            except PowstonError as err:
                errors.append(str(err))
                if expires and self._too_old(expires, err):
                    return {}
                return default
            fetched += 1
            if expires:
                self._mark_good(expires)
            return result

        async def optional(coro, default):
            # Tuning and scheduled changes may need control rights the key's account
            # lacks. A refusal there must not mark the whole entry as needing reauth.
            try:
                return await coro
            except PowstonError as err:
                _LOGGER.debug("Optional Powston REST call failed: %s", err)
                return default

        try:
            price = await safe(self.api.get_my_price(self.site_id), prev.price, "price")
            stats = await safe(self.api.get_site_statistics(self.site_id), prev.stats)
            tuning = await optional(self.api.get_training_parameters(self.site_id), prev.tuning)
            scheduled = await optional(self.api.get_scheduled_changes(self.site_id), prev.scheduled)
            inverters: dict[int, dict[str, Any]] = {}
            manual: dict[int, dict[str, Any] | None] = {}
            codes: dict[int, list[dict[str, Any]]] = {}
            for inverter_id in self.inverter_ids:
                params = await safe(
                    self.api.get_inverter_params(inverter_id),
                    prev.inverters.get(inverter_id, {}),
                    f"decision data for inverter {inverter_id}",
                )
                inverters[inverter_id] = params if isinstance(params, dict) else {}
                actions = await safe(self.api.get_manual_actions(inverter_id), None)
                manual[inverter_id] = (
                    active_manual_action(actions)
                    if actions is not None
                    else prev.manual.get(inverter_id)
                )
                codes[inverter_id] = await safe(
                    self.api.get_user_codes(inverter_id), prev.codes.get(inverter_id, [])
                )
        except PowstonAuthError as err:
            raise ConfigEntryAuthFailed from err
        except PowstonSubscriptionError as err:
            raise_subscription_issue(self.hass, self._entry, self.site_name)
            raise UpdateFailed(f"Powston subscription inactive: {err}") from err

        if fetched == 0:
            raise UpdateFailed(f"All Powston REST calls failed: {'; '.join(errors[:3])}")
        if errors:
            _LOGGER.debug("Partial Powston REST failure: %s", errors)
        clear_subscription_issue(self.hass, self._entry)
        return ParamsData(
            inverters=inverters,
            manual=manual,
            codes=codes,
            price=price if isinstance(price, dict) else {},
            stats=stats if isinstance(stats, dict) else {},
            tuning=tuning if isinstance(tuning, dict) else {},
            scheduled=scheduled if isinstance(scheduled, list) else None,
        )
