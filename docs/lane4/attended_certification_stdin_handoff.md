# Lane 4 certification stdin handoff

- Recorded: 2026-12-20
- Owner: LANE-4
- PR: `#162`
- Status: source correction prepared. Not workstation certification.
- This note does not authorize migration, campaign reset, or integration.

## Fourth sitting

Executed source `edc5ab92bfaaa2719fe8d0ea5b4a471ca4e98098` /
`2d08a1a9953d1238c4b05230ea3d054d623d6ff4` inspected
`VERSION_SELECT_ABSENT`, repaired the committed schema, and reported
`migration=already_committed`. Application-role certification then
failed because pytest captured stdin while the suite read the
application password. Combined persistence did not run. Invocation
`sit-app-20261220195913` remains `FAILED` in campaign history.

## Correction

The attended launcher still passes the application password on pytest
stdin and still strips password environment variables. Real database
suites now invoke pytest with `--capture=no` so the child can read
stdin. The parent process still captures output and rejects a leaked
password.

The Operator continuation entry is `certify`. It inspects the committed
schema, refuses remigration, preserves the failed invocation ID, and
runs only unfinished suites.

## Remaining gates

| Item | State |
| --- | --- |
| `DEP-DB-001` | `OPEN` |
| `DEP-DB-002` | `OPEN` |
| Application-role certification on `127.0.0.1:5433` | `NOT_RUN` after the stdin failure |
| Combined persistence on `127.0.0.1:5433` | `NOT_RUN` |
| Order durability | `ORDER_DURABILITY_UNAVAILABLE` |
| `trading_ready` | `false` |
| Gate C2 | `false` |
| Stage E | `NOT_CERTIFIED` |
| Stage F | `BLOCKED` |
| `LIVE` | `NOT_AUTHORIZED` |

Disposable PostgreSQL evidence is not workstation certification.
