"""The robot itself: read state, run a verb, prove the verb actually landed."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import discovery, spec as spec_mod, verbs
from .errors import Ignored, NotAuthenticated, Refused, Unreachable, Unsupported
from .spec import Spec
from .store import Device, Store
from .verbs import State, classify

# Which states count as "the command landed", per verb.
EXPECTED: dict[str, tuple[State, ...]] = {
    "start": (State.RUNNING,),
    "pause": (State.PAUSED,),
    "resume": (State.RUNNING,),
    "stop": (State.IDLE, State.PAUSED, State.DOCKED),
    "dock": (State.RETURNING, State.DOCKED),
    "find": (),  # beeps; no state change to wait for
}

# Verbs that are already satisfied when the robot is in one of these states.
NOOP_WHEN: dict[str, tuple[State, ...]] = {
    "start": (State.RUNNING,),
    "dock": (State.DOCKED,),
    "pause": (State.PAUSED,),
}

# Verbs that only make sense from certain states.
REQUIRES: dict[str, tuple[State, ...]] = {
    "pause": (State.RUNNING,),
    "resume": (State.PAUSED,),
}

# Only verbs that *begin* work are blocked by a fault. Sending a faulted robot
# home, stopping it, or making it beep are recovery actions — refusing those is
# exactly backwards, since a fault is when you most need them.
FAULT_BLOCKS = ("start", "resume")


class Transport(Protocol):
    def get(self, items: list[tuple[int, int]]) -> dict[tuple[int, int], Any]: ...
    def set(self, siid: int, piid: int, value: Any) -> Any: ...
    def call(self, siid: int, aiid: int) -> Any: ...


class CloudTransport:
    """Same MIoT addressing, routed through Xiaomi's servers.

    Slower and internet-dependent, but reachable from any network — which is
    the whole point when you are not at home.
    """

    def __init__(self, cloud, server: str, did: str) -> None:
        self._cloud = cloud
        self._server = server
        self.did = did

    def get(self, items: list[tuple[int, int]]) -> dict[tuple[int, int], Any]:
        return self._cloud.props(self._server, self.did, items)

    def set(self, siid: int, piid: int, value: Any) -> Any:
        return self._cloud.set_prop(self._server, self.did, siid, piid, value)

    def call(self, siid: int, aiid: int) -> Any:
        return self._cloud.action(self._server, self.did, siid, aiid)


class MiioTransport:
    """Local miIO over UDP, via python-miio's crypto."""

    def __init__(self, ip: str, token: str, did: str) -> None:
        from miio import MiotDevice

        self.did = did
        self._dev = MiotDevice(ip, token)

    def get(self, items: list[tuple[int, int]]) -> dict[tuple[int, int], Any]:
        params = [{"did": self.did, "siid": s, "piid": p} for s, p in items]
        out: dict[tuple[int, int], Any] = {}
        for entry in self._dev.send("get_properties", params) or []:
            if entry.get("code") == 0:
                out[(entry["siid"], entry["piid"])] = entry.get("value")
        return out

    def set(self, siid: int, piid: int, value: Any) -> Any:
        return self._dev.set_property_by(siid, piid, value)

    def call(self, siid: int, aiid: int) -> Any:
        return self._dev.call_action_by(siid, aiid)


@dataclass
class Status:
    state: State
    readings: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def fault(self) -> int:
        return int(self.raw.get("fault") or 0)

    @property
    def battery(self) -> int | None:
        value = self.raw.get("battery")
        return int(value) if value is not None else None

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state.value, **self.readings}


class Robot:
    def __init__(
        self, device: Device, spec: Spec, transport: Transport, via: str = "local"
    ) -> None:
        self.device = device
        self.spec = spec
        self.t = transport
        self.via = via

    @classmethod
    def connect(
        cls,
        device: Device,
        store: Store,
        prefer: str = "auto",
        refresh_spec: bool = False,
    ) -> Robot:
        """Local first, cloud as fallback.

        Local is ~30ms and works without internet, so it always wins when the
        robot is on this network. When it isn't — you are out of the house, or
        on another Wi-Fi — the cloud reaches it anyway.
        """
        model_spec = spec_mod.load(device.model, refresh=refresh_spec)

        local_problem: Exception | None = None
        if prefer in ("auto", "local"):
            try:
                return cls(device, model_spec, cls._local(device, store), "local")
            except (Unreachable, NotAuthenticated) as e:
                local_problem = e
                if prefer == "local":
                    raise

        try:
            return cls(device, model_spec, cls._cloud(device, store), "cloud")
        except NotAuthenticated:
            if isinstance(local_problem, Unreachable) and prefer == "auto":
                # Both roads are shut, but only one of them has a fix the user
                # can act on, so this stays exit 3: re-authenticating is what
                # unblocks it, not chasing the network.
                raise NotAuthenticated(
                    f"{device.label} is not on this network, and there is no usable "
                    "cloud session to fall back on. Run `mivac login` to enable "
                    "remote control."
                ) from local_problem
            raise

    @staticmethod
    def _local(device: Device, store: Store) -> Transport:
        token = store.token(device.did)
        ip = device.ip
        if not ip or discovery.ping(ip) is None:
            found = discovery.locate(device.did)
            if not found:
                raise Unreachable(
                    f"{device.label} did not answer on this network. "
                    "Is it powered on and on this Wi-Fi? Try: mivac discover"
                )
            if found != ip:
                store.remember_ip(device.did, found)
            ip = found
        return MiioTransport(ip, token, device.did)

    @staticmethod
    def _cloud(device: Device, store: Store) -> Transport:
        from .cloud import Cloud

        saved = store.cloud()
        if not saved:
            raise NotAuthenticated(
                "No cloud session stored. Run `mivac login` to enable remote control."
            )
        cloud = Cloud.restore(saved)
        if not cloud.alive():
            raise NotAuthenticated(
                "Cloud session expired and could not be renewed. Run: mivac login"
            )
        store.put_cloud(cloud.dump())  # keep the refreshed serviceToken
        return CloudTransport(cloud, device.server, device.did)

    # -- reading ---------------------------------------------------------

    def read(self) -> Status:
        wanted = {
            name: prop
            for name in verbs.READINGS
            if (prop := verbs.resolve_reading(self.spec, name))
        }
        addrs = [(p.siid, p.piid) for p in wanted.values()]

        try:
            values = self.t.get(addrs)
        except Exception as e:  # noqa: BLE001 - transport failures are all fatal here
            raise Unreachable(f"Could not read from {self.device.label}: {e}") from e

        raw: dict[str, Any] = {}
        readings: dict[str, Any] = {}
        for name, prop in wanted.items():
            value = values.get((prop.siid, prop.piid))
            raw[name] = value
            readings[name] = prop.label(value)

        status_prop = wanted.get("status")
        description = status_prop.label(raw.get("status")) if status_prop else None
        return Status(classify(description), readings, raw)

    # -- acting ----------------------------------------------------------

    def supports(self, verb: str) -> bool:
        return verbs.resolve_action(self.spec, verb) is not None

    def do(self, verb: str, wait: float = 30.0, force: bool = False) -> Status:
        action = verbs.resolve_action(self.spec, verb)
        if action is None:
            raise Unsupported(
                f"{self.device.label} has no '{verb}' action in its MIoT spec. "
                f"Supported here: {', '.join(v for v in verbs.ACTIONS if self.supports(v))}"
            )

        before = self.read()

        if before.fault and verb in FAULT_BLOCKS and not force:
            # Faults can be transient — a robot relocating itself on the map
            # will flash one and clear it a second later. Confirm before
            # refusing, or scheduled runs fail at random.
            time.sleep(2)
            before = self.read()
            if before.fault:
                raise Refused(
                    f"Robot reports fault {before.fault}; refusing to {verb}. "
                    "Clear it in the Xiaomi Home app, or pass --force. "
                    "Recovery commands (stop, dock, find) still work."
                )

        if before.state in NOOP_WHEN.get(verb, ()):
            return before
        required = REQUIRES.get(verb)
        if required and before.state not in required and not force:
            want = " or ".join(s.value for s in required)
            raise Refused(f"Cannot {verb} while {before.state.value}; needs to be {want}.")

        self.t.call(action.siid, action.aiid)

        expected = EXPECTED.get(verb, ())
        if not expected:
            return self.read()
        return self._await(expected, before.state, verb, wait)

    def _await(
        self, expected: tuple[State, ...], was: State, verb: str, wait: float
    ) -> Status:
        """Poll until the robot really moves.

        Xiaomi returns code 0 for actions the robot silently drops, so the
        acknowledgement means nothing. The transition is the only proof.
        """
        deadline = time.time() + wait
        latest: Status | None = None
        while time.time() < deadline:
            time.sleep(2)
            latest = self.read()
            if latest.state in expected:
                return latest
        want = " or ".join(s.value for s in expected)
        still = latest.state.value if latest else was.value
        raise Ignored(
            f"Sent {verb}, but the robot is still {still} after {wait:.0f}s "
            f"(wanted {want}). The command was accepted and ignored."
        )

    # -- settings --------------------------------------------------------

    def set(self, reading: str, value: int) -> Any:
        prop = verbs.resolve_reading(self.spec, reading)
        if prop is None:
            raise Unsupported(f"{self.device.label} has no '{reading}' property.")
        if not prop.writable:
            raise Unsupported(f"'{reading}' is read-only on {self.device.label}.")
        return self.t.set(prop.siid, prop.piid, value)

    def options(self, reading: str) -> dict[int, str]:
        prop = verbs.resolve_reading(self.spec, reading)
        return dict(prop.values) if prop and prop.values else {}
