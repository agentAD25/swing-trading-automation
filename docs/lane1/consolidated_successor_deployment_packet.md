# Consolidated successor deployment packet

- Status: Prepared attended packet. Do not run until the Operator names
  an exact independently verified combined commit and tree.
- Protected Gmail checkout stays `70e20d19` / `ba43bac2` unless a later
  grant names a different executable.
- Installed runtime today: `D:\SwingTrade\lane2-paper-runtime` at
  `57ab12f` / `33306e96`. Do not install an incomplete successor.

Placeholder values `<COMBINED_COMMIT>` and `<COMBINED_TREE>` are not
authorization. Replace them only with the independently verified
combined SHA/tree after `LANE1_COMBINED_PAPER_SUCCESSOR_EXACT_INTEGRATION_AUTHORIZED`.

## Preserve

- Campaign `paper-campaign-1` counters and all historical consume
  records. Do not reset or delete.
- Track A broker fill `direct_aapl_replacement_01` /
  `59e934e3-0fba-47b3-b468-977a73d7bd1c` at 341.95.
- Test A quarantine. Emergency disable. LIVE prohibition.
- Writer blob `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`. Do not rerun
  Lane 4 atomic-writer certification.
- Replacement-root enrollment already on `b87a12ba`. Do not repeat
  lost-key enrollment.
- Gmail poll task and checkout HEAD.

## Do not transfer

`57ab12f` receipts `final-writer-consumer.json`,
`release-consume.json`, and `runtime-app-role.json` do not bind a new
tree. Refresh those three sittings after install. Historical
`DEP-DB-005` writer identity may be reused.

## Attended sequence (one sitting, existing scripts)

Commands are the established scripts. They are not a custom runner.
Do not execute them in this coordinator sitting.

Working directory after canonical promotion: the production Lane 2
checkout. The install script does **not** check out the successor. The
attended sitting must first make HEAD equal the authorized SHA/tree.

```
cd D:\SwingTrade\lane2-paper-runtime
git status --porcelain
git fetch origin
git checkout --detach <COMBINED_COMMIT>
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git status --porcelain
```

Abort unless porcelain is empty and both hashes equal
`<COMBINED_COMMIT>` / `<COMBINED_TREE>`. Do not update
`D:\swing-trading-automation`.

Install scheduled task (already registered; `-Force` replaces in place
if the Operator deploy token is effective):

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_install_unattended_runtime.ps1 -ExpectedCommit "<COMBINED_COMMIT>" -ExpectedTree "<COMBINED_TREE>"
```

Three current-source PostgreSQL sittings, existing wrappers, one
password prompt pattern already used by those scripts:

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_final_writer_postgres_acceptance.ps1 -ExpectedCommit "<COMBINED_COMMIT>" -ExpectedTree "<COMBINED_TREE>" -AuthorizationName "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"

powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_release_consume_postgres_acceptance.ps1 -ExpectedCommit "<COMBINED_COMMIT>" -ExpectedTree "<COMBINED_TREE>" -AuthorizationName "OPERATOR_LANE2_RELEASE_CONSUME_POSTGRES_TEST_ONLY_AUTHORIZED"

powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_runtime_app_role_acceptance.ps1 -ExpectedCommit "<COMBINED_COMMIT>" -ExpectedTree "<COMBINED_TREE>" -AuthorizationName "OPERATOR_LANE2_RUNTIME_APP_ROLE_TEST_ONLY_AUTHORIZED"
```

Or the existing aggregator, if the Operator prefers one wrapper.
That aggregator still requires ExpectedCommit/Tree **and** all three
grant environment values equal to `1`; otherwise a sitting is
`NOT_RUN` and the aggregator fails closed:

```
$env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT = "1"
$env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT = "1"
$env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT = "1"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_attended_database_acceptance.ps1 -ExpectedCommit "<COMBINED_COMMIT>" -ExpectedTree "<COMBINED_TREE>"
```

Rebind `C:\ProgramData\swing-trading\lane2-paper-standing\unattended-activation.json`
from the prepared template
`docs/lane1/proposed_unattended_activation_successor.json`, replacing
the placeholders with the installed combined commit and tree. Keep
decision `OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED`, campaign
`paper-campaign-1`, `activated=true`, `live=DENIED`, writer blob
`b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`. Do not copy the
`57ab12f` record.

Verify scheduler: task `swing-trading-lane2-paper-runtime` Ready;
`last-cycle.log` contains terminal `UNATTENDED_CYCLE_OUTCOME`;
`LIVE=DENIED`; submit calls 0 until a later economic token.

Observed on the current installed `57ab12f` runtime at 10:45 ET:
task Ready, last result 0, `UNATTENDED_STATUS=ACTIVATED`,
`UNATTENDED_SUBMIT_CALLS=0`, `LIVE=DENIED`. That installed tree does
not emit `UNATTENDED_CYCLE_OUTCOME`. The successor must.

Fill persist (submit 0) only after
`OPERATOR_LANE2_TRACK_A_FILL_PERSIST_SUBMIT_ZERO_AUTHORIZED` and after
the successor is installed. Use the PR #181
`reconcile_acknowledged_fill` path. Zero additional broker POST.

Closing-order execution stays denied until
`OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED`.

## Hash verification

After checkout:

- `git rev-parse HEAD` = authorized commit
- `git rev-parse "HEAD^{tree}"` = authorized tree
- `git status --porcelain` empty
- writer blob `b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`
- inspection JSON blob on `origin/main` still
  `e77bc6ee651ac900dfedccef3c4df2d47ce4c106` unless a later Dual S+A
  renamed it
- Gmail HEAD still `70e20d19`

## Prohibitions

- Do not run this packet now.
- Do not install `5671f68` or `84f5a242`.
- Do not create a second production scheduler.
- Do not request Alpaca or PostgreSQL passwords in this sitting.
- Do not poll Gmail.
- LIVE remains denied.
