# Approach B Operator-local signing-key procedure

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: Operator procedure. Not a provisioning action.
- Custody policy: `OPERATOR_LANE4_PG_SIGNING_KEY_CUSTODY_AUTHORIZED`

This is the single reviewed procedure for later Operator-local key
provisioning, public-pin review, and one-time authorization signing.
It does not generate a production key. It does not pin
`APPROACH_B_TRUST_ANCHOR_MODULUS`. It does not authorize PostgreSQL.

The private key and passphrase must never be transmitted to Cursor,
committed to GitHub, printed in logs, or included in chat.

## Fixed cryptographic contract

- RSA-3072 or stronger
- Public exponent `65537`
- Signature: PKCS#1 v1.5 SHA-256 over canonical UTF-8 JSON
- Fingerprint: SHA-256 of the big-endian modulus bytes plus the
  exponent as four big-endian bytes, using
  `migrations_dev.plan.trust_anchor_fingerprint`
- Domain: `SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1`
- Policy: `OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED`
- Execution decision field:
  `OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_AUTHORIZED`
- Alpaca modulus fingerprint
  `82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88`
  is not a PostgreSQL trust anchor

## Operator-only provisioning

Perform every step in a terminal that is not an agent session.

1. Choose a directory outside the repository, every Cursor worktree,
   staging, and `D:\SwingTrade\PostgreSQL16\data`.
2. Create one encrypted PKCS#8 RSA-3072 key with exponent 65537.
   Read the passphrase with a local `getpass` prompt. Do not pass the
   passphrase as an argument or environment variable.
3. Remove inherited ACEs on the encrypted file. An ACL that still names
   the Windows identity Cursor uses is not isolation.
4. In that same independent terminal, load only the public numbers.
   Compute the fingerprint with
   `migrations_dev.plan.trust_anchor_fingerprint`.
5. Stop. Record the public modulus and fingerprint for later review.
   Do not pin source in this step.

A later separate Operator decision is required before any production
key is generated. This procedure does not itself authorize generation.

## Public trust-anchor pin

After the Operator reviews the fingerprint, a later security-sensitive
source commit may pin only:

- `migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_MODULUS`
- the matching fingerprint computed from that modulus and exponent
  `65537`

The pin is source. It is not an environment variable, caller argument,
or authorization-document field. Approach A `TRUST_ANCHOR_MODULUS`
stays `None`.

After pinning, re-verify the exact commit and tree, confirm
`STAGE_E_CERTIFIED` remains `False`, confirm
`DATABASE_EXECUTION_EFFECTIVE` remains `False`, and obtain a new
independent exact-tree verification. The pin commit is not execution
authority.

## Exact signing procedure for the future one-time authorization

Perform signing only after the pin commit is independently verified and
a later Operator execution decision names that commit and tree.

1. Confirm the checkout is clean and matches the independently verified
   implementation or pin commit and tree.
2. Confirm accepted migration SHA-256 values for revisions `0001`
   through `0004_instruction_receipts`.
3. Compute runtime SHA-256 values for `alembic.dev.ini`,
   `migrations_dev/__init__.py`, `migrations_dev/env.py`, and
   `migrations_dev/plan.py`.
4. Build the Approach B payload with the exact keys in
   `APPROACH_B_PAYLOAD_KEYS`, including host `127.0.0.1`, port `5433`,
   database `swingtrade_receipt_dev`, system identifier
   `7707684291752896980`, executor `swingtrade_migrator`,
   administrative actor `swingtrade_cluster_admin`, revision ceiling
   `0004_instruction_receipts`, and the reviewed grant matrix.
5. Canonicalize with `migrations_dev.plan.canonical_payload`.
6. Sign those bytes in the independent terminal with the encrypted
   private key. Do not export the private key.
7. Write only the JSON envelope `{"payload": ..., "signature": ...}`
   to a file outside the source tree.
8. The attended entry reads that file from
   `SWINGTRADE_DEV_SCHEMA_ONE_TIME_AUTHORIZATION`. The file is not
   authority without the pinned public key.

Until the production pin exists, `invoke_one_time_bootstrap()` returns
`TRUST_ANCHOR_ABSENT` for a syntactically complete document and does
not open PostgreSQL.
