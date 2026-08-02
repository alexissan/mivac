"""Transport selection in Robot.connect(): local first, cloud as the fallback.

The fallback only ever runs once the local attempt has already failed, so no
happy-path test reaches it. That is exactly where a NameError sat unnoticed:
the ``except`` tuple named an exception the module never imported, and Python
only evaluates that tuple when something is actually raised.
"""
from __future__ import annotations

import pytest

from mivac import robot as robot_mod
from mivac.errors import NotAuthenticated, Unreachable
from mivac.robot import Robot
from mivac.store import Device

from .conftest import FakeTransport, load_spec

MODEL = "xiaomi.vacuum.b108gl"


@pytest.fixture(autouse=True)
def offline_spec(monkeypatch):
    """connect() loads the MIoT spec; tests must not reach miot-spec.org."""
    monkeypatch.setattr(
        robot_mod.spec_mod, "load", lambda model, refresh=False: load_spec(MODEL)
    )


@pytest.fixture
def device() -> Device:
    return Device(did="123", name="Test Robot", model=MODEL, ip="10.0.0.5", server="de")


def script(monkeypatch, *, local, cloud):
    """Script both transports. An Exception value is raised, anything else returned."""
    tried: list[str] = []

    def attempt(name, outcome):
        def run(device, store):
            tried.append(name)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return run

    monkeypatch.setattr(Robot, "_local", attempt("local", local))
    monkeypatch.setattr(Robot, "_cloud", attempt("cloud", cloud))
    return tried


def test_auto_falls_back_to_cloud_when_the_robot_is_not_on_the_lan(monkeypatch, device):
    """The robot dozing on its dock does not answer the LAN ping. That must
    reach the cloud, not crash the process."""
    cloud = FakeTransport()
    script(monkeypatch, local=Unreachable("did not answer on this network"), cloud=cloud)

    bot = Robot.connect(device, store=object())

    assert bot.via == "cloud"
    assert bot.t is cloud


def test_auto_falls_back_to_cloud_when_there_is_no_local_token(monkeypatch, device):
    """The other half of the same except clause: no token in the keyring."""
    cloud = FakeTransport()
    script(monkeypatch, local=NotAuthenticated("no token in keyring"), cloud=cloud)

    bot = Robot.connect(device, store=object())

    assert bot.via == "cloud"


def test_local_wins_when_the_robot_answers(monkeypatch, device):
    local = FakeTransport()
    tried = script(monkeypatch, local=local, cloud=FakeTransport())

    bot = Robot.connect(device, store=object())

    assert bot.via == "local"
    assert tried == ["local"], "the cloud should not be touched when the LAN works"


def test_prefer_local_refuses_to_fall_back(monkeypatch, device):
    """`--local` means 'fail if not home', not 'quietly use the cloud'."""
    tried = script(monkeypatch, local=Unreachable("not home"), cloud=FakeTransport())

    with pytest.raises(Unreachable):
        Robot.connect(device, store=object(), prefer="local")

    assert tried == ["local"]


def test_prefer_cloud_skips_the_lan_entirely(monkeypatch, device):
    tried = script(monkeypatch, local=FakeTransport(), cloud=FakeTransport())

    bot = Robot.connect(device, store=object(), prefer="cloud")

    assert bot.via == "cloud"
    assert tried == ["cloud"]


def test_neither_path_available_asks_for_a_login_and_exits_3(monkeypatch, device):
    """Away from home with a dead cloud session. The robot being off-LAN is not
    the actionable part — the login is — so schedulers must see 3, not 2. The
    local diagnosis still belongs in the message."""
    script(
        monkeypatch,
        local=Unreachable("did not answer on this network"),
        cloud=NotAuthenticated("cloud session expired"),
    )

    with pytest.raises(NotAuthenticated) as e:
        Robot.connect(device, store=object())

    assert e.value.exit_code == 3
    assert "mivac login" in str(e.value)
    assert "not on this network" in str(e.value)


def test_no_credentials_at_all_does_not_blame_the_network(monkeypatch, device):
    """store.token() raises before the ping, so a missing keyring entry fails
    the local path even with the robot sitting on the LAN. Reporting that as
    'not on this network' sends the user chasing a problem that isn't there."""
    script(
        monkeypatch,
        local=NotAuthenticated("No token in the keyring for 123. Run: mivac login"),
        cloud=NotAuthenticated("No cloud session stored."),
    )

    with pytest.raises(NotAuthenticated) as e:
        Robot.connect(device, store=object())

    assert e.value.exit_code == 3
    assert "not on this network" not in str(e.value)


def test_prefer_cloud_surfaces_an_expired_session_as_exit_3(monkeypatch, device):
    """With no local attempt to blame, the auth failure must survive as itself."""
    script(monkeypatch, local=FakeTransport(), cloud=NotAuthenticated("expired"))

    with pytest.raises(NotAuthenticated) as e:
        Robot.connect(device, store=object(), prefer="cloud")

    assert e.value.exit_code == 3
