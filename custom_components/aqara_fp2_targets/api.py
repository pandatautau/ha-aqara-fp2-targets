"""Async client for the private Aqara app API, as far as the FP2 targets need it.

The protocol (signing, sign-in, token refresh, push socket, view subscription
and the 4.22.85 heartbeat) was worked out and documented by
sfortis/fp2-companion (docs/PROTOCOL.md, MIT licence). This module follows
that description; the request shapes are the same as in its aqara_cloud.py,
rewritten for asyncio and aiohttp.

Rules kept from that project:
1. A refresh revokes the old token at once, so the new session is saved
   before any other request is sent.
2. Code 108 (token expired) gets one refresh and one retry, never a loop.
3. One PhoneId per session, reused at every sign-in.

Nothing here logs a token, a user id, a password or the app key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import uuid
from urllib.parse import urlencode
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .const import GRID_COLUMNS, GRID_ROWS, TARGET_PERSON, UNITS_PER_BLOCK
from .regions import identity_for, region_for

TIMEOUT = aiohttp.ClientTimeout(total=20)

CODE_OK = 0
CODE_INVALID_SIGN = 106
CODE_TOKEN_EXPIRED = 108
CODE_ACCOUNT_UNKNOWN = 810

REFRESH_MARGIN_SECONDS = 3 * 86400

RID_POSITIONS = "4.22.700"
RID_VIEW_HEARTBEAT = "4.22.85"
VIEW_HEARTBEAT_SECONDS = 60
VIEW_ID = "control"
VIEW_VERSION = "1.8"
PUSH_SOCKET_PATH = "push/ws/aqarahome"

STATIC_HEADERS = {
    "User-Agent": "okhttp/4.12.0",
    "Lang": "en",
    "App-Version": "6.4.3",
    "Phone-Model": "Pixel 8##Mobile",
    "Sys-Type": "1",
    "Sys-Version": "15",
    "ClientId": "",
}

# Aqara's public 1024-bit key for the password hash at sign-in.
LOGIN_PUBKEY_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCG46slB57013JJs4Vvj5cVyMpR\n"
    "9b+B2F+YJU6qhBEYbiEmIdWpFPpOuBikDs2FcPS19MiWq1IrmxJtkICGurqImRUt\n"
    "4lP688IWlEmqHfSxSRf2+aH0cH8VWZ2OaZn5DWSIHIPBF2kxM71q8stmoYiV0oZs\n"
    "rZzBHsMuBwA4LQdxBwIDAQAB\n"
    "-----END PUBLIC KEY-----\n"
)


class AqaraError(Exception):
    """The server answered with a code other than 0, or not at all."""

    def __init__(self, endpoint: str, code: int | None, message: str) -> None:
        super().__init__(f"{endpoint}: code={code} {message}")
        self.endpoint = endpoint
        self.code = code
        self.message = message


class AqaraAuthError(AqaraError):
    """The session is gone. A new sign-in (reauth) is needed."""


# ------------------------------------------------------------------ helpers
def did_from_serial(serial: str | None) -> str:
    """`54EF44A1B2C3` (HomeKit serial) -> `lumi1.54ef44a1b2c3` (cloud id)."""
    text = str(serial or "").strip().lower()
    if len(text) != 12 or any(c not in "0123456789abcdef" for c in text):
        raise ValueError(f"not an FP2 serial: {serial!r}")
    return f"lumi1.{text}"


def sign(appid: str, appkey: str, nonce: str, time_ms: str,
         token: str | None, payload: str) -> str:
    """MD5 over Appid, Nonce, Time, Token (not at sign-in), payload, key."""
    parts = [f"Appid={appid}", f"Nonce={nonce}", f"Time={time_ms}"]
    if token is not None:
        parts.append(f"Token={token}")
    parts += [payload, appkey]
    return hashlib.md5("&".join(parts).encode()).hexdigest()


def jwt_exp(token: str | None) -> float | None:
    """Expiry of a JWT in epoch seconds, or None."""
    try:
        claims = str(token).split(".")[1]
        claims += "=" * (-len(claims) % 4)
        exp = json.loads(base64.urlsafe_b64decode(claims)).get("exp")
    except (AttributeError, IndexError, ValueError):
        return None
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        return None
    return exp / 1000 if exp > 1e12 else exp


def encrypt_password(password: str) -> str:
    """RSA-PKCS1v1.5 of the password's MD5 hex, base64 (as the app sends it)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_public_key(LOGIN_PUBKEY_PEM.encode())
    digest = hashlib.md5(password.encode()).hexdigest()
    return base64.b64encode(key.encrypt(digest.encode(), padding.PKCS1v15())).decode()


def parse_targets(value: Any) -> list[dict[str, Any]]:
    """The live targets of a 4.22.700 value (JSON text or list of 20 slots).

    A slot is live when its `state` is "1". Each target gets the raw x/y the
    cloud sends, and its place on the 16 x 20 map grid as the Aqara app draws
    it for a wall mount: column = 8 - x / 50, row = y / 50.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if isinstance(value, dict):
        value = value.get("targets") or value.get("data") or [value]
    if not isinstance(value, list):
        return []
    out = []
    for slot in value:
        if not isinstance(slot, dict) or str(slot.get("state")) != "1":
            continue
        try:
            x, y = float(slot.get("x")), float(slot.get("y"))
        except (TypeError, ValueError):
            continue
        try:
            kind = int(slot.get("targetType", TARGET_PERSON))
        except (TypeError, ValueError):
            kind = TARGET_PERSON
        zone = slot.get("rangeId")
        out.append({
            "id": slot.get("id"),
            "type": "person" if kind == TARGET_PERSON else "interference",
            "x": x,
            "y": y,
            "zone": zone if isinstance(zone, int) and not isinstance(zone, bool) else None,
            "col": round(GRID_COLUMNS / 2 - x / UNITS_PER_BLOCK, 2),
            "row": round(y / UNITS_PER_BLOCK, 2),
        })
    out.sort(key=lambda t: (t["type"] != "person", str(t["id"])))
    return out


ZONE_TYPES = {0: "detection", 1: "interference", 2: "entrance", 3: "edge"}


def parse_zones(items: Any) -> list[dict[str, Any]]:
    """Zones for the map: id, name, type and blocks as [col, row] pairs.

    Block ids run 1..320 row by row on the 16 x 20 grid:
    id = row * 16 + col + 1. The edge zone holds the blocks OUTSIDE the room.
    """
    out = []
    for z in items if isinstance(items, list) else []:
        if not isinstance(z, dict):
            continue
        blocks = []
        for b in z.get("blockList") or []:
            try:
                b = int(b)
            except (TypeError, ValueError):
                continue
            if 1 <= b <= GRID_COLUMNS * GRID_ROWS:
                blocks.append([(b - 1) % GRID_COLUMNS, (b - 1) // GRID_COLUMNS])
        rid = z.get("rangeId")
        out.append({"id": rid if isinstance(rid, int) else None,
                    "name": str(z.get("name") or ""),
                    "type": ZONE_TYPES.get(z.get("regionType"), str(z.get("regionType"))),
                    "blocks": sorted(blocks, key=lambda c: (c[1], c[0]))})
    out.sort(key=lambda z: (z["type"] != "detection", z["id"] if z["id"] is not None else 999))
    return out


def positions_from(message: Any):
    """Every (did, timestamp, targets) one socket message carries."""
    items = message if isinstance(message, list) else [message]
    for item in items:
        result = item.get("result") if isinstance(item, dict) else None
        if not isinstance(result, dict) or result.get("attr") != RID_POSITIONS:
            continue
        yield result.get("subjectId"), result.get("timeStamp"), parse_targets(result.get("value"))


# ------------------------------------------------------------------ client
SaveSession = Callable[[dict[str, Any]], Awaitable[None] | None]


class AqaraClient:
    """One signed-in Aqara account.

    `session` is the dict a sign-in returns (it lives in the config entry).
    `save` is called with the new session after a token refresh, before any
    other request is sent.
    """

    def __init__(self, http: aiohttp.ClientSession, session: dict[str, Any],
                 save: SaveSession | None = None, clock=time.time) -> None:
        self._http = http
        self.session = dict(session)
        self._save = save
        self._clock = clock

    # ---- sign-in (no session yet) ----
    @classmethod
    async def sign_in(cls, http: aiohttp.ClientSession, account: str, password: str,
                      country: str, previous: dict[str, Any] | None = None,
                      clock=time.time) -> dict[str, Any]:
        """Sign in and return the new session dict. The password is used for
        this one request (as an RSA-encrypted MD5) and is not kept."""
        previous = previous or {}
        code, area, host = region_for(country)
        phone_id = previous.get("phone_id") or str(uuid.uuid4()).upper()
        headers = dict(STATIC_HEADERS)
        headers.update({"Cuty": code, "Area": area})
        body = json.dumps({"account": account.strip(), "encryptType": 2,
                           "password": encrypt_password(password)})
        pair = identity_for(area)
        if pair is None:
            raise AqaraError("user/login", None, f"no app identity for region {area}")
        session = {"phone_id": phone_id, "headers": headers, "country": code,
                   "area": area, "host": host, "appid": pair[0], "appkey": pair[1]}
        client = cls(http, session, clock=clock)
        result = await client._send("POST", "user/login", body, token=None)
        if not isinstance(result, dict) or not result.get("token") or not result.get("userId"):
            raise AqaraAuthError("user/login", CODE_OK, "the answer carried no session")
        session.update({"user_id": result["userId"], "token": result["token"],
                        "account": account.strip()})
        return session

    # ---- token ----
    def needs_refresh(self, margin: float = REFRESH_MARGIN_SECONDS) -> bool:
        exp = jwt_exp(self.session.get("token"))
        return exp is not None and exp - self._clock() < margin

    async def refresh_token(self) -> None:
        try:
            result = await self._send("POST", "user/refresh-token", "{}")
        except AqaraError as exc:
            if exc.code == CODE_TOKEN_EXPIRED:
                raise AqaraAuthError(exc.endpoint, exc.code, exc.message) from None
            raise
        token = result.get("token") if isinstance(result, dict) else None
        if not isinstance(token, str) or token.count(".") != 2:
            raise AqaraAuthError("user/refresh-token", CODE_OK, "the answer carried no token")
        self.session["token"] = token
        if self._save is not None:
            res = self._save(dict(self.session))
            if res is not None:
                await res

    async def ensure_fresh(self) -> None:
        if self.needs_refresh():
            await self.refresh_token()

    # ---- calls ----
    async def query(self, did: str, rids: list[str]) -> dict[str, Any]:
        body = json.dumps({"data": [{"options": list(rids), "subjectId": did}]})
        result = await self._call("POST", "res/query/by/resourceId", body)
        return {i.get("resourceId"): i.get("value") for i in result or []
                if isinstance(i, dict) and i.get("subjectId") == did}

    async def list_zones(self, did: str) -> list[dict[str, Any]]:
        """The FP2's zones as the Aqara app shows them (raw items)."""
        result = await self._call("GET", "devex/radar/range/list", urlencode({"deviceId": did}))
        if not isinstance(result, list):
            raise AqaraError("devex/radar/range/list", CODE_OK, "expected a list")
        return result

    async def view_heartbeat(self, did: str) -> None:
        """Tell the FP2 its map is watched. Without it the FP2 sends no positions."""
        await self._call("POST", "res/write",
                         json.dumps({"subjectId": did, "data": {RID_VIEW_HEARTBEAT: 1}}))

    async def view_subscribe(self, did: str, client_id: str) -> None:
        await self._view("app/view/subscribe", did, client_id)

    async def view_unsubscribe(self, did: str, client_id: str) -> None:
        await self._view("app/view/unsubscribe", did, client_id)

    def push_socket(self) -> tuple[str, dict[str, str]]:
        """URL and signed headers of the push socket (signed over an empty
        payload, no UserId; CN leaves the empty payload part out)."""
        headers = self._headers(self.session["token"], "")
        if self.session.get("area") == "CN":
            appid, appkey = self.session["appid"], self.session["appkey"]
            headers["Sign"] = hashlib.md5(
                f"Appid={appid}&Nonce={headers['Nonce']}&Time={headers['Time']}"
                f"&Token={self.session['token']}&{appkey}".encode()).hexdigest()
        headers.pop("UserId", None)
        headers.pop("Content-Type", None)
        return self._base().replace("https://", "wss://", 1) + PUSH_SOCKET_PATH, headers

    async def _view(self, endpoint: str, did: str, client_id: str) -> None:
        body = json.dumps({"subjectId": did, "viewId": VIEW_ID, "version": VIEW_VERSION})
        await self._call("POST", endpoint, body, {"Clientid": str(client_id)})

    async def _call(self, method: str, endpoint: str, payload: str,
                    extra: dict[str, str] | None = None) -> Any:
        try:
            return await self._send(method, endpoint, payload, extra=extra)
        except AqaraError as exc:
            if exc.code != CODE_TOKEN_EXPIRED:
                raise
        await self.refresh_token()
        try:
            return await self._send(method, endpoint, payload, extra=extra)
        except AqaraError as exc:
            if exc.code == CODE_TOKEN_EXPIRED:
                raise AqaraAuthError(endpoint, exc.code, exc.message) from None
            raise

    def _base(self) -> str:
        return f"{self.session['host']}/app/v1.0/lumi/"

    def _headers(self, token: str | None, payload: str) -> dict[str, str]:
        nonce = uuid.uuid4().hex.upper() if token is None else secrets.token_hex(16)
        now_ms = str(int(self._clock() * 1000))
        appid, appkey = self.session["appid"], self.session["appkey"]
        headers = dict(STATIC_HEADERS)
        headers.update(self.session.get("headers") or {})
        headers.update({
            "PhoneId": self.session.get("phone_id", ""),
            "Appid": appid,
            "Nonce": nonce,
            "Time": now_ms,
            "Sign": sign(appid, appkey, nonce, now_ms, token, payload),
            "Content-Type": "application/json; charset=utf-8",
        })
        if token is not None:
            headers["Token"] = token
            headers["UserId"] = self.session["user_id"]
        return headers

    async def _send(self, method: str, endpoint: str, payload: str, token: Any = ...,
                    extra: dict[str, str] | None = None) -> Any:
        if token is ...:
            token = self.session.get("token")
            if not token:
                raise AqaraAuthError(endpoint, None, "no session")
        headers = self._headers(token, payload)
        headers.update(extra or {})
        url = self._base() + endpoint
        data = None
        if method == "GET":
            url = f"{url}?{payload}"
        else:
            data = payload.encode()
        try:
            resp = await self._http.request(method, url, headers=headers, data=data,
                                            timeout=TIMEOUT, allow_redirects=False)
            try:
                status = resp.status
                raw = await resp.read()
            finally:
                resp.release()
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise AqaraError(endpoint, None, f"transport: {type(exc).__name__}") from None
        try:
            answer = json.loads(raw)
        except (TypeError, ValueError):
            raise AqaraError(endpoint, None, f"http {status}, not JSON") from None
        if not isinstance(answer, dict):
            raise AqaraError(endpoint, None, f"http {status}, unexpected body")
        code = answer.get("code")
        if code != CODE_OK:
            raise AqaraError(endpoint, code, str(answer.get("message") or ""))
        return answer.get("result")
