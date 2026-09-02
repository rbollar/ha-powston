"""Switches: one per Powston decision script (user code), on = enabled."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import PowstonError
from .const import DOMAIN
from .coordinator import PowstonParamsCoordinator
from .data import PowstonConfigEntry, PowstonData
from .entity import PowstonEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowstonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    known: set[tuple[int, int]] = set()

    @callback
    def _sync() -> None:
        params = data.params.data
        if params is None:
            return
        new: list[PowstonUserCodeSwitch] = []
        for inverter_id, codes in params.codes.items():
            for code in codes:
                code_id = code.get("id")
                if not isinstance(code_id, int) or (inverter_id, code_id) in known:
                    continue
                known.add((inverter_id, code_id))
                new.append(PowstonUserCodeSwitch(data.params, data, inverter_id, code))
        if new:
            async_add_entities(new)

    _sync()
    entry.async_on_unload(data.params.async_add_listener(_sync))


class PowstonUserCodeSwitch(PowstonEntity[PowstonParamsCoordinator], SwitchEntity):
    """Enable/disable one decision script. Enabling one disables its siblings."""

    def __init__(
        self,
        coordinator: PowstonParamsCoordinator,
        data: PowstonData,
        inverter_id: int,
        code: dict[str, Any],
    ) -> None:
        self._code_id = int(code["id"])
        description = SwitchEntityDescription(
            key=f"user_code_{self._code_id}",
            name=f"Script: {code.get('name') or self._code_id}",
            icon="mdi:script-text-play-outline",
        )
        super().__init__(coordinator, data, description, inverter_id)

    def _code(self) -> dict[str, Any] | None:
        params = self.coordinator.data
        if params is None or self.inverter_id is None:
            return None
        for code in params.codes.get(self.inverter_id, []):
            if code.get("id") == self._code_id:
                return code
        return None

    @property
    def available(self) -> bool:
        return super().available and self._code() is not None

    @property
    def is_on(self) -> bool | None:
        code = self._code()
        if code is None:
            return None
        return bool(code.get("enabled"))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        code = self._code()
        if code is None:
            return None
        return {
            "code_id": self._code_id,
            "created_at": code.get("created_at"),
            "paused_at": code.get("paused_at"),
            "resume_at": code.get("resume_at"),
            "paused_reason": code.get("paused_reason"),
            "tests_passed": code.get("tests_passed"),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._call(self.data.api.enable_code(self._code_id))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._call(self.data.api.disable_code(self._code_id))

    async def _call(self, coro) -> None:
        try:
            await coro
        except PowstonError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="user_code_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_request_refresh()
