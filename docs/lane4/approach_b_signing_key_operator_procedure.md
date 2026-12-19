# Approach B Operator-local signing-key procedure

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: Operator procedure. Not a provisioning action.
- Custody policy: `OPERATOR_LANE4_PG_SIGNING_KEY_CUSTODY_AUTHORIZED`

This procedure replaces the earlier multiline `python -c` command.
PowerShell 5.1 must invoke a hash-verified file. It does not generate a
production key in this campaign. It does not pin
`APPROACH_B_TRUST_ANCHOR_MODULUS`. It does not authorize PostgreSQL.

The private key and passphrase must never be transmitted to Cursor,
committed to GitHub, printed in logs, or included in chat.

## Fixed cryptographic contract

- RSA-3072 or stronger
- Public exponent `65537`
- Encrypted PKCS#8 private key
- Signature: PKCS#1 v1.5 SHA-256 over canonical UTF-8 JSON
- Fingerprint: SHA-256 of the big-endian modulus bytes plus the
  exponent as four big-endian bytes
- Domain: `SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1`
- Alpaca modulus is not a PostgreSQL trust anchor
- Approach A `TRUST_ANCHOR_MODULUS` stays `None`

## Operator-only provisioning

Required approval text before generation:

`OPERATOR_LANE4_PG_SIGNING_KEY_PROVISIONING_AUTHORIZED`

Run only in a local Windows PowerShell 5.1 terminal that is not Cursor
and not a cloud-agent session.

The provisioning file is:

`tests/unit/provision_pg_signing_key.py`

After the independently verified commit is published, compute the file
SHA-256 and refuse to run if it differs.

Safe Operator command, after that decision, from the verified checkout:

```powershell
$Commit = "REPLACE_WITH_VERIFIED_COMMIT"
$Expected = "REPLACE_WITH_VERIFIED_SCRIPT_SHA256"
$Actual = (Get-FileHash -Algorithm SHA256 ".\tests\unit\provision_pg_signing_key.py").Hash.ToLower()
if ($Actual -ne $Expected) { throw "SCRIPT_HASH_MISMATCH" }
$Head = (git rev-parse HEAD).Trim()
if ($Head -ne $Commit) { throw "SOURCE_MISMATCH" }
$env:PYTHONPATH = "$PWD;$PWD\src;$PWD\tests\unit"
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe `
  .\tests\unit\provision_pg_signing_key.py `
  --production `
  --expected-commit $Commit `
  --cursor-identity "REPLACE_WITH_CURSOR_WINDOWS_IDENTITY"
```

The script:

- refuses Cursor or cloud-agent environment markers
- refuses production generation when the current Windows identity is
  the Cursor agent identity
- resolves the custody path, including junctions
- refuses repository, worktree, synchronized, database-data, and
  agent-accessible paths
- refuses overwrite of an existing key or packet
- prompts for the passphrase with `getpass`
- writes only under `D:\SwingTrade\operator-custody\pg-dev-schema`
- restricts the key ACL to the Operator identity, SYSTEM, and
  Administrators
- verifies the effective ACL text
- recomputes the fingerprint independently
- refuses the Alpaca modulus
- writes one secret-free approval packet
- leaves Approach A untouched

If Cursor and the Operator share one Windows identity, production
provisioning fails closed with `CURSOR_IDENTITY_NOT_ISOLATED`. Do not
improvise a second command. Do not run this procedure in Cursor.

Disposable fixture tests cover path refusal, overwrite refusal, ACL
refusal, Alpaca refusal, fingerprint recomputation, and packet secrecy.
Those tests are not production provisioning and were not executed as a
production sitting on the Operator workstation.

## Public trust-anchor pin

After the Operator reviews the fingerprint, a later security-sensitive
source commit may pin only:

- `migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_MODULUS`
- `migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_FINGERPRINT`

The pin is source. Approach A stays closed. The pin commit is not
execution authority.

## Exact signing procedure for the future one-time authorization

Sign only after the pin commit is independently verified. Do not sign
against `5ae07b67a821be60e6ed276d630520c935ead1ec`. Use the final pin
commit, tree, and runtime hashes.
