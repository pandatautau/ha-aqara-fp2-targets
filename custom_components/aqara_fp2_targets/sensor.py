"""Sensors: the targets of each FP2."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Fp2, Fp2TargetsConfigEntry
from .const import GRID_COLUMNS, GRID_ROWS, MAX_TARGETS, STATUS_LIVE, STATUS_WATCHING, STATUSES
from .entity import Fp2TargetsEntity


async def async_setup_entry(hass: HomeAssistant, entry: Fp2TargetsConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entities: list[SensorEntity] = []
    for fp2 in entry.runtime_data.devices.values():
        entities.append(TargetsSensor(entry, fp2))
        entities.append(StatusSensor(entry, fp2))
        for n in range(1, MAX_TARGETS + 1):
            for axis in ("x", "y"):
                entities.append(TargetAxisSensor(entry, fp2, n, axis))
    async_add_entities(entities)


def _people(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in targets if t.get("type") == "person"]


class TargetsSensor(Fp2TargetsEntity, SensorEntity):
    """Number of people the FP2 tracks; every target in the attributes.

    The coordinates change about every 0.75 s, so the `targets` attribute is
    not recorded. Only the count goes to the history.
    """

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "people"
    _unrecorded_attributes = frozenset({"targets", "timestamp", "zones", "grid"})

    def __init__(self, entry: Fp2TargetsConfigEntry, fp2: Fp2) -> None:
        super().__init__(entry, fp2, "targets")

    @property
    def native_value(self) -> int | None:
        # Unknown while tracking is off or not connected; the zones stay in
        # the attributes, so the map card can still draw the room.
        if self._state.status not in (STATUS_LIVE, STATUS_WATCHING):
            return None
        return len(_people(self._state.targets))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"status": self._state.status, "targets": self._state.targets,
                "cleared": self._entry.runtime_data.tracker.cleared_count(self._fp2.did), "timestamp": self._state.timestamp,
                "zones": self._state.zones, "grid": [GRID_COLUMNS, GRID_ROWS]}


class StatusSensor(Fp2TargetsEntity, SensorEntity):
    """What the live tracking does now."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: Fp2TargetsConfigEntry, fp2: Fp2) -> None:
        super().__init__(entry, fp2, "status")

    @property
    def native_value(self) -> str:
        return self._state.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"error": self._state.error}


class TargetAxisSensor(Fp2TargetsEntity, SensorEntity):
    """x or y of the Nth person (sorted by target id). Off by default:
    each one records a value about every 0.75 s while someone moves."""

    _attr_entity_registry_enabled_default = False
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: Fp2TargetsConfigEntry, fp2: Fp2, n: int, axis: str) -> None:
        super().__init__(entry, fp2, f"target_{axis}")
        self._attr_unique_id = f"{fp2.did}_target_{n}_{axis}"
        self._attr_translation_placeholders = {"n": str(n)}
        self._n = n
        self._axis = axis

    @property
    def available(self) -> bool:
        return self._state.status in (STATUS_LIVE, STATUS_WATCHING)

    @property
    def native_value(self) -> float | None:
        people = _people(self._state.targets)
        if len(people) < self._n:
            return None
        return people[self._n - 1][self._axis]
