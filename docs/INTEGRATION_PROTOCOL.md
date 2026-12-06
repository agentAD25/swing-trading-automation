# Integration Protocol

Lane 1 (Integration / Coordinator) is the only lane authorized to propose
integration of certified specialist work into canonical `main`. No automatic
merge is permitted merely because CI is green. No specialist may self-certify
and self-integrate.

## Preconditions

- `docs/CURRENT_STATE.md` still denies credentials, broker/account/network
  activity, TradeStation `SIM`, and `LIVE` unless a later explicit Operator
  authorization expands those gates.
- Safety prohibitions in `docs/AGENT_AUTHORITY.md` and `.cursor/rules/` remain
  non-overridable.
- Candidate work respects lane ownership in `docs/WORKSTREAM_OWNERSHIP.md`.

## Mandatory steps before integration

1. **Fetch current GitHub state.** Refresh `origin/main` and the candidate PR
   refs. Do not trust chat-reported SHAs alone.
2. **Attest canonical main SHA/tree.** Record exact commit and tree hashes.
3. **Attest candidate PR SHA/tree.** Record exact head commit and tree hashes.
4. **Verify workstream ownership.** Candidate changes must belong to the
   claiming lane; shared-file edits need reconciliation notes.
5. **Verify no unauthorized scope expansion.** Reject credential, broker auth,
   paid infra, remote migration, or LIVE-capable paths unless explicitly
   authorized in current state.
6. **Verify accepted contract compatibility.** Proposed ADRs are not Accepted.
   Accepted ADRs on main remain authoritative.
7. **Verify required tests.** Record commands and outcomes; skipped tests stay
   skipped and are never reported as passed.
8. **Verify independent adversarial verification.** Implementer and verifier
   must be distinct.
9. **Verify environmental skips and inherited evidence.** Cloud/local Postgres
   gaps and inherited PASS artifacts must be labeled honestly.
10. **Verify secret and safety scans.** No secrets in Git, chat, logs, or PR
    descriptions; no LIVE path; no unauthorized network auth.
11. **Verify dependency closure.** Open `BLOCKING` dependencies in
    `docs/WORKSTREAM_DEPENDENCIES.md` that apply to the candidate must be
    resolved with evidence or explicitly waived by Operator authority.
12. **Determine ancestry.** Prefer candidates that contain current main.
13. **Prefer exact fast-forward where possible.** Preserve certified trees.
14. **Never silently rewrite a certified tree.** No squash/rebase/force-push of
    certified evidence to manufacture a clean merge.
15. **If main diverged, stop for reconciliation.** Classify the difference;
    never overwrite unexpected changes.
16. **Integrate only after explicit authorization.** Operator authorization is
    required for material merges affecting safety or architecture.
17. **Verify local/origin/GitHub identity.** Local tip, `origin`, and GitHub API
    must agree after push.
18. **Record integration evidence.** Append `docs/ENGINEERING_JOURNAL.md` and
    update `docs/CURRENT_STATE.md` with exact SHAs/trees and mechanism.
19. **Update workstream status.** Set lane state and certification fields in
    `docs/WORKSTREAM_STATUS.md`.
20. **Preserve historical auditability.** Keep superseded PRs (for example PR
    #19) readable; do not reconstruct them as current authority.

## Conflict handling

- Shared-file collisions across lanes → reconcile explicitly or return
  `CROSS_WORKSTREAM_CONTRACT_CONFLICT`.
- ADR number collisions → accepted main ADR wins; conflicting Proposed numbers
  on stale branches remain non-authoritative (PR #19 vs accepted ADR-0003).
- Conversation vs contract → contract wins.

## Specialist reconciliation contract

Shared files on canonical `main` (`docs/CURRENT_STATE.md`, `docs/ENGINEERING_JOURNAL.md`, `docs/WORKSTREAM_STATUS.md`, `docs/WORKSTREAM_DEPENDENCIES.md`, `docs/adr/`, and this protocol) stay coordinator-owned. Branch-local evidence stays specialist-owned until Lane 1 accepts it onto `main`.

Each specialist owner must:

1. Keep the existing branch and PR. Do not recreate the branch, force-push, or rebase away certified history.
2. Merge the then-current `main` with a normal merge commit or an equivalent descendant that preserves both parents. Do not force-push.
3. Resolve only that lane's conflicts. Keep main's governance sentences. Append specialist evidence. Do not drop ADR-0003 Accepted, `DRY_RUN`-only, or `LIVE` unauthorized statements.
4. Do not accept Proposed ADRs and do not mark another lane's `DEP-*` resolved.
5. Obtain a fresh independent verification of the exact reconciled SHA and tree before asking Lane 1 to integrate.
6. Avoid writing the branch while Lane 1 is writing that same branch. Lane 1 does not edit specialist branches during coordination checkpoints.

Current owners:

- Lane 2: reconcile draft PR #22 (`cursor/p2-ts-provider-evidence-99c1`) head `330c47c40249fdf4e1f2a1bf3fa61e36e05ae4fc`. Its merge-base with main `8a17bec501df94238fe7588f84f7f1f51fee8baf` is `5a04c5eadd5b61dcf7153cc46fdf363c6ff8029d`. It does not contain that main tip. `DEP-TS-001`, `DEP-TS-002`, `DEP-TS-003`, and `DEP-TS-004` stay open. Do not accept ADR-0005 during that reconcile.
- Lane 3: PR #21 is MERGED at `2c895291a3b4282f8cf5c7426c705bfdab365c47`. `DEP-GMAIL-001` stays open. Do not start Gate B from that merge.
- Lane 4: draft PR #24 (`cursor/db-dep-db-002-verify-c385`) tip `d491c3434872fac88b1c5be28281dce94ea11a8b` contains attested main `8cef3d7fe3fa57ec5138e64fc96ee2dbeb0f3829`. If a later coordinator commit advances `main` past that attestation, merge that tip without opening a second PR. `DEP-DB-001` and `DEP-DB-002` stay open. Do not self-merge.

Documentation-only eligibility is not operational authorization.

## Autonomous specialist operation

ADR-0010 is Proposed. Until the three acceptance facts in that ADR are true, this section does not change the mandatory integration steps and ADR-0009 remains the development rule.

After those facts, ordinary commits inside the ADR-0010 packages are not integration events. They do not need an Operator decision or a current-state item. Lane 1 batches completed milestones into one verification and, where the merge is materially consequential, one Operator decision. Security-sensitive candidates still need an independent verifier distinct from the author. Specialists do not self-merge. A standing-access decision named in ADR-0010 is not implied by a development commit.

## Connectivity autonomy

The preceding section is the pre-acceptance text of ADR-0010. ADR-0010 development authority is effective for commit `92ea9527236647773312d0713c76da418bd2fcfc`, verifier `bc-a78f0a1c-aaa9-5c1f-b3df-df2d3f27ea11`, and Operator decision `OPERATOR_AUTONOMOUS_LANES_2_3_4_EXACT_INTEGRATION_AUTHORIZED`. ADR-0011 is Proposed. Until its three acceptance facts are true, the expanded packages and direct-grant procedure are not authority.

After those facts, ordinary work inside the expanded packages is not an integration event. The Operator may issue one named attended grant directly to the owning specialist. That grant does not require a Lane 1 relay or a commit per attempt. Canonical integration of a security-sensitive milestone still needs one independent verification and, where the merge is materially consequential, one Operator decision. Specialists do not self-merge. The capability registry does not authorize runtime access.

## Alpaca PAPER validation campaign

ADR-0012 Option A is the effective Alpaca PAPER policy by Operator decision
`OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED` and the
fast-forward of `0ce3712c05316c198743592de6fbd38f0c89ba25`. Signed
operational activation has not occurred. PR #92 campaign-read source is an
ancestor of canonical `main`: independently verified commit
`ac6d6fec6e6f0f098b8335cc51f2e94bec93f805`, tree
`caefea991e7cb50346ef34799954f10a1a24ba94`, Operator decision
`LANE1_PR92_CAMPAIGN_READ_EXACT_INTEGRATION_AUTHORIZED`, verifier
`0d227d55-5bd8-426c-8d16-d410ecea86c8`. PR #92 head
`99faa05e31a4c9ce8b4ecf489ea1f04493804fe1` is an ancestor of that commit.
Do not merge GitHub PR #92 again. ADR-0010 development authority already
covers ordinary Lane 2 `alpaca_paper*` work. ADR-0011 is not required. This
section does not change Lane 3 or Lane 4 authority.

Lane 1 coordinates Lane 2 by exception after this policy is on `main`.
Ordinary implementation, repairs, tests, and permitted campaign operations
are not Lane 1 approval events. Lane 1 still proposes canonical integration
of independently verified security-sensitive source, records that
integration, and returns on shared-contract conflict, envelope expansion, or
a safety-boundary change.

The stages are distinct: policy preparation, exact-candidate Operator
approval, canonical integration, technical readiness, and signed operational
activation. The fourteen-day window starts at signed operational activation.

Independent exact-tree verification, the Operator decision, and canonical
ancestry are now true for `0ce3712c05316c198743592de6fbd38f0c89ba25`. The
named campaign is the sole Alpaca PAPER policy authority for its duration.
For that duration only it satisfies or supersedes
`LANE1_ALPACA_STANDING_PAPER_ACCOUNT_READ_AUTHORIZED` and
`LANE1_ALPACA_STANDING_PAPER_ORDER_AUTHORIZED`. Outside the campaign those
capabilities remain denied. No additional Operator decision is required for
each approved endpoint, permitted retry, order-status query, cancellation, or
replacement while the campaign remains operationally effective and ADR-0012
gates are satisfied.

Those policy facts do not themselves permit a credential read or an Alpaca
request and do not start the fourteen-day window. Production account-read,
request-budget reservation and initialization, campaign preflight, and
signed campaign validation use `authorize_campaign()`. Operational use still
requires a trusted public modulus in independently verified source, matching
signed campaign and revocation bundles, approved Windows identity and PAPER
account, and ADR-0008 credential targets. Installing that modulus is a Lane 2
source change of `PRODUCTION_PUBLIC_MODULUS` in
`src/swingtrade/alpaca_paper_grant.py`. It needs independent exact-tree
verification and ordinary security-sensitive canonical integration.
Production `authorize_campaign()` accepts no caller-supplied verification
key, path, clock, or authorization boolean. No environment variable, runtime
override, or fabricated grant may substitute. Read-only use is independent of
order execution. Order mutations remain unavailable while
`ORDER_DURABILITY_UNAVAILABLE` is the production stop. Lane 4 owns durable
`client_order_id` correlation. Lane 1 does not assign that work and consumes
the handoff when Lane 4 independently completes it.

PR #92 campaign-read source is integrated. A later Lane 2 trust-anchor source
change still requires ordinary exact-tree verification. It does not require a
new campaign grant. Keep the Lane 1 ADR-0012 integrator blob over any earlier
specialist copy. Specialists do not self-merge. `LIVE` remains unauthorized.
`DRY_RUN` is not redefined. The seven Gate C2 flags stay false.

## Serialized canonical integration

This paragraph restates the existing procedure. It does not create a new
approval cycle, grant operational authority, or change GitHub permissions
or branch protection.

Parallel specialist development continues independently. Only canonical
integration is serialized through Lane 1, with one active cooperative
reservation at a time. Specialists submit integration-ready evidence
packets; they do not direct the Operator to GitHub-merge pull requests
into canonical `main`. Exact-tree independent verification and explicit
Operator approval remain mandatory before mutation. Mandatory protocol
steps 18 and 19 complete before reservation release. Queue state grants
no merge or operational authority. Cooperative exclusivity is
`CANONICAL_WRITER_COOPERATIVELY_CONFIRMED_BY_OPERATOR` and is not
technically enforced. Intermediate evidence stays branch-local until
Lane 1 consolidates it at integration.

## Non-goals

- Automatic merging of draft PRs #21 or #22 from this protocol document alone
- TradeStation, Gmail, or Supabase authentication during governance bootstrap
- Paid database provisioning
- Custom runners that hide skips or invent evidence
