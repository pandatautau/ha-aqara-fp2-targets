"""Config flow and the whole integration, with the Aqara cloud mocked."""

import asyncio
import base64
import json
from unittest.mock import patch

import aiohttp
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.aqara_fp2_targets import tracker as tracker_mod
from custom_components.aqara_fp2_targets.const import DOMAIN

HOST = "https://rpc-ger.aqara.com/app/v1.0/lumi/"
DID = "lumi1.54ef44a7e5f2"
PASSWORD = "Correct-Horse-Battery-Staple-9"


def _token(exp=9_999_999_999):
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{body}.sig"


SESSION = {"phone_id": "P", "headers": {"Cuty": "IT", "Area": "EU"}, "country": "IT",
           "area": "EU", "host": "https://rpc-ger.aqara.com", "appid": "A", "appkey": "K",
           "user_id": "U", "token": _token(), "account": "me@example.com"}

SLOTS = json.dumps([{"id": 1, "x": -50, "y": 400, "rangeId": 1, "targetType": 0, "state": "1"},
                    {"id": 2, "x": 120, "y": 150, "rangeId": 2, "targetType": 0, "state": "1"}]
                   + [{"id": 0, "x": 0, "y": 0, "rangeId": 0, "targetType": 0, "state": "0"}] * 18)


class FakeSocket:
    def __init__(self, messages):
        self.queue = list(messages)
        self.closed = False

    async def receive(self, timeout=None):
        if self.queue:
            return aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps(self.queue.pop(0)), None)
        await asyncio.sleep(timeout or 0.01)
        raise TimeoutError

    async def close(self):
        self.closed = True


async def test_user_flow(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.post(HOST + "user/login", json={"code": 0, "result": {"token": _token(), "userId": "U"}})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.aqara_fp2_targets.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"account": "me@example.com", "password": PASSWORD, "country": "IT"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    session = result["data"]["session"]
    assert session["host"] == "https://rpc-ger.aqara.com" and session["user_id"] == "U"
    assert "password" not in result["data"] and PASSWORD not in json.dumps(result["data"])
    # the password went RSA-encrypted, never in clear
    sent = aioclient_mock.mock_calls[0][2]
    assert PASSWORD.encode() not in sent and json.loads(sent)["encryptType"] == 2


async def test_user_flow_bad_password(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.post(HOST + "user/login", json={"code": 1004, "message": "wrong"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"account": "me@example.com", "password": "pw", "country": "IT"})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "invalid_auth"}


async def _setup(hass, aioclient_mock, messages):
    hk = MockConfigEntry(domain="homekit_controller", data={})
    hk.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=hk.entry_id, identifiers={("homekit_controller:accessory-id", "10:44:65:4C:3B:56:aid:1")},
        manufacturer="Aqara", model="PS-S02E", name="Presence-Sensor-FP2-E5F2", serial_number="54EF44A7E5F2")
    for ep in ("res/write", "app/view/subscribe", "app/view/unsubscribe"):
        aioclient_mock.post(HOST + ep, json={"code": 0, "result": None})
    aioclient_mock.get(HOST + "devex/radar/range/list", json={"code": 0, "result": []})
    entry = MockConfigEntry(domain=DOMAIN, unique_id="me@example.com",
                            data={"account": "me@example.com", "country": "IT", "session": SESSION})
    entry.add_to_hass(hass)
    sock = FakeSocket(messages)

    async def connect(self, url, headers):
        assert url == "wss://rpc-ger.aqara.com/app/v1.0/lumi/push/ws/aqarahome"
        assert "UserId" not in headers and headers["Token"] == SESSION["token"]
        return sock

    with patch.object(tracker_mod.Tracker, "_ws_connect", connect):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry, sock


async def test_targets_arrive_and_expire(hass: HomeAssistant, aioclient_mock, monkeypatch) -> None:
    monkeypatch.setattr(tracker_mod, "STALE_SECONDS", 1.0)
    push = [{"result": {"attr": "4.22.700", "subjectId": DID, "timeStamp": 123, "value": SLOTS}}]
    entry, sock = await _setup(hass, aioclient_mock, [{"success": True, "uniqueKey": "CID"}, push])

    ent = er.async_get(hass)
    people = ent.async_get_entity_id("sensor", DOMAIN, f"{DID}_targets")
    status = ent.async_get_entity_id("sensor", DOMAIN, f"{DID}_status")
    switch = ent.async_get_entity_id("switch", DOMAIN, f"{DID}_tracking")
    assert hass.states.get(switch).state == "on"

    for _ in range(40):                      # the push is read on the next socket tick
        await asyncio.sleep(0.05)
        if hass.states.get(people).state == "2":
            break
    st = hass.states.get(people)
    assert st.state == "2"
    assert st.attributes["targets"][0]["x"] == -50.0 and st.attributes["targets"][0]["col"] == 9.0
    assert hass.states.get(status).state == "live"

    # subscribe went with the socket's client id, and the heartbeat was written
    calls = [(str(c[1]), c[2], c[3]) for c in aioclient_mock.mock_calls]
    sub = [c for c in calls if c[0].endswith("app/view/subscribe")]
    assert sub and json.loads(sub[0][1]) == {"subjectId": DID, "viewId": "control", "version": "1.8"}
    assert sub[0][2]["Clientid"] == "CID"
    beat = [c for c in calls if c[0].endswith("res/write")]
    assert beat and json.loads(beat[0][1]) == {"subjectId": DID, "data": {"4.22.85": 1}}

    # no more pushes: the room is empty, the targets clear
    for _ in range(60):
        await asyncio.sleep(0.05)
        if hass.states.get(people).state == "0":
            break
    assert hass.states.get(people).state == "0"
    assert hass.states.get(status).state == "watching"

    # switch off: the socket closes and nothing more is sent
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    for _ in range(40):
        await asyncio.sleep(0.05)
        if sock.closed:
            break
    assert sock.closed
    assert hass.states.get(status).state == "off"
    assert any(str(c[1]).endswith("app/view/unsubscribe") for c in aioclient_mock.mock_calls)

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_axis_sensors_disabled_by_default(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup(hass, aioclient_mock, [{"success": True, "uniqueKey": "CID"}])
    ent = er.async_get(hass)
    eid = ent.async_get_entity_id("sensor", DOMAIN, f"{DID}_target_1_x")
    assert eid and ent.async_get(eid).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    dev = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DID)})
    assert dev.name == "Presence-Sensor-FP2-E5F2 Targets" and dev.via_device_id is not None


async def test_card_served_and_loaded(hass: HomeAssistant, aioclient_mock, fake_frontend_and_http) -> None:
    await _setup(hass, aioclient_mock, [{"success": True, "uniqueKey": "CID"}])
    [static] = fake_frontend_and_http["static"]
    assert static.url_path == "/aqara_fp2_targets/fp2-targets-card.js"
    import os
    assert os.path.isfile(static.path)
    fake_frontend_and_http["extra_js"].assert_called_once()
    assert "/aqara_fp2_targets/fp2-targets-card.js?v=" in fake_frontend_and_http["extra_js"].call_args[0][1]


async def test_zones_in_attributes(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(HOST + "devex/radar/range/list", json={"code": 0, "result": [
        {"rangeId": 1, "name": "Sofa", "regionType": 0, "blockList": [1, 2, 17]},
        {"rangeId": 103, "name": "Edge", "regionType": 3, "blockList": [320]}]})
    await _setup(hass, aioclient_mock, [{"success": True, "uniqueKey": "CID"}])
    await hass.async_block_till_done()
    eid = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{DID}_targets")
    zones = hass.states.get(eid).attributes["zones"]
    assert zones[0] == {"id": 1, "name": "Sofa", "type": "detection", "blocks": [[0, 0], [1, 0], [0, 1]]}
    assert zones[1]["type"] == "edge" and zones[1]["blocks"] == [[15, 19]]
    assert hass.states.get(eid).attributes["grid"] == [16, 20]


async def test_clear_ghost_targets(hass: HomeAssistant, aioclient_mock) -> None:
    ghost = {"id": 7, "x": 100, "y": 300, "rangeId": 1, "targetType": 0, "state": "1"}
    empty = {"id": 0, "x": 0, "y": 0, "rangeId": 0, "targetType": 0, "state": "0"}

    def push(slots):
        return [{"result": {"attr": "4.22.700", "subjectId": DID, "timeStamp": 1,
                            "value": json.dumps(slots + [empty] * (20 - len(slots)))}}]

    entry, sock = await _setup(hass, aioclient_mock, [{"success": True, "uniqueKey": "CID"}, push([ghost])])
    ent = er.async_get(hass)
    people = ent.async_get_entity_id("sensor", DOMAIN, f"{DID}_targets")
    button = ent.async_get_entity_id("button", DOMAIN, f"{DID}_clear_targets")

    async def wait(state):
        for _ in range(40):
            await asyncio.sleep(0.05)
            if hass.states.get(people).state == state:
                return
        assert hass.states.get(people).state == state

    await wait("1")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await wait("0")
    # the ghost keeps coming, in place: still hidden
    sock.queue.append(push([{**ghost, "x": 110}]))
    await asyncio.sleep(0.3)
    assert hass.states.get(people).state == "0" and hass.states.get(people).attributes["cleared"] == 1
    # it walks away (a real person): it shows again
    sock.queue.append(push([{**ghost, "x": 300}]))
    await wait("1")
    # the action clears it as well
    await hass.services.async_call(DOMAIN, "clear_targets", {"entity_id": people}, blocking=True)
    await wait("0")
    assert await hass.config_entries.async_unload(entry.entry_id)
