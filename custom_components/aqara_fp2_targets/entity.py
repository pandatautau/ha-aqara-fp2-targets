"""Base entity of one FP2."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, signal_update

if TYPE_CHECKING:
    from . import Fp2, Fp2TargetsConfigEntry
    from .tracker import DeviceState


class Fp2TargetsEntity(Entity):
    """An entity of one FP2. Updated by the tracker, never polled."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: Fp2TargetsConfigEntry, fp2: Fp2, key: str) -> None:
        self._entry = entry
        self._fp2 = fp2
        self._attr_unique_id = f"{fp2.did}_{key}"
        self._attr_translation_key = key
        # Since HA 2026.10 a device belongs to one config entry, so the targets
        # get a device of their own, linked to the HomeKit FP2.
        via = next(iter(sorted(fp2.homekit_identifiers)), None)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, fp2.did)},
            name=f"{fp2.name} Targets",
            manufacturer="Aqara",
            model=f"Presence Sensor FP2 ({fp2.model})" if fp2.model else "Presence Sensor FP2",
            serial_number=fp2.serial,
            via_device=via,
        )

    @property
    def _state(self) -> DeviceState:
        return self._entry.runtime_data.tracker.states[self._fp2.did]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, signal_update(self._entry.entry_id, self._fp2.did), self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()
