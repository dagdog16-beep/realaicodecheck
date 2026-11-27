# RealAICodeCheck report — tunekit

**Verdict: BLOCKED**

- Project: `/home/hatch/workspace/tunekit/study/tunekit`
- Interpreter used: `/home/hatch/workspace/tunekit/study/tunekit/.venv/bin/python`
- Tests found: 25 in 1 file(s), 38 assertion(s) counted
- RealAICodeCheck's own run: 24 passed, 1 failed, 0 errors, 0 skipped
- Third-party imports checked: 13 (0 phantom, 7 declared-but-not-installed)

## Findings

- ⚠ WARN `tunekit/eval/metrics.py:15` — `import bert_score` — declared by the project but not installed in this environment (cannot be verified here)
- ⚠ WARN `tunekit/train/finetune.py:17` — `import datasets` — declared by the project but not installed in this environment (cannot be verified here)
- ⚠ WARN `tunekit/eval/metrics.py:8` — `import rouge_score` — declared by the project but not installed in this environment (cannot be verified here)
- ⚠ WARN `tunekit/train/finetune.py:84` — `import torch` — declared by the project but not installed in this environment (cannot be verified here)
- ⚠ WARN `tunekit/train/finetune.py:18` — `import transformers` — declared by the project but not installed in this environment (cannot be verified here)
- ⚠ WARN `tunekit/train/finetune.py:19` — `import trl` — declared by the project but not installed in this environment (cannot be verified here)
- ⚠ WARN `tunekit/train/finetune.py:20` — `import unsloth` — declared by the project but not installed in this environment (cannot be verified here)
- ⛔ BLOCK `tests.test_smoke::test_evaluation_is_not_faked` — test FAILED when RealAICodeCheck re-ran the suite itself

## Test-run tail (RealAICodeCheck's own run)

```
E               # note: in v1 we ship the structure. actual inference is v1.1....
E         
E         ...Full output truncated, use '-vv' to show

tests/test_smoke.py:87: AssertionError
=============================== warnings summary ===============================
tests/test_smoke.py::test_report_flags_regression
tests/test_smoke.py::test_report_improvement_is_not_a_regression
tests/test_smoke.py::test_report_small_drop_is_tolerated
  /home/hatch/workspace/tunekit/study/tunekit/tunekit/eval/report.py:30: DeprecationWarning: datetime.datetime.utcnow() is deprecated and scheduled for removal in a future version. Use timezone-aware objects to represent datetimes in UTC: datetime.datetime.now(datetime.UTC).
    "timestamp": datetime.utcnow().isoformat(),

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_smoke.py::test_evaluation_is_not_faked - AssertionError: ev...
```
