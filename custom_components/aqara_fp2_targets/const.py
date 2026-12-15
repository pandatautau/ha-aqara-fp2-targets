"""Constants of Aqara FP2 Targets."""

from __future__ import annotations

DOMAIN = "aqara_fp2_targets"

CONF_ACCOUNT = "account"
CONF_PASSWORD = "password"
CONF_COUNTRY = "country"
CONF_SESSION = "session"

HOMEKIT_DOMAIN = "homekit_controller"
# The HomeKit models of the FP2 (the same list as sfortis/fp2-companion).
FP2_MODELS = ("PS-S02D", "PS-S02E", "PS-T02E", "RTCZCGQ12LM")

# Targets the entities show one by one. The cloud sends 20 slots; the FP2
# tracks at most 5 people.
MAX_TARGETS = 5

# A map block is 50 position units. The grid is 16 columns by 20 rows.
UNITS_PER_BLOCK = 50
GRID_COLUMNS = 16
GRID_ROWS = 20

TARGET_PERSON = 0
TARGET_INTERFERENCE = 1

# The cloud pushes about every 0.75 s while the FP2 tracks someone, and sends
# nothing at all while the room is empty. With no push for this long, the
# targets are cleared.
STALE_SECONDS = 3.0

# Tracking states (the "live status" sensor).
STATUS_OFF = "off"
STATUS_CONNECTING = "connecting"
STATUS_WATCHING = "watching"   # subscribed, nobody tracked
STATUS_LIVE = "live"           # pushes are arriving
STATUS_RETRYING = "retrying"
STATUS_REFUSED = "refused"     # the cloud refused this device
STATUS_AUTH_FAILED = "auth_failed"
STATUSES = [STATUS_OFF, STATUS_CONNECTING, STATUS_WATCHING, STATUS_LIVE,
            STATUS_RETRYING, STATUS_REFUSED, STATUS_AUTH_FAILED]


def signal_update(entry_id: str, did: str) -> str:
    """Dispatcher signal: new targets or a new status for one FP2."""
    return f"{DOMAIN}_{entry_id}_{did}"
