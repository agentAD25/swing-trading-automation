# ADR-0015: Development-schema entry source scope

- Status: Proposed
- Date: 2026-12-12
- Sole Phase 1 decider: Human Operator
- Scope: Offline authorship of five development-migration entry paths
- Supersedes: None
- Superseded by: None

## Context

Canonical main at preparation is `80cd2dab318e1673e45f39fe304d01dd1d2f40ef`, tree `028dd01cdf0dd533f845ca4099227ef626103c9e`. ADR-0010 Option A is the effective development rule for commit `92ea9527236647773312d0713c76da418bd2fcfc`. Its Lane 4 package does not include a separate development-database entry point. ADR-0011 remains Proposed and is not this grant. The test-target guard `migrations/env.py` git blob `d342f2750b072297c216512c27cef90418c33399` stays unchanged. The working-tree SHA-256 `b06473edf6ac64bbe464ee73fc604005532c6240` is the CRLF checkout of that same blob and is not a second guard. Pull request #142, head `08591f434b5c9c145bbae62ff4ffe4c41179f469`, is a separate draft and is not part of this candidate.

The Operator decision `LANE1_DEV_SCHEMA_MIGRATION_ENTRY_SOURCE_AUTHORIZED` directs preparation of this source-scope candidate for these paths only:

- `alembic.dev.ini`
- `migrations_dev/__init__.py`
- `migrations_dev/env.py`
- `migrations_dev/plan.py`
- `tests/unit/test_dev_schema_entry.py`

That decision is not an integration authorization, not a PostgreSQL execution grant, and not proof that the allowlist is effective. The staged files remain outside this commit. Their SHA-256 values at preparation are:

- `alembic.dev.ini` `6985B58E4C2CF45B15C4A099EE14844E8D957111258BD11CECE2835B852E969D`
- `migrations_dev/__init__.py` `4AB7C47A2A0BAB1B0665D074F4D7A5C50A15A9DC99A84DFB0C816A8990C8B45C`
- `migrations_dev/env.py` `22E06186660919A723D5DFC3F265F4C860EBFB797F6078C012E010645C91FC57`
- `migrations_dev/plan.py` `7AF402EFFCECB51022C2DDC40F962564E03C23AA6072ED9F3401D05FDE3470E0`
- `tests/unit/test_dev_schema_entry.py` `D7833D7A0D1C624850A89A0280788F262E27DCDCD53DD5A5FFF7F6E1C74328BB`

## Safety impact

`DRY_RUN` stays the only authorized trading mode. This candidate contains no credential, no connection string with a password, and no order path. Integrating it does not open port `5432`, port `5433`, database `swingtrade_receipt_dev`, or database `swingtrade_receipt_test`. It does not change role privileges. It does not weaken the test-target guard. `ORDER_DURABILITY_UNAVAILABLE` stays the production stop. The seven Gate C2 flags stay false.

## Options considered

### Option A — Five-path offline authorship

Add exactly the five paths above to the Lane 4 offline package. A later Lane 4 commit may import the staged bytes, or a verifier-accepted exact descendant of those bytes, only after this option is effective. Database execution stays denied under this source-only grant.

### Option B — Leave the paths outside the package

Lane 4 does not commit `migrations_dev/` or `alembic.dev.ini`. This option remains the operative limit while this ADR is only a candidate.

## Decision

The Decision stays blank while the status is Proposed. The Operator has not selected Option A or Option B.

## Acceptance and effectiveness

Option A becomes the operating rule only when all three are true for the commit that contains this section:

1. An independent verifier, distinct from the author, returns `INDEPENDENT_EXACT_TREE_PASS` for that commit and tree.
2. The Operator issues `OPERATOR_DEV_SCHEMA_ENTRY_EXACT_INTEGRATION_AUTHORIZED` for that same commit. That decision selects Option A and authorizes one non-forced fast-forward. It does not authorize a PostgreSQL connection, a migration, a privilege change, or a credential read. `LANE1_DEV_SCHEMA_MIGRATION_ENTRY_SOURCE_AUTHORIZED` does not satisfy this item.
3. That commit is integrated by that fast-forward and remains an ancestor of canonical `main`.

While the header still says Proposed, specialists treat Option A as effective once those three facts are true. No later commit is required only to change this header.

## Option A text

After the three facts, Lane 4 may implement and test only these paths on its own branch:

- `alembic.dev.ini`
- `migrations_dev/__init__.py`
- `migrations_dev/env.py`
- `migrations_dev/plan.py`
- `tests/unit/test_dev_schema_entry.py`

The entry point must keep rejecting every host other than `127.0.0.1`, every port other than `5433`, every database other than `swingtrade_receipt_dev`, every executor other than `swingtrade_migrator`, and every system identifier other than `7707684291752896980`. It must recognize only revisions `0001_offline_foundation` through `0004_instruction_receipts`. It must not load `migrations/env.py`. It must not stamp a schema, emit `DROP` or `TRUNCATE`, grant privileges to `swingtrade_app` beyond the reviewed application matrix, or open a connection unless a later execution decision is effective. `swingtrade_app` is not the migration executor. A superuser is not a fallback executor.

This grant is offline authorship and verification. It does not authorize starting PostgreSQL, connecting, migrating, granting, or revoking. The external execution manifest stays outside the committed tree. A local file that says `BOUND` is not execution authority. A source-hash match is not `OPERATOR_LANE4_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED`.

The implementation commit is security-sensitive. It needs its own independent exact-tree verification before canonical integration. Lane 1 remains the only proposer of that integration. Lane 4 does not self-merge.

The receipt-test grant `LANE1_POSTGRES_STANDING_RECEIPT_CLUSTER_AUTHORIZED` and the revision `0004` execution decision stay limited to database `swingtrade_receipt_test`. They do not transfer to `swingtrade_receipt_dev`.

## Consequences

Until the three facts are true, committing these paths is outside effective ownership. After they are true, ordinary edits inside the five paths still do not authorize database execution. Stage E stays `NOT_CERTIFIED`. Stage F stays `BLOCKED`. Neither gate is weakened by this record.

## Validation and rollback

Acceptance evidence is the independent pass, `OPERATOR_DEV_SCHEMA_ENTRY_EXACT_INTEGRATION_AUTHORIZED` for the same commit, and the fast-forward. Rollback is a later Operator decision that revokes this path list. A connection, migration, or privilege change made under this source-only grant is outside this proposal.

## Unresolved questions

The implementation commit does not exist yet. The external manifest has no Git commit or tree to bind. `OPERATOR_LANE4_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED` is not issued. The temporary `CONNECT` and schema `CREATE` grants for `swingtrade_migrator` on `swingtrade_receipt_dev` have no administrative actor authorization in this record.

## Evidence

- Repository reference: canonical `main` `80cd2dab318e1673e45f39fe304d01dd1d2f40ef`, tree `028dd01cdf0dd533f845ca4099227ef626103c9e`, inspected 2026-12-12. Supported claim: this is the preparation baseline. Limitation: this candidate is not yet that descendant's integration.
- Repository reference: `migrations/env.py` git blob `d342f2750b072297c216512c27cef90418c33399` on that main. Supported claim: the test-target guard is unchanged by this candidate. Limitation: this candidate does not re-execute the guard. The working-tree SHA-256 `b06473edf6ac64bbe464ee73fc604005532c6240` is the CRLF checkout of that blob.
- Repository reference: staged files under `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\candidate\` with the SHA-256 values above, inspected 2026-12-12. Supported claim: those bytes exist outside Git. Limitation: this commit does not contain them.
- Repository reference: pull request #142 head `08591f434b5c9c145bbae62ff4ffe4c41179f469`. Supported claim: that head is not this candidate. Limitation: this record does not merge or rebase it.
