# Offline production preflight 2026-12-21 (no deploy)

Observed on this machine. Not a completed deployment.

## Identities

- Frozen canonical main: `cdb9cbc39a823956f5cd57da19c91fc903ff39cb` /
  `cf30d66bebd7e97d391b471c21af25e8e6516bb8`
- Protected Gmail checkout `D:\swing-trading-automation`: `29bc355`
- Test A checkout `D:\SwingTrade\lane2-final-acceptance-v3`: `cdb9cbc`
- Certified engineering baseline PR #173 `73b15d8` remains an ancestor of
  any successor that repairs pending-before-admission.

## Gmail runtime

- Task `swing-trading-lane3-gmail-poll` Ready
- Last run 2026-12-21 10:00:02 ET result 0
- Next run 2026-12-21 14:00:00 ET
- Command remains `python -m swingtrade.gmail_local_connect poll-once`
  with `PYTHONPATH=src` in `D:\swing-trading-automation`
- Health `GMAIL_READONLY_LIST_WINDOW_EXHAUSTED` `message_count=0`
  `skipped=50`
- Research-store mtime 2026-12-12 11:48:05, unchanged
- OAuth custody path unchanged; grant-key was not opened

## Publication / Lane 2 consumer

- `%LOCALAPPDATA%\swing-trading\lane3\handoff` is absent
- Publication key is not provisioned
- `LANE2_STATSEDGE_HANDOFF_PATH` is not set in the Gmail task
- Attended Lane 2 public CLI on PR #173 is the consumer
- PR #171 unattended custody is excluded

## PostgreSQL

ProgramData Lane 2 receipts on freeze SHA are writer/release/runtime
sittings, not broker fills. `C:\ProgramData\swing-trading\lane2-paper-release`
is empty.

## Required before Windows Gmail deploy of economic wiring

1. Test A freeze release
2. Lane 1 exact integration of the certified successor
3. Dual S+A economic JSON on `origin/main`
4. Separate Windows deploy grant
5. Create handoff directory and publication key with Lane 3 ACLs
6. Point Lane 2 `LANE2_STATSEDGE_HANDOFF_PATH` at the plaintext file
7. Do not reset checkpoints, budgets, HMAC store, or the four-hour task
