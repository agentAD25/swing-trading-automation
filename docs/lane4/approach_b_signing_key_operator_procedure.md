# Approach B Operator-local signing-key procedure

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: Operator procedure. Not a provisioning action.
- Custody policy: `OPERATOR_LANE4_PG_SIGNING_KEY_CUSTODY_AUTHORIZED`

This procedure uses a hash-verified file under Windows PowerShell 5.1
and Python 3.13. It does not generate a production key in this
campaign. It does not pin `APPROACH_B_TRUST_ANCHOR_MODULUS`. It does
not authorize PostgreSQL.

The private key and passphrase must never be transmitted to Cursor,
committed to GitHub, printed in logs, or included in chat.

## Current Windows isolation finding

On this workstation, Cursor processes run as
`DESKTOP-OL6M08L\AlphaDrip`. The current agent session is the same
account. `D:\SwingTrade` grants that account full control. A
caller-supplied Cursor name is not isolation proof. Production
provisioning therefore fails closed until a separate Operator-controlled
Windows principal exists and the custody parent chain no longer grants
the Cursor account.

Required arrangement:

1. Create a dedicated local Windows account that Cursor does not use.
2. Sign in interactively as that account in a terminal that is not
   Cursor.
3. Place custody on a path whose parents do not grant
   `DESKTOP-OL6M08L\AlphaDrip`.
4. Keep Cursor running only as `DESKTOP-OL6M08L\AlphaDrip`.

Do not improvise a second command on the current shared account.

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

The provisioning file is:

`tests/unit/provision_pg_signing_key.py`

Safe Operator command, after that decision, from the verified checkout,
and only after the separate Operator principal exists:

```powershell
$Commit = "REPLACE_WITH_VERIFIED_COMMIT"
$Expected = "f2558134dad5db614a7c1e9100c6d0b64358831ffeaffdd9bb5adc4b93135486"
$Actual = (Get-FileHash -Algorithm SHA256 ".\tests\unit\provision_pg_signing_key.py").Hash.ToLower()
if ($Actual -ne $Expected) { throw "SCRIPT_HASH_MISMATCH" }
$Head = (git rev-parse HEAD).Trim()
if ($Head -ne $Commit) { throw "SOURCE_MISMATCH" }
$Dirty = (git status --porcelain)
if ($Dirty) { throw "SOURCE_MISMATCH" }
$env:PYTHONPATH = "$PWD;$PWD\src;$PWD\tests\unit"
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe `
  .\tests\unit\provision_pg_signing_key.py `
  --production `
  --expected-commit $Commit `
  --expected-script-sha256 $Expected
```

The script:

- refuses a caller-supplied `--cursor-identity`
- observes the current Windows SID and Cursor process-owner SIDs
- refuses Cursor environment markers
- refuses same-SID or unknown Cursor identity
- resolves custody paths and refuses reparse points and junctions
- refuses unexpected pre-existing custody state and overwrite
- verifies parent-directory access before key generation
- prompts for the passphrase with `getpass`
- writes a partial file, applies ACLs, then renames
- deletes usable key material if ACL or write verification fails
- verifies effective ACLs, including inherited entries
- refuses Cursor-agent access to the key
- recomputes the fingerprint independently
- refuses the Alpaca modulus
- writes one secret-free approval packet
- prints only stable refusal codes or the public packet
- leaves Approach A untouched

Expected public packet fields: `bits`, `exponent`, `fingerprint`,
`modulus`.

Disposable fixture tests cover isolation, spoofing, ACL, junction,
overwrite, partial write, Alpaca refusal, fingerprint mismatch, and
packet secrecy. Those tests are not production provisioning.

## Public trust-anchor pin

After the Operator reviews the fingerprint, a later security-sensitive
source commit may pin only:

- `migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_MODULUS`
- `migrations_dev.plan.APPROACH_B_TRUST_ANCHOR_FINGERPRINT`

The pin is source. Approach A stays closed. The pin commit is not
execution authority.

## Exact signing procedure for the future one-time authorization

Sign only after the pin commit is independently verified. Do not sign
against `5ae07b67a821be60e6ed276d630520c935ead1ec` or
`66910695921aef53ea0f14b3221d01845817608f`. Use the final pin commit,
tree, and runtime hashes.
