"""Pure helpers: signing, ids, target parsing."""

import hashlib
import json

from custom_components.aqara_fp2_targets.api import (did_from_serial, encrypt_password,
                                                     parse_targets, positions_from, sign)


async def test_sign_matches_protocol():
    # docs/PROTOCOL.md of sfortis/fp2-companion: MD5 hex of the parts joined with &
    expected = hashlib.md5(b"Appid=A&Nonce=n&Time=1&Token=T&{}&K").hexdigest()
    assert sign("A", "K", "n", "1", "T", "{}") == expected
    # at sign-in there is no token part at all
    expected = hashlib.md5(b"Appid=A&Nonce=N&Time=1&{\"a\":1}&K").hexdigest()
    assert sign("A", "K", "N", "1", None, '{"a":1}') == expected


async def test_did_from_serial():
    assert did_from_serial("54EF44A7E5F2") == "lumi1.54ef44a7e5f2"


async def test_encrypted_password_is_one_rsa_block():
    import base64
    assert len(base64.b64decode(encrypt_password("secret"))) == 128


SLOTS = [{"id": 3, "x": 100, "y": 250, "rangeId": 2, "targetType": 0, "state": "1"},
         {"id": 1, "x": -50, "y": 400, "rangeId": 1, "targetType": 0, "state": "1"},
         {"id": 9, "x": 0, "y": 100, "rangeId": 101, "targetType": 1, "state": "1"}] + \
        [{"id": 0, "x": 0, "y": 0, "rangeId": 0, "targetType": 0, "state": "0"}] * 17


async def test_parse_targets():
    out = parse_targets(json.dumps(SLOTS))
    assert [t["id"] for t in out] == [1, 3, 9]          # people first, by id
    assert out[0] == {"id": 1, "type": "person", "x": -50.0, "y": 400.0, "zone": 1,
                      "col": 9.0, "row": 8.0}
    assert out[2]["type"] == "interference"
    assert parse_targets("not json") == []
    assert parse_targets(None) == []


async def test_positions_from_push():
    push = [{"result": {"attr": "4.22.700", "subjectId": "lumi1.x", "timeStamp": 5,
                        "value": json.dumps(SLOTS)}}]
    [(did, ts, targets)] = list(positions_from(push))
    assert did == "lumi1.x" and ts == 5 and len(targets) == 3
    assert list(positions_from({"result": {"attr": "1.1.85"}})) == []
