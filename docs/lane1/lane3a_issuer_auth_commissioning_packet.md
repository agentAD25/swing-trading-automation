# Lane 1 source-bound Lane 3A commissioning overlay

This overlay does not replace `docs/lane3a/COMMISSIONING_PACKET.md`. It
binds commissioning to the Lane 1 reconciled issuer-auth candidate, not
the specialist-only worktree. It does not perform OAuth, credential
writes, Gmail calls, broker submission, or `LIVE`.

Classification until the exact integration token is issued, independent
PASS is effective, Operator RSA signature is present, sender is
confirmed, and source-bound grants exist:

`LANE1_LANE3A_ISSUER_AUTH_REPAIR_CERTIFIED_INTEGRATION_AUTHORITY_PENDING`

plus

`LANE1_LANE3A_COMMISSIONING_SIGNER_SETUP_REQUIRED`

## Bound launch checkout

Do not launch from `D:\SwingTrade\lane3a-commissioning-driver` after
canonical integration unless that worktree is first updated to the
integrated SHA without copying ignored files.

Do not launch from `D:\SwingTrade\lane3a-trade-completion`.

Do not launch from the Gmail freeze workspace
`D:\swing-trading-automation` at `70e20d191d0f0abe9a5ad12562fafc2aaee2b63a`.

After the Operator issues the exact integration token and `origin/main`
fast-forwards, launch from a clean checkout of that integrated SHA.
Until then, inspect-only from this isolated worktree:

`D:\SwingTrade\lane1-p0-lane3a-issuer-auth-onto-fd568a2`

The driver prints HEAD commit and tree. A dirty worktree fails closed.
This overlay cannot embed the post-commit hash. Use the printed values.

Expected specialist blob after merge:

`src/swingtrade/lane3a/gmail_operational.py` =
`96fb2666dcbf214227a66330d7ae5ce054098f42`

Campaign: `LANE3A_COMMISSIONING`

Production StatsEdge target, never used:

`swing-trading/lane3/gmail/dev/refresh-token`

Lane 3A custody target:

`swing-trading/lane3a/gmail/dev/refresh-token`

## Recipient configuration (do not print addresses)

`RECIPIENT_UNCONFIGURED` was caused by a different worktree and working
directory, not by a schema mismatch and not by a different Windows user.

`load_mail_roles()` reads cwd `.lane3a.local.json` (gitignored). Keys
consumed: `approval_recipient`, `reply_address`, `sender_account`. Extra
keys are ignored. Placeholders ending in `@example.invalid` are treated
as unconfigured.

Observed on this workstation:

- Present in `D:\SwingTrade\lane3a-commissioning-driver` and
  `D:\SwingTrade\lane3a-trade-completion`: `approval_recipient`,
  `reply_address`, plus unused `outbound_transport` and
  `outbound_scope_preference`.
- Absent in those files: `sender_account`.
- Absent in this merge worktree and the freeze workspace: the file.

Do not copy the ignored file or any grant between worktrees. Recreate
`.lane3a.local.json` in the accepted launch checkout with the already
known recipient and reply identities. Add `sender_account` only after
the Operator confirms the authenticated Gmail mailbox. Do not re-ask
for the recipient address.

Until that local file exists in the launch cwd, inspect reports
`RECIPIENT_UNCONFIGURED`. After recipient/reply exist but sender is
empty, the next gate is `SENDER_UNCONFIRMED`.

## Signed operational authority

Unsigned JSON cannot mint trust. The loader requires PKCS#1 SHA-256 over
`canonical_operational_payload()` verified against
`PRODUCTION_PUBLIC_MODULUS` / exponent `65537`. An in-process HMAC is
only a post-auth seal.

Do not fabricate a signing key. Do not have the commissioning process
mint and verify its own Operator authorization. Use the existing
Operator RSA-3072 whose public modulus is `PRODUCTION_PUBLIC_MODULUS`.

Decision string:

`OPERATOR_LANE3A_OPERATIONAL_COMMISSIONING_AUTHORIZED`

Capability:

`LANE3A_OPERATIONAL_COMMISSIONING`

Signed keys, canonical JSON `separators=(",", ":")` and `sort_keys=True`:

`authorized_commit`, `authorized_tree`, `campaign_id`, `capability`,
`custody_authorized`, `custody_target`, `decision`, `expires_at`,
`oauth_enrollment_authorized`, `revoked`, `windows_sid`

File also contains `signature` as hex. Bind:

- commit and tree printed by the driver
- `campaign_id=LANE3A_COMMISSIONING`
- `custody_target=swing-trading/lane3a/gmail/dev/refresh-token`
- `oauth_enrollment_authorized=true`
- `custody_authorized=true`
- `revoked=false`
- `windows_sid` = current process SID from `current_windows_sid()`
- `expires_at` = Unix seconds, bounded attended window

Observed commissioning-user SID on this workstation (not a secret):

`S-1-5-21-3743536133-2908991368-2530198406-1001`

### Attended signing procedure

Run only after the launch checkout matches the independently verified
integrated SHA. Passphrase is typed at the terminal and is not stored.
Replace COMMIT, TREE, SID, and EXPIRY with the printed values.

```powershell
$ErrorActionPreference = "Stop"
Set-Location "<LAUNCH_CHECKOUT>"
$env:PYTHONPATH = (Join-Path (Get-Location) "src")
py -3 -c @"
from pathlib import Path
import json, getpass
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives import hashes
from swingtrade.alpaca_paper_grant import PRODUCTION_PUBLIC_MODULUS, PRODUCTION_PUBLIC_EXPONENT
from swingtrade.alpaca_paper_key_load import load_rsa_signing_key
from swingtrade.lane3a.gmail_operational import canonical_operational_payload, OPERATIONAL_DECISION, OPERATIONAL_CAPABILITY

key_path = Path(input('RSA private key path: ').strip())
fields = {
    'authorized_commit': input('commit: ').strip(),
    'authorized_tree': input('tree: ').strip(),
    'campaign_id': 'LANE3A_COMMISSIONING',
    'capability': OPERATIONAL_CAPABILITY,
    'custody_authorized': True,
    'custody_target': 'swing-trading/lane3a/gmail/dev/refresh-token',
    'decision': OPERATIONAL_DECISION,
    'expires_at': int(input('expires_at unix: ').strip()),
    'oauth_enrollment_authorized': True,
    'revoked': False,
    'windows_sid': input('windows_sid: ').strip(),
}
pem = key_path.read_bytes()
key = load_rsa_signing_key(pem, getpass.getpass('RSA Signing Key Password: '))
pub = key.public_key().public_numbers()
if pub.n != PRODUCTION_PUBLIC_MODULUS or pub.e != PRODUCTION_PUBLIC_EXPONENT:
    raise SystemExit('SIGNER_IDENTITY_MISMATCH')
payload = canonical_operational_payload(fields)
signature = key.sign(payload, padding.PKCS1v15(), hashes.SHA256())
document = dict(fields)
document['signature'] = signature.hex()
out = Path('.lane3a-operational.json')
if out.exists():
    raise SystemExit('OPERATIONAL_FILE_EXISTS')
out.write_text(json.dumps(document, indent=2), encoding='utf-8')
print('wrote .lane3a-operational.json')
"@
icacls .\.lane3a-operational.json /inheritance:r /grant:r "$($env:USERNAME):(R,W)"
```

Then inspect only:

```powershell
powershell -NoProfile -File .\scripts\lane3a_commissioning_driver.ps1
```

Expected until remaining gates clear: `FAIL_CLOSED` with the next unmet
gate, zero Gmail calls, zero broker submissions.

Send and reply grants are not auto-issued. After operational authority
is `EFFECTIVE` and sender is confirmed, an attended call to
`write_source_bound_grants()` may write `.lane3a-grant.json` using the
loaded trusted authority object. Do not write that file by hand as
unsigned JSON.

## Bounded procedure after integration and signature

1. Verify printed SHA/tree equals the independently verified integrated
   identity.
2. Recreate ignored `.lane3a.local.json` in that checkout. Do not copy.
3. Confirm sender identity (`OPERATOR_LANE3A_AUTHENTICATED_SENDER_IS_CONFIGURED_MAILBOX`).
4. Sign `.lane3a-operational.json` as above. Verify `EFFECTIVE`.
5. Google Desktop OAuth consent for `gmail.readonly` and `gmail.send`.
6. Dedicated Lane 3A Credential Manager enrollment only.
7. Attended source-bound send (budget 1) and reply-intake (LIST 2, GET 5)
   grants.
8. One source-bound Gmail request send.
9. Provider acknowledgment reconciliation. UNKNOWN is not retried.
10. One genuine reply.
11. Bounded reply intake.
12. Attended approval confirmation. Test replies are not economic
    approval.
13. Replay and duplicate denial.
14. Sanitized evidence. `executable_trade=false`.
15. Zero broker orders. `LIVE` denied.
16. Safe revocation/rollback of Lane 3A grants only.

No Gmail call until operational grants and human OAuth consent are
effective. Existing one-test-send authorization remains recognized and
does not grant OAuth enrollment or unrestricted mailbox reading.

## Preservation

- PAPER MARKET-close program and installed runtime stay on their current
  checkout. This overlay does not redeploy them.
- Production StatsEdge poller, selector `label:StatsEdgeSignals`, and
  freeze `70e20d19` stay unread and unmodified.
- Lane 2A and Lane 4A are not modified.
- No operational PostgreSQL migration.
