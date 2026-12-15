"""Diagnostics, without the session secrets."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import Fp2TargetsConfigEntry
from .const import CONF_ACCOUNT

REDACT = {"token", "user_id", "phone_id", "appid", "appkey", CONF_ACCOUNT, "account"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: Fp2TargetsConfigEntry) -> dict[str, Any]:
    rt = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), REDACT),
        "devices": {did: {"model": d.model, "name": d.name} for did, d in rt.devices.items()},
        "states": {did: asdict(s) for did, s in rt.tracker.states.items()},
    }
