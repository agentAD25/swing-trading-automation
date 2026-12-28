# Lane 3A handoff to Lane 1 after accepted-ADR commissioning repair

Lane 3A does not self-certify integration and does not merge canonical main.

## Identities

- Canonical `origin/main` at assignment review: `e95fe0c45b6ca0c50e298322372c4c835e277d49` /
  `77f005fce92215c6b4ec2c9e1a7680f3f70dff0f`
- Parent published PR #190 head:
  `abbcc40848f04e2757d8246ab5fe07909e7f475d` /
  `cf0d49039c8818e5a1cab4d98766009041e9e0cb`
- Failed combined source:
  `167eddda39390455f016890b07a1976d523f8db5` /
  `3844a178e35343ab634ddb2a4150835f7dac59bf`
- Independent failure record: `d9f8525a-6deb-43fd-9a05-a17ff17c81d2`

This repair descendant needs its own exact-tree verification. Prior PASS
artifacts, including `7419ad2` and `abbcc408`, are not transferred.

## Closed gaps

1. The three combined-suite tests no longer unconditionally expect
   `ADR0019_PROPOSED`. Proposed ADR still denies commissioning. Accepted ADR
   clears only the design-policy gate.
2. Accepted ADR-0019 cannot open native custody, start OAuth, exchange
   tokens, write a refresh token, or issue send/reply grants.
3. Operational authority is a separately authenticated, source-exact ignored
   file. Missing, stale, revoked, or wrong-source authority fails closed.
4. The driver no longer auto-creates send/reply grants.
5. `FileSendLedger.save()` is atomic and fail-closed. A torn write cannot
   erase an UNKNOWN attempt and permit another send.

## Operational-authority contract

- Design acceptance and operational permission are separate.
- `.lane3a-operational.json` is the only issuer of trusted operational proof.
- Caller booleans, Accepted ADR text, and one-send grants cannot mint that
  proof.
- Sender identity is checked against the authenticated Google profile and
  the Operator confirmation requirement.
- Production StatsEdge custody remains isolated.
- `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED` remains False.
- Broker authorization remains False.
- `LIVE` remains denied.

## Remaining Operator / Lane 1 decisions

- Exact integration of this independently certified successor remains
  unauthorized until Lane 1 names it. Lane 1 preserves the Accepted
  ADR-0019 Option A record from `828ab105` during reconciliation.
- This specialist branch keeps `docs/adr/0019-lane3a-offline-windows-credential-custody.md`
  Status Proposed and does not rewrite that Lane 1 record.
- Sender confirmation remains pending authenticated Gmail profile evidence.
- Operational authority, actual Google OAuth consent, Lane 3A-only
  enrollment, and real Gmail sending remain separate operational gates.
- One bounded Gmail test send is already authorized after those gates.

## Launch

```powershell
$ErrorActionPreference = "Stop"
Set-Location "D:\SwingTrade\lane3a-commissioning-driver"
powershell -NoProfile -File .\scripts\lane3a_commissioning_driver.ps1
```

While this branch's ADR-0019 file remains Proposed, the driver exits 2,
reports `ADR0019_PROPOSED`, and makes zero Gmail or credential calls.
When the ADR file is Accepted, the driver still exits 2 until the next
operational gate is effective.
