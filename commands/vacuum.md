---
description: Check on or control the robot vacuum
argument-hint: "[status | start | pause | resume | stop | dock | find | doctor]"
allowed-tools: Bash(mivac:*)
---

Run the requested vacuum action using the `mivac` CLI, then report the result
in one or two plain sentences.

Requested action: `$ARGUMENTS` (default to `status` if empty).

- Use `--json` and read the exit code; do not judge success from the text.
- Exit 0 means the state change was verified. Exit 4 means refused or ignored —
  say which, and why.
- On exit 3, tell the user to run `mivac login` themselves. Do not run it.
- If anything is broken, run `mivac doctor` and report the failing check.

Follow the `vacuum-control` skill for interpreting states and faults.
