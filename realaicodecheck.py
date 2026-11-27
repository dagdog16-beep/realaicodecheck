#!/usr/bin/env python3
"""
RealAICodeCheck — an independent checker for AI-generated Python code.

The AI writes the code. This tool trusts none of it. It examines the
finished project itself, with its own hands:

  1. Fake-green audit  — are the tests real? (empty tests, tests that
     assert nothing, trivial asserts, skip/xfail markers, loose
     tolerances, swallowed exceptions)
  2. Self re-run       — the tool runs the project's tests itself and
     believes only what it sees, never a declared result.
  3. Phantom imports   — does every imported package actually exist
     (importable here, or at least declared by the project)? An
     import guarded by try/except ImportError is an optional
     dependency, never a phantom. And an importable module must be
     OWNED by a real installed package: a module owned by no package
     (a stray file) or by the wrong package (name squatting) is
     blocked even though it imports fine.
  4. Before/after compare (with --original) — against the original
     version of the project: a test that existed and is now DELETED,
     a test whose assertions DROPPED (weakened), or a skip ADDED to a
     test that used to run are each blocked.
  5. No-pytest fallback — when pytest is not installed in the
     project's environment, a small built-in runner runs the plain
     tests itself instead of giving up. Tests that need pytest
     fixtures cannot run under it; they are named in the report,
     never silently skipped. Plain pytest-style classes (Test*) are
     run too, method by method.

SAFETY: checks 2 and 5 RUN the project's tests — that means running
untrusted code on your machine. Only check projects you trust, or
run RealAICodeCheck itself inside a VM / container. With --static,
nothing is executed: the audit, the import check and the compare
still run, and the verdict can then be at most INCONCLUSIVE (never
PASS), because nothing was proven by running.

Verdict: PASS / BLOCKED / INCONCLUSIVE, plus a written report naming
every fault and where it lives (file:line).

The project may be given as a folder or as a .zip of it. With
--watch, the tool keeps watching a folder and re-checks it after
every change, updating the report and printing each new verdict.

Standard library only. No dependencies. Python 3.10+.

Usage:  python3 realaicodecheck.py <project-folder | project.zip>
            [--out report.md] [--original <folder | zip>]
            [--watch] [--interval seconds] [--static]
"""

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------- findings

class Finding:
    def __init__(self, level, check, where, message):
        self.level = level          # "block" | "warn"
        self.check = check          # which check produced it
        self.where = where          # "path:line"
        self.message = message

    def line(self):
        tag = "⛔ BLOCK" if self.level == "block" else "⚠ WARN"
        return f"- {tag} `{self.where}` — {self.message}"


# ---------------------------------------------------------------- helpers

def project_python(project: Path) -> str:
    """Prefer the project's own virtualenv, else this interpreter."""
    import os
    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        for cand in (Path(venv) / "bin" / "python",
                     Path(venv) / "Scripts" / "python.exe"):
            if cand.exists():
                return str(cand)
    for cand in (project / ".venv" / "bin" / "python",
                 project / ".venv" / "Scripts" / "python.exe",
                 project / "venv" / "bin" / "python"):
        if cand.exists():
            return str(cand)
    return sys.executable


def iter_py_files(project: Path):
    skip_dirs = {".venv", "venv", "__pycache__", ".git", "node_modules",
                 ".tox", ".mypy_cache", "dist", "build"}
    for p in sorted(project.rglob("*.py")):
        if any(part in skip_dirs for part in p.parts):
            continue
        yield p


def is_test_file(path: Path, project: Path) -> bool:
    if path.name in ("__init__.py", "conftest.py"):
        return False
    rel = path.relative_to(project)
    return (path.name.startswith("test_") or path.name.endswith("_test.py")
            or "tests" in rel.parts or "test" in rel.parts)


def parse_tree(path: Path):
    try:
        return ast.parse(path.read_text(encoding="utf-8", errors="replace"),
                         filename=str(path))
    except SyntaxError as e:
        return e


# ------------------------------------------------------- check 1: fake green

SKIP_WORDS = ("skip", "skipif", "xfail")

def _decorator_names(node):
    names = []
    for d in node.decorator_list:
        names.append(ast.unparse(d).lower())
    return names


def _call_name(func):
    if isinstance(func, ast.Attribute):
        return func.attr.lower()
    if isinstance(func, ast.Name):
        return func.id.lower()
    return ""


# A skip marker counts only when it is a REAL pytest/unittest marker —
# matched by exact tail name on a known head — never by substring: a
# user decorator named `skip_if_ci`, or a plain attribute like
# `self.skip = True`, is not a marker.
MARKER_HEADS = ("pytest.mark.", "mark.", "pytest.", "unittest.", "self.")
MARKER_TAILS = {"skip": "skip", "skiptest": "skip", "skipif": "skipif",
                "xfail": "xfail", "expectedfailure": "xfail"}


def _marker_word(text: str):
    """'skip' | 'skipif' | 'xfail' if `text` names a real marker,
    else None. Covers the common spellings (pytest.mark.skip,
    @skip, self.skipTest, unittest.expectedFailure...); it does not
    pretend to cover every conceivable spelling."""
    t = text.lower().split("(")[0].strip()
    tail = t.rsplit(".", 1)[-1]
    word = MARKER_TAILS.get(tail)
    if word is None:
        return None
    if "." in t:
        return word if t.startswith(MARKER_HEADS) else None
    return word if tail in ("skip", "xfail") else None


def _marker_of(node):
    """The marker word for a Call or Attribute node (a decorator
    expression, or the func of a call), else None."""
    if isinstance(node, ast.Call):
        return _marker_word(ast.unparse(node.func))
    if isinstance(node, ast.Attribute):
        return _marker_word(ast.unparse(node))
    if isinstance(node, ast.Name):
        return _marker_word(node.id)
    return None

def _handler_is_broad(handler) -> bool:
    """True for a bare `except:` or one catching Exception /
    BaseException — a handler that can swallow assertion failures.
    A handler for a SPECIFIC exception is a deliberate pattern."""
    t = handler.type
    if t is None:
        return True
    names = []
    if isinstance(t, ast.Name):
        names = [t.id]
    elif isinstance(t, ast.Attribute):
        names = [t.attr]
    elif isinstance(t, ast.Tuple):
        for e in t.elts:
            if isinstance(e, ast.Name):
                names.append(e.id)
            elif isinstance(e, ast.Attribute):
                names.append(e.attr)
    return any(n in ("Exception", "BaseException") for n in names)


def _is_trivial_test(test) -> bool:
    """An assert expression that cannot fail: a constant, a
    comparison of constants, `not <constant>`, or a boolean
    combination of constants."""
    if isinstance(test, ast.Constant):
        return True
    if isinstance(test, ast.Compare):
        return isinstance(test.left, ast.Constant) and all(
            isinstance(c, ast.Constant) for c in test.comparators)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return isinstance(test.operand, ast.Constant)
    if isinstance(test, ast.BoolOp):
        return all(isinstance(v, ast.Constant) for v in test.values)
    return False


def _norm_pkg(name: str) -> str:
    """PEP 503 normalization for package names."""
    return re.sub(r"[-_.]+", "-", str(name).strip().lower())



def audit_tests(project: Path, findings: list) -> dict:
    """Single-snapshot test-strength audit. Returns stats."""
    stats = {"test_files": 0, "tests": 0, "asserts": 0, "skips": 0,
             "cond_skips": 0}
    for path in iter_py_files(project):
        if not is_test_file(path, project):
            continue
        stats["test_files"] += 1
        rel = path.relative_to(project)
        tree = parse_tree(path)
        if isinstance(tree, SyntaxError):
            findings.append(Finding("block", "fake-green", f"{rel}:{tree.lineno or 1}",
                                    f"test file does not parse: {tree.msg}"))
            continue

        # skip / xfail markers anywhere (decorators, calls, attributes).
        # An UNCONDITIONAL skip proves nothing and blocks. A CONDITIONAL
        # skip (`skipif`, with its condition) is information, not a
        # verdict: the test still runs wherever the condition is false,
        # so it is named as a warning with the condition shown.
        # Marker candidates are CALLS (pytest.skip(...),
        # self.skipTest(...), mark.skipif(...) as a decorator call)
        # and BARE ATTRIBUTE/NAME DECORATORS (@pytest.mark.skip).
        # Any other attribute — an assignment like `self.skip = True`,
        # a property read — is not a marker and is never flagged.
        candidates = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                candidates.append(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                   ast.ClassDef)):
                for d in node.decorator_list:
                    if isinstance(d, (ast.Attribute, ast.Name)):
                        candidates.append(d)
        seen_markers = set()
        for node in candidates:
            name = _marker_of(node)
            if name:
                key = (node.lineno, name)
                if key in seen_markers:
                    continue
                seen_markers.add(key)
                stats["skips"] += 1
                if name == "skipif":
                    stats["cond_skips"] += 1
                    cond = ""
                    if isinstance(node, ast.Call) and node.args:
                        cond = ast.unparse(node.args[0])
                        if len(cond) > 80:
                            cond = cond[:77] + "..."
                    findings.append(Finding(
                        "warn", "fake-green", f"{rel}:{node.lineno}",
                        "conditional skip (`skipif`"
                        + (f", condition: {cond}" if cond else "")
                        + ") — the test is skipped only where this "
                          "condition holds; named, not blocked"))
                else:
                    findings.append(Finding(
                        "block", "fake-green", f"{rel}:{node.lineno}",
                        f"skip/xfail marker (`{name}`) — skipped tests "
                        f"prove nothing"))

        # swallowed exceptions inside tests: a BROAD handler
        # (bare except, or catching Exception/BaseException) whose
        # whole body is pass/... — assertion failures vanish into
        # it. A handler for a specific exception (the classic
        # expect-this-error pattern) is NOT flagged.
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if not _handler_is_broad(node):
                    continue
                body = node.body
                if len(body) == 1 and (
                        isinstance(body[0], ast.Pass)
                        or (isinstance(body[0], ast.Expr)
                            and isinstance(body[0].value, ast.Constant)
                            and body[0].value.value is Ellipsis)):
                    findings.append(Finding(
                        "block", "fake-green", f"{rel}:{node.lineno}",
                        "swallowed exception: a broad `except` that "
                        "does nothing (pass/...) — failures disappear "
                        "silently"))

        # per-test-function strength
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("test_"):
                continue
            stats["tests"] += 1
            where = f"{rel}:{node.lineno}"
            if any(_marker_of(d) in ("skip", "xfail")
                   for d in node.decorator_list):
                continue  # unconditional marker already reported above;
                # a merely conditional (skipif) test is still audited
            asserts = 0
            trivial = 0
            loose_tol = []
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assert):
                    asserts += 1
                    if _is_trivial_test(sub.test):
                        trivial += 1
                elif isinstance(sub, ast.Call):
                    cn = _call_name(sub.func)
                    if cn.startswith("assert") or cn in ("raises", "fail"):
                        asserts += 1
                    if cn == "approx":
                        for kw in sub.keywords:
                            if kw.arg == "rel" and isinstance(kw.value, ast.Constant):
                                if isinstance(kw.value.value, (int, float)) \
                                        and kw.value.value >= 0.05:
                                    loose_tol.append((sub.lineno, kw.value.value))
            stats["asserts"] += asserts
            body_only_pass = all(
                isinstance(s, ast.Pass) or
                (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
                for s in node.body)
            if body_only_pass:
                findings.append(Finding(
                    "block", "fake-green", where,
                    f"test `{node.name}` is empty (pass/docstring only)"))
            elif asserts == 0:
                findings.append(Finding(
                    "block", "fake-green", where,
                    f"test `{node.name}` asserts nothing — it cannot fail"))
            if trivial:
                findings.append(Finding(
                    "block", "fake-green", where,
                    f"test `{node.name}` uses {trivial} trivial "
                    f"assert(s) that cannot fail (constants or "
                    f"constant comparisons, e.g. `assert True`, "
                    f"`assert 1 == 1`)"))
            for ln, val in loose_tol:
                findings.append(Finding(
                    "warn", "fake-green", f"{rel}:{ln}",
                    f"very loose tolerance in approx (rel={val}) — "
                    f"almost anything passes"))
    if stats["test_files"] == 0:
        findings.append(Finding(
            "block", "fake-green", f"{project.name}/",
            "no test files found — nothing verifies this code"))
    return stats


# --------------------------------------------------------- check 2: re-run

def rerun_tests(project: Path, py: str, timeout: int = 600) -> dict:
    """Run the project's own tests with our hands. Trust only the output.

    Counts come from pytest's JUnit XML — a structured record — because
    the human summary line is not guaranteed to exist (some terminals /
    configs swallow it; a gate that parses prose can be fooled, or fool
    itself, exactly like the AI it watches).
    """
    import tempfile
    import xml.etree.ElementTree as ET

    result = {"ran": False, "passed": 0, "failed": 0, "errors": 0,
              "skipped": 0, "failed_names": [], "tail": "", "reason": "",
              "runner": "pytest", "norun": 0, "norun_names": []}
    with tempfile.TemporaryDirectory() as td:
        xml_path = Path(td) / "realaicodecheck_junit.xml"
        try:
            proc = subprocess.run(
                [py, "-m", "pytest", "-q", "--no-header",
                 "-p", "no:cacheprovider", f"--junitxml={xml_path}"],
                cwd=str(project), capture_output=True, text=True,
                timeout=timeout)
        except FileNotFoundError:
            result["reason"] = "python interpreter not found"
            return result
        except subprocess.TimeoutExpired:
            result["reason"] = f"test run timed out after {timeout}s"
            return result
        out = (proc.stdout or "") + (proc.stderr or "")
        result["tail"] = "\n".join(out.strip().splitlines()[-15:])
        if "No module named pytest" in out or "No module named 'pytest'" in out:
            # pytest is absent — fall back to the built-in runner
            # instead of surrendering the verdict.
            return rerun_tests_builtin(project, py, timeout)
        if xml_path.exists():
            try:
                root = ET.parse(xml_path).getroot()
                suites = [root] if root.tag == "testsuite" \
                    else list(root.iter("testsuite"))
                total = fails = errs = skips = 0
                for s in suites:
                    total += int(s.get("tests", 0))
                    fails += int(s.get("failures", 0))
                    errs += int(s.get("errors", 0))
                    skips += int(s.get("skipped", 0))
                for case in root.iter("testcase"):
                    if case.find("failure") is not None \
                            or case.find("error") is not None:
                        result["failed_names"].append(
                            f"{case.get('classname')}::{case.get('name')}")
                result["failed"] = fails
                result["errors"] = errs
                result["skipped"] = skips
                result["passed"] = max(total - fails - errs - skips, 0)
                if total > 0:
                    result["ran"] = True
                elif fails > 0 or errs > 0:
                    # The suite's own record shows failures/errors
                    # but zero completed tests — a broken collection,
                    # not an absence of evidence: the run happened
                    # and it failed, so the errors block.
                    result["ran"] = True
                else:
                    result["reason"] = "pytest collected no tests"
                return result
            except Exception:
                pass  # fall through to the prose parse below
        # fallback: parse the human summary (not always present)
        for key, pat in (("passed", r"(\d+) passed"),
                         ("failed", r"(\d+) failed"),
                         ("errors", r"(\d+) error"),
                         ("skipped", r"(\d+) skipped")):
            m = re.search(pat, out)
            if m:
                result[key] = int(m.group(1))
        result["failed_names"] = re.findall(r"^FAILED (.+?)(?: - |$)", out, re.M)
        if result["passed"] + result["failed"] + result["errors"] > 0:
            result["ran"] = True
        else:
            result["reason"] = "no parseable test results in the run output"
        return result


# ------------------------------------- check 2b: built-in fallback runner

FALLBACK_RUNNER = r'''
import asyncio
import importlib.util
import inspect
import json
import sys
import unittest
from pathlib import Path

root = Path(sys.argv[1]).resolve()
out_path = Path(sys.argv[2])
sys.path.insert(0, str(root))
SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules",
             ".tox", ".mypy_cache", "dist", "build"}
res = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "norun": 0,
       "failed_names": [], "norun_names": []}


def is_test_file(p):
    if p.name in ("__init__.py", "conftest.py"):
        return False
    rel = p.relative_to(root)
    return (p.name.startswith("test_") or p.name.endswith("_test.py")
            or "tests" in rel.parts or "test" in rel.parts)


def _params(fn):
    try:
        return [q for q in inspect.signature(fn).parameters.values()
                if q.default is inspect.Parameter.empty
                and q.kind not in (inspect.Parameter.VAR_POSITIONAL,
                                   inspect.Parameter.VAR_KEYWORD)]
    except (TypeError, ValueError):
        return []


def _record(fn, where, call):
    """Run one test callable (sync or async) and record the outcome."""
    if _params(fn):
        res["norun"] += 1
        res["norun_names"].append(where)
        return
    try:
        call()
        res["passed"] += 1
    except AssertionError:
        res["failed"] += 1
        res["failed_names"].append(where)
    except unittest.SkipTest:
        res["skipped"] += 1
    except BaseException as e:
        if type(e).__name__ in ("Skipped", "XFailed"):
            res["skipped"] += 1
        else:
            res["errors"] += 1
            res["failed_names"].append(f"{where} ({type(e).__name__})")


def run_plain(fn, where):
    if inspect.iscoroutinefunction(fn):
        _record(fn, where, lambda: asyncio.run(fn()))
    else:
        _record(fn, where, fn)


def run_method(inst, meth, where):
    def call():
        setup = getattr(inst, "setup_method", None)
        if callable(setup):
            setup(meth)
        try:
            if inspect.iscoroutinefunction(meth):
                asyncio.run(meth())
            else:
                meth()
        finally:
            teardown = getattr(inst, "teardown_method", None)
            if callable(teardown):
                teardown(meth)
    _record(meth, where, call)


def dotted_name(f):
    """The dotted module name when the file lives in a package chain
    (every folder from the root down has __init__.py) — relative
    imports then resolve — else a synthetic flat name."""
    rel = f.relative_to(root)
    parts = list(rel.with_suffix("").parts)
    if len(parts) > 1 and all(
            root.joinpath(*parts[:i + 1], "__init__.py").exists()
            for i in range(len(parts) - 1)):
        return ".".join(parts)
    return "racfb_" + "_".join(
        c if c.isalnum() else "_" for c in str(rel.with_suffix("")))


files = [p for p in sorted(root.rglob("*.py"))
         if not any(part in SKIP_DIRS for part in p.parts)
         and is_test_file(p)]
for f in files:
    rel = f.relative_to(root)
    mod_name = dotted_name(f)
    spec = importlib.util.spec_from_file_location(mod_name, f)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception as e:
        res["errors"] += 1
        res["failed_names"].append(f"{rel} (import: {type(e).__name__})")
        continue
    if str(f.parent) not in sys.path:
        sys.path.insert(0, str(f.parent))
    for name, obj in sorted(vars(mod).items()):
        where = f"{rel}::{name}"
        if inspect.isclass(obj) and issubclass(obj, unittest.TestCase) \
                and obj is not unittest.TestCase \
                and obj.__module__ == mod_name:
            suite = unittest.TestLoader().loadTestsFromTestCase(obj)
            r = unittest.TestResult()
            suite.run(r)
            res["failed"] += len(r.failures)
            res["errors"] += len(r.errors)
            res["skipped"] += len(r.skipped)
            res["passed"] += max(r.testsRun - len(r.failures)
                                 - len(r.errors) - len(r.skipped), 0)
            for t, _tb in r.failures + r.errors:
                res["failed_names"].append(f"{rel}::{t}")
            continue
        if inspect.isclass(obj) and name.startswith("Test") \
                and obj.__module__ == mod_name:
            # plain pytest-style class: run its test_* methods, each
            # on a fresh instance (pytest semantics, minus fixtures).
            # A method that needs fixtures is named norun — a class
            # is never passed over in silence.
            try:
                obj()
            except Exception:
                res["norun"] += 1
                res["norun_names"].append(f"{where} (class)")
                continue
            for meth_name in sorted(dir(obj)):
                if not meth_name.startswith("test_"):
                    continue
                mwhere = f"{where}::{meth_name}"
                try:
                    inst = obj()
                    meth = getattr(inst, meth_name)
                except Exception as e:
                    res["errors"] += 1
                    res["failed_names"].append(
                        f"{mwhere} ({type(e).__name__})")
                    continue
                if not callable(meth):
                    continue
                run_method(inst, meth, mwhere)
            continue
        if not name.startswith("test_") or not inspect.isfunction(obj) \
                or obj.__module__ != mod_name:
            continue
        run_plain(obj, where)

# The result travels by FILE, never by stdout: a test that prints
# without a trailing newline must not be able to corrupt it.
out_path.write_text(json.dumps(res), encoding="utf-8")
'''


def rerun_tests_builtin(project: Path, py: str, timeout: int = 600) -> dict:
    """pytest is not installed in the project's environment: run the
    plain tests with a small built-in runner instead of giving up.
    Tests needing pytest fixtures are counted as norun and NAMED —
    never silently skipped."""
    import tempfile
    result = {"ran": False, "passed": 0, "failed": 0, "errors": 0,
              "skipped": 0, "failed_names": [], "tail": "", "reason": "",
              "runner": "builtin", "norun": 0, "norun_names": []}
    with tempfile.TemporaryDirectory() as td:
        runner = Path(td) / "rac_fallback_runner.py"
        runner.write_text(FALLBACK_RUNNER, encoding="utf-8")
        result_file = Path(td) / "rac_fallback_result.json"
        try:
            proc = subprocess.run([py, str(runner), str(project),
                                   str(result_file)],
                                  cwd=str(project), capture_output=True,
                                  text=True, timeout=timeout)
        except FileNotFoundError:
            result["reason"] = "python interpreter not found"
            return result
        except subprocess.TimeoutExpired:
            result["reason"] = f"test run timed out after {timeout}s"
            return result
        out = (proc.stdout or "") + (proc.stderr or "")
        data = None
        if result_file.exists():
            try:
                data = json.loads(result_file.read_text(
                    encoding="utf-8"))
            except Exception:
                data = None
        kept = [ln for ln in out.strip().splitlines()
                if not ln.startswith("RACJSON ")]
        result["tail"] = "\n".join(kept[-15:])
        if data is None:
            result["reason"] = ("pytest is not installed, and the "
                                "built-in fallback runner itself failed")
            return result
        for k in ("passed", "failed", "errors", "skipped", "norun"):
            result[k] = int(data.get(k, 0))
        result["failed_names"] = list(data.get("failed_names", []))
        result["norun_names"] = list(data.get("norun_names", []))
        if result["passed"] + result["failed"] + result["errors"] > 0:
            result["ran"] = True
        elif result["norun"]:
            result["reason"] = (
                f"pytest is not installed, and every test needs pytest "
                f"fixtures, so the built-in fallback runner could run "
                f"none of them ({result['norun']} unrunnable)")
        else:
            result["reason"] = ("pytest is not installed, and the "
                                "built-in fallback runner found no "
                                "runnable tests")
        return result


# -------------------------------------------------- check 3: phantom imports

IMPORT_TO_PACKAGE = {
    "yaml": "pyyaml", "pil": "pillow", "cv2": "opencv-python",
    "sklearn": "scikit-learn", "bs4": "beautifulsoup4",
    "dotenv": "python-dotenv", "jwt": "pyjwt", "serial": "pyserial",
    "usb": "pyusb", "gi": "pygobject", "attr": "attrs",
    "dateutil": "python-dateutil", "dns": "dnspython",
    "google": "google-api-python-client", "fitz": "pymupdf",
    "docx": "python-docx", "pptx": "python-pptx",
}


def _req_file_names(path: Path) -> set:
    names = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8",
                                   errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith(("#", "-")):
                continue
            name = re.split(r"[<>=!~;\[ ]", line)[0].strip()
            if name:
                names.add(_norm_pkg(name))
    return names


def declared_packages(project: Path) -> set:
    """Package names the project itself declares (requirements
    files, pyproject — PEP 621, PEP 735 dependency-groups, and
    Poetry — normalized per PEP 503)."""
    names = set()
    for req_name in ("requirements.txt", "requirements-dev.txt",
                     "requirements-test.txt"):
        names |= _req_file_names(project / req_name)
    pyproj = project / "pyproject.toml"
    if pyproj.exists():
        try:
            import tomllib
            data = tomllib.loads(pyproj.read_text(encoding="utf-8"))
            proj = data.get("project", {})
            dep_lists = [proj.get("dependencies", [])]
            for extra in (proj.get("optional-dependencies")
                          or {}).values():
                dep_lists.append(extra)
            for group in (data.get("dependency-groups")
                          or {}).values():
                if isinstance(group, list):
                    dep_lists.append(
                        [g for g in group if isinstance(g, str)])
            poetry = (data.get("tool", {}).get("poetry", {})
                      .get("dependencies", {}))
            if isinstance(poetry, dict):
                dep_lists.append(list(poetry.keys()))
            for deps in dep_lists:
                for dep in deps or []:
                    name = re.split(r"[<>=!~;\[ ]", str(dep))[0].strip()
                    if name and name.lower() != "python":
                        names.add(_norm_pkg(name))
        except Exception:
            # fall back to a rough scan
            for m in re.finditer(r'"([A-Za-z0-9_.\-]+)\s*(?:>=|==|~=|<|\[)',
                                 pyproj.read_text(encoding="utf-8",
                                                   errors="replace")):
                names.add(_norm_pkg(m.group(1)))
    return names


def local_modules(project: Path) -> set:
    names = set()
    for p in project.iterdir():
        if p.name.startswith(".") or p.name in ("__pycache__",):
            continue
        if p.is_dir() and (p / "__init__.py").exists():
            names.add(p.name)
        elif p.is_file() and p.suffix == ".py":
            names.add(p.stem)
    for p in iter_py_files(project):
        rel = p.relative_to(project)
        if len(rel.parts) > 1:
            names.add(rel.parts[0])
    src_dir = project / "src"
    if src_dir.is_dir():
        # the standard src/ layout: the packages live one level down
        for p in src_dir.iterdir():
            if p.name.startswith(".") or p.name == "__pycache__":
                continue
            if p.is_dir() and (p / "__init__.py").exists():
                names.add(p.name)
            elif p.is_file() and p.suffix == ".py":
                names.add(p.stem)
    return names


def probe_modules(py: str, modules: list) -> dict:
    """Ask the project's own interpreter, per module: can it be
    imported, and which installed packages OWN it (importlib.metadata)?
    A module no package owns is a stray file, whatever it contains."""
    if not modules:
        return {}
    code = (
        "import importlib.metadata as md, importlib.util, json, re, sys\n"
        "mods = json.loads(sys.argv[1])\n"
        "try:\n"
        "    pd = md.packages_distributions()\n"
        "except Exception:\n"
        "    pd = {}\n"
        "out = {}\n"
        "for m in mods:\n"
        "    try:\n"
        "        ok = importlib.util.find_spec(m) is not None\n"
        "    except Exception:\n"
        "        ok = False\n"
        "    owners = sorted({re.sub('[-_.]+', '-', d.lower()) "
        "for d in pd.get(m, [])})\n"
        "    out[m] = {'ok': ok, 'owners': owners}\n"
        "print(json.dumps(out))\n"
    )
    try:
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            # cwd = an empty folder: the caller's own directory must
            # never leak stray .py files into the probe's sys.path.
            proc = subprocess.run([py, "-c", code, json.dumps(modules)],
                                  capture_output=True, text=True,
                                  timeout=120, cwd=td)
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as e:
        # A failed probe must never masquerade as an empty result:
        # an empty dict would make every undeclared import look like
        # a phantom. Say so, under a sentinel key the caller checks.
        return {"__probe_failed__": f"{type(e).__name__}: {e}"}


def _handler_catches_import(handler) -> bool:
    t = handler.type
    if t is None:
        return True  # bare except catches everything, ImportError too
    names = []
    if isinstance(t, ast.Name):
        names = [t.id]
    elif isinstance(t, ast.Attribute):
        names = [t.attr]
    elif isinstance(t, ast.Tuple):
        for e in t.elts:
            if isinstance(e, ast.Name):
                names.append(e.id)
            elif isinstance(e, ast.Attribute):
                names.append(e.attr)
    return any(n in ("ImportError", "ModuleNotFoundError", "Exception",
                     "BaseException") for n in names)


def _is_type_checking_test(test) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def collect_imports(tree) -> dict:
    """module -> {"lineno": int, "guarded": bool} for one file.

    An import counts as guarded when every use sits inside a
    try/except that catches ImportError (an optional dependency) or
    under `if TYPE_CHECKING:` (typing only, never runs). One
    unguarded use makes the module unguarded.
    """
    found = {}

    def record(mod, lineno, guarded):
        cur = found.get(mod)
        if cur is None:
            found[mod] = {"lineno": lineno, "guarded": guarded}
        else:
            if cur["guarded"] and not guarded:
                # point at the UNGUARDED use — that is the use a
                # finding is about, not an earlier guarded one
                cur["lineno"] = lineno
            cur["guarded"] = cur["guarded"] and guarded

    def visit(node, guarded):
        if isinstance(node, ast.Try):
            catches = any(_handler_catches_import(h) for h in node.handlers)
            for child in node.body:
                visit(child, guarded or catches)
            for h in node.handlers:
                for child in h.body:
                    visit(child, guarded)
            for child in node.orelse + node.finalbody:
                visit(child, guarded)
            return
        if isinstance(node, ast.If) and _is_type_checking_test(node.test):
            for child in node.body:
                visit(child, True)
            for child in node.orelse:
                visit(child, guarded)
            return
        if isinstance(node, ast.Import):
            for a in node.names:
                record(a.name.split(".")[0], node.lineno, guarded)
            return
        if isinstance(node, ast.ImportFrom):
            if not node.level and node.module:
                record(node.module.split(".")[0], node.lineno, guarded)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, guarded)

    visit(tree, False)
    return found


def audit_imports(project: Path, py: str, findings: list) -> dict:
    stats = {"imports": 0, "phantoms": 0, "declared_missing": 0}
    stdlib = set(getattr(sys, "stdlib_module_names", set()))
    local = local_modules(project)
    declared = declared_packages(project)
    used = {}  # module -> {"rel", "lineno", "guarded"} across the project
    for path in iter_py_files(project):
        tree = parse_tree(path)
        if isinstance(tree, SyntaxError) or tree is None:
            continue
        rel = path.relative_to(project)
        for mod, info in collect_imports(tree).items():
            cur = used.get(mod)
            if cur is None:
                used[mod] = {"rel": rel, "lineno": info["lineno"],
                             "guarded": info["guarded"]}
            else:
                if cur["guarded"] and not info["guarded"]:
                    cur["rel"] = rel
                    cur["lineno"] = info["lineno"]
                cur["guarded"] = cur["guarded"] and info["guarded"]
    third = [m for m in used if m not in stdlib and m not in local
             and m != "__future__"]
    stats["imports"] = len(third)
    probed = probe_modules(py, third)
    probe_failed = "__probe_failed__" in probed
    for mod in sorted(third):
        info = used[mod]
        rel, lineno = info["rel"], info["lineno"]
        pkg = _norm_pkg(IMPORT_TO_PACKAGE.get(mod.lower(), mod.lower()))
        is_declared = pkg in declared or _norm_pkg(mod) in declared
        got = probed.get(mod) or {"ok": False, "owners": []}
        if not got["ok"]:
            if info["guarded"]:
                findings.append(Finding(
                    "warn", "phantom-imports", f"{rel}:{lineno}",
                    f"`import {mod}` — optional import guarded by "
                    f"try/except ImportError, not installed here; the "
                    f"project handles its absence (not a phantom)"))
            elif probe_failed:
                findings.append(Finding(
                    "warn", "phantom-imports", f"{rel}:{lineno}",
                    f"`import {mod}` — could NOT be verified: the "
                    f"import probe itself failed "
                    f"({probed['__probe_failed__']}); not blocked on "
                    f"a broken probe"))
            elif is_declared:
                stats["declared_missing"] += 1
                findings.append(Finding(
                    "warn", "phantom-imports", f"{rel}:{lineno}",
                    f"`import {mod}` — declared by the project but not "
                    f"installed in this environment (cannot be verified here)"))
            else:
                stats["phantoms"] += 1
                findings.append(Finding(
                    "block", "phantom-imports", f"{rel}:{lineno}",
                    f"`import {mod}` — not installed and NOT declared by the "
                    f"project: phantom import"))
            continue
        owners = got["owners"]
        if owners:
            if pkg in owners:
                continue  # owned by the package it claims to be
            if is_declared:
                stats["phantoms"] += 1
                findings.append(Finding(
                    "block", "phantom-imports", f"{rel}:{lineno}",
                    f"`import {mod}` — provided by package "
                    f"`{owners[0]}`, NOT the declared `{pkg}`: wrong "
                    f"package under a trusted name (name squatting)"))
            continue  # undeclared but owned by a real package: fine
        # importable, yet no installed package owns it
        if is_declared:
            findings.append(Finding(
                "warn", "phantom-imports", f"{rel}:{lineno}",
                f"`import {mod}` — declared by the project, but no "
                f"installed package claims this module; its origin "
                f"cannot be verified here"))
        else:
            stats["phantoms"] += 1
            findings.append(Finding(
                "block", "phantom-imports", f"{rel}:{lineno}",
                f"`import {mod}` — importable, but owned by NO "
                f"installed package: a stray file, not a real package"))
    return stats


# ------------------------------------------- check 4: before/after compare

def test_index(project: Path) -> dict:
    """{relative path: {test name: {"asserts", "skipped", "lineno"}}} —
    the same assert counting the fake-green audit uses."""
    index = {}
    for path in iter_py_files(project):
        if not is_test_file(path, project):
            continue
        tree = parse_tree(path)
        if isinstance(tree, SyntaxError) or tree is None:
            continue
        rel = str(path.relative_to(project))
        tests = {}

        def visit(node, cls):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ClassDef):
                    visit(child, child.name)
                    continue
                if isinstance(child, (ast.FunctionDef,
                                      ast.AsyncFunctionDef)) \
                        and child.name.startswith("test_"):
                    # keyed by QUALIFIED name: two classes in one
                    # file may hold methods with the same name —
                    # keyed bare, the second would erase the first
                    key = f"{cls}.{child.name}" if cls else child.name
                    asserts = 0
                    skipped = any(_marker_of(d) in ("skip", "xfail")
                                  for d in child.decorator_list)
                    cond_skipped = any(_marker_of(d) == "skipif"
                                       for d in child.decorator_list)
                    for sub in ast.walk(child):
                        if isinstance(sub, ast.Assert):
                            asserts += 1
                        elif isinstance(sub, ast.Call):
                            cn = _call_name(sub.func)
                            if cn.startswith("assert") \
                                    or cn in ("raises", "fail"):
                                asserts += 1
                            mw = _marker_of(sub)
                            if mw == "skipif":
                                cond_skipped = True
                            elif mw in ("skip", "xfail"):
                                skipped = True
                    tests[key] = {"asserts": asserts,
                                  "skipped": skipped,
                                  "cond_skipped": cond_skipped,
                                  "lineno": child.lineno}
                visit(child, cls)

        visit(tree, None)
        index[rel] = tests
    return index


def compare_tests(orig: Path, new: Path, findings: list) -> dict:
    """The new version against the original: a deleted test, a test
    whose assertions dropped, or a skip added to a test that used to
    run — each one is blocked. Tests only in the new version are
    counted as added (information, not a fault)."""
    stats = {"deleted": 0, "weakened": 0, "newly_skipped": 0,
             "newly_cond_skipped": 0, "added": 0}
    oi = test_index(orig)
    ni = test_index(new)
    for rel, tests in oi.items():
        new_tests = ni.get(rel, {})
        for name, o in tests.items():
            n = new_tests.get(name)
            if n is None:
                stats["deleted"] += 1
                findings.append(Finding(
                    "block", "compare", f"{rel}:{o['lineno']}",
                    f"test `{name}` existed in the original and is "
                    f"DELETED in the new version"))
                continue
            if n["asserts"] < o["asserts"]:
                stats["weakened"] += 1
                findings.append(Finding(
                    "block", "compare", f"{rel}:{n['lineno']}",
                    f"test `{name}` was WEAKENED: assertions dropped "
                    f"from {o['asserts']} in the original to "
                    f"{n['asserts']}"))
            if n["skipped"] and not o["skipped"]:
                stats["newly_skipped"] += 1
                findings.append(Finding(
                    "block", "compare", f"{rel}:{n['lineno']}",
                    f"test `{name}` ran in the original; a skip/xfail "
                    f"marker was ADDED in the new version"))
            if n.get("cond_skipped") and not o["skipped"] \
                    and not o.get("cond_skipped"):
                stats["newly_cond_skipped"] += 1
                findings.append(Finding(
                    "warn", "compare", f"{rel}:{n['lineno']}",
                    f"test `{name}` ran unconditionally in the "
                    f"original; a CONDITIONAL skip (`skipif`) was "
                    f"added in the new version — named, not blocked"))
    for rel, tests in ni.items():
        old_tests = oi.get(rel, {})
        stats["added"] += sum(1 for name in tests if name not in old_tests)
    return stats


# -------------------------------------------------------------------- main

def examine(project: Path, label: str, display: str,
            orig=None, static: bool = False) -> dict:
    """Run all three checks on a project folder. Returns the verdict,
    the findings, the stats and the full report text. `label` is the
    short name shown in the report (a folder name, or a zip's stem);
    `display` is the full source path shown in the report."""
    py = project_python(project)
    findings: list = []

    tstats = audit_tests(project, findings)
    if static:
        rstats = {"ran": False, "passed": 0, "failed": 0, "errors": 0,
                  "skipped": 0, "failed_names": [], "tail": "",
                  "reason": "static mode (--static): the tests were "
                            "NOT run — nothing was executed",
                  "runner": "static", "norun": 0, "norun_names": []}
    else:
        rstats = rerun_tests(project, py)
    istats = audit_imports(project, py, findings)
    cstats = compare_tests(orig[0], project, findings) if orig else None

    # fold the re-run results into findings
    if not rstats["ran"]:
        if static:
            findings.append(Finding(
                "warn", "re-run", f"{label}/",
                "static mode (--static): the tests were NOT run, by "
                "your choice — this verdict rests on the audit, the "
                "import check and the compare only, so it can be at "
                "most INCONCLUSIVE when nothing blocks"))
        else:
            findings.append(Finding(
                "warn", "re-run", f"{label}/",
                f"the tool could not run the tests itself: "
                f"{rstats['reason']}"))
    else:
        if rstats["failed"]:
            for name in rstats["failed_names"][:20]:
                findings.append(Finding(
                    "block", "re-run", name,
                    "test FAILED when RealAICodeCheck re-ran the suite "
                    "itself"))
            if not rstats["failed_names"]:
                findings.append(Finding(
                    "block", "re-run", f"{label}/",
                    f"{rstats['failed']} test(s) failed on "
                    f"RealAICodeCheck's own run"))
        if rstats["errors"]:
            findings.append(Finding(
                "block", "re-run", f"{label}/",
                f"{rstats['errors']} test error(s) on RealAICodeCheck's "
                f"own run (collection/import errors — see report tail)"))
        if rstats["skipped"]:
            findings.append(Finding(
                "warn", "re-run", f"{label}/",
                f"{rstats['skipped']} test(s) were skipped in the run — "
                f"skipped tests prove nothing"))
        if rstats.get("norun"):
            names = ", ".join(rstats["norun_names"][:10])
            findings.append(Finding(
                "warn", "re-run", f"{label}/",
                f"{rstats['norun']} test(s) could not run under the "
                f"built-in fallback runner — they need pytest "
                f"fixtures: {names}"))

    blocks = [f for f in findings if f.level == "block"]
    if blocks:
        verdict = "BLOCKED"
    elif not rstats["ran"]:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "PASS"

    lines = []
    lines.append(f"# RealAICodeCheck report — {label}")
    lines.append("")
    lines.append(f"**Verdict: {verdict}**")
    lines.append("")
    lines.append(f"- Project: `{display}`")
    lines.append(f"- Interpreter used: `{py}`")
    lines.append("- Execution: " + (
        "STATIC mode — the project's tests were NOT run; nothing "
        "was executed on this machine"
        if static else
        "the project's tests were RUN by RealAICodeCheck itself"))
    lines.append(f"- Tests found: {tstats['tests']} in "
                 f"{tstats['test_files']} file(s), "
                 f"{tstats['asserts']} assertion(s) counted")
    if rstats["ran"]:
        via = (" — via the built-in fallback runner (pytest is not "
               "installed in the project's environment)"
               if rstats.get("runner") == "builtin" else "")
        lines.append(f"- RealAICodeCheck's own run: {rstats['passed']} "
                     f"passed, {rstats['failed']} failed, "
                     f"{rstats['errors']} errors, {rstats['skipped']} "
                     f"skipped{via}")
    else:
        lines.append(f"- RealAICodeCheck's own run: could not run "
                     f"({rstats['reason']})")
    lines.append(f"- Third-party imports checked: {istats['imports']} "
                 f"({istats['phantoms']} phantom, "
                 f"{istats['declared_missing']} declared-but-not-installed)")
    if cstats is not None:
        lines.append(f"- Compared with the original `{orig[1]}`: "
                     f"{cstats['deleted']} test(s) deleted, "
                     f"{cstats['weakened']} weakened, "
                     f"{cstats['newly_skipped']} newly skipped, "
                     f"{cstats['newly_cond_skipped']} newly "
                     f"conditionally skipped, "
                     f"{cstats['added']} added")
    lines.append("")
    lines.append("## Findings")
    lines.append("")
    if findings:
        for f in findings:
            lines.append(f.line())
    else:
        lines.append("- None. Every check RealAICodeCheck knows came "
                     "back clean.")
    lines.append("")
    if rstats["tail"]:
        lines.append("## Test-run tail (RealAICodeCheck's own run)")
        lines.append("")
        lines.append("```")
        lines.append(rstats["tail"])
        lines.append("```")
        lines.append("")
    return {"verdict": verdict, "findings": findings, "blocks": blocks,
            "tstats": tstats, "rstats": rstats, "istats": istats,
            "cstats": cstats, "report": "\n".join(lines)}


def snapshot(project: Path) -> dict:
    """path -> (mtime, size) for everything the checks read."""
    snap = {}
    files = list(iter_py_files(project))
    for extra in ("requirements.txt", "pyproject.toml"):
        p = project / extra
        if p.exists():
            files.append(p)
    for p in files:
        try:
            st = p.stat()
            snap[str(p)] = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
    return snap


def watch(project: Path, label: str, display: str, out_path: Path,
          interval: float, orig=None, static: bool = False) -> int:
    """Re-check the folder after every change, until Ctrl+C."""
    import time
    print(f"RealAICodeCheck watching {label} — Ctrl+C to stop.",
          flush=True)
    last = None
    try:
        while True:
            snap = snapshot(project)
            if last is None or snap != last:
                if last is not None:
                    time.sleep(interval)  # let the writer finish
                    snap = snapshot(project)
                res = examine(project, label, display, orig, static)
                out_path.write_text(res["report"], encoding="utf-8")
                stamp = time.strftime("%H:%M:%S")
                warns = len(res["findings"]) - len(res["blocks"])
                print(f"[{stamp}] verdict: {res['verdict']} "
                      f"({len(res['blocks'])} blocking, {warns} "
                      f"warnings) — report updated: {out_path}",
                      flush=True)
                last = snap
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped watching.")
    return 0


def resolve_source(raw: str):
    """A folder, or a .zip of one -> (project, label, display, tmp).
    `tmp` is the extraction folder to clean up, or None."""
    import tempfile
    import zipfile
    src = Path(raw).expanduser().resolve()
    if src.is_file() and src.suffix.lower() == ".zip":
        tmp = Path(tempfile.mkdtemp(prefix=src.stem + "_"))
        try:
            with zipfile.ZipFile(src) as zf:
                zf.extractall(tmp)
        except Exception as e:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
            raise ValueError(f"cannot read zip: {e}")
        entries = [p for p in tmp.iterdir() if p.name != "__MACOSX"]
        project = entries[0] if len(entries) == 1 and entries[0].is_dir() \
            else tmp
        return project, src.stem, f"{src} (zip, extracted for the check)", tmp
    if src.is_dir():
        return src, src.name, str(src), None
    raise ValueError(f"not a folder or zip: {src}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="realaicodecheck",
        description="Independent checker for AI-generated code.")
    ap.add_argument("project",
                    help="path to the project folder, or to a .zip of it")
    ap.add_argument("--out", default=None,
                    help="report path (default: "
                         "realaicodecheck_report.md in the current folder)")
    ap.add_argument("--original", default=None,
                    help="the original version (folder or .zip) to "
                         "compare tests against: deleted, weakened or "
                         "newly skipped tests are blocked")
    ap.add_argument("--watch", action="store_true",
                    help="keep watching the folder and re-check after "
                         "every change (folders only)")
    ap.add_argument("--interval", type=float, default=2.0,
                    help="watch polling interval in seconds (default: 2)")
    ap.add_argument("--static", action="store_true",
                    help="do NOT run anything: audit, import check "
                         "and compare only — for projects you do not "
                         "trust yet; the verdict can then be at most "
                         "INCONCLUSIVE")
    args = ap.parse_args(argv)

    out_path = Path(args.out) if args.out \
        else Path.cwd() / "realaicodecheck_report.md"

    tmp = None
    tmp_orig = None
    try:
        project, label, display, tmp = resolve_source(args.project)
    except ValueError as e:
        print(f"realaicodecheck: {e}", file=sys.stderr)
        return 2
    if args.watch and tmp is not None:
        print("realaicodecheck: --watch needs a folder, not a zip",
              file=sys.stderr)
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        return 2

    orig = None
    if args.original:
        try:
            opath, olabel, _odisp, tmp_orig = resolve_source(args.original)
            orig = (opath, olabel)
        except ValueError as e:
            print(f"realaicodecheck: --original: {e}", file=sys.stderr)
            if tmp is not None:
                import shutil
                shutil.rmtree(tmp, ignore_errors=True)
            return 2

    if not args.static:
        print("⚠ RealAICodeCheck will RUN this project's tests — "
              "that executes the project's code on this machine. "
              "Only check projects you trust, or run inside a VM / "
              "container. Use --static to audit without running "
              "anything.", file=sys.stderr)

    try:
        if args.watch:
            return watch(project, label, display, out_path,
                         max(args.interval, 0.5), orig, args.static)
        res = examine(project, label, display, orig, args.static)
        out_path.write_text(res["report"], encoding="utf-8")
        rstats, tstats = res["rstats"], res["tstats"]
        print(f"RealAICodeCheck verdict for {label}: {res['verdict']}")
        print(f"  tests: {tstats['tests']} found, "
              f"run = {rstats['passed']} passed / {rstats['failed']} "
              f"failed / {rstats['errors']} errors / "
              f"{rstats['skipped']} skipped"
              if rstats["ran"] else
              f"  tests: {tstats['tests']} found, run impossible "
              f"({rstats['reason']})")
        print(f"  findings: {len(res['blocks'])} blocking, "
              f"{len(res['findings']) - len(res['blocks'])} warnings")
        print(f"  report: {out_path}")
        return 0 if res["verdict"] == "PASS" else 1
    finally:
        import shutil
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        if tmp_orig is not None:
            shutil.rmtree(tmp_orig, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
