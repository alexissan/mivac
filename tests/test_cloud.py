"""Cloud crypto. These are pure functions, so they test offline."""
from __future__ import annotations

import base64
import json

import pytest

from mivac.cloud import Cloud, api_base

KEY = base64.b64encode(b"0123456789abcdef").decode()


def test_seal_unseal_round_trips():
    payload = json.dumps({"params": [{"did": "123", "siid": 2, "aiid": 1}]})
    assert Cloud._unseal(KEY, Cloud._seal(KEY, payload)).decode() == payload


def test_unseal_requires_the_base64_decode():
    """The original bug: feeding the raw response text to RC4 without
    base64-decoding it produces garbage that fails to parse as UTF-8/JSON."""
    sealed = Cloud._seal(KEY, '{"code": 0}')
    assert Cloud._unseal(KEY, sealed).decode() == '{"code": 0}'

    # Skipping the decode must NOT accidentally work.
    wrong = Cloud._rc4(KEY, sealed.encode())
    with pytest.raises((UnicodeDecodeError, ValueError)):
        json.loads(wrong)


def test_rc4_is_symmetric():
    data = b"the same call encrypts and decrypts"
    assert Cloud._rc4(KEY, Cloud._rc4(KEY, data)) == data


def test_signed_nonce_is_deterministic():
    ssecurity = base64.b64encode(b"secret-secret-16").decode()
    nonce = base64.b64encode(b"nonce-12").decode()
    first = Cloud._signed_nonce(ssecurity, nonce)
    assert first == Cloud._signed_nonce(ssecurity, nonce)
    assert base64.b64decode(first)  # valid base64


@pytest.mark.parametrize(
    "server,expected",
    [
        ("cn", "https://api.io.mi.com/app"),
        ("de", "https://de.api.io.mi.com/app"),
        ("us", "https://us.api.io.mi.com/app"),
    ],
)
def test_api_base_per_region(server, expected):
    """China has no region prefix; everywhere else does."""
    assert api_base(server) == expected


def test_restore_round_trips_a_session():
    saved = {
        "user_id": "42",
        "ssecurity": "s",
        "service_token": "t",
        "pass_token": "p",
        "agent": "a",
        "device_id": "d",
    }
    assert Cloud.restore(saved).dump() == saved


def test_refresh_without_a_pass_token_fails_cleanly():
    """No passToken means no silent re-login — it must return False, not raise."""
    assert Cloud.restore({"user_id": "42"}).refresh() is False
