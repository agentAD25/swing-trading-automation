# ADR-0020: Lane 2A approved-trade and protective-exit lifecycle

- Status: Proposed
- Date: 2026-12-24
- Sole Phase 1 decider: Human Operator
- Scope: Lane 2A offline execution consumer
- Supersedes: None
- Superseded by: None

## Context

Lane 3A PR #185 can produce a complete Operator-approved instruction that
includes stop, targets, and time rules. Current Lane 2 consumes AAPL BUY 1
LIMIT DAY entry only and ignores protection fields. Ignoring those fields
would misrepresent an unprotected fill as a protected trade.

## Safety impact

This proposal does not authorize SELL, stops, brackets, LIVE, credential
use, or a broker POST. Current economic grants remain in force. Missing
authorization fails closed.

## Options considered

### Option A

Add a versioned Lane 2A consumer that reuses the certified entry lifecycle
for currently authorized unprotected entries, implements offline protection
and exit architecture, and refuses protected execution until a later grant.

### Option B

Project protected instructions onto the current unprotected entry path.

## Decision

## Consequences

Option B is unsafe. Option A keeps current grants and records broker
capability restrictions, including native single-target brackets and
non-native multi-target handling.
