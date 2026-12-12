# ADR-0014: Local Gmail research-candidate delivery

- Status: Accepted
- Date: 2026-12-12
- Sole Phase 1 decider: Human Operator
- Scope: Privacy-minimized, non-executable local research output for
  read-only Gmail classification
- Supersedes: None
- Superseded by: None

## Context

Scheduled `poll-once` classifies newly acquired messages into
research-watchlist labels and operator research classes, then discards
the in-memory report. `health.json` stores only operational counts.
The HMAC Gmail checkpoint stores completed provider IDs and is not a
research store. Task Scheduler does not retain stdout.

Accepted ADR-0003 remains the economic-instruction retention policy
`HASH_PROVIDER_REF_FIELD_EVIDENCE`. It does not authorize a Gmail-derived
research file. This record authorizes a **separate** local research-output
capability. It does not amend ADR-0003.

Operator decision `OPERATOR_ADR0014_GMAIL_RESEARCH_DELIVERY_OPTION_A_ACCEPTED`
selects Option A below. This is development authorization only. It does
not deploy Windows, call Gmail, merge source, or enable `LIVE`.

## Safety impact

Records are non-executable Operator review artifacts.
`economic_dispatch=False` and `order_intent=NONE` stay mandatory on every
record. The store is not a second Gmail checkpoint, an order queue, or a
broker ledger. Raw bodies, subjects, senders, mailbox identity, raw
provider IDs, OAuth material, HMAC keys, page tokens, unfiltered spans,
and broker-account data are forbidden. Fail closed on tamper, ACL
failure, and capacity exhaustion. A delivery failure must not mark the
provider message complete.

## Options considered

### Option A — Minimal local research-candidate delivery

Persist HMAC-sealed, allowlisted records under the existing Windows-user
path `%LOCALAPPDATA%\swing-trading\lane3\gmail\` (campaign directory).
Identity is HMAC-SHA256 over classification fields plus the content
digest as **HMAC input only**; the digest and Gmail IDs are not stored.
Retention is 30 days from local processing. Maximum 2048 unexpired
records. Expired records may be purged with an auditable count. Unexpired
records are never discarded to make room; capacity exhaustion fails
closed and leaves the Gmail checkpoint unchanged.

Ordering for an eligible completed message:

1. Retrieve and classify.
2. Construct a sanitized candidate when policy requires persistence.
3. Persist and verify the HMAC record.
4. Acknowledge the durable write.
5. Only then mark the provider ID complete in the existing checkpoint.

A crash between 3 and 5 is recovered on the next poll by idempotent
identity match, then checkpoint. Historical commentary and company-name
rows do not persist.

A minimum certified-pilot hook passes an `AcquiredMessage` into the
delivery module before `on_completed`. Public authorization must name the
new source commit together with this source. Integrating the pilot alone
fail-closes `_require_live_anchor()`.

Benefits: Operator-accessible research, crash-safe with the existing
checkpoint, ADR-0003 unchanged. Costs: certified pilot blob changes;
live polling fail-closes until matching public authorization is
integrated with this source.

### Option B — Best-effort write after checkpoint

Write from `gmail_local_connect.py` after `execute_trusted_runtime`
returns. A crash loses classification because completed IDs are not
re-fetched. Rejected: it cannot meet crash-safe delivery.

### Option C — No persistence

Operator must run attended inventory. Rejected: it does not meet the
unattended delivery goal.

## Decision

On 2026-12-12 the human Operator issued
`OPERATOR_ADR0014_GMAIL_RESEARCH_DELIVERY_OPTION_A_ACCEPTED` and selected
Option A. Option A becomes the effective policy only when this commit is
independently verified, the Operator authorizes exact canonical
integration of the independently verified source **together with** its
matching public-authorization amendment, and that combined candidate is
an ancestor of canonical `main`. This acceptance does not deploy the
Windows runtime, amend private authorization, call Gmail, reset
checkpoints or budgets, change Task Scheduler, or authorize `LIVE`.

## Consequences

- Certified Gmail source blob changes.
- Public JSON must later name the new source, tree, blob, and verifier
  in the same canonical integration as this pilot.
- ADR-0003 stays Accepted and unchanged.
- Draft PR #127 classification labels are consumed, not rewritten.
- Already-checkpointed provider IDs are not reread; they will not appear
  in this store unless a later Operator decision authorizes replay.

## Operator inspection

The Operator inspects records locally with the existing Windows Python
runtime and `research-status`. That path authenticates the local grant,
opens the HMAC-sealed store, and prints allowlisted fields only:
record identity, processing time, derived age, coarsened received date,
supported tickers, research labels, completeness, article-access
limitation, instrument confidence, missing-field codes, ambiguity codes,
and human-review eligibility. Raw mailbox identity, subjects, senders,
bodies, spans, provider IDs, OAuth material, and page tokens are
refused. Age is computed at inspect time from `processed_at_unix`.

## Implementation details (2026-12-12 hardening)

Windows publication writes an empty temporary file, applies restrictive
ACLs to the directory and that empty file, then writes the payload,
re-verifies the temporary ACL, and replaces. Destination ACLs are
verified after replace. SYSTEM and Administrators remain; Everyone,
Authenticated Users, BUILTIN\\Users, and other unexpected explicit ACEs
fail closed. An ACL failure is not a successful delivery.

Physical expiration: `inspect()` and each authorized poll call
`maintain()` so cleanup does not depend on a new research candidate.
`expired_removed` is this cycle's physical deletions. `expired_purged`
is the durable cumulative count. Unexpired rows are not rewritten unless
a purge or identity upsert requires a new sealed document.

Physical 30-day deletion is guaranteed only when an authorized local
process opens the store (poll-once or research-status), the Windows user
session can run, and the grant/key is available. Offline hosts, missed
Interactive scheduled runs, and unavailable user sessions delay physical
removal until the next successful local open. View filtering and physical
removal are distinct; this limitation is not a silent weakening of the
30-day policy.

A sidecar HMAC seal records that a store was published. It stores no
provider IDs and is not a second ingestion checkpoint. Store missing
with seal present fails closed. Deleting both the store and the seal is
indistinguishable from first-run; already-completed provider IDs are
not reread. Stronger deletion detection would require a policy expansion
or checkpoint coupling and is not implemented.

HMAC identity remains content-level: classification fields plus the
content digest as HMAC input. Distinct provider IDs or received dates
with identical content and classification share one record. That is
crash-safe content idempotency, not message-level uniqueness. Adding an
HMAC of the provider ID as additional input would be an Operator
identity change and is not applied here.

## Forward recovery

Interrupted `.tmp` write: the prior HMAC file remains the store. The
temporary file is not loaded. The next authorized poll writes a new
temporary file and replaces it.

Interrupted replace after a verified write: the next poll reconstructs
the candidate from the in-memory `AcquiredMessage`, matches the HMAC
identity, and does not create a second record. Checkpoint completion
then proceeds.

Interrupted checkpoint after a verified research write: the next poll
re-fetches the uncompleted provider ID, reconstructs the candidate,
idempotently acknowledges the existing record, and then completes the
Gmail checkpoint. The research store is not a second checkpoint.

## Validation and rollback

Acceptance evidence is the offline research-delivery suite, existing
Gmail contract tests, Ruff, and independent exact-tree verification of
the source commit. Rollback is reverting the source and leaving public
JSON bound to Commit S `b78b5448b596f9aa8db50d92739512ce706dcce0`.
Rollback does not authorize a mailbox call or an order path.

## Unresolved questions

- Windows Task Scheduler remains Interactive-only until a separate
  unattended-logon decision.
- One-time replay of already-checkpointed messages is not authorized.

## Evidence

- Title: Operator ADR-0014 Option A acceptance
- Canonical reference: Operator instruction
  `OPERATOR_ADR0014_GMAIL_RESEARCH_DELIVERY_OPTION_A_ACCEPTED`
- Access date: 2026-12-12
- Claim supported: authorize minimized local research-candidate
  persistence with crash-safe delivery before Gmail checkpoint
  completion, without amending ADR-0003.
- Limitation: development authorization only; not Windows deployment.
