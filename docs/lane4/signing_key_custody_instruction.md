# Signing-key custody instruction

- Recorded: 2026-12-13
- Status: Operator instruction, branch-local evidence
- Decision: `OPERATOR_LANE4_PG_SIGNING_KEY_CUSTODY_AUTHORIZED`
- Effect: the custody policy below is accepted for PostgreSQL development-schema authorization only

This file records the Operator instruction on the Lane 4 branch. `docs/CURRENT_STATE.md` is coordinator-owned. Lane 1 records the instruction there when it accepts this evidence. This record does not backdate an earlier approval. It does not issue `OPERATOR_LANE4_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED`, a public-modulus pin, a database grant, or `OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED`.

The agent must not generate, read, export, decrypt, copy, or sign with the production private key.

## Accepted policy

- RSA keypair of at least 3072 bits.
- Public exponent 65537.
- PostgreSQL development-schema authorization purpose only.
- No Alpaca signing-key reuse.
- Encrypted private-key material.
- Operator-controlled strong passphrase.
- No persistent unencrypted private-key material.
- Private-key storage outside Git, Cursor worktrees, staging directories, and PostgreSQL data directories.
- Operator-controlled file permissions with inheritance removed.
- A Windows ACL under Cursor's own Windows identity is not isolation from Cursor.
- Passphrase entered only in an independently controlled local terminal.
- No private key or passphrase in Cursor, chat, logs, environment variables, command-line arguments, or repository files.
- No unattended signing service.
- Revocation, replacement, and destruction stay explicit Operator actions.

`TRUST_ANCHOR_MODULUS` stays `None`. `STAGE_E_CERTIFIED` stays false. `DATABASE_EXECUTION_EFFECTIVE` stays false. `CAMPAIGN_STATE_PATH` stays empty.

## Operator-only provisioning

Run this in a terminal that is not an agent session. Do not paste the passphrase or the private key back into Cursor.

1. Choose a directory that is outside the repository, outside every Cursor worktree, outside staging, and outside `D:\SwingTrade\PostgreSQL16\data`.
2. Create the encrypted PKCS#8 file there with RSA 3072 and exponent 65537. Read the passphrase with `getpass`, not with an argument or an environment variable.
3. Remove inherited ACEs on that file. An ACL that still names the same Windows identity Cursor uses is not isolation.
4. In that same independent terminal, load only the public numbers and compute the fingerprint with the repository function `migrations_dev.plan.trust_anchor_fingerprint`: SHA-256 of the big-endian modulus bytes plus the exponent as four big-endian bytes.
5. Stop at that fingerprint. Review it before any later decision names it. Do not set `TRUST_ANCHOR_MODULUS` in this step.

Replacement writes a new encrypted file and retires the old fingerprint only by a later Operator decision. Destruction deletes the encrypted file from the Operator-chosen directory and does not place the key or passphrase in Git, chat, or logs.
