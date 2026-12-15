"""Aqara FP2 Targets: live target positions of the Aqara FP2 as entities.

The FP2's presence zones stay local over the HomeKit Device integration. This
integration adds what HomeKit does not carry: the x/y of every target the FP2
tracks, which the FP2 sends only to the Aqara cloud.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from .api import AqaraAuthError, AqaraClient, AqaraError, did_from_serial, parse_zones
from .const import CONF_SESSION, DOMAIN, FP2_MODELS, HOMEKIT_DOMAIN, signal_update
from .tracker import Tracker

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ZONES_REFRESH = timedelta(minutes=30)
CARD_URL = f"/{DOMAIN}/fp2-targets-card.js"
VERSION = "0.3.0"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the map card and load it on every dashboard (no resource to add),
    and register the clear_targets action."""

    async def clear_targets(call: ServiceCall) -> None:
        """Clear the targets of the FP2s whose entities are named (any of their entities)."""
        ent_reg = er.async_get(hass)
        wanted = set(call.data[ATTR_ENTITY_ID])
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
                if e.entity_id in wanted:
                    did = e.unique_id.split("_", 1)[0]
                    if did in entry.runtime_data.devices:
                        entry.runtime_data.tracker.clear_targets(did)

    hass.services.async_register(DOMAIN, "clear_targets", clear_targets,
                                 schema=vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_ids}))
    await hass.http.async_register_static_paths([StaticPathConfig(
        CARD_URL, str(Path(__file__).parent / "www" / "fp2-targets-card.js"), True)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    return True


@dataclass
class Fp2:
    """One FP2 found in the HomeKit Device integration."""

    did: str
    serial: str
    name: str
    model: str | None
    area_id: str | None
    homekit_device_id: str
    homekit_identifiers: set[tuple[str, str]]


@dataclass
class RuntimeData:
    client: AqaraClient
    tracker: Tracker
    devices: dict[str, Fp2]


type Fp2TargetsConfigEntry = ConfigEntry[RuntimeData]


def find_fp2s(hass: HomeAssistant) -> dict[str, Fp2]:
    """Every FP2 paired through HomeKit Device, by cloud device id."""
    homekit_entries = {e.entry_id for e in hass.config_entries.async_entries(HOMEKIT_DOMAIN)}
    found: dict[str, Fp2] = {}
    for device in dr.async_get(hass).devices.values():
        if not set(device.config_entries) & homekit_entries:
            continue
        model = device.model or ""
        if model not in FP2_MODELS and not model.startswith("PS-"):
            continue
        try:
            did = did_from_serial(device.serial_number)
        except ValueError:
            continue
        found[did] = Fp2(
            did=did,
            serial=str(device.serial_number).upper(),
            name=device.name_by_user or device.name or f"FP2 {device.serial_number}",
            model=device.model,
            area_id=device.area_id,
            homekit_device_id=device.id,
            homekit_identifiers=set(device.identifiers),
        )
    return found


async def async_setup_entry(hass: HomeAssistant, entry: Fp2TargetsConfigEntry) -> bool:
    http = async_get_clientsession(hass)

    @callback
    def save_session(session: dict[str, Any]) -> None:
        # A refresh revokes the old token at once: store the new one now.
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_SESSION: session})

    client = AqaraClient(http, entry.data[CONF_SESSION], save=save_session)
    devices = find_fp2s(hass)
    if not devices:
        _LOGGER.warning("No Aqara FP2 found in the HomeKit Device integration")

    @callback
    def changed(did: str) -> None:
        async_dispatcher_send(hass, signal_update(entry.entry_id, did))

    @callback
    def auth_failed() -> None:
        entry.async_start_reauth(hass)

    tracker = Tracker(client, http, list(devices), changed, auth_failed)
    entry.runtime_data = RuntimeData(client=client, tracker=tracker, devices=devices)
    entry.async_on_unload(tracker.stop)

    async def refresh_zones(_now: Any = None) -> None:
        """The zones change only in the Aqara app: read them now and then."""
        for did in devices:
            try:
                tracker.set_zones(did, parse_zones(await client.list_zones(did)))
            except AqaraAuthError:
                auth_failed()
                return
            except AqaraError as exc:
                _LOGGER.debug("zones of %s: %s", did, exc)

    entry.async_create_background_task(hass, refresh_zones(), "aqara_fp2_targets zones")
    entry.async_on_unload(async_track_time_interval(hass, refresh_zones, ZONES_REFRESH))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Fp2TargetsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
