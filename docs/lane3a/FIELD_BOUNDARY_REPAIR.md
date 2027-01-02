# Lane 3A reply field-boundary repair

Status: engineering candidate. Not canonical. Not operationally activated.

## Failure

Certified successor `e2239de1482766583a228fd2a8ca5a3f0fe5c91d` /
`26b37f70072f7f9fcec1172630b8b86bcf229686` parsed one physical line with
`line.split("=", 1)`. Multiple `KEY=VALUE` fields on one line became one
contaminated field.

A sanitized nine-line reconstruction reproduced the attended diagnostics for
provider identity `1a2d3d1cf07d7331`:

- `authored_line_count=9`
- `recognized_field_count=9`
- missing `SYMBOL`, `SIDE`, `ENTRY_LIMIT`, `TARGET_1`, `QUANTITY`, `DECISION`
- `revision_match=false`
- `expiration_valid=false`
- `STOP_LOSS` contaminated as `9.00 TARGET_1=12.00 QUANTITY=1`

The locally prepared REJECT body remains 15 separate LF lines. Original MIME
for `1a2d3d1cf07d7331` is not retained, so the authentic Gmail wire wrapping
is not established.

## Repair

`swingtrade.lane3a.reply_fields` extracts allowlisted `KEY=VALUE` fields across
CRLF, LF, spaces, tabs, and mixed physical boundaries. Quoted history is not an
approval source. Ambiguous leftovers fail closed.

## Recovery

Existing request `apr_0b21b78d6fa8d0b3f205fcc19573d985` remains bound to launch
`05a40c4` / `509ee0ac`. Recovery overlay:
`D:\SwingTrade\lane3a-commissioning-packet-05a40c4-field-boundary`.

One attended command:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "D:\SwingTrade\lane3a-commissioning-packet-05a40c4-field-boundary\LANE3A_FIELD_BOUNDARY_RECOVERY.ps1"
```

Limits: one GET of `1a2d3d1cf07d7331`, zero LIST, zero SEND, REJECT only, no
counter reset, no automatic retry. Commissioning nonce and token remain
unsuitable for economic authorization.

The Operator later executed that command. Sanitized recovery evidence records
`SUCCESSFUL_ACCEPTANCE_ONLY_RECORDING` with fifteen recognized fields. Do not
repeat the Gmail read. Ordinary Lane 3A source now uses the same extractor.
