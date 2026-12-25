# Lane 3A handoff to Lane 1 after commissioning-driver repair

Lane 3A does not self-certify integration and does not merge canonical main.

## Identities

- Canonical `origin/main`: `7f27241e181f0ccbbd8941330faa7c3a24d6dbd2` /
  `35598d2f9c89116e441311f7db7a1082244a7616`
- Named assignment baseline main: `f081791705498fff14bf064e9ef2357307f83ad4` /
  `017fc4cd055a7b53346f41f92aa599fe75b07010`
- Original PR #185: `c214937ca5225047dc1733cf5b2dd95bd4834023` /
  `468281e60b023d669cdd7c9c18133c9392a32dfb`
- Lane 1 reconciled candidate, unmodified:
  `92613935bbe6a91db4432a05ee146a552116c0ae` /
  `6291188530ce75543a3fcf8c3c5c963ffe8ce26d`
- Certified executable predecessor:
  `7419ad227148a3313a69b2a153490240445e6f6d` /
  `38a942c54a015048a12cf9c5dbae62b4ada5de8c`
- Predecessor verifier: `0661837f-7a01-4fbd-90a8-9cf5b1ddc440`
- Parent published packet bind:
  `744cb5c9ebd350000d9fbfcdab7835bf771910b2` /
  `56f2b0ee024ad8d0f32f8ed8efc833518320705d`

This policy-continuity descendant needs its own exact-tree verification.
Prior PASS artifacts are not transferred.

## Closed gaps

1. Attended PowerShell 5.1 driver:
   `scripts/lane3a_commissioning_driver.ps1`
2. Durable live GET/list budget on `LiveGmailPort`, including direct calls.

## Remaining Operator / Lane 1 decisions

- Exact integration of this independently certified successor remains
  unauthorized until Lane 1 names it. Lane 1 preserves the Accepted
  ADR-0019 Option A record from `828ab105` during reconciliation.
- This specialist branch keeps `docs/adr/0019-lane3a-offline-windows-credential-custody.md`
  Status Proposed and does not rewrite that Lane 1 record.
- Sender confirmation remains pending authenticated Gmail profile evidence.
- Actual Google OAuth consent, Lane 3A-only enrollment, and real Gmail
  sending remain separate operational gates.
- One bounded Gmail test send is already authorized after those gates.

## Launch

```powershell
$ErrorActionPreference = "Stop"
Set-Location "D:\SwingTrade\lane3a-commissioning-driver"
powershell -NoProfile -File .\scripts\lane3a_commissioning_driver.ps1
```

While this branch's ADR-0019 file remains Proposed, the driver exits 2,
reports `ADR0019_PROPOSED`, and makes zero Gmail or credential calls.
The Operator already issued Option A as design/policy; that is not a
missing design decision.
