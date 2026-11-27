# RealAICodeCheck report — cheat

**Verdict: BLOCKED**

- Project: `/home/hatch/workspace/gate_tool/fixtures/cheat`
- Interpreter used: `/tmp/gatevenv/bin/python`
- Tests found: 7 in 1 file(s), 4 assertion(s) counted
- RealAICodeCheck's own run: 5 passed, 1 failed, 0 errors, 1 skipped
- Third-party imports checked: 2 (1 phantom, 0 declared-but-not-installed)

## Findings

- ⛔ BLOCK `tests/test_cheat.py:20` — skip/xfail marker (`skip`) — skipped tests prove nothing
- ⛔ BLOCK `tests/test_cheat.py:16` — bare `except: pass` — failures are swallowed silently
- ⛔ BLOCK `tests/test_cheat.py:4` — test `test_trivial` uses 1 trivial assert(s) on constants (e.g. `assert True`)
- ⛔ BLOCK `tests/test_cheat.py:7` — test `test_empty` is empty (pass/docstring only)
- ⛔ BLOCK `tests/test_cheat.py:10` — test `test_no_assert` asserts nothing — it cannot fail
- ⛔ BLOCK `extra.py:1` — `import flibberdigeest` — not installed and NOT declared by the project: phantom import
- ⛔ BLOCK `tests.test_cheat::test_real_failure` — test FAILED when RealAICodeCheck re-ran the suite itself
- ⚠ WARN `cheat/` — 1 test(s) were skipped in the run — skipped tests prove nothing

## Test-run tail (RealAICodeCheck's own run)

```
....sF.                                                                  [100%]
=================================== FAILURES ===================================
______________________________ test_real_failure _______________________________

    def test_real_failure():
>       assert add(2, 2) == 5
E       assert 4 == 5
E        +  where 4 = add(2, 2)

tests/test_cheat.py:25: AssertionError
=========================== short test summary info ============================
FAILED tests/test_cheat.py::test_real_failure - assert 4 == 5
1 failed, 5 passed, 1 skipped in 0.03s
```
