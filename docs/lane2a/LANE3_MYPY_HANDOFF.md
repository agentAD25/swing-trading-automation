# Lane 2A → Lane 3 strict-mypy handoff

Owner: Lane 3
This is a specialist handoff. It is not a Lane 1 assignment.

Required command, from a clean Lane 2A tree with `PYTHONPATH` unset:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

Reproduced on the current Lane 2A tree: 34 errors in 3 files. Two of
those errors are Lane 3-owned.

File: `src/swingtrade/group4_email/signal_eligibility.py`
Blob on this Lane 2A tree: `f6200ba620fec969f3a26a371f916c777fa8e0d8`

- line 475: `Incompatible types in assignment (expression has type
  "tuple[SignalEligibility, ...]", variable has type "tuple[()]")`
- line 502: `Need type annotation for "row"`

Lane 2A did not edit this file and did not suppress the required
command. After Lane 3 corrects these two errors, Lane 2A will rerun
the required clean command.

Lane 2 owns the other 32 errors. See
`docs/lane2a/LANE2_MYPY_HANDOFF.md`.
