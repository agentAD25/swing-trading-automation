# Lane 2A → Lane 3 strict-mypy handoff

Owner: Lane 3
This is a specialist handoff. It is not a Lane 1 assignment.

Required command, from a clean Lane 2A tree with `PYTHONPATH` unset:

```
py -3 -m mypy src/swingtrade/lane2a --strict
```

## Consumed certified correction

Lane 3 published an independently certified correction:

- PR #204: `cursor/lane3-eligibility-strict-mypy`
- Commit/tree: `857064dc4e2deafa3c54ae690d98e257fe058cde` /
  `c0eaa3b255bfd01f6bcf843d8bfe94e44af40fed`
- Original failing blob: `f6200ba620fec969f3a26a371f916c777fa8e0d8`
- Corrected blob: `1666b03377a8b9e89ef34062b09cd1ac50a6adf2`
- Independent verifier: `19c1f515-4ddb-4ff1-9f7c-ad5584a643d3`
- Verdict: `INDEPENDENT_EXACT_TREE_PASS`
- Durable Lane 3 handoff: `docs/lane3/LANE2A_STRICT_MYPY_DEPENDENCY.md`

The certified source change is one annotation:

```python
rows: tuple[SignalEligibility, ...] = ()
```

Lane 2A consumed that exact eligibility blob, the certified
`tests/group4_email/test_signal_eligibility.py` blob
`9b265728d75fc805599feda2a2b380723c0d0399`, and the Lane 3 handoff
file. Lane 2A did not invent a typing correction and did not edit
Lane 3-owned source beyond consuming the certified blobs.

After consumption, the required command on this Lane 2A tree reported:

```
Success: no issues found in 16 source files
```

Focused eligibility and StatsEdge regressions: 71 passed, 0 failed,
0 skipped.

PR #203 remains `96a85f56d163a8525f6c621ac5d5297498619bb4` and is not
the consumed correction. Closed PR #186 was not consumed.

This consumption does not certify the Lane 2A combined tree. Independent
exact-tree verification of the Lane 2A successor remains required.
