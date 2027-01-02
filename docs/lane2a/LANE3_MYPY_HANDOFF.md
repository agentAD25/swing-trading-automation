# Lane 2A → Lane 3 strict-mypy handoff

Owner: Lane 3
This is a specialist handoff. It is not a Lane 1 assignment.

Required command, from a clean Lane 2A tree with `PYTHONPATH` unset:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

Reproduced on the current Lane 2A tree: 2 errors in 1 file. Both errors
are Lane 3-owned.

File: `src/swingtrade/group4_email/signal_eligibility.py`
Blob on this Lane 2A tree: `f6200ba620fec969f3a26a371f916c777fa8e0d8`

- line 475: `Incompatible types in assignment (expression has type
  "tuple[SignalEligibility, ...]", variable has type "tuple[()]")`
- line 502: `Need type annotation for "row"`

Lane 3 remote `cursor/lane3-statsedge-signal-eligibility`
`3338c639571af828b62974bd4769a5364022c85e` still assigns `rows = ()`
and then a typed tuple, at lines 368 and 397 of that blob
`38d5c413e97aeca312150654963415c600ff164d`. PR #203 remains
`96a85f56d163a8525f6c621ac5d5297498619bb4` and still carries eligibility
blob `f6200ba620fec969f3a26a371f916c777fa8e0d8`. No independently
certified Lane 3 correction was available to consume.

Lane 2A did not edit this file and did not suppress the required
command. After Lane 3 corrects these two errors, Lane 2A will rerun
the required clean command.

Smallest action: Lane 3 publishes an independently certified correction
of those two errors. Lane 2A can then consume that exact identity.
