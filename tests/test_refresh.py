"""Token expiry: one refresh, the new session saved first, one retry."""

import json

import pytest

from custom_components.aqara_fp2_targets.api import AqaraAuthError, AqaraClient

from .test_init import SESSION, _token


class Resp:
    def __init__(self, body):
        self.status = 200
        self._body = json.dumps(body).encode()

    async def read(self):
        return self._body

    def release(self):
        pass


class Http:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    async def request(self, method, url, **kw):
        self.calls.append((url.rsplit("/lumi/", 1)[1], kw["headers"].get("Token")))
        return Resp(self.answers.pop(0))


async def test_expired_token_refreshes_once_and_saves_first():
    new = _token(8_888_888_888)
    http = Http([{"code": 108}, {"code": 0, "result": {"token": new}}, {"code": 0, "result": None}])
    saved = []
    client = AqaraClient(http, SESSION, save=lambda s: saved.append((s["token"], len(http.calls))))
    await client.view_heartbeat("lumi1.x")
    assert [c[0] for c in http.calls] == ["res/write", "user/refresh-token", "res/write"]
    assert saved == [(new, 2)]                 # saved before the retry was sent
    assert http.calls[2][1] == new


async def test_refresh_refused_is_auth_error():
    http = Http([{"code": 108}, {"code": 108}])
    client = AqaraClient(http, SESSION)
    with pytest.raises(AqaraAuthError):
        await client.view_heartbeat("lumi1.x")
