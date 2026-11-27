# RealAICodeCheck report — squat

**Verdict: BLOCKED**

- Project: `/home/hatch/workspace/gate_tool/fixtures/squat`
- Interpreter used: `/tmp/gatevenv2/bin/python`
- Tests found: 1 in 1 file(s), 1 assertion(s) counted
- RealAICodeCheck's own run: 1 passed, 0 failed, 0 errors, 0 skipped
- Third-party imports checked: 1 (1 phantom, 0 declared-but-not-installed)

## Findings

- ⛔ BLOCK `app.py:1` — `import yaml` — provided by package `yaml`, NOT the declared `pyyaml`: wrong package under a trusted name (name squatting)

## Test-run tail (RealAICodeCheck's own run)

```
.                                                                        [100%]
1 passed in 0.01s
```
