"""Xiaomi cloud: QR login, and the one-time device-token fetch.

This is the *only* part of mivac that talks to Xiaomi's servers, and you run it
once. Afterwards every command goes straight to the robot over your own LAN.

Login is QR-only, on purpose. Xiaomi rejects third-party password logins now
(``MiCloudAccessDenied``), and a tool that never asks for a password can never
mishandle one. You scan a code in the Xiaomi Home app; we long-poll until you
approve.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import random
import time
from dataclasses import dataclass

import requests
from Crypto.Cipher import ARC4

from .errors import MivacError

LOGIN_URL = "https://account.xiaomi.com/longPolling/loginUrl"
SERVERS = ("de", "sg", "us", "ru", "i2", "cn", "tw", "in")


def _to_json(text: str) -> dict:
    return json.loads(text.replace("&&&START&&&", ""))


def _agent() -> str:
    suffix = "".join(chr(random.randint(65, 69)) for _ in range(13))
    return (
        "Android-7.1.1-1.0.0-ONEPLUS A3010-136-"
        f"{suffix} APP/xiaomi.smarthome APPV/62830"
    )


def api_base(server: str) -> str:
    prefix = "" if server == "cn" else f"{server}."
    return f"https://{prefix}api.io.mi.com/app"


@dataclass
class CloudDevice:
    did: str
    name: str
    model: str
    token: str
    ip: str | None
    online: bool
    server: str


class Cloud:
    """A logged-in Xiaomi cloud session."""

    def __init__(self) -> None:
        self._s = requests.Session()
        self._agent = _agent()
        self._device_id = "".join(chr(random.randint(97, 122)) for _ in range(6))
        self.user_id: str | None = None
        self._ssecurity: str | None = None
        self._service_token: str | None = None

        self.qr_png: bytes | None = None
        self.login_url: str | None = None
        self._lp_url: str | None = None
        self.timeout: int = 300

    # -- QR login --------------------------------------------------------

    def begin(self) -> bytes:
        """Ask Xiaomi for a login QR. Returns the PNG bytes."""
        params = {
            "_qrsize": "480",
            "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
            "callback": "https://sts.api.io.mi.com/sts",
            "_hasLogo": "false",
            "sid": "xiaomiio",
            "serviceParam": "",
            "_locale": "en_GB",
            "_dc": str(int(time.time() * 1000)),
        }
        r = self._s.get(LOGIN_URL, params=params, timeout=20)
        data = _to_json(r.text) if r.status_code == 200 else {}
        if "qr" not in data:
            raise MivacError("Xiaomi did not return a login QR code.")

        self.login_url = data["loginUrl"]
        self._lp_url = data["lp"]
        self.timeout = int(data.get("timeout", 300))
        self.qr_png = self._s.get(data["qr"], timeout=20).content
        return self.qr_png

    def await_scan(self) -> None:
        """Block until the QR is scanned and approved in the Xiaomi Home app."""
        if not self._lp_url:
            raise MivacError("begin() must be called first.")

        started = time.time()
        response = None
        while time.time() - started < self.timeout:
            try:
                response = self._s.get(self._lp_url, timeout=15)
            except requests.Timeout:
                continue  # long-poll cycling is normal
            except requests.RequestException as e:
                raise MivacError(f"Login polling failed: {e}") from e
            if response.status_code == 200:
                break
        if not response or response.status_code != 200:
            raise MivacError("QR code expired before it was scanned.")

        data = _to_json(response.text)
        self.user_id = data["userId"]
        self._ssecurity = data["ssecurity"]

        location = self._s.get(
            data["location"],
            headers={"content-type": "application/x-www-form-urlencoded"},
            timeout=20,
        )
        if location.status_code != 200 or "serviceToken" not in location.cookies:
            raise MivacError("Could not obtain a Xiaomi service token.")
        self._service_token = location.cookies["serviceToken"]

    # -- signed API ------------------------------------------------------

    @staticmethod
    def _signed_nonce(ssecurity: str, nonce: str) -> str:
        digest = hashlib.sha256(
            base64.b64decode(ssecurity) + base64.b64decode(nonce)
        ).digest()
        return base64.b64encode(digest).decode()

    @staticmethod
    def _nonce() -> str:
        millis = int(time.time() * 1000)
        return base64.b64encode(
            os.urandom(8) + (millis // 60000).to_bytes(4, "big")
        ).decode()

    @staticmethod
    def _rc4(key: str, payload: bytes | str) -> bytes:
        cipher = ARC4.new(base64.b64decode(key))
        cipher.encrypt(bytes(1024))  # Xiaomi discards the first 1024 keystream bytes
        raw = payload.encode() if isinstance(payload, str) else payload
        return cipher.encrypt(raw)

    @classmethod
    def _signature(cls, url: str, signed_nonce: str, params: dict) -> str:
        parts = ["POST", url.split("com")[1].replace("/app/", "/")]
        parts += [f"{k}={v}" for k, v in params.items()]
        parts.append(signed_nonce)
        return base64.b64encode(
            hashlib.sha1("&".join(parts).encode()).digest()
        ).decode()

    def _post(self, server: str, path: str, data: str) -> dict | None:
        if not self._service_token or not self._ssecurity:
            raise MivacError("Not logged in.")

        url = api_base(server) + path
        nonce = self._nonce()
        signed = self._signed_nonce(self._ssecurity, nonce)

        fields: dict = {"data": data}
        fields["rc4_hash__"] = self._signature(url, signed, fields)
        for k, v in list(fields.items()):
            fields[k] = base64.b64encode(self._rc4(signed, v)).decode()
        fields.update(
            {
                "signature": self._signature(url, signed, fields),
                "ssecurity": self._ssecurity,
                "_nonce": nonce,
            }
        )

        r = self._s.post(
            url,
            params=fields,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": self._agent,
                "Content-Type": "application/x-www-form-urlencoded",
                "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
                "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
            },
            cookies={
                "userId": str(self.user_id),
                "yetAnotherServiceToken": self._service_token,
                "serviceToken": self._service_token,
                "locale": "en_GB",
                "channel": "MI_APP_STORE",
            },
            timeout=25,
        )
        if r.status_code != 200:
            return None
        decrypted = self._rc4(self._signed_nonce(self._ssecurity, nonce), r.text)
        try:
            return json.loads(decrypted)
        except json.JSONDecodeError:
            return None

    # -- devices ---------------------------------------------------------

    def vacuums(self, servers: tuple[str, ...] = SERVERS) -> list[CloudDevice]:
        """Every vacuum on the account, across regions.

        Xiaomi partitions accounts by region, so we try each until one answers
        with homes and stop there.
        """
        found: list[CloudDevice] = []
        for server in servers:
            homes = self._post(
                server,
                "/v2/homeroom/gethome",
                '{"fg": true, "fetch_share": true, "fetch_share_dev": true,'
                ' "limit": 300, "app_ver": 7}',
            )
            homelist = ((homes or {}).get("result") or {}).get("homelist") or []
            if not homelist:
                continue

            for home in homelist:
                payload = (
                    f'{{"home_owner": {self.user_id}, "home_id": {home["id"]},'
                    ' "limit": 200, "get_split_device": true,'
                    ' "support_smart_home": true}'
                )
                devices = self._post(server, "/v2/home/home_device_list", payload)
                for d in ((devices or {}).get("result") or {}).get("device_info") or []:
                    if "vacuum" not in str(d.get("model", "")):
                        continue
                    found.append(
                        CloudDevice(
                            did=str(d.get("did")),
                            name=d.get("name") or "Robot",
                            model=d.get("model") or "",
                            token=d.get("token") or "",
                            ip=d.get("localip") or None,
                            online=bool(d.get("isOnline")),
                            server=server,
                        )
                    )
            if found:
                break
        return found
