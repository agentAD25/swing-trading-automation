# Lane 1 handoff — Lane 2A combined v7/v8 protected lifecycle

Status: specialist packet. Not integration approval.
Classification: SOURCE_READY for the unpublished successor of `6864f70`.
`INDEPENDENTLY_CERTIFIED` is not claimed for this successor.
`COMBINED_INTEGRATION_CERTIFIED` is not claimed.
`CANONICAL_INTEGRATED` is not claimed.
`OPERATIONALLY_DEPLOYED` is not claimed.
`ACTUAL_OPERATIONAL_PROOF` is not claimed.
`LANE2A_V7_V8_AUTONOMOUS_PROTECTED_LIFECYCLE_EXACT_TREE_PASS` is not claimed.
Two Lane 3 strict-mypy errors remain.

This packet is evidence. It is not a new Lane 1 assignment.

## Identities

- Parent Lane 2A: `6864f7064097f7b820dd1fe6a2aa546505c5996f` /
  `37432ae9f07170d9c9202c80bbeafbc614a7e41e`
- Parent independent packet for `6864f70` does not transfer to this
  successor.
- Successor SHA/tree: attested after this commit
- Independent verifier of this successor: pending exact-tree review
- Canonical main: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- This branch was not rebased.

## Dependency identities

- Certified Lane 2 producer: `63d0f19f49c4ec0162b9642cefa58944501da8ed` /
  `64f8b83a1a00d212d6e0e520212e5dbf9f708f19`
  (`lane2.close_capacity.v5.producer.1`, close blob
  `420c6b68af97f677d1a0c666c77aa9b59a9722e6`, verifier
  `eab75e32-5017-4573-8880-a98cdd90b9ca`)
- Independently certified Lane 4 close-capacity.7:
  `70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77` /
  `19dba9a4bea1ee8cacda9c989d2299544d259b10`
  close blob `420c6b68af97f677d1a0c666c77aa9b59a9722e6`
  writer blob `fd70733ce925f45e12df45fb2daea26f14adff9a`
  economics `lane4.execution_economics.2`
  verifier `fc072e00-946c-414d-83cc-ad76766fed17`
  `INDEPENDENT_EXACT_TREE_PASS`
- Earlier certified executable parent:
  `24b2b7fafe19b20f49a6dff450ab9236dfc3b87f` /
  `9c9886a75f37a5f4498b3d0330a34f4d8da67ba3`
  verifier `25d435fb-5bcd-4492-bde6-ec79f66084c8`
  `24b2b7..70e010a` changes only
  `docs/lane4/native_bracket_coverage_handoff.md`. Close and writer
  blobs are identical. The `24b2b7` PASS does not transfer. The
  `70e010a` PASS is the consumed certification.
- Lane 4A v8: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20` /
  `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`
  (`lane4a.trade_completion.8`, `lane2.broker_client_order_id.1`)
  verifier `4eb5b6e1-0e7e-456d-b46d-2fe046928aca`
- Lane 3 mypy correction: none independently certified. PR #203 remains
  `96a85f56d163a8525f6c621ac5d5297498619bb4`. Eligibility blob remains
  `f6200ba620fec969f3a26a371f916c777fa8e0d8`.

## Actual production-path call sites

Lane 2A does not enter `authenticated_close_capacity_producer()`.
The intended production consumer already uses
`persist_authenticated_broker_receipts`.

Combined isolated path exercised:

1. Authenticated completed StatsEdge instruction and durable admission
2. Original instruction identity reconstruction
3. Certified Lane 2 `build_paper_order_request` / `serialize_bracket`
4. Isolated synthetic transport only
5. Authenticated observation producer
6. Lane 4 receipt persistence
7. close-capacity.7 reservation and release
8. Lane 4A v8 protected lifecycle durability
9. Automatic protective exit reconciliation
10. Fresh-process recovery

Production `dispatch_paper_order` remains default-denied.
`LANE2A_PROTECTIVE_ROUTES_ENABLED` remains False.
Isolated authorized-path execution is distinct from default-denied tests.

## PostgreSQL evidence

Exclusive disposable database `lane2a_p0_exclusive` on
`127.0.0.1:55434`. Synthetic broker only.

Required suites: 236 passed, 0 failed, 0 skipped.
Historical 18-case autonomous regressions passed.
Ruff passed.

Isolated native bracket dispatch consumed the certified serializer.
Nested receipts remained `bracket` with empty coverage group.
Two quantity-one siblings reserved total exposure of one.
Automatic target close required no Operator SELL.
Restart reconstructed stored identity and did not resubmit.

## Stop and target evidence

Isolated automatic target and stop cases observed a synthetic exit fill,
sibling cancellation, flat broker and ledger positions, and durable
terminal closure. Policy denial alone is not treated as proof that an
exit occurred.

## Failure and recovery evidence

Covered on the combined disposable path: dual-sibling fill freeze,
late-fill durability, UNKNOWN no-resubmit, remaining-position refusal,
separate verified close refused while protective reservations remain,
overlapping child and close observations counted once, unsupported
historical identity fail-closed, LIVE denied before transport.

## Clean strict mypy

Required command: `py -3 -m mypy src/swingtrade/lane2a --strict`

Result: two remaining Lane 3 errors in
`src/swingtrade/group4_email/signal_eligibility.py` lines 475 and 502.
Direct owner handoff: `docs/lane2a/LANE3_MYPY_HANDOFF.md`.

## Windows PowerShell 5.1 rehearsal

`scripts/lane2a_windows_runtime_rehearsal.ps1` attested checkout pins,
production imports, default-denied flags, and no mutation.
This rehearsal is not operational deployment.

## Remaining genuine dependencies

- Independently certified Lane 3 correction of the two remaining
  strict-mypy errors
- Independent exact-tree verification of this Lane 2A successor
- Lane 1 integration of published Lane 4A v8, certified Lane 4 `.7`, and
  certified Lane 2 `63d0f19`
- Guarded revision 0005 remains `PROPOSED_REVISION_NOT_AUTHORIZED`
- Production route remains closed
- Economic grants for stops, targets, brackets, and timed exits remain
  unauthorized
- Zero real broker operations
