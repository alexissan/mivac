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

        self._pass_token: str | None = None

        self.qr_png: bytes | None = None
        self.login_url: str | None = None
        self._lp_url: str | None = None
        self.timeout: int = 300

    # -- persistence -----------------------------------------------------

    def dump(self) -> dict:
        return {
            "user_id": self.user_id,
            "ssecurity": self._ssecurity,
            "service_token": self._service_token,
            "pass_token": self._pass_token,
            "agent": self._agent,
            "device_id": self._device_id,
        }

    @classmethod
    def restore(cls, saved: dict) -> Cloud:
        c = cls()
        c.user_id = saved.get("user_id")
        c._ssecurity = saved.get("ssecurity")
        c._service_token = saved.get("service_token")
        c._pass_token = saved.get("pass_token")
        c._agent = saved.get("agent") or c._agent
        c._device_id = saved.get("device_id") or c._device_id
        return c

    def refresh(self) -> bool:
        """Re-authenticate silently using the long-lived passToken.

        serviceToken expires; passToken does not (until the password changes
        or the session is revoked). This is what keeps you from re-scanning a
        QR code every time.
        """
        if not (self._pass_token and self.user_id):
            return False
        try:
            r = self._s.get(
                "https://account.xiaomi.com/pass/serviceLogin",
                params={"sid": "xiaomiio", "_json": "true"},
                cookies={"userId": str(self.user_id), "passToken": self._pass_token},
                headers={"User-Agent": self._agent},
                timeout=20,
            )
            data = _to_json(r.text)
            if not data.get("location") or not data.get("ssecurity"):
                return False
            self._ssecurity = data["ssecurity"]
            located = self._s.get(
                data["location"],
                headers={"content-type": "application/x-www-form-urlencoded"},
                timeout=20,
            )
            token = located.cookies.get("serviceToken")
            if not token:
                return False
            self._service_token = token
            return True
        except (requests.RequestException, json.JSONDecodeError, KeyError):
            return False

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
        self._pass_token = data.get("passToken")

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
    def _rc4(key: str, raw: bytes) -> bytes:
        """RC4 with Xiaomi's 1024-byte keystream discard. Symmetric."""
        cipher = ARC4.new(base64.b64decode(key))
        cipher.encrypt(bytes(1024))
        return cipher.encrypt(raw)

    @classmethod
    def _seal(cls, key: str, text: str) -> str:
        """Plaintext -> base64(rc4)."""
        return base64.b64encode(cls._rc4(key, text.encode())).decode()

    @classmethod
    def _unseal(cls, key: str, text: str) -> bytes:
        """base64(rc4) -> plaintext. The base64 decode is not optional; without
        it RC4 chews on ASCII and yields garbage."""
        return cls._rc4(key, base64.b64decode(text))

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
            fields[k] = self._seal(signed, v)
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
        try:
            return json.loads(self._unseal(signed, r.text))
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return None

    # -- MIoT over the cloud ---------------------------------------------
    #
    # Same siid/piid/aiid addressing as the local protocol, so everything
    # resolved from the spec works identically here.

    def _miot(self, server: str, path: str, params: list[dict] | dict):
        # Shape matters and is not uniform: prop/get and prop/set take a LIST
        # of targets, but action takes a SINGLE OBJECT. Sending a list to
        # /miotspec/action fails with "data type not valid".
        body = json.dumps({"params": params})
        result = self._post(server, path, body)

        if result is None or result.get("code") not in (0, None):
            # Most often an expired serviceToken. Refresh once, then retry.
            if self.refresh():
                result = self._post(server, path, body)
        if result is None:
            raise MivacError("Xiaomi cloud did not answer. Try `mivac login` again.")
        if result.get("code") not in (0, None):
            raise MivacError(
                f"Xiaomi cloud rejected the request: {result.get('message') or result}"
            )
        return result.get("result") or []

    def props(
        self, server: str, did: str, items: list[tuple[int, int]]
    ) -> dict[tuple[int, int], object]:
        params = [{"did": did, "siid": s, "piid": p} for s, p in items]
        out: dict[tuple[int, int], object] = {}
        for entry in self._miot(server, "/miotspec/prop/get", params):
            if entry.get("code") == 0:
                out[(entry["siid"], entry["piid"])] = entry.get("value")
        return out

    def set_prop(self, server: str, did: str, siid: int, piid: int, value):
        return self._miot(
            server,
            "/miotspec/prop/set",
            [{"did": did, "siid": siid, "piid": piid, "value": value}],
        )

    def action(self, server: str, did: str, siid: int, aiid: int) -> object:
        return self._miot(
            server, "/miotspec/action", {"did": did, "siid": siid, "aiid": aiid, "in": []}
        )

    def alive(self) -> bool:
        """Cheap check that the stored session still works."""
        if self._service_token and self.user_id:
            return True
        return self.refresh()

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
