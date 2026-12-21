# Local Cursor execution responsibility matrix

Date: 2026-12-21
Local agent identity observed: `desktop-ol6m08l\alphadrip`
Interactive: true
Elevation: Medium Mandatory Level. Administrators group is deny-only.
Cloud-agent execution is a different identity and is not this matrix.

| Operation | Local Cursor agent | Deployed runtime | One-time operator |
| --- | --- | --- | --- |
| Read source, receipts, public campaign files | Yes | Yes | No |
| Classify signing-key format without unlocking | Yes | Yes | No |
| Query Windows PostgreSQL 5433 | Only with attended App Password; not unattended | After custody enrollment | Enroll PostgreSQL App Password once |
| Read Alpaca PAPER API Key ID / Secret | Targets exist; unattended service identity not proven | After identity-bound custody check | Confirm runtime identity access |
| Unlock original RSA key | No. Two unlocks failed. Do not retry | No | Lost-key recovery, not another original-password attempt |
| Generate replacement root key | No | No | Yes, after consolidated authorization |
| Pin replacement modulus | Source change only | Verify pin | Authorize replacement |
| Standing authorization issuance | Prepare only | Load signed policy | Issue decision |
| Unattended PAPER submission | No | After activation gates | Consolidated authorization |
| LIVE | Denied | Denied | Denied |

Launching a reviewed source-bound enrollment script is operator attendance
for that script's described scope. The agent must not simulate that launch.
