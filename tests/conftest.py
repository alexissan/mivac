from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mivac.spec import Spec
from mivac.store import Device

FIXTURES = Path(__file__).parent / "fixtures"

# Real specs, downloaded from miot-spec.org and pinned. These three models
# disagree with each other in every way that matters, which is the point.
MODELS = ["xiaomi.vacuum.b108gl", "xiaomi.vacuum.ov51gl", "xiaomi.vacuum.d106gl"]


def load_spec(model: str) -> Spec:
    return Spec(model, json.loads((FIXTURES / f"{model}.json").read_text()))


@pytest.fixture(params=MODELS)
def any_spec(request) -> Spec:
    return load_spec(request.param)


@pytest.fixture
def b108gl() -> Spec:
    return load_spec("xiaomi.vacuum.b108gl")


@pytest.fixture
def d106gl() -> Spec:
    return load_spec("xiaomi.vacuum.d106gl")


class FakeTransport:
    """In-memory robot. Records calls; lets tests script state transitions."""

    def __init__(self, values: dict[tuple[int, int], Any] | None = None) -> None:
        self.values: dict[tuple[int, int], Any] = values or {}
        self.calls: list[tuple[int, int]] = []
        self.sets: list[tuple[int, int, Any]] = []
        # (siid, piid) -> value to apply after the next action call
        self.on_call: dict[tuple[int, int], Any] = {}

    def get(self, items):
        return {k: self.values.get(k) for k in items}

    def set(self, siid, piid, value):
        self.sets.append((siid, piid, value))
        self.values[(siid, piid)] = value

    def call(self, siid, aiid):
        self.calls.append((siid, aiid))
        self.values.update(self.on_call)
        return {"code": 0, "out": []}


@pytest.fixture
def device() -> Device:
    return Device(did="123", name="Test Robot", model="xiaomi.vacuum.b108gl",
                  ip="10.0.0.5", server="de")
