# Lane 3A handoff to Lane 1 after operational-authority issuer repair

Lane 3A does not self-certify integration and does not merge canonical main.

## Identities

- Canonical `origin/main` at assignment review:
  `1505d594f5f69aeca5740378d5a149ab40cb089d` /
  `c9d179769a94fe021a553632ed3461e218a28db2`
- Parent integrated PR #192 merge of that tree
- This successor repairs issuer provenance on that parent

This repair descendant needs its own exact-tree verification. Prior PASS
artifacts, including PR #192, are not transferred.

## Closed gap

Integrated `load_operational_authority()` validated local JSON fields and
then constructed a trusted process object. An untrusted local writer could
create schema-valid `.lane3a-operational.json` with both authority booleans
True. The process HMAC sealed that untrusted object. File ACLs were not
checked. Copied or modified unsigned files minted OAuth and native custody
authority.

This successor requires:

- Human Operator PKCS#1 SHA-256 signature over the canonical decision
  payload, verified against the approved public identity
- Current Windows SID binding
- Local file custody check that refuses world-writable authority files
- Existing source SHA/tree, campaign, expiry, revocation, and Lane 3A
  credential-target enforcement

Unsigned, copied, modified, or caller-minted documents fail closed.
Production StatsEdge custody remains isolated.

## Operational-authority contract

- Design acceptance and operational permission are separate.
- Operator-signed `.lane3a-operational.json` is the only issuer of trusted
  operational proof.
- Caller booleans, Accepted ADR text, unsigned JSON, and one-send grants
  cannot mint that proof.
- Sender identity is checked against the authenticated Google profile and
  the Operator confirmation requirement.
- Production StatsEdge custody remains isolated.
- `TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED` remains False.
- Broker authorization remains False.
- `LIVE` remains denied.

## Remaining Operator / Lane 1 decisions

- Exact integration of this independently certified successor remains
  unauthorized until Lane 1 names it.
- Do not operate this repaired source before governed integration.
- After integration, the Operator must issue a source-exact signed
  operational-authority file for the integrated commit and tree.
- Sender confirmation remains pending authenticated Gmail profile evidence.
- Actual Google OAuth consent, Lane 3A-only enrollment, and real Gmail
  sending remain separate operational gates.
- One bounded Gmail test send is already authorized after those gates.

## Launch after integration and signed authority

```powershell
$ErrorActionPreference = "Stop"
Set-Location "<integrated-lane3a-worktree>"
powershell -NoProfile -File .\scripts\lane3a_commissioning_driver.ps1
```
