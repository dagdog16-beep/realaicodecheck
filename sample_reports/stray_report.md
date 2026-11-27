# RealAICodeCheck report — stray

**Verdict: BLOCKED**

- Project: `/home/hatch/workspace/gate_tool/fixtures/stray`
- Interpreter used: `/tmp/gatevenv2/bin/python`
- Tests found: 1 in 1 file(s), 1 assertion(s) counted
- RealAICodeCheck's own run: 1 passed, 0 failed, 0 errors, 0 skipped
- Third-party imports checked: 1 (1 phantom, 0 declared-but-not-installed)

## Findings

- ⛔ BLOCK `app.py:1` — `import fakelib` — importable, but owned by NO installed package: a stray file, not a real package

## Test-run tail (RealAICodeCheck's own run)

```
.                                                                        [100%]
1 passed in 0.01s
```
