# mivac

Control Xiaomi robot vacuums from your terminal — and from Claude — **locally, over your own network**.

No Home Assistant. No cloud round-trip on every command. No password, ever.

```console
$ mivac status
Xiaomi Robot Vacuum S20+ (xiaomi.vacuum.b108gl)
  state      Charged  [docked]
  battery    100%  (Charging)
  suction    Standard
  water      Level 2
  DND        True

$ mivac start
start -> Sweeping [running]
```

## Why it's local

The Xiaomi cloud is touched exactly once, during `mivac login`, to fetch your
robot's device token. After that every command is a ~30 ms UDP round trip to the
robot on your own LAN. It keeps working when your internet doesn't.

## Install

```bash
uv tool install mivac
```

Or run it without installing:

```bash
uvx mivac status
```

## Setup

```bash
mivac login
```

This shows a QR code. Scan it in the Xiaomi Home app and approve.

**mivac never asks for your Xiaomi password.** Xiaomi rejects third-party
password logins now, and a tool that never handles a password can't leak one.
Your device token goes straight into your OS keyring — Keychain on macOS,
Secret Service on Linux, Credential Locker on Windows. It is never written to
disk, never passed in `argv`, never logged.

## Use

```bash
mivac status                 # what is it doing
mivac start                  # start cleaning
mivac pause                  # pause
mivac resume                 # resume
mivac stop                   # stop
mivac dock                   # send it home
mivac find                   # make it beep

mivac set suction strong     # or: quiet, standard, max, or a raw number
mivac set water 2

mivac capabilities           # what YOUR model can actually do
mivac doctor                 # diagnose an unattended setup
mivac discover               # scan the LAN for miIO devices
mivac devices                # list linked robots
```

Every command takes `--json` for scripting, and `--device <did>` if you own
more than one robot.

## Which robots work

Any Xiaomi vacuum that appears in the [MIoT spec
registry](http://miot-spec.org/miot-spec-v2/instances?status=all) — around 90
models at the time of writing.

mivac does **not** hardcode command numbers, because they are not portable:

| action | S20+ `b108gl` | H40 `ov51gl` | S20 `d106gl` |
|---|---|---|---|
| `start-sweep` | 2/1 | 2/1 | 2/1 |
| `pause-sweeping` | 2/**6** | 2/**7** | *absent* |
| `continue-sweep` | **6**/1 | **2**/8 | *absent* |
| `stop-and-gocharge` | **6/15** | **2/3** | *absent* |

Worse, the status *values* differ too — `4` means "Sweeping" on an S20+ and
"Charging" on an S20. So mivac downloads your model's spec, resolves every verb
by its semantic name, and decodes every enum through that model's own value
list. `mivac capabilities` tells you honestly what your robot can't do rather
than sending it a command that means something else.

## Exit codes

Built for unattended use. A scheduler can branch without parsing prose:

| code | meaning |
|---|---|
| `0` | success |
| `2` | robot unreachable |
| `3` | not authenticated |
| `4` | refused by current state (fault, wrong state, or accepted-then-ignored) |
| `5` | this model has no such command |

### About that "accepted-then-ignored"

Xiaomi returns `code: 0` for commands the robot silently drops. An
acknowledgement proves nothing. So mivac polls the robot's state after every
action and only reports success once it has *actually* transitioned. Without
this, an unattended 10 a.m. clean reports success while the robot sits on its
dock.

## Use with Claude Code

This repo is also a Claude Code plugin. Add it and you can just ask.

```
/plugin marketplace add alexissan/mivac
/plugin install mivac
```

Then:

> "Is the vacuum done yet?"
> "Clean the flat, but only if the battery is above 50%."
> "Every weekday at 10am, start a clean and tell me when it finishes."

## Development

```bash
uv venv && uv pip install -e ".[dev]"
uv run pytest
```

Tests run offline against pinned spec fixtures for three different robots, so
the resolver is verified against real divergent hardware without touching the
network.

## Credits

Local miIO transport via [python-miio](https://github.com/rytilahti/python-miio).
The QR login flow follows the approach proven by
[Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor).

## License

MIT
