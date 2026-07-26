---
name: vacuum-control
description: Use when the user wants to check on, start, stop, pause, resume, dock, locate, or configure a Xiaomi robot vacuum — including questions like "is the vacuum done?", "clean the flat", "send it home", "why did the vacuum stop?", or setting suction and water levels.
---

# Controlling a Xiaomi robot vacuum

Use the `mivac` CLI. It talks to the robot directly over the local network, so
commands are fast (~30ms) and work without internet.

## Before anything else

If a command fails, run `mivac doctor` before guessing. It checks config,
keyring token, network reachability, handshake, faults, battery and supported
verbs in one pass, and it will tell you which of those is broken.

## Commands

```bash
mivac status --json          # current state — always read before acting
mivac start                  # begin cleaning
mivac pause
mivac resume
mivac stop
mivac dock                   # send home
mivac find                   # beep, to locate it
mivac set suction strong     # quiet | standard | strong | max
mivac set water off          # off | low | medium | max
mivac capabilities           # what THIS model supports
```

Add `--json` to anything you need to parse. Add `--device <did>` when more than
one robot is linked.

Level words are translated to whatever the model calls them, so use the plain
words above rather than a robot's own labels or raw numbers.

## Local and cloud

`mivac` uses the LAN when the user is home and falls back to the Xiaomi cloud
when they aren't, automatically. `status --json` reports which in the `via`
field. Local is faster and free to poll; cloud is rate-limited, so prefer slow
polling intervals when `via` is `cloud`.

Don't mention the transport unless it's relevant to a problem. `--local` and
`--cloud` force one, which is mostly useful for diagnosing.

## Read the exit code, not the text

| code | meaning | what to do |
|---|---|---|
| 0 | worked, and the state change was verified | report success |
| 2 | robot unreachable | it may be off, asleep, or on another network — run `mivac discover` |
| 3 | not authenticated | tell the user to run `mivac login`; **never** attempt this yourself |
| 4 | refused, or accepted then ignored | read the message — it says whether it was a fault, wrong state, or the robot ignoring the command |
| 5 | this model has no such command | run `mivac capabilities` and tell the user what it *can* do |

## Things that will mislead you

**A successful `mivac start` means the robot really started.** The tool polls
until the state actually changes, because Xiaomi returns `code: 0` for commands
the robot silently drops. If you get exit 0, it is genuinely running. If you get
exit 4 saying "accepted and ignored", the robot took the command and did nothing
— usually Do Not Disturb, an unseated dustbin, or a mop that needs attaching.

**Faults are often transient.** A robot relocating itself on its map will flash
a fault code and clear it a second later. `mivac` already re-checks before
refusing, so don't add your own retry loop on top.

**Recovery commands work during a fault.** `stop`, `dock` and `find` are
deliberately not fault-blocked. If the user's robot is stuck or erroring,
`mivac dock` is the right move.

**Status numbers are not portable.** Never compare raw status integers, and
never quote them to the user. Use the decoded label from `--json` (`state` is a
normalised value like `running`/`docked`, and `status` is the model's own
wording like `Sweeping`).

## Reporting to the user

Lead with what the robot is doing and the number that matters (battery, area
cleaned, time). Don't recite the whole JSON.

Good: "It's mopping, 34 minutes in, 41 m² done, battery 62%."
Bad: "state=running status=Sweeping battery=62 suction=Basic water=Level2..."

If there's a fault, give the code and say it needs clearing in the Xiaomi Home
app — `mivac` cannot clear faults.

## Never

- Never run `mivac login` on the user's behalf. It requires them to scan a QR
  code with their phone. Tell them to run it and stop.
- Never ask for or handle their Xiaomi password. `mivac` never needs one.
- Never print the device token. It lives in the OS keyring and no `mivac`
  command outputs it.
