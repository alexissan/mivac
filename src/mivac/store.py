"""Where devices and tokens live.

Device metadata (did, model, last known IP) is not secret and lives in a JSON
config file. The 32-char device token *is* secret and lives in the OS keyring —
Keychain on macOS, Secret Service on Linux, Credential Locker on Windows.

The token is never written to disk, never placed in argv (where ``ps`` would
show it), and never logged.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

import keyring

from .errors import NotAuthenticated

SERVICE = "mivac"


def config_dir() -> Path:
    if override := os.environ.get("MIVAC_CONFIG_DIR"):
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "mivac"


def cache_dir() -> Path:
    if override := os.environ.get("MIVAC_CACHE_DIR"):
        return Path(override)
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "mivac"


@dataclass
class Device:
    did: str
    name: str
    model: str
    ip: str | None = None
    server: str = "de"

    @property
    def label(self) -> str:
        return f"{self.name} ({self.model})"


class Store:
    """Reads and writes the device list; brokers tokens to the keyring."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "config.json")

    # -- devices ---------------------------------------------------------

    def _raw(self) -> dict:
        if not self.path.exists():
            return {"devices": [], "default_did": None}
        return json.loads(self.path.read_text())

    def devices(self) -> list[Device]:
        return [Device(**d) for d in self._raw().get("devices", [])]

    def get(self, did: str | None = None) -> Device:
        """Return the named device, or the default, or the only one."""
        devices = self.devices()
        if not devices:
            raise NotAuthenticated("No robot configured yet. Run: mivac login")

        if did:
            for d in devices:
                if d.did == did:
                    return d
            known = ", ".join(x.did for x in devices)
            raise NotAuthenticated(f"No device with did {did}. Known: {known}")

        default = self._raw().get("default_did")
        if default:
            for d in devices:
                if d.did == default:
                    return d
        if len(devices) == 1:
            return devices[0]
        names = ", ".join(f"{d.did} ({d.name})" for d in devices)
        raise NotAuthenticated(f"Several robots configured; pass --device. {names}")

    def save(self, devices: list[Device], default_did: str | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "devices": [asdict(d) for d in devices],
            "default_did": default_did or (devices[0].did if devices else None),
        }
        self.path.write_text(json.dumps(payload, indent=2) + "\n")
        self.path.chmod(0o600)

    def remember_ip(self, did: str, ip: str) -> None:
        """Persist a rediscovered address so the next run starts warm."""
        devices = self.devices()
        for d in devices:
            if d.did == did:
                if d.ip == ip:
                    return
                d.ip = ip
        self.save(devices, self._raw().get("default_did"))

    # -- secrets ---------------------------------------------------------

    @staticmethod
    def put_token(did: str, token: str) -> None:
        if len(token) != 32:
            raise ValueError(f"token should be 32 hex chars, got {len(token)}")
        keyring.set_password(SERVICE, did, token)

    @staticmethod
    def token(did: str) -> str:
        secret = keyring.get_password(SERVICE, did)
        if not secret:
            raise NotAuthenticated(
                f"No token in the keyring for {did}. Run: mivac login"
            )
        return secret

    @staticmethod
    def forget_token(did: str) -> None:
        try:
            keyring.delete_password(SERVICE, did)
        except keyring.errors.PasswordDeleteError:
            pass

    # -- cloud session ---------------------------------------------------
    #
    # Kept so the robot stays reachable when you are not on its network.
    # The passToken allows a silent re-login when the shorter-lived
    # serviceToken expires, so you only scan a QR code once.

    CLOUD_KEY = "__cloud__"

    @classmethod
    def put_cloud(cls, session: dict) -> None:
        keyring.set_password(SERVICE, cls.CLOUD_KEY, json.dumps(session))

    @classmethod
    def cloud(cls) -> dict | None:
        blob = keyring.get_password(SERVICE, cls.CLOUD_KEY)
        if not blob:
            return None
        try:
            return json.loads(blob)
        except json.JSONDecodeError:
            return None

    @classmethod
    def forget_cloud(cls) -> None:
        try:
            keyring.delete_password(SERVICE, cls.CLOUD_KEY)
        except keyring.errors.PasswordDeleteError:
            pass
