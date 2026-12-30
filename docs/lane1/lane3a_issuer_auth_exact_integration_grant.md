# Prepared Lane 1 exact integration grant (not issued)

This file prepares one source-bound Operator decision. It does not issue
that decision. This assignment prompt is not a merge token. Historical
verifier `b456c654-904e-4ff3-ba73-23747de37ae1` certified specialist
`1cad25f0d50d85f8a930367e733a0705f324f496` / `78098b613625715aba7ac236e5ccb347f4c02b4d`
only and does not certify any descendant.

## Prepared token

`LANE1_LANE3A_ISSUER_AUTH_1CAD25F_FD568A2_EXACT_INTEGRATION_AUTHORIZED`

When independently verified, the Operator may issue that token for one
non-forced fast-forward of the exact independently verified commit and
tree of this coordinator descendant onto current canonical main:

- Canonical parent: `fd568a2bd1b05aaa00cd7bece67442c2326747c0` /
  `200e1e78ee2522234e21b93e41b6d3809d0b2c87`
- Specialist parent (preserved, not rewritten):
  `1cad25f0d50d85f8a930367e733a0705f324f496` /
  `78098b613625715aba7ac236e5ccb347f4c02b4d`
- Required `gmail_operational.py` blob: `96fb2666dcbf214227a66330d7ae5ce054098f42`
- Writer tree identity on this merge: Lane 4A tree
  `6ebf063c87d447b1f8752192d2f7931707dc0caa` matches `origin/main`
- Mechanism: `git merge --ff-only` of the independently verified SHA.
  Do not use the GitHub merge button. Do not squash. Do not rebase.

This descendant cannot embed its own hash. Name the independently
verified commit and tree in the issued token, not in this authoring
file.

## Preconditions that remain unsatisfied until Operator issue

1. Independent `INDEPENDENT_EXACT_TREE_PASS` for the exact SHA/tree.
2. Standing Lane 1 integration authority covering that SHA/tree.
3. No change to production Gmail freeze `70e20d19`, PAPER runtime, Lane
   2A, Lane 4A, or LIVE denials.

Issuing the token does not start OAuth, Credential Manager enrollment,
Gmail send, or PAPER order submission.
