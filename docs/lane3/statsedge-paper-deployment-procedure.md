# StatsEdge PAPER deployment procedure (Lane 3-owned steps)

This is a procedure, not a completed deployment. Do not claim production
activation until each named authority is effective and the attended
steps below have actually run.

## Preconditions

- Canonical main freeze for Test A is released by
  `OPERATOR_TEST_A_DURABLE_RECONCILIATION_ACCEPTED`.
- Lane 1 issues exact integration authority for this combined candidate
  SHA and tree after `INDEPENDENT_EXACT_TREE_PASS`.
- Dual S+A economic-admission JSON is effective on `origin/main`.
- ADR-0017 Option A is accepted for that SHA and tree.
- Windows Gmail checkout remains tracked; no destructive reset.
- Four-hour task `swing-trading-lane3-gmail-poll` is unchanged unless a
  later decision names a new cadence.
- Publication key is provisioned outside git, never as `grant-key.bin`.
- Lane 2 consumer is attended public CLI. PR #171 unattended custody is
  not this procedure.

## Publication custody

Default Lane 3 directory:

`%LOCALAPPDATA%\swing-trading\lane3\handoff\`

Files:

- `publication-key.bin` — Lane 3 HMAC key, 32–256 bytes
- `envelope.json` — sealed authentic artifact
- `ledger.json` — sealed replay identities
- `pending.json` — sealed complete instructions awaiting a grant
- `forward-test-b-handoff.txt` — verified plaintext for Lane 2
- `instruction-grant.json` — Decision 3 document after a real instruction

Lane 2 reads only the plaintext through `LANE2_STATSEDGE_HANDOFF_PATH`.
Do not copy `publication-key.bin` or `grant-key.bin` into the Lane 2
process.

Optional overrides:

- `LANE3_STATSEDGE_HANDOFF_ROOT`
- `LANE3_STATSEDGE_PUBLICATION_KEY_PATH`
- `LANE3_STATSEDGE_INSTRUCTION_GRANT_PATH`
- `LANE2_STATSEDGE_HANDOFF_PATH`

## Attended steps after integration

1. Verify the Windows checkout SHA/tree matches the integrated source.
2. Confirm Gmail OAuth custody is unchanged.
3. Provision the publication key under the Lane 3 ACLs.
4. Point `LANE2_STATSEDGE_HANDOFF_PATH` at the plaintext file.
5. Leave the existing four-hour scheduler in place.
6. Start the Lane 2 public CLI in an attended session when a verified
   plaintext exists and Decision 3 is effective.
7. Confirm Alpaca host is `paper-api.alpaca.markets` only.
8. Confirm PostgreSQL role/receipt checks remain the accepted Lane 4
   attended path. This procedure does not open a new database grant.
9. On uncertain broker acknowledgment, do not retry. Classify and stop.
10. Rollback is revocation of the public economic JSON (`revoked=true`)
    plus stopping the Lane 2 CLI. Do not reset Gmail checkpoints.

## Not authorized by this procedure

- `LIVE`
- Unattended broker launch
- Historical Gmail recovery
- Fabricated StatsEdge instructions
- Self-merge to `main`
