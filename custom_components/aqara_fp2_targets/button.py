"""Button: clear the targets of an FP2 (ghost detections)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Fp2, Fp2TargetsConfigEntry
from .entity import Fp2TargetsEntity


async def async_setup_entry(hass: HomeAssistant, entry: Fp2TargetsConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities(ClearTargetsButton(entry, fp2) for fp2 in entry.runtime_data.devices.values())


class ClearTargetsButton(Fp2TargetsEntity, ButtonEntity):
    """Hide the targets reported now. A cleared target shows again when it
    moves (a real person); a ghost that stays in place stays hidden."""

    _attr_icon = "mdi:account-cancel"

    def __init__(self, entry: Fp2TargetsConfigEntry, fp2: Fp2) -> None:
        super().__init__(entry, fp2, "clear_targets")

    async def async_press(self) -> None:
        self._entry.runtime_data.tracker.clear_targets(self._fp2.did)
