"""Typed failures, each mapping to a stable CLI exit code.

Exit codes are the contract for schedulers: a cron job or a Claude scheduled
task must be able to tell "the robot is unreachable" from "the robot refused"
without parsing prose.
"""
from __future__ import annotations


class MivacError(Exception):
    """Base for everything this tool raises deliberately."""

    exit_code = 1


class NotAuthenticated(MivacError):
    """No device configured, or no token in the keyring."""

    exit_code = 3


class Unreachable(MivacError):
    """The robot did not answer on the network."""

    exit_code = 2


class Refused(MivacError):
    """The robot is reachable but its current state forbids this.

    Fault present, Do Not Disturb active, already running, battery too low.
    """

    exit_code = 4


class Unsupported(MivacError):
    """This model's MIoT spec has no action for the requested verb."""

    exit_code = 5


class Ignored(Refused):
    """The action was accepted but the robot never changed state.

    Xiaomi returns ``code: 0`` for commands the robot silently drops, so an
    accepted action proves nothing. Only the state transition does.
    """
