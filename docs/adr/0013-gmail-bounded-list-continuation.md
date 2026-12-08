# ADR-0013: Bounded Gmail list continuation

- Status: Accepted
- Date: 2026-12-08
- Sole Phase 1 decider: Human Operator
- Scope: Read-only Gmail listing beyond the newest fifty provider IDs
- Supersedes: None
- Superseded by: None

## Context

Certified `gmail_readonly_pilot.py` blob
`65210fffcea9bbff1a7eea5a47faf56c6692fbfd` lists at most five pages of ten
IDs per poll and restarts from the newest page every time. Offline tests
proved an unseen ID on page six is never fetched while the newest fifty
IDs remain checkpointed. Live `GMAIL_IDEMPOTENT_REPLAY_PASS` with
`skipped=48` is not proof the selector is exhausted. Silent lexicographic
truncation at 512 completed IDs can discard valid identities.

Operator decision `LANE3_GMAIL_CERTIFIED_SOURCE_CHANGE_REQUIRED` accepted
that finding and authorized offline implementation without deployment.

## Safety impact

The change stays inside `gmail.readonly`, the approved selector, DRY_RUN,
`economic_dispatch=False`, and `order_intent=NONE`. It does not call Gmail
from Cursor, alter the Windows task, expand OAuth, or enable broker or
`LIVE` paths. A leftover page token is HMAC-sealed in the existing
checkpoint. Health records do not store page tokens, message IDs, bodies,
or mailboxes. Exhausting the five-page window is not classified as mailbox
completion.

## Options considered

### Option A — Persist a resume token in the existing checkpoint

Each poll lists the newest page first. If that page contains unseen IDs,
newest mail is fetched and the stored backlog cursor is kept. If the
newest page is all skipped, remaining pages of the same five-page bound
follow the sealed resume token. A leftover token is saved. A missing
`nextPageToken` clears the cursor and is the only mailbox-complete
signal. An expired resume token is dropped and newest listing continues.
Completed IDs are never silently truncated. The HMAC checkpoint is
versioned (`version=2`) with a ceiling of 8192 completed provider IDs.
That bound covers one 90-day grant of worst-case 10-message polls every
four hours (5400) plus the existing backlog and headroom. File size stays
under a few hundred kilobytes. A full checkpoint is refused before
message-body retrieval. This is not unlimited durability.

Benefits: eventual older discovery, newest priority, restart safety,
unchanged GET/token ceilings. Costs: the certified pilot blob changes
and live polling fail-closes until a matching public-authorization
amendment is integrated with this source.

### Option B — Raise `_LIST_PAGES` only

Raising the per-poll window still restarts from the newest page, so a
large checkpointed prefix still starves older IDs.

## Decision

On 2026-12-08 the Operator issued
`OPERATOR_ADR0013_OPTION_A_ACCEPTED` and selected Option A — Bounded
Gmail List Continuation. The original Proposed text remains an ancestor
of this file. Option A becomes the effective policy only when this
commit is independently verified, the Operator authorizes exact
canonical integration of that independently verified commit, and that
commit is an ancestor of canonical `main`. This acceptance does not
deploy the Windows runtime, amend private authorization, call Gmail,
or authorize `LIVE`.

## Consequences

- Certified Gmail source blob changes.
- Public JSON blob `16d02c4b31b745dcd9109174970565aea5eedae6` must later
  name the new source, tree, blob, and verifier in the same canonical
  integration as this pilot. Integrating the pilot alone fail-closes live
  `_require_live_anchor()`.
- Existing 48-ID checkpoints remain loadable. Legacy four-key documents
  migrate to `version=2` on the next save. The resume field is optional.
- Eventual historical discovery is guaranteed only while listing is
  stable, resume tokens remain valid, the checkpoint is not full, and
  daily GET budget can complete newest-page plus resume pages. Token
  expiry, inserts, deletes, and reordering make progress best effort.
  A five-page scan is never proof the selector is exhausted.
- PR #127 research-watchlist work is unrelated and is not included.

## Validation and rollback

Offline injected tests must prove page-six discovery on the second poll,
expired-token recovery, legacy four-key checkpoint load, fail-closed
capacity before body retrieval, duplicate list-id suppression, restart
prefix checkpointing, and budget deferral. Rollback is leaving the
Windows runtime on `65210fffcea9bbff1a7eea5a47faf56c6692fbfd` until dual
integration exists.

## Unresolved questions

- Whether the live mailbox currently contains messages beyond the newest
  fifty. That requires a later authorized poll of the integrated source.
- Operator acceptance of this ADR. Independent verification and a
  matching public-authorization amendment are required before Windows
  runtime update.

## Evidence

- Repository: `src/swingtrade/group4_email/gmail_readonly_pilot.py`
  `_collect_ids`, `PersistentCheckpoint`, `_inspection`. Access date
  2026-12-08. Claim: five-page newest-only listing cannot reach page six.
- Tests: `tests/group4_email/test_gmail_backlog_pagination.py`. Access
  date 2026-12-08. Claim: skip-only newest window plus leftover token is
  `GMAIL_READONLY_LIST_WINDOW_EXHAUSTED`, not mailbox completion.
