"""Manual action select for each Powston inverter."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import PowstonError
from .const import CONF_MANUAL_MINUTES, DEFAULT_MANUAL_MINUTES, DOMAIN, MANUAL_ACTIONS
from .coordinator import PowstonParamsCoordinator
from .data import PowstonConfigEntry, PowstonData
from .entity import PowstonEntity

_LOGGER = logging.getLogger(__name__)

MANUAL_ACTION_DESCRIPTION = SelectEntityDescription(
    key="manual_action",
    name="Manual action",
    icon="mdi:hand-back-right-outline",
    options=MANUAL_ACTIONS,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowstonConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    data = entry.runtime_data
    async_add_entities(
        PowstonManualActionSelect(data.params, data, inverter_id, entry)
        for inverter_id in data.inverters
    )


class PowstonManualActionSelect(PowstonEntity[PowstonParamsCoordinator], SelectEntity):
    """Shows the manual override in force and lets you set a new one.

    Selecting an option calls Powston's ``set_manual_action`` for the number of
    minutes configured in the integration options (default 60). When no manual
    action is active the entity reports no current option.
    """

    entity_description: SelectEntityDescription

    def __init__(
        self,
        coordinator: PowstonParamsCoordinator,
        data: PowstonData,
        inverter_id: int,
        entry: PowstonConfigEntry,
    ) -> None:
        super().__init__(coordinator, data, MANUAL_ACTION_DESCRIPTION, inverter_id)
        self._entry = entry
        self._attr_options = list(MANUAL_ACTIONS)

    def _active(self) -> dict[str, Any] | None:
        if self.coordinator.data is None or self.inverter_id is None:
            return None
        return self.coordinator.data.manual.get(self.inverter_id)

    @property
    def current_option(self) -> str | None:
        active = self._active()
        if not active:
            return None
        mode = active.get("action")
        if mode not in self._attr_options and isinstance(mode, str) and mode:
            # Keep unknown script-specific modes visible rather than erroring.
            self._attr_options = [*MANUAL_ACTIONS, mode]
        return mode if isinstance(mode, str) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        active = self._active()
        if not active:
            return {"active": False}
        return {
            "active": True,
            "start_time": active.get("start_time"),
            "end_time": active.get("end_time"),
            "notes": active.get("notes"),
            "reason": active.get("reason"),
            "min_soc": active.get("min_soc"),
            "max_soc": active.get("max_soc"),
        }

    async def async_select_option(self, option: str) -> None:
        assert self.inverter_id is not None
        minutes = int(self._entry.options.get(CONF_MANUAL_MINUTES, DEFAULT_MANUAL_MINUTES))
        try:
            await self.data.api.set_manual_action(
                self.inverter_id, option, minutes=minutes, notes="Home Assistant select"
            )
        except PowstonError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="manual_action_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_request_refresh()
