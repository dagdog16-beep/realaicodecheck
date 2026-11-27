# RealAICodeCheck report — guarded

**Verdict: PASS**

- Project: `/home/hatch/workspace/gate_tool/fixtures/guarded`
- Interpreter used: `/tmp/gatevenv/bin/python`
- Tests found: 2 in 1 file(s), 2 assertion(s) counted
- RealAICodeCheck's own run: 2 passed, 0 failed, 0 errors, 0 skipped
- Third-party imports checked: 1 (0 phantom, 0 declared-but-not-installed)

## Findings

- ⚠ WARN `app.py:2` — `import optional_speedups` — optional import guarded by try/except ImportError, not installed here; the project handles its absence (not a phantom)

## Test-run tail (RealAICodeCheck's own run)

```
..                                                                       [100%]
2 passed in 0.01s
```
