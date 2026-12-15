"""The push socket that brings the FP2 targets into Home Assistant.

One socket per Aqara account. For every FP2 whose tracking switch is on it:
1. subscribes the device's "control" view with the socket's client id,
2. writes the 4.22.85 heartbeat every 60 s (without it the FP2 sends nothing),
3. renews the subscription every 300 s, as the Aqara app does,
4. turns each 4.22.700 push (about every 0.75 s) into targets.

The cloud sends nothing while the FP2 tracks nobody, so targets older than
STALE_SECONDS are cleared. The socket is closed while no switch is on.

The order of these steps follows the protocol description of
sfortis/fp2-companion (docs/PROTOCOL.md, MIT licence).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from .api import (VIEW_HEARTBEAT_SECONDS, AqaraAuthError, AqaraClient, AqaraError,
                  positions_from)
from .const import (STALE_SECONDS, STATUS_AUTH_FAILED, STATUS_CONNECTING, STATUS_LIVE,
                    STATUS_OFF, STATUS_REFUSED, STATUS_RETRYING, STATUS_WATCHING)

_LOGGER = logging.getLogger(__name__)

RESUBSCRIBE_SECONDS = 300
TICK_SECONDS = 0.5
CONNECT_TIMEOUT = 10
PING_SECONDS = 30
RETRY_MIN_SECONDS = 5
RETRY_MAX_SECONDS = 120
# A cleared (ghost) target comes back when it moves this far from where it was
# cleared: a ghost stands still, a person walks. 100 units = 2 map blocks.
CLEAR_RELEASE_UNITS = 100


@dataclass
class DeviceState:
    """What the entities of one FP2 show."""

    status: str = STATUS_OFF
    targets: list[dict[str, Any]] = field(default_factory=list)
    timestamp: Any = None
    last_push: float | None = None
    error: str | None = None
    zones: list[dict[str, Any]] = field(default_factory=list)


class Tracker:
    """Holds the push socket while at least one FP2 is switched on."""

    def __init__(self, client: AqaraClient, http: aiohttp.ClientSession,
                 dids: list[str], on_change: Callable[[str], None],
                 on_auth_failed: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 connect: Callable[..., Any] | None = None) -> None:
        self._client = client
        self._http = http
        self.states = {did: DeviceState() for did in dids}
        self._wanted: set[str] = set()
        self._on_change = on_change
        self._on_auth_failed = on_auth_failed
        self._clock = clock
        self._connect = connect or self._ws_connect
        self._task: asyncio.Task | None = None
        # did -> {target id: (x, y) when it was cleared}
        self._cleared: dict[str, dict[Any, tuple[float, float]]] = {did: {} for did in dids}
        self._wake = asyncio.Event()
        self._stopping = False

    # ---------------------------------------------------------------- control
    def set_enabled(self, did: str, on: bool) -> None:
        """A tracking switch changed."""
        if on:
            self._wanted.add(did)
            if self.states[did].status == STATUS_OFF:
                self._set(did, status=STATUS_CONNECTING)
        else:
            self._wanted.discard(did)
            self._set(did, status=STATUS_OFF, targets=[], error=None)
        self._wake.set()
        if self._wanted and (self._task is None or self._task.done()) and not self._stopping:
            self._task = asyncio.get_running_loop().create_task(self._run(), name="aqara_fp2_targets")

    def clear_targets(self, did: str) -> int:
        """Hide the targets the FP2 reports now (ghost detections).

        Each one stays hidden while the cloud keeps reporting it near the
        place where it was cleared. It shows again when it moves more than
        CLEAR_RELEASE_UNITS, and its id is forgotten when it disappears.
        Returns how many targets were cleared.
        """
        state = self.states[did]
        cleared = self._cleared[did]
        for t in state.targets:
            cleared[t["id"]] = (t["x"], t["y"])
        n = len(state.targets)
        self._set(did, targets=[])
        return n

    def cleared_count(self, did: str) -> int:
        return len(self._cleared[did])

    def _filter(self, did: str, targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleared = self._cleared[did]
        if not cleared:
            return targets
        present = {t["id"] for t in targets}
        for tid in [i for i in cleared if i not in present]:
            del cleared[tid]                       # gone: forget it
        out = []
        for t in targets:
            at = cleared.get(t["id"])
            if at is not None and abs(t["x"] - at[0]) + abs(t["y"] - at[1]) <= CLEAR_RELEASE_UNITS:
                continue                           # still the ghost
            cleared.pop(t["id"], None)             # it moved: a real person
            out.append(t)
        return out

    def set_zones(self, did: str, zones: list[dict[str, Any]]) -> None:
        self._set(did, zones=zones)

    def is_enabled(self, did: str) -> bool:
        return did in self._wanted

    async def stop(self) -> None:
        self._stopping = True
        self._wanted.clear()
        self._wake.set()
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    # -------------------------------------------------------------- internals
    def _set(self, did: str, **changes: Any) -> None:
        state = self.states[did]
        changed = False
        for key, value in changes.items():
            if getattr(state, key) != value:
                setattr(state, key, value)
                changed = True
        if changed:
            self._on_change(did)

    async def _ws_connect(self, url: str, headers: dict[str, str]):
        return await self._http.ws_connect(url, headers=headers, heartbeat=PING_SECONDS,
                                           timeout=aiohttp.ClientWSTimeout(ws_close=CONNECT_TIMEOUT))

    async def _run(self) -> None:
        delay = RETRY_MIN_SECONDS
        while self._wanted and not self._stopping:
            try:
                await self._session()
                delay = RETRY_MIN_SECONDS
            except asyncio.CancelledError:
                raise
            except AqaraAuthError:
                _LOGGER.warning("Aqara session ended; sign in again (reauthenticate)")
                for did in list(self._wanted):
                    self._set(did, status=STATUS_AUTH_FAILED, targets=[], error="auth")
                if self._on_auth_failed:
                    self._on_auth_failed()
                return
            except Exception as exc:  # noqa: BLE001
                reason = f"code {exc.code}" if isinstance(exc, AqaraError) else type(exc).__name__
                _LOGGER.warning("FP2 targets socket: %s; retrying in %s s", reason, delay)
                for did in list(self._wanted):
                    self._set(did, status=STATUS_RETRYING, targets=[], error=reason)
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), delay)
                except TimeoutError:
                    pass
                delay = min(delay * 2, RETRY_MAX_SECONDS)

    async def _session(self) -> None:
        """One socket, from open to close."""
        await self._client.ensure_fresh()
        url, headers = self._client.push_socket()
        ws = await self._connect(url, headers)
        subscribed: dict[str, float] = {}
        beats: dict[str, float] = {}
        client_id: str | None = None
        opened = self._clock()
        try:
            while True:
                wanted = set(self._wanted)
                if not wanted or self._stopping:
                    return
                if client_id is not None:
                    await self._sync(client_id, subscribed, beats, wanted)
                elif self._clock() - opened > CONNECT_TIMEOUT:
                    raise ConnectionError("push socket sent no client id")
                self._expire(subscribed)
                try:
                    msg = await ws.receive(timeout=TICK_SECONDS)
                except TimeoutError:
                    continue
                if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.ERROR):
                    raise ConnectionError(f"push socket {msg.type.name.lower()}")
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    message = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(message, dict) and "uniqueKey" in message:
                    if message.get("success") is False:
                        raise AqaraError("push socket", message.get("code"), str(message.get("message") or ""))
                    client_id = message.get("uniqueKey")
                    continue
                if isinstance(message, dict) and message.get("code") not in (None, 0):
                    raise AqaraError("push socket", message.get("code"), str(message.get("message") or ""))
                for did, stamp, targets in positions_from(message):
                    if did in subscribed:
                        self._set(did, status=STATUS_LIVE, targets=self._filter(did, targets), timestamp=stamp,
                                  last_push=self._clock(), error=None)
        finally:
            if client_id is not None:
                for did in list(subscribed):
                    await self._quietly(self._client.view_unsubscribe(did, client_id))
            await ws.close()

    def _expire(self, subscribed: dict[str, float]) -> None:
        now = self._clock()
        for did in subscribed:
            state = self.states[did]
            if state.status == STATUS_LIVE and (state.last_push is None or now - state.last_push > STALE_SECONDS):
                self._set(did, status=STATUS_WATCHING, targets=[])

    async def _sync(self, client_id: str, subscribed: dict[str, float],
                    beats: dict[str, float], wanted: set[str]) -> None:
        now = self._clock()
        for did in [d for d in subscribed if d not in wanted]:
            del subscribed[did]
            beats.pop(did, None)
            await self._quietly(self._client.view_unsubscribe(did, client_id))
        for did in wanted:
            since = subscribed.get(did)
            if since is not None and now - since < RESUBSCRIBE_SECONDS:
                continue
            if since is not None:
                await self._quietly(self._client.view_unsubscribe(did, client_id))
            try:
                await self._client.view_subscribe(did, client_id)
            except AqaraAuthError:
                raise
            except AqaraError as exc:
                if exc.code is None:
                    raise
                # A device this account cannot see (706, 755): refuse it alone.
                _LOGGER.warning("Aqara cloud refused live targets for %s: code %s", did, exc.code)
                self._wanted.discard(did)
                self._set(did, status=STATUS_REFUSED, targets=[], error=f"code {exc.code}")
                continue
            if since is None:
                self._set(did, status=STATUS_WATCHING, error=None)
            subscribed[did] = now
        for did in subscribed:
            if now - beats.get(did, -1e9) >= VIEW_HEARTBEAT_SECONDS:
                beats[did] = now
                try:
                    await self._client.view_heartbeat(did)
                except AqaraAuthError:
                    raise
                except AqaraError as exc:
                    _LOGGER.debug("heartbeat for %s failed: %s", did, exc)

    async def _quietly(self, coro) -> None:
        try:
            await coro
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("ignored: %s", type(exc).__name__)
