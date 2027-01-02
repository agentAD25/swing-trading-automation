# Lane 3 → Lane 2A strict-mypy eligibility correction

Owner: Lane 3
Consumer: Lane 2A PR #201
This is a specialist dependency handoff. It is not a Lane 1 assignment.
It is not Operator acceptance, canonical integration, or Windows deploy.

## Identity

- Lane identifier: Lane 3 — Gmail / StatsEdge
- Branch: `cursor/lane3-eligibility-strict-mypy`
- Canonical main baseline: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
  `509ee0ac6a40bec47c058cd01ebf5019baa84afb`
- Lane 2A consumed head at reproduction:
  `6864f7064097f7b820dd1fe6a2aa546505c5996f` /
  `37432ae9f07170d9c9202c80bbeafbc614a7e41e`
- Original failing eligibility blob:
  `f6200ba620fec969f3a26a371f916c777fa8e0d8`
- Corrected eligibility blob:
  `1666b03377a8b9e89ef34062b09cd1ac50a6adf2`
- Handoff date: 2027-01-01
- This file cannot embed its own commit hash. Use the published PR head.

## Original reproduction

From a clean Lane 2A tree with `PYTHONPATH` unset:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

Python 3.13.0, mypy 2.4.1, `pyproject.toml` `[tool.mypy] strict = true`
`python_version = 3.12`.

Before (Lane 2A `6864f70`, eligibility blob `f6200ba6`):

```
src/swingtrade/group4_email/signal_eligibility.py:475: error: Incompatible types in assignment (expression has type "tuple[SignalEligibility, ...]", variable has type "tuple[()]")  [assignment]
src/swingtrade/group4_email/signal_eligibility.py:502: error: Need type annotation for "row"  [var-annotated]
Found 2 errors in 1 file (checked 16 source files)
```

No other files reported errors under that command on this Lane 2A head.

## Minimal correction to consume

In `render_two_order_handoff`:

```python
rows: tuple[SignalEligibility, ...] = ()
```

Do not consume closed PR #186. Do not consume arrival-metadata source.

Exact one-line semantic-preserving type annotation plus owned tests and
this handoff. Eligibility classification, authentication, economic
admission, freshness, campaign restrictions, and fail-closed binding
are unchanged.

## After overlay

Copy the corrected `signal_eligibility.py` onto Lane 2A `6864f70`.
The same command reports:

```
Success: no issues found in 16 source files
```

Both Lane 3 diagnostics are gone. No unrelated Lane 2A/4A/3A mypy
errors remained on that reproduction command.

## Behavior preservation

Rendered `render_two_order_handoff` output for empty `()`, malformed
non-tuple, one valid AAPL-shaped research dict, and one rejected
ambiguous dict is byte-identical before vs after.

Focused pytest (implementer):

- `tests/group4_email/test_signal_eligibility.py`: 42 passed, 0 failed, 0 skipped
- economic admission + authenticated handoff + poll-to-handoff e2e: 29 passed
- `tests/group4_email/test_research_delivery.py` excluding capacity: 36 passed, 1 deselected

Ruff PASS on changed Python files. Strict mypy PASS on the eligibility
module without `--follow-imports=silent`.

## Source-binding implications

`production_forward_intake_enabled()` compares `HEAD` eligibility blob
to the blob at the public JSON `integrated_commit` (`70e20d19`).
Changing this module changes the Git blob, so a future combined Windows
runtime of this source will fail closed until a later Dual S+A public
authorization names the new blob together with the installed tree.

Do not weaken that gate. Do not edit public JSON in this consumption.
Installed Gmail executable `70e20d19` / `ba43bac2` is unchanged and
must stay installed.

Isolated activation fixtures continue to return False for mismatched
`source_blob` / `recorded_blob`.

## Required combined verification after consumption

1. Keep PYTHONPATH unset.
2. `py -3 -m mypy src/swingtrade/lane2a --strict`
3. Confirm zero `signal_eligibility.py` errors.
4. Rerun Lane 2A owned regressions that import eligibility.
5. Do not treat this handoff as independent certification of a Lane 2A
   combined tree. Lane 2A must independently certify its successor.

## Remaining unrelated diagnostics

None on the original Lane 2A `lane2a --strict` command after overlay.
Lane 3 does not own later Lane 2A source added after `6864f70`.

## Safety

- No Gmail provider requests
- No Alpaca provider requests
- No credential access
- No production deploy or scheduler change
- `LIVE` unauthorized
