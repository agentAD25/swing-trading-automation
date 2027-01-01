# Lane 2A → Lane 2 strict-mypy handoff

Owner: Lane 2
This is a specialist handoff. It is not a Lane 1 assignment.

Required command, from a clean Lane 2A tree with `PYTHONPATH` unset:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

Reproduced on the current Lane 2A tree: 34 errors in 3 files. No error
is in `src/swingtrade/lane2a`. Lane 2A did not add ignores, `Any`
substitutions, `follow-imports=silent`, or a narrower command.

Lane 2 owns the followed-import errors reached through
`alpaca_paper_lifecycle` / `alpaca_paper_campaign` /
`alpaca_paper_m13_acceptance._rehearsal()`.
m13 blob on this tree and certified Lane 2 `dc776a96`:
`dac85be466b75acdc3262f933bb984d2ed6e36d3`

- `tests/unit/test_execution_ledger_correlation.py` lines 131, 229, 386,
  449, 504, 569, 595, 619, 685, 686, 852
- `tests/unit/test_alpaca_paper_attempt.py` lines 287, 346, 366, 381,
  391, 401, 437, 448, 556, 568, 579, 591, 602, 612, 624, 680, 681, 695,
  741, 824, 831

Lane 3 owns the remaining two errors. See
`docs/lane2a/LANE3_MYPY_HANDOFF.md`.

A narrower successful command is not acceptance. After Lane 2 and Lane 3
correct these files, Lane 2A will rerun the required clean command.
