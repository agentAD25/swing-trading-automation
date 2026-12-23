# Lane 4 R2 PAPER PostgreSQL certification evidence

Classification: `LANE4_PAPER_R2_REAL_POSTGRESQL_CERTIFIED_EVIDENCE_READY_FOR_LANE1`

`PAPER_WRITER_R2_TEST_RUNNER_POSTGRES_CERTIFICATION = PASS`

`SWINGTRADE_APP_RUNTIME_ROLE_CERTIFIED` is not PASS.

This packet records the authorized R2 sitting. It does not certify Stage E,
does not open Stage F, and does not clear `ORDER_DURABILITY_UNAVAILABLE`.
All seven Gate C2 flags stay false. `trading_ready` stays false. `LIVE`
stays unauthorized.

## Source identity

| Item | Value |
| --- | --- |
| Canonical main | `e7c1ad2f39e7d5da2d7001fe1d1a103a530cf3d5` |
| Main tree | `07d59f12976139010e3a82c4780732e5392c98b7` |
| R2 harness commit | `c58426af5d5ab76d84e13d1fea9d341a3ca8af04` |
| R2 harness tree | `467ba0b0c1af0b96bf6f336cc1eaa6d6ef03f31f` |
| Harness branch | `cursor/db-paper-postgres-cert-r2` |
| Harness blob | `507a1b0b0776275d62d5a75a6a873203acdf2bc5` |
| Writer blobs | `domain.py` `20cd4c3b8659bb1e7e31637c984127a0c60cfa26`; `persistence.py` `6ad3228ac50451e03bc117b49d99f549c69a7204`; `execution_ledger_paper.py` `bb8d4136f9b5616c81af75a359d6ead6f8cca8d2` |
| Campaign | `LANE4_PAPER_POSTGRES_CERT_20261214_R2` |
| Role | `swingtrade_test_runner` |
| Database | `127.0.0.1:5433/swingtrade_receipt_test` |
| System identifier | `7707684291752896980` |
| Schema revision | `0004_instruction_receipts` |

The harness worktree was clean at evidence review. GitHub `main` and
`origin/main` still named `e7c1ad2`. GitHub
`cursor/db-paper-postgres-cert-r2` still named `c58426af`. The harness is
not on canonical main.

Independent source verifier `6e06ad3c-d98c-4db8-9b1e-9e063d750ccf`
returned `INDEPENDENT_EXACT_TREE_PASS` for the harness commit and tree.
Independent runbook verifier `2468660a-af56-45ca-be16-483dbc314403`
returned `INDEPENDENT_EXACT_PROCEDURE_PASS`. Earlier procedure verifier
`352c35f8-4100-4887-952d-1c6aac9f719a` returned
`INDEPENDENT_EXACT_PROCEDURE_FAIL` on unwrapped line length and does not
cover the wrapped files. Logic SHA256
`2C360A80F03A6D1A13F7EC648D44A435DD684A60AFD9A64512B43AB53533ADC5`.
Common script SHA256
`7575AC47B46B215759184116FFD06E08A6497CFAF45D2BD7F121EBB620677991`.

## Pytest result

One integrated test ran. It was not twenty separately executed pytest
tests.

Local transcript `r2-cert-transcript.txt`, SHA256
`5EDEC4A983CA76BA0D9F1BC38B45BE6E0AB7A7FA8E43B1918FDA5AD044F6476D`,
records:

- start `20261219084208`, end `20261219084221`
- PowerShell 5.1
- pytest rootdir of the R2 harness checkout
- `collected 1 item`
- `tests\integration\test_paper_writer_postgres_r2.py`
- password prompt `swingtrade_test_runner password:` with no password value
- one passing node
- `1 passed in 11.77s`

`certify.ps1` stops the transcript before printing the procedure lines.
Those lines are Operator-provided for the authorized retry:

- `PYTEST_EXIT=0`
- `PROCEDURE_OUTCOME=SUCCESS`
- `TRANSACTION_STATE=NOT_A_GRANT`
- `SERVICE_STOP_RESULT=STOPPED_MANUAL`
- `PROTECTED_CHECK=PROTECTED_SERVICE_UNCHANGED`

The passing node is
`test_paper_postgres_certification_sitting`. Any failed assertion inside
that function would have failed the sitting. The pass therefore covers
the assertions named in the matrix below. It does not create a separate
pytest result for each assertion.

No independently queried post-run row inventory exists in the surviving
evidence. This packet does not claim one.

## Permission evidence

Accepted grant text remains:

```sql
GRANT SELECT, INSERT ON TABLE
    public.order_intents,
    public.domain_events,
    public.idempotency_records,
    public.outbox_items
TO swingtrade_test_runner;

GRANT SELECT ON TABLE
    public.alembic_version
TO swingtrade_test_runner;
```

Local PowerShell command history records invocation of `grant.ps1` and
then `verify.ps1`. No surviving local output log contains
`GRANT_PROCEDURE_SQL_COMPLETED`, `TRANSACTION_STATE=COMMITTED`, or
`PRIVILEGE_VERIFICATION_MATCH`. The Operator stated that table-grant
execution and independent privilege verification had already passed
before the retry. That statement is Operator provenance.

The later passing sitting is independent sitting-time evidence that
`_preflight` accepted `swingtrade_test_runner` SELECT and INSERT on the
four ledger tables, SELECT on `alembic_version`, and absence of UPDATE,
DELETE, TRUNCATE, and `public` CREATE. The three negative probes then
required UPDATE, DELETE, and CREATE TABLE to return `REJECTED`.

The R2 test-runner table grants remain installed. This assignment did
not query the catalog, revoke a grant, or alter a role.

## Historical failure and authorized retry

Earlier campaign-manifest blocks remain unchanged, including
`LANE4_POSTGRES_CONNECT_PRIVILEGE_BLOCKED_CONFIRMED` for R1 and
`LANE4_PAPER_R2_ATOMIC_RUNBOOKS_INDEPENDENTLY_VERIFIED` for the
unexecuted R2 procedures.

Local PowerShell command history records a first `certify.ps1`
invocation after grant and verify. The same history then records the
Operator retry script, including:

- `Prior sitting failed before database connection and synthetic writes.`
- prompt `AUTHORIZE_R2_ONE_RETRY`
- `OPERATOR_LANE4_R2_ONE_RETRY_AUTHORIZED`
- a second `certify.ps1` invocation

The surviving transcript is the retry, because `certify.ps1` starts the
transcript with `-Force`. The first sitting's pytest output and exact
stop code are not in a surviving local log. The recorded first-attempt
classification is therefore the Operator retry-script statement: failure
before database connection and synthetic writes. The exact stop code is
`NOT_IN_SURVIVING_LOG`.

No further R2 execution is authorized.

## Final service states

Operator-reported after the retry, and re-read during this evidence
review without starting or stopping a service:

- `postgresql-swingtrade-16`: Stopped / Manual
- `postgresql-x64-16`: Running / Automatic

## Coverage matrix

Status `PASS` means the named assertion is inside the one passing
sitting. Status `NOT_EXERCISED` means the sitting did not test that
capability.

| Claim | Status | Supporting assertion or function |
| --- | --- | --- |
| Atomic PAPER intent admission | PASS | `record_paper_intent` for `paper_r2_intent_01`; `ADMISSION_FAILED` if `first.inserted` is false, `replay.inserted` is true, or `first.authorizes_submission` is true; `paper_counters` must equal admissions 1 and the other three ticks 0, else `COUNTER_FAILED`; caller then commits |
| Economic idempotency | PASS | Same intent and `paper_r2_event_0001` replay must leave `replay.inserted` false; quantity `Decimal("2")` must raise `LedgerConflict`; concurrent identical economics use `_one_winner(identical)` on `paper_r2_intent_06` |
| Transaction rollback | PASS | `paper_r2_intent_04` is recorded and the outer transaction rolls back; a fresh connection count of that intent must be 0, else `ROLLBACK_VISIBLE` |
| Fresh-connection durability | PASS | After commit, a new `_sitting` calls `confirm_paper_intent` for `paper_r2_intent_01` and the stored digest; `confirmed.inserted` and `confirmed.authorizes_submission` must be false, else `FRESH_CONFIRM_FAILED`; later fresh confirm requires `outcome == "FILL"`, else `UNKNOWN_OR_FILL_NOT_DURABLE` |
| Concurrent admission | PASS | `_concurrency` runs conflicting quantities on `paper_r2_intent_05`, identical economics on `paper_r2_intent_06`, and limited admission on `paper_r2_intent_07` / `paper_r2_intent_08`; each uses `_one_winner`, which requires two results and exactly one `True`, else `CONCURRENCY_AMBIGUOUS` |
| Exclusive attempt handling | PASS | `_one_winner(_claim_once)` on `paper_r2_intent_01`; later `replay_attempt.inserted` must be false, else `OUTCOME_FAILED` |
| Campaign admission ceiling | PASS | `paper_r2_intent_03` with `admission_ceiling=1` must raise `LedgerConflict`; concurrent ceiling uses `_one_winner(limited)` on campaign `paper_r2_campaign03` |
| Submission counting | PASS | `_one_winner(_submit_once)`; later `replay_submission.inserted` must be false; fresh `paper_counters` require submissions 1, else `COUNTER_FAILED` |
| Fill accounting | PASS | `record_paper_outcome` FILL quantity 1 must insert; fresh counters require fills 1; fresh confirm requires outcome FILL |
| Duplicate and conflicting events | PASS | Duplicate FILL quantity 1 must not insert; FILL quantity 2 must raise `LedgerConflict`; cross-campaign reuse of client order `paper_r2_client_001` on `paper_r2_intent_02` must raise `LedgerConflict` |
| UNKNOWN outcome handling | PASS | `record_paper_outcome` UNKNOWN must leave `unknown.outcome == "UNKNOWN"`; a later FILL is accepted; fresh confirm after commit must see FILL. The sitting does not re-read a stored UNKNOWN event row after the fill |
| Least-privilege enforcement | PASS | `_preflight` / `privilege_problem` / `schema_privilege_problem`; `_negative` UPDATE, DELETE `AND false`, and `CREATE TABLE public.paper_r2_forbidden` must each return `REJECTED`, else `LEAST_PRIVILEGE_FAIL` |
| Unrelated-row preservation | PASS | `_unrelated` count before writes must equal the count after, else `UNRELATED_ROW_CHANGED` |
| Broker non-execution | PASS, limited | Every checked admission requires `authorizes_submission` false. The harness imports the PAPER writer and does not import a broker client. No network capture was taken. The Operator reported no broker activity |
| `swingtrade_app` runtime role | NOT_EXERCISED | Sitting role is `swingtrade_test_runner` only. `REFUSED_ROLES` includes `swingtrade_app` |
| ACKNOWLEDGED outcome | NOT_EXERCISED | Sitting records UNKNOWN and FILL only |
| Process crash between commit and confirm | NOT_EXERCISED | Fresh-connection reads ran after a normal commit |
| Post-run independent row inventory | NOT_EXERCISED | No such query was authorized or recorded |
| Port 5432 / `postgresql-x64-16` data | NOT_EXERCISED | Target guard refuses port 5432; protected service was checked unchanged |

Preflight identity checks that also had to pass: writer blob identity,
same-connection `pg_control_system()` identifier `7707684291752896980`,
session user and database, revision `0004_instruction_receipts`, and no
existing `paper_r2_` collision.

## Certified scope

Certified: one attended PAPER writer sitting as `swingtrade_test_runner`
against `swingtrade_receipt_test` on the named harness commit and tree,
covering the PASS rows above.

Not certified: `swingtrade_app` runtime use, `swingtrade_receipt_dev`
writer execution, broker submission, Gate C2, `trading_ready`, Stage E,
Stage F, TokenStore, remote PostgreSQL, or `LIVE`.

`docs/lane4/persistence_integration_contract.md` still describes the
DRY_RUN caller contract and names `swingtrade_migrator` for the test
database. It is not the PAPER certification contract.
`docs/lane4/paper_execution_mode_contract.md` on the harness tree still
says canonical integration is not done. Canonical main already contains
the PR #153 PAPER writer. Lane 2 should use the integrated writer
behavior, not those stale sentences.

## Runtime-role path, not executed

Shortest remaining evidence path:

1. Keep `swingtrade_app` denied on `swingtrade_receipt_test`.
2. Use the already isolated `swingtrade_receipt_dev` database and the
   existing `swingtrade_app` role. Historical SE-A-14 and SE-A-15 record
   app CONNECT denial on the test database and app USAGE on the dev
   database only. Those catalog facts were not re-queried here.
3. Confirm, under a later Operator authorization, that
   `swingtrade_receipt_dev` is at revision `0004_instruction_receipts`
   and that `swingtrade_app` holds only the writer SELECT/INSERT rights
   required on that database. Current schema state of
   `swingtrade_receipt_dev` is unknown in this packet. The external
   development-schema execution manifest remains `STAGED_UNBOUND` /
   `REFUSED`.
4. After a separate Operator authorization, run one attended
   `swingtrade_app` sitting on `swingtrade_receipt_dev`. Do not copy the
   R2 test-runner grants onto `swingtrade_app` for the test database.

This assignment does not perform that certification.

## Grant retention

Status: R2 test-runner table grants are installed.

Accepted policy: retain the two grants through the R2 sitting; do not
copy them to `swingtrade_app`; after sitting evidence is recorded,
revocation requires a separate Operator decision.

Recommendation: retain the grants for future authorized isolated tests.
They are limited to `swingtrade_test_runner` on the disposable test
database, they do not authorize another sitting, and automatic
revocation is outside the accepted policy. Revocation remains an
Operator decision.

## Lane 1 handoff

A. R2 certified one attended PAPER writer sitting as
`swingtrade_test_runner` on `swingtrade_receipt_test`, covering the PASS
rows in the matrix.

B. Exercised harness `c58426af5d5ab76d84e13d1fea9d341a3ca8af04`, tree
`467ba0b0c1af0b96bf6f336cc1eaa6d6ef03f31f`. Canonical main remains
`e7c1ad2f39e7d5da2d7001fe1d1a103a530cf3d5`, tree
`07d59f12976139010e3a82c4780732e5392c98b7`.

C. Authorization used: `OPERATOR_LANE4_R2_ONE_RETRY_AUTHORIZED`, after the
first sitting failed before database connection and synthetic writes.

D. Intact restrictions: `swingtrade_app` remains denied on
`swingtrade_receipt_test`; no broker submission; Gate C2 false;
`trading_ready=false`; `ORDER_DURABILITY_UNAVAILABLE`; Stage E
`NOT_CERTIFIED`; Stage F `BLOCKED`; no `LIVE`.

E. The evidence is sufficient to close the isolated PAPER writer
PostgreSQL test milestone for the test-runner role only. It is not
sufficient to declare Stage E certified or the runtime role certified.

F. Open operational readiness conditions: runtime-role certification,
production order durability, Gate C2, signing-key and campaign-state
holds, `DEP-DB-001`, `DEP-DB-002`, and any later broker campaign gates.

G. Next milestone: Lane 1 review of this evidence, then a separately
authorized `swingtrade_app` sitting on `swingtrade_receipt_dev`.

## Lane 2 persistence contract

The caller opens the connection and owns the outer transaction. The PAPER
writer accepts `PaperIntent` only, stores mode `PAPER`, and accepts
environment `alpaca_paper` only. `authorizes_submission` stays false.
`inserted is True` means the unit was written in the open transaction.
Durability is a later `confirm_paper_intent` on a new connection after
the caller commits. A lost commit acknowledgement is reconciled by that
later read. Identical economics replay. Conflicting economics raise
`LedgerConflict`. Exclusive attempt, submission, UNKNOWN, and FILL are
separate ticks. A PAPER persistence record is not permission to submit
an order. This is a contract summary, not a Lane 2 implementation
assignment.

## Safety holds

- `ORDER_DURABILITY_UNAVAILABLE`
- Gate C2 flags false
- `trading_ready=false`
- Stage E `NOT_CERTIFIED`
- Stage F `BLOCKED`
- `DEP-DB-001` OPEN
- `DEP-DB-002` OPEN
- no `LIVE` trading
- no `swingtrade_app` grant on `swingtrade_receipt_test`
