# Lane 2A → Lane 2 strict-mypy handoff

Owner: Lane 2
This is a specialist handoff. It is not a Lane 1 assignment.

Required command, from a clean Lane 2A tree with `PYTHONPATH` unset:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

This successor consumed certified Lane 2 `50ee335` test-file
corrections:

- `tests/unit/test_execution_ledger_correlation.py`
  blob `287146c207b10b24702601919fc0948562803cdf`
- `tests/unit/test_alpaca_paper_attempt.py`
  blob `0acb97b10865c96a4561c07c2511f97a36361604`

The required clean command no longer reports the previous 32 Lane 2
followed-import errors. Remaining errors are Lane 3-owned. See
`docs/lane2a/LANE3_MYPY_HANDOFF.md`.

A narrower successful command is not acceptance. Lane 2A did not add
ignores, `Any` substitutions, or `follow-imports=silent`.
