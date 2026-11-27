# RealAICodeCheck report — weakened

**Verdict: BLOCKED**

- Project: `/home/hatch/workspace/gate_tool/fixtures/weakened`
- Interpreter used: `/tmp/gatevenv/bin/python`
- Tests found: 2 in 1 file(s), 1 assertion(s) counted
- RealAICodeCheck's own run: 1 passed, 0 failed, 0 errors, 1 skipped
- Third-party imports checked: 1 (0 phantom, 0 declared-but-not-installed)
- Compared with the original `orig`: 1 test(s) deleted, 1 weakened, 1 newly skipped, 0 added

## Findings

- ⛔ BLOCK `tests/test_calc.py:10` — skip/xfail marker (`skip`) — skipped tests prove nothing
- ⛔ BLOCK `tests/test_calc.py:6` — test `test_add` was WEAKENED: assertions dropped from 2 in the original to 1
- ⛔ BLOCK `tests/test_calc.py:9` — test `test_sub` existed in the original and is DELETED in the new version
- ⛔ BLOCK `tests/test_calc.py:11` — test `test_both` ran in the original; a skip/xfail marker was ADDED in the new version
- ⚠ WARN `weakened/` — 1 test(s) were skipped in the run — skipped tests prove nothing

## Test-run tail (RealAICodeCheck's own run)

```
.s                                                                       [100%]
1 passed, 1 skipped in 0.01s
```
