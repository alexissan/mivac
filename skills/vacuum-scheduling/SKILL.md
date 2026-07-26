---
name: vacuum-scheduling
description: Use when the user wants a robot vacuum to run on a schedule or under conditions — "clean every weekday at 10", "vacuum when I leave", "only if the battery is above 50%", "tell me when it finishes" — or wants to review, change, or stop an existing cleaning schedule.
---

# Scheduling cleans

The Xiaomi Home app already does fixed-time schedules. The reason to schedule
from Claude is *judgement*: skipping when conditions are wrong, reacting to
faults, and reporting back. If the user wants a plain unconditional daily clean
at a fixed time and nothing else, say so — the app is the simpler tool.

## Shape of a scheduled run

A scheduled clean is three phases. Don't collapse them.

**1. Preflight — decide whether to run at all.**

```bash
mivac status --json
```

Skip the run, and say why, when:
- `fault` is non-zero — something needs a human
- `state` is already `running` — it's mid-clean
- battery is low and it isn't docked — it can't finish
- the user set conditions that aren't met

**2. Start, and confirm.**

```bash
mivac start --json
```

Exit 0 means the robot genuinely transitioned to running — the tool verifies
this, so you don't need to poll to confirm the *start*. Exit 4 with "accepted
and ignored" means Do Not Disturb or a hardware condition blocked it; report
that rather than retrying.

**3. Watch for completion.**

Poll `mivac status --json` on a slow interval — 5 minutes is plenty, a full
clean takes 30–90 minutes. It's finished when `state` becomes `docked`, or
`returning` then `docked`. Report area cleaned and elapsed time from the
`area` and `elapsed` fields.

Don't poll in a tight loop. Don't hold a session open for an hour waiting —
schedule a follow-up check instead.

## Notifications

Send a push when the state *changes in a way the user would act on*:

- **started** — brief: "Vacuum started, battery 98%."
- **finished** — include the outcome: "Done. 63 m² in 47 minutes, back on the dock."
- **skipped** — always say why: "Skipped — fault 210017, needs clearing in the app."
- **failed** — what happened and what to do.

Don't notify on every poll. A silent poll that found "still cleaning" is not an
event.

## Do Not Disturb will bite you

Most robots have a DND window and will silently refuse to start inside it. The
`dnd` reading in `mivac status` is the *feature toggle*, not "we are currently
in the quiet window" — most models expose no live flag for that. So a `True`
here does not mean the robot will refuse.

The reliable signal is exit code 4 with "accepted and ignored" on `mivac start`.
If a scheduled run fails that way at the same time every day, DND is the first
thing to check in the Xiaomi Home app.

## Setting one up

Use the scheduling mechanism available in the current environment (a scheduled
task, cron, or launchd). Whatever you use:

- Give it the **full path** to `mivac` — a scheduler's `PATH` is not the
  user's shell `PATH`, and this is the single most common reason a scheduled
  run does nothing. Find it with `which mivac`.
- Branch on the **exit code**, not on the output text.
- Make it idempotent. If it fires twice, the second `mivac start` is a
  no-op because the robot is already running — rely on that rather than
  tracking state yourself.

## Never

- Never run `mivac login` unattended. It needs a QR scan on the user's phone.
- Never schedule a clean at a time the user didn't ask for.
- Never retry a refused start in a loop. A refusal is information, not a
  transient error.
