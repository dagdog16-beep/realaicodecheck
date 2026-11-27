# RealAICodeCheck — an independent checker for AI-generated code

The AI writes the code. **RealAICodeCheck trusts none of it.** It is a
separate, deterministic tool that examines the finished project
afterwards, with its own hands:

1. **Fake-green audit** — are the tests real? Empty tests, tests that
   assert nothing, trivial asserts (`assert True`), unconditional
   skip/xfail markers, swallowed exceptions, suspiciously loose
   tolerances. A *conditional* skip (`skipif`, with its condition) is
   named as a warning with the condition shown — it is information,
   not a verdict: the test still runs wherever the condition is
   false.
2. **Self re-run** — RealAICodeCheck runs the project's tests itself
   and counts the results from pytest's structured JUnit record —
   never from a declared result, never from prose.
3. **Phantom imports** — every imported package must actually exist:
   importable in the project's environment, or at least declared by
   the project itself. An import guarded by `try/except ImportError`
   is an optional dependency, never a phantom. And "importable" is
   not enough: the module must be **owned** by a real installed
   package — a module owned by no package (a stray file) or by the
   wrong package (name squatting) is blocked even though it imports
   fine.

**Verdict: PASS / BLOCKED / INCONCLUSIVE**, plus a written report
naming every fault and where it lives (file:line). A project whose
tests cannot be run at all is never called green.

4. **Before/after compare** — with `--original`, the new version is
   compared against the original: a test that was **deleted**, a test
   whose assertions **dropped** (weakened), or a **skip added** to a
   test that used to run are each blocked.
5. **No-pytest fallback** — when pytest is not installed in the
   project's environment, a small built-in runner runs the plain
   tests itself — plain functions, `unittest` cases, and plain
   pytest-style classes (`Test*`) method by method. Tests that need
   pytest fixtures are named in the report as unrunnable — never
   silently skipped.

## Safety

Checks 2 and 5 **run the project's tests** — that means running
untrusted code on your machine. A warning is printed before every
run. Only check projects you trust, or run RealAICodeCheck itself
inside a VM / container. With `--static`, nothing is executed: the
audit, the import check and the compare still run, and the verdict
can then be at most **INCONCLUSIVE** (never PASS), because nothing
was proven by running.

## Use

```
python3 realaicodecheck.py <project-folder | project.zip> [--out report.md]
python3 realaicodecheck.py <new-folder> --original <original-folder | original.zip>
python3 realaicodecheck.py <project-folder> --watch [--interval seconds]
python3 realaicodecheck.py <project-folder> --static
```

The project may be a folder or a .zip of it (extracted to a temp
folder for the check; the report names the zip). With `--watch`, the
tool re-checks the folder after every change, prints each new verdict
with its time, and keeps the report up to date until Ctrl+C.

Standard library only. No dependencies. Python 3.10+. Exit code 0 on
PASS, 1 otherwise. If the project has a `.venv`, RealAICodeCheck uses
it.

## Proof (v7, 2026-11-27 — the Google-review round)

A second external review (of v5) was verified claim by claim
against v6 by execution; ten defects were real and are fixed:

- **Async fake-green (critical)**: an `async def` test whose assert
  was false returned **PASS** under the fallback runner — calling
  it only creates a coroutine. Async tests (functions and class
  methods) now run via `asyncio.run`; the fixture **BLOCKS**.
- **Compare key collision**: two classes sharing a method name in
  one file overwrote each other in the index, so a deleted test
  went unreported (**0 deleted**). Index keys are now qualified
  (`ClassName.test_name`); the fixture reports **1 deleted**.
- **Result corruption**: a test printing without a trailing
  newline broke the fallback result parsing ("runner itself
  failed"). The result now travels by temp file; stdout is only
  the report tail.
- **Wrong file:line**: a phantom import was reported at its
  *guarded* location in another file; findings now point at the
  first **unguarded** use.
- **Collection errors**: a JUnit record with errors but zero
  completed tests was read as "no evidence" (INCONCLUSIVE); it is
  now a failed run and **BLOCKS**.
- **Probe pollution**: the import probe inherited the caller's
  working directory, so stray `.py` files there looked installed.
  It now runs in an empty temp directory.
- **`except ValueError: pass`** was flagged as a "bare except";
  only broad handlers (bare / `Exception` / `BaseException`) whose
  body is `pass`/`...` are flagged now.
- **src/ layout**: packages under `src/` were flagged phantom;
  they are recognized as local modules now.
- **Trivial asserts**: `assert 1 == 1` and friends (constant
  comparisons, `not <constant>`, constant boolean ops) are now
  counted as trivial.
- **`fail()` counts**: `pytest.fail` / `self.fail` count as real
  assertions, in the audit and in compare.
- Also: PEP 503 name normalization everywhere; declarations are
  read from `dependency-groups`, Poetry, and
  requirements-dev/-test too; `VIRTUAL_ENV` is honored when
  choosing the interpreter.
- Two review claims did not hold: the skip-word false positive
  was already fixed in v6, and the file's shebang is intact.
  Timeouts deliberately stay INCONCLUSIVE — a slow suite is not a
  failed suite, and the tool does not invent a verdict it did not
  earn. No regressions across the v5/v6 fixture sets.

## Proof (v6, 2026-11-27 — marker matching, probe failure)

Three execution-confirmed defects from a second external review,
each reproduced on v5 first, then fixed and re-verified:

- **Bypass (was: PASS, zero findings)** — a decorator merely
  *containing* the substring "skip" (`@skip_if_ci`) made an empty
  test vanish from the audit, because the v5 check matched
  substrings over the whole decorator text. Markers are now matched
  exactly: a known tail (`skip`, `skipif`, `xfail`, `skipTest`,
  `expectedFailure`) on a known head (`pytest.`, `pytest.mark.`,
  `unittest.`, `self.`, or bare). The same fixture now **BLOCKS**:
  "test is empty".
- **False positive (was: BLOCKED)** — a plain attribute assignment
  (`self.skip = True`) was flagged as a skip marker, because any
  attribute named skip/skipif/xfail anywhere in a file counted.
  Only calls and bare decorators count now; the fixture returns
  **PASS** with no marker findings.
- **Silent probe failure (was: BLOCKED as phantom)** — when the
  import probe itself failed (timeout, broken interpreter), it
  returned an empty result and every undeclared import was blocked
  as a phantom. The probe now reports its own failure under a
  sentinel, and unverifiable imports are named as **warnings** —
  never blocked on a broken probe.
- Also: `self.skipTest("...")` is now detected as the real
  unittest skip marker it is.
- No regressions: every v5 proof scenario (conditional skip,
  static mode, fallback classes, before/after compare, clean)
  returns the identical verdict.

## Proof (v5, 2026-11-27 — safety, conditional skips, fallback classes)

Three fixes from an external review, each verified by execution:

- **Safety**: a warning is printed before every run (the tool
  executes the project's tests). New `--static` mode runs nothing:
  on a fixture whose test writes a marker file, `--static` left the
  marker **absent** while the phantom import still **BLOCKED**; a
  normal run created the marker. A clean project under `--static`
  can reach at most **INCONCLUSIVE**.
- **Conditional skips**: a fixture with `@skipIf(platform == 'win32')`
  now yields a **warning naming the condition**, and the test's
  assertions are counted again; an unconditional `@skip` in the same
  file still **BLOCKS**. In compare mode, a newly added `skipif`
  warns; a newly added unconditional skip still blocks.
- **Fallback classes**: on a fixture whose tests live in a plain
  `class TestCalc` (one passing, one failing, one needing a
  fixture), v4 reported **PASS** — the whole class was silently
  invisible to its fallback runner, failing test included. v5
  reports **BLOCKED**: 2 passed / 1 failed (`TestCalc::test_bad`),
  with `TestCalc::test_needs` named as unrunnable.
- No regressions: a clean fixture still returns **PASS** with zero
  findings.

## Proof (v4, 2026-11-27 — before/after compare, no-pytest fallback)

- Compare: a doctored copy of a healthy project (one test deleted,
  one weakened from 2 assertions to 1, one given a new skip) checked
  with `--original` → **BLOCKED**, with all three faults named at
  file:line and a summary line in the report. The same project
  compared against itself → all zeros, **PASS**.
- Fallback (run with an interpreter that has NO pytest): the clean
  and guarded fixtures → **PASS** via the built-in runner; a fixture
  whose test needs `tmp_path` → **PASS** with that test named as
  unrunnable in a warning; a project whose only test needs a fixture
  → **INCONCLUSIVE** with the reason stated; a deliberately broken
  assertion → **BLOCKED** (1 failed) under the fallback runner.
- No regressions: every v3 proof (clean, cheat, guarded, squat,
  stray, real-PyYAML, TuneKit, zip input) returns the same verdict.

## Proof (v3, 2026-11-27 — the name, zip input, watch mode)

- The tool now carries its real name, **RealAICodeCheck**, chosen
  because it explains the program; exact-name checks found it unused
  on PyPI, on GitHub, and on the web.
- Zip input: the clean fixture zipped flat → **PASS**; the cheating
  fixture zipped inside a top folder → **BLOCKED**, 7 findings.
- Watch mode, live test: a watched project printed **PASS**; a file
  containing a phantom import was added and the next verdict printed
  **BLOCKED**; the file was removed and the verdict returned to
  **PASS** — each change timestamped, the report rewritten each time.
- No regressions: all seven folder-mode proofs (clean, cheat,
  guarded, squat, stray, real-PyYAML, TuneKit) return exactly the
  v2 verdicts.

## Proof (v2, 2026-11-27 — the imports fix)

Three new fixtures, each one a case v1 got wrong, re-run before and
after the fix:

- A project whose only fault was an optional import guarded by
  `try/except ImportError` → v1 **BLOCKED** it as a phantom; v2
  **PASS** with one warning note.
- A project declaring `pyyaml` in an environment containing a fake
  package literally named `yaml` → v1 **PASS**; v2 **BLOCKED** —
  "provided by package `yaml`, NOT the declared `pyyaml`".
- A project importing a loose module file dropped into site-packages,
  owned by no package → v1 **PASS**; v2 **BLOCKED** — "a stray file,
  not a real package".
- The same project with the *real* PyYAML installed → **PASS**, zero
  findings (the ownership check does not punish honest packages).
- No regressions: clean fixture **PASS**, cheating fixture
  **BLOCKED** (7 findings), TuneKit **BLOCKED** (24 passed / 1
  failed, 7 warnings) — identical to v1.

## Proof (v1, 2026-11-22)

- A clean fixture project → **PASS**, zero findings.
- A deliberately cheating fixture (trivial/empty/assert-free tests, a
  skipped test, a swallowed exception, a phantom import, a real
  failure) → **BLOCKED**, every fault class named with file:line —
  while plain pytest alone called 5 of its 7 tests "passed".
- TuneKit (a real AI-built toolkit) → **BLOCKED**: on Gate's own run,
  24 passed and 1 failed — its own canary test proving its evaluation
  still uses placeholder predictions instead of real inference.

By dagdog.Tools.
