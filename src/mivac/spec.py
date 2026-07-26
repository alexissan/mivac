"""MIoT-Spec-V2 lookup and semantic resolution.

Xiaomi publishes a machine-readable spec for every device. Crucially, the
*names* in those specs are standardised while the *numbers* are not:

    action                  S20+ b108gl   H40 ov51gl   S20 d106gl
    start-sweep             2/1           2/1          2/1
    pause-sweeping          2/6           2/7          absent
    continue-sweep          6/1           2/8          absent
    stop-and-gocharge       6/15          2/3          absent

So an action must always be resolved by its type name. Hardcoding ``6/15`` as
"dock" would send an H40 somewhere else entirely.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from .errors import MivacError
from .store import cache_dir

INSTANCES_URL = "http://miot-spec.org/miot-spec-v2/instances?status=all"
INSTANCE_URL = "http://miot-spec.org/miot-spec-v2/instance?type={urn}"
REGISTRY_TTL = 7 * 24 * 3600  # models appear rarely; a week is plenty


def _name(type_urn: str) -> str:
    """``urn:miot-spec-v2:action:start-sweep:00002806:xiaomi-b108gl:1`` -> ``start-sweep``."""
    parts = type_urn.split(":")
    return parts[3] if len(parts) > 3 else type_urn


@dataclass(frozen=True)
class Action:
    service: str
    name: str
    siid: int
    aiid: int

    def __str__(self) -> str:
        return f"{self.name} ({self.siid}/{self.aiid})"


@dataclass(frozen=True)
class Property:
    service: str
    name: str
    siid: int
    piid: int
    access: tuple[str, ...]
    values: dict[int, str] | None = None

    @property
    def writable(self) -> bool:
        return "write" in self.access

    def label(self, raw):
        if self.values and isinstance(raw, int):
            return self.values.get(raw, raw)
        return raw


class Spec:
    """A parsed device spec, queryable by semantic name."""

    def __init__(self, model: str, raw: dict) -> None:
        self.model = model
        self.raw = raw
        self.actions: list[Action] = []
        self.properties: list[Property] = []

        for service in raw.get("services", []):
            sname = _name(service["type"])
            for a in service.get("actions", []) or []:
                self.actions.append(
                    Action(sname, _name(a["type"]), service["iid"], a["iid"])
                )
            for p in service.get("properties", []) or []:
                values = None
                if p.get("value-list"):
                    values = {v["value"]: v["description"] for v in p["value-list"]}
                self.properties.append(
                    Property(
                        service=sname,
                        name=_name(p["type"]),
                        siid=service["iid"],
                        piid=p["iid"],
                        access=tuple(p.get("access", [])),
                        values=values,
                    )
                )

    def action(self, *names: str) -> Action | None:
        """First action matching any of ``names``, in the order given."""
        for wanted in names:
            for a in self.actions:
                if a.name == wanted:
                    return a
        return None

    def property(self, *names: str, service: str | None = None) -> Property | None:
        for wanted in names:
            for p in self.properties:
                if p.name == wanted and (service is None or p.service == service):
                    return p
        return None


# -- fetching ------------------------------------------------------------


def _cached(path: Path, ttl: float | None, fetch):
    if path.exists() and (ttl is None or time.time() - path.stat().st_mtime < ttl):
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError:
            pass  # corrupt cache is not worth dying over
    data = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def _get(url: str, timeout: int = 30) -> dict:
    try:
        r = requests.get(url, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        raise MivacError(f"Could not reach the MIoT spec registry: {e}") from e


def urn_for(model: str) -> str:
    registry = _cached(
        cache_dir() / "instances.json",
        REGISTRY_TTL,
        lambda: _get(INSTANCES_URL, timeout=60),
    )
    for instance in registry.get("instances", []):
        if instance.get("model") == model:
            return instance["type"]
    raise MivacError(
        f"Model {model!r} is not in the MIoT spec registry. "
        "If your robot works in the Xiaomi Home app, please open an issue."
    )


def load(model: str, refresh: bool = False) -> Spec:
    """Fetch (and cache indefinitely — specs are versioned, not mutated)."""
    path = cache_dir() / f"spec-{model}.json"
    if refresh:
        path.unlink(missing_ok=True)
    urn = urn_for(model)
    raw = _cached(path, None, lambda: _get(INSTANCE_URL.format(urn=urn)))
    return Spec(model, raw)
