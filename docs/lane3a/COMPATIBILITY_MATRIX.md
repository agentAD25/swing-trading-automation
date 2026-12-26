# Lane 3A / Lane 2 compatibility matrix

| Capability | Status |
| --- | --- |
| AAPL BUY 1 LIMIT DAY entry | Supported unchanged |
| Adapter to `ExecutableStatsEdgeInstruction` | Adapter required |
| Stop-loss | Lane 2-owned implementation required |
| Take-profit | Lane 2-owned implementation required |
| Multiple targets | Lane 2-owned implementation required |
| Bracket/OCO | Lane 2-owned implementation required |
| Partial fills | Lane 2-owned implementation required |
| Time-based close | Lane 2-owned implementation required |
| Conditional close | Lane 2-owned implementation required |
| SELL entry | New economic authorization required |
| Non-AAPL | New economic authorization required |
| Quantity != 1 | New economic authorization required |
| MARKET | New economic authorization required |

Lane 3A tests the existing Lane 2 consumer with synthetic approved
instructions. That is structural compatibility, not broker proof.
