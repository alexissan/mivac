"""mivac command line."""
from __future__ import annotations

import json as jsonlib
import platform
import subprocess
import sys
from pathlib import Path

import click

from . import discovery, spec as spec_mod, verbs
from .cloud import Cloud
from .errors import MivacError
from .robot import Robot
from .store import Device, Store, cache_dir

VERBS = ("start", "stop", "pause", "resume", "dock", "find")


def json_flag(f):
    """Accept --json after the subcommand too.

    `mivac status --json` is what everyone types; making it only work as
    `mivac --json status` is a trap.
    """

    def remember(ctx: click.Context, _param, value):
        if value:
            ctx.ensure_object(dict)
            ctx.obj["json"] = True
        return value

    return click.option(
        "--json",
        is_flag=True,
        expose_value=False,
        callback=remember,
        help="Machine-readable output.",
    )(f)


def _emit(payload: dict, as_json: bool, human: str | None = None) -> None:
    if as_json:
        click.echo(jsonlib.dumps(payload, indent=2, default=str))
    elif human:
        click.echo(human)


def _open(path: Path) -> None:
    opener = {"Darwin": "open", "Windows": "start", "Linux": "xdg-open"}.get(
        platform.system()
    )
    if not opener:
        return
    try:
        subprocess.run([opener, str(path)], check=False, capture_output=True)
    except OSError:
        pass  # opening the QR is a convenience, not a requirement


def _status_lines(status) -> str:
    r = status.readings
    out = [f"  state      {r.get('status')}  [{status.state.value}]"]
    if r.get("battery") is not None:
        charging = r.get("charging")
        out.append(f"  battery    {r['battery']}%" + (f"  ({charging})" if charging else ""))
    if status.fault:
        out.append(f"  fault      {r.get('fault')}  <-- needs attention")
    for key, label in (("suction", "suction"), ("water", "water"), ("mop", "mop")):
        if r.get(key) is not None:
            out.append(f"  {label:<10} {r[key]}")
    area = status.raw.get("area")
    if isinstance(area, int) and area:
        out.append(f"  cleaned    {area / 100:.1f} m² in {status.raw.get('elapsed', 0)}s")
    if r.get("dnd") is not None:
        out.append(f"  DND        {r['dnd']}")
    return "\n".join(out)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--device", "did", default=None, help="Target a specific did.")
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output.")
@click.option("--local", "force_local", is_flag=True, help="LAN only; fail if not home.")
@click.option("--cloud", "force_cloud", is_flag=True, help="Force the Xiaomi cloud.")
@click.version_option(package_name="mivac")
@click.pass_context
def main(
    ctx: click.Context,
    did: str | None,
    as_json: bool,
    force_local: bool,
    force_cloud: bool,
) -> None:
    """Control Xiaomi robot vacuums — locally when you're home, via the cloud
    when you're not.

    Run `mivac login` once, then everything else just works.
    """
    if force_local and force_cloud:
        raise click.UsageError("--local and --cloud are mutually exclusive.")
    ctx.ensure_object(dict)
    ctx.obj["did"] = did
    ctx.obj["json"] = as_json
    ctx.obj["prefer"] = "local" if force_local else "cloud" if force_cloud else "auto"
    ctx.obj["store"] = Store()


def _robot(ctx: click.Context) -> Robot:
    store: Store = ctx.obj["store"]
    return Robot.connect(store.get(ctx.obj["did"]), store, prefer=ctx.obj["prefer"])


# -- setup ---------------------------------------------------------------


@main.command()
@json_flag
@click.pass_context
def login(ctx: click.Context) -> None:
    """Link your Xiaomi account by scanning a QR code. No password needed."""
    as_json = ctx.obj["json"]
    cloud = Cloud()

    click.echo("Asking Xiaomi for a login QR code...")
    png = cloud.begin()
    path = cache_dir() / "login-qr.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    _open(path)

    click.echo(f"\n  Scan this in the Xiaomi Home app:  {path}")
    click.echo(f"  Or open in a browser:              {cloud.login_url}")
    click.echo(f"\nWaiting up to {cloud.timeout}s for you to approve...")

    cloud.await_scan()
    click.echo("Approved. Fetching your robots...")

    found = cloud.vacuums()
    if not found:
        raise MivacError("No vacuums found on that Xiaomi account.")

    devices = [
        Device(did=d.did, name=d.name, model=d.model, ip=d.ip, server=d.server)
        for d in found
    ]
    store: Store = ctx.obj["store"]
    store.save(devices)
    for d in found:
        store.put_token(d.did, d.token)
    # Keeps remote control working without re-scanning a QR code.
    store.put_cloud(cloud.dump())

    payload = {
        "devices": [
            {"did": d.did, "name": d.name, "model": d.model, "ip": d.ip,
             "online": d.online, "server": d.server}
            for d in found
        ]
    }
    lines = "\n".join(
        f"  {d.name}  {d.model}  did={d.did}  ip={d.ip}  online={d.online}"
        for d in found
    )
    _emit(payload, as_json, f"\nLinked {len(found)} robot(s):\n{lines}\n\nTokens stored in your OS keyring. Try: mivac status")


@main.command()
@json_flag
@click.pass_context
def devices(ctx: click.Context) -> None:
    """List linked robots."""
    store: Store = ctx.obj["store"]
    known = store.devices()
    payload = {"devices": [d.__dict__ for d in known]}
    lines = "\n".join(f"  {d.did}  {d.label}  {d.ip or '?'}" for d in known) or "  (none)"
    _emit(payload, ctx.obj["json"], lines)


@main.command()
@click.option("--subnet", default=None, help="e.g. 192.168.1.0/24")
@json_flag
@click.pass_context
def discover(ctx: click.Context, subnet: str | None) -> None:
    """Scan the network for miIO devices."""
    found = discovery.scan(subnet)
    payload = {"found": [{"ip": ip, "did": did} for ip, did in found.items()]}
    lines = "\n".join(f"  {ip}  did={did}" for ip, did in found.items()) or "  (nothing answered)"
    _emit(payload, ctx.obj["json"], lines)


# -- reading -------------------------------------------------------------


@main.command()
@json_flag
@click.pass_context
def status(ctx: click.Context) -> None:
    """Show what the robot is doing right now."""
    robot = _robot(ctx)
    current = robot.read()
    _emit(
        {"device": robot.device.__dict__, "via": robot.via, **current.as_dict()},
        ctx.obj["json"],
        f"{robot.device.label}  [via {robot.via}]\n{_status_lines(current)}",
    )


@main.command()
@json_flag
@click.pass_context
def capabilities(ctx: click.Context) -> None:
    """Show which verbs and readings this model actually supports."""
    store: Store = ctx.obj["store"]
    device = store.get(ctx.obj["did"])
    model_spec = spec_mod.load(device.model)
    caps = verbs.capabilities(model_spec)
    lines = "\n".join(
        f"  {name:<10} {value or '— not supported'}" for name, value in caps.items()
    )
    _emit({"model": device.model, "capabilities": caps}, ctx.obj["json"],
          f"{device.label}\n{lines}")


@main.command()
@json_flag
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Diagnose an unattended setup end to end."""
    store: Store = ctx.obj["store"]
    checks: list[tuple[str, bool, str]] = []

    try:
        device = store.get(ctx.obj["did"])
        checks.append(("config", True, device.label))
    except MivacError as e:
        checks.append(("config", False, str(e)))
        _report(checks, ctx.obj["json"])
        sys.exit(3)

    try:
        store.token(device.did)
        checks.append(("token", True, "present in keyring"))
    except MivacError as e:
        checks.append(("token", False, str(e)))

    ip = device.ip
    did_seen = discovery.ping(ip) if ip else None
    if did_seen is None:
        found = discovery.locate(device.did)
        if found:
            store.remember_ip(device.did, found)
            checks.append(("network", True, f"moved to {found}"))
            ip = found
        else:
            checks.append(("network", bool(store.cloud()),
                           "not on this LAN — cloud fallback available"
                           if store.cloud() else
                           "not on this LAN and no cloud session; run mivac login"))
    else:
        checks.append(("network", True, f"{ip} answered"))

    try:
        robot = Robot.connect(device, store, prefer=ctx.obj["prefer"])
        current = robot.read()
        checks.append(("handshake", True, f"via {robot.via}: state readable"))
        checks.append(("fault", not current.fault,
                       "none" if not current.fault else f"fault {current.fault}"))
        battery = current.battery
        checks.append(("battery", battery is None or battery > 20,
                       f"{battery}%" if battery is not None else "unknown"))
        if current.readings.get("dnd") is not None:
            checks.append(("dnd", True, f"toggle is {current.readings['dnd']} "
                                        "(a scheduled run may be refused in the quiet window)"))
        missing = [v for v in VERBS if not robot.supports(v)]
        checks.append(("verbs", not missing,
                       "all supported" if not missing else f"unsupported: {', '.join(missing)}"))
    except MivacError as e:
        checks.append(("handshake", False, str(e)))

    _report(checks, ctx.obj["json"])
    sys.exit(0 if all(ok for _, ok, _ in checks) else 1)


def _report(checks: list[tuple[str, bool, str]], as_json: bool) -> None:
    if as_json:
        click.echo(jsonlib.dumps(
            {"ok": all(ok for _, ok, _ in checks),
             "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks]},
            indent=2))
    else:
        for name, ok, detail in checks:
            click.echo(f"  {'PASS' if ok else 'FAIL'}  {name:<10} {detail}")


# -- acting --------------------------------------------------------------


def _make_verb(verb: str):
    @click.option("--wait", default=30.0, help="Seconds to wait for the state change.")
    @click.option("--force", is_flag=True, help="Skip preflight guards.")
    @json_flag
    @click.pass_context
    def command(ctx: click.Context, wait: float, force: bool) -> None:
        robot = _robot(ctx)
        after = robot.do(verb, wait=wait, force=force)
        _emit(
            {"verb": verb, "device": robot.device.__dict__, "via": robot.via,
             **after.as_dict()},
            ctx.obj["json"],
            f"{verb} -> {after.readings.get('status')} [{after.state.value}]",
        )

    command.__name__ = verb
    command.__doc__ = {
        "start": "Start cleaning.",
        "stop": "Stop cleaning.",
        "pause": "Pause the current clean.",
        "resume": "Resume a paused clean.",
        "dock": "Send the robot back to its dock.",
        "find": "Make the robot beep so you can find it.",
    }[verb]
    return command


for _verb in VERBS:
    main.command(name=_verb)(_make_verb(_verb))


@main.command(name="set")
@click.argument("reading", type=click.Choice(verbs.WRITABLE))
@click.argument("value")
@json_flag
@click.pass_context
def set_cmd(ctx: click.Context, reading: str, value: str) -> None:
    """Set suction or water level (a number, or a name like 'strong')."""
    robot = _robot(ctx)
    options = robot.options(reading)

    if value.isdigit():
        resolved = int(value)
    else:
        found = verbs.resolve_level(options, value)
        if found is None:
            choices = ", ".join(f"{k}={v}" for k, v in sorted(options.items()))
            words = ", ".join(sorted(set(verbs.LEVEL_ALIASES)))
            raise MivacError(
                f"Unknown {reading} {value!r}.\n"
                f"  This model: {choices}\n"
                f"  Or any of:  {words}"
            )
        resolved = found

    robot.set(reading, resolved)
    _emit({reading: resolved, "label": options.get(resolved)}, ctx.obj["json"],
          f"{reading} -> {options.get(resolved, resolved)}")


def run() -> int:
    try:
        main(standalone_mode=False)
    except MivacError as e:
        click.echo(f"error: {e}", err=True)
        return e.exit_code
    except click.ClickException as e:
        e.show()
        return e.exit_code
    except click.Abort:
        click.echo("aborted", err=True)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(run())
