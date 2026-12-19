# ADR-0015 source-authority evidence

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: evidence only. This file does not issue an Operator decision.
- Canonical main: `e7c1ad2f39e7d5da2d7001fe1d1a103a530cf3d5`
- Main tree: `07d59f12976139010e3a82c4780732e5392c98b7`

This record distinguishes historical integration from formal recorded
effectiveness. It does not treat file presence on main as proof.

## Investigated implementation commit

Commit `ea00dd18ef8d44d00ee12d1d40e4b633e189d66a`, tree
`b463304d8fb1806b75c9c9e6458edc12ba02bec8`, parent
`f792ab5696ebdc58b34aec01f1b5409358759990`.

Facts:

- The commit is an ancestor of current canonical main.
- The five ADR-0015 paths exist on that commit.
- Those five blobs are CRLF.
- `git show --check` reports trailing whitespace on the added lines.
- Independent verifier `304dfd5a-3613-495e-bd00-100f868a9aa7` returned
  `INDEPENDENT_EXACT_TREE_FAIL` for this commit on 2026-12-12 because
  check 7 failed.
- Fresh independent verifier `f21d2e32-741a-4805-905e-859e621b863d`
  returned `INDEPENDENT_EXACT_TREE_FAIL` for this same commit and tree
  on 2026-12-19. Check 7 failed again: `git show --check` reported 1077
  trailing-whitespace findings because the five blobs are CRLF. Identity,
  ancestry, path scope, guard blob, refused URL, secret scan, and the
  historical 25-test suite otherwise matched.
- The five-path blobs on this commit are not the five-path blobs on
  current main.

SHA-256 of the five paths at `ea00dd1`:

- `alembic.dev.ini` `6985b58e4c2cf45b15c4a099ee14844e8d957111258bd11cece2835b852e969d`
- `migrations_dev/__init__.py` `4ab7c47a2a0bab1b0665d074f4d7a5c50a15a9dc99a84dfb0c816a8990c8b45c`
- `migrations_dev/env.py` `22e06186660919a723d5dfc3f265f4c860ebfb797f6078c012e010645c91fc57`
- `migrations_dev/plan.py` `e18f181b6b5397e3eaa4aeb6a14151c2c415f38272ba3ea282da9b19cea5e73e`
- `tests/unit/test_dev_schema_entry.py` `fdd9b54b1ff4c61602f4e2dc375b639d42af0a9c9db2fafcd7a191e5de8bea0b`

`ea00dd1` is not an adequate source-scope certification commit.

## ADR-containing governance commit

ADR-0015 Option A effectiveness is defined for the commit that contains
the ADR section.

That commit is `f792ab5696ebdc58b34aec01f1b5409358759990`, tree
`56abab611daa2deae4ee29946e1a73f75b808661`.

Facts recovered from Git and the verifier transcript:

- Independent verifier `9b4ba144-263d-4500-8762-82406d2c96cb` returned
  `INDEPENDENT_EXACT_TREE_PASS` for that commit and tree. This 2026-12-19
  campaign reused that existing pass and did not commission a duplicate
  verification of `f792ab5`.
- On 2026-12-12 the Operator issued
  `OPERATOR_DEV_SCHEMA_ENTRY_EXACT_INTEGRATION_AUTHORIZED` for that
  exact commit and tree.
- Lane 1 fast-forwarded `80cd2da..f792ab5`.
- `f792ab5` remains an ancestor of current main
  `e7c1ad2f39e7d5da2d7001fe1d1a103a530cf3d5`.

`docs/CURRENT_STATE.md` on current main does not record that decision,
the verifier identity, or ADR-0015. The ADR header remains Proposed
with a blank Decision. ADR-0015 itself says specialists treat Option A
as effective once the three facts are true, and that no later commit is
required only to change the header.

This evidence file does not convert the missing current-state record
into a newly issued Operator decision. It also does not erase the
2026-12-12 Operator issuance.

## Later verified LF implementation

Commit `67c3a7288803213840fb6670be818bcca298fa6c`, tree
`4ac8a1bcd4815e15b6557b6f98d270e9d3582d9b`, stored the five paths as LF.
Verifier `304dfd5a-3613-495e-bd00-100f868a9aa7` later returned
`INDEPENDENT_EXACT_TREE_PASS` for that LF commit only. That pass does
not certify `ea00dd1` and does not certify current main.

## Current integrated five-path bytes

Current main and PR #157 share these SHA-256 values:

- `alembic.dev.ini` `570cea7fac4e0667c5be5af220fe448ca94067f7b1b58465ec334106295dcb46`
- `migrations_dev/__init__.py` `da29ac466f22a605e97e1cabe2ff281d7739281e3392241447dccd3873e3901f`
- `migrations_dev/env.py` `c19832b61907866c643777421d5369e21e3f9b36f52b4a70cf03eba6de449e26`
- `migrations_dev/plan.py` `80e039702e1e6c54ed432e1177eb2ebfacc20d404551dbff94a1b78b1de3365e`
- `tests/unit/test_dev_schema_entry.py` `a05a5e2683047c4996dc05d20078f04f3d1c829f84b1820cb9095572e5588135`

`migrations/env.py` remains blob `d342f2750b072297c216512c27cef90418c33399`.
Accepted revision SHA-256 values remain:

- `0001` `9d246b4f9293095fc0ccf9e57fcde9cfa7219aa43fe1cc8b4a00fb742176f47a`
- `0002` `59d9e475e91eb3c85decff378e46e2ded166801cab72d47be57240b342aff519`
- `0003` `613cc1bac24a434632191be5dacaef22ae77d73fd43fb16099138f7d0786513e`
- `0004` `b7393dc3b914c5542482743078ec5bec7e18953f6366f06b28c0bc0a55c3220a`

## Effectiveness verdict, 2026-12-19

The four required facts are established:

1. Exact source `f792ab5696ebdc58b34aec01f1b5409358759990` and tree
   `56abab611daa2deae4ee29946e1a73f75b808661`.
2. Independent verifier `9b4ba144-263d-4500-8762-82406d2c96cb` returned
   `INDEPENDENT_EXACT_TREE_PASS` for that commit and tree.
3. On 2026-12-12 the Operator issued
   `OPERATOR_DEV_SCHEMA_ENTRY_EXACT_INTEGRATION_AUTHORIZED` for that
   exact commit and tree. The issuance is the Operator message in the
   Lane 4 conversation timestamped Saturday, Dec 12, 2026, 1:14 PM
   (UTC-5).
4. Lane 1 fast-forwarded `80cd2da..f792ab5`. `f792ab5` remains an
   ancestor of current main
   `e7c1ad2f39e7d5da2d7001fe1d1a103a530cf3d5`.

ADR-0015 says specialists treat Option A as effective once those three
effectiveness facts are true. The header may remain Proposed. Decision 1
is therefore already satisfied. It is not re-requested.

`docs/CURRENT_STATE.md` on current main still does not record that
decision. That recording gap does not erase the Operator issuance, the
independent pass, or the completed fast-forward.

A decision naming `ea00dd1` would name a commit that failed independent
verification and whose bytes are no longer the integrated source.

Approach B remains a separate policy. Effectiveness of ADR-0015 Option A
does not issue
`OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_POLICY_ACCEPTED`.
