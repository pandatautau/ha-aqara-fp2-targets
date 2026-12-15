"""Switch: live tracking on or off, for each FP2."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import Fp2, Fp2TargetsConfigEntry
from .entity import Fp2TargetsEntity


async def async_setup_entry(hass: HomeAssistant, entry: Fp2TargetsConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities(TrackingSwitch(entry, fp2) for fp2 in entry.runtime_data.devices.values())


class TrackingSwitch(Fp2TargetsEntity, SwitchEntity, RestoreEntity):
    """On: hold the cloud socket and keep the FP2 sending positions.
    Off: send nothing to the cloud for this FP2. On by default."""

    _attr_icon = "mdi:radar"

    def __init__(self, entry: Fp2TargetsConfigEntry, fp2: Fp2) -> None:
        super().__init__(entry, fp2, "tracking")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        on = not (last is not None and last.state == STATE_OFF)
        self._entry.runtime_data.tracker.set_enabled(self._fp2.did, on)

    async def async_will_remove_from_hass(self) -> None:
        self._entry.runtime_data.tracker.set_enabled(self._fp2.did, False)

    @property
    def is_on(self) -> bool:
        return self._entry.runtime_data.tracker.is_enabled(self._fp2.did)

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._entry.runtime_data.tracker.set_enabled(self._fp2.did, True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._entry.runtime_data.tracker.set_enabled(self._fp2.did, False)
        self.async_write_ha_state()
