"""Run the Python quality acceptance against a locally prepared check image."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from masf import checks, ub_checks
from masf.network_smoke import test_policy, test_reservations
from masf.system import command, docker_env


POSITIVE = "def is_positive(value):\n    return value > 0\n"
UNCOVERED = "def is_positive(value):\n    if value == 12:\n        return True\n    return value > 0\n"
DELETION_BASE = ("def is_positive(value):\n    adjusted = value + 1\n"
                 "    if value == 12:\n        return True\n    return adjusted > 0\n")
DELETION_CANDIDATE = DELETION_BASE.replace("    if value == 12:\n        return True\n", "")
DELETION_TESTS = """import unittest
import app

class Behavior(unittest.TestCase):
    def test_values(self):
        for value in (-2, -1, 0, 1):
            self.assertIs(app.is_positive(value), value >= 0)
"""

DUPLICATE = """def calculate(value):
    total = value + 2
    scaled = total * 3
    shifted = scaled - 4
    adjusted = shifted * 5
    offset = adjusted + 6
    result = offset - 7
    return result
"""

COMPLEX = "def calculate(value):\n" + "".join(
    f"    if value == {number}:\n        return {number * 2}\n"
    for number in range(1, 10)
) + "    return 0\n"

TESTS = """import unittest

import app


class Behavior(unittest.TestCase):
    def test_positive(self):
        self.assertIs(app.is_positive(1), True)
"""
BOUNDARIES = """
    def test_non_positive(self):
        self.assertIs(app.is_positive(0), False)
        self.assertIs(app.is_positive(-1), False)
"""
COMPLEX_TEST = """
    def test_calculate(self):
        for value in range(10):
            self.assertEqual(app.calculate(value), value * 2)
"""
DUPLICATE_TEST = """
    def test_both_calculations(self):
        import existing

        for value, candidate, base in ((0, -21, 9), (1, -21, 24), (5, -6, 84), (9, 24, 144)):
            self.assertEqual(app.calculate(value), candidate)
            self.assertEqual(existing.calculate(value), base)
"""

TOOL_IMAGE = os.environ.get("MASF_UB_MODE_TEST_IMAGE")


class QualityFixture:
    scenarios = {
        "passed": (POSITIVE, TESTS + BOUNDARIES),
        "crapper": (POSITIVE + "\n\n" + COMPLEX, TESTS + BOUNDARIES + COMPLEX_TEST),
        "dryer": (POSITIVE + "\n\n" + DUPLICATE.replace("+ 2", "// 3"), TESTS + BOUNDARIES + DUPLICATE_TEST),
        "mutator": (POSITIVE, TESTS),
        "uncovered": (UNCOVERED, TESTS + BOUNDARIES),
    }

    def export(self, work, source, tests, policy, *, base_source=None, extra_files=None):
        work.mkdir()
        repository = work / "git"
        command(["git", "init", "--quiet", str(repository)])

        def git(*args):
            return command(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                            *args], cwd=repository)

        (repository / "existing.py").write_text(DUPLICATE, encoding="utf-8")
        if base_source is not None:
            (repository / "app.py").write_text(base_source, encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "Base")
        base = git("rev-parse", "HEAD")
        (repository / "app.py").write_text(source, encoding="utf-8")
        (repository / "verify.py").write_text(tests, encoding="utf-8")
        for name, contents in (extra_files or {}).items():
            (repository / name).write_text(contents, encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "Candidate")
        candidate = git("rev-parse", "HEAD")
        bare = work / "bare"
        git("clone", "--quiet", "--bare", str(repository), str(bare))
        workspace = work / "workspace"
        workspace.mkdir()

        def store(*args):
            return command(["git", "--git-dir", str(bare), *args], cwd=work)

        store("read-tree", candidate)
        store("--work-tree", str(workspace), "checkout-index", "--all",
              "--prefix=" + str(workspace) + "/")
        self.assertFalse((workspace / ".git").exists())
        selection = ub_checks.scope(store, base, base, candidate, policy)
        self.assertEqual(selection["changed"], ["app.py"])
        self.assertEqual(selection["comparison"], ["app.py", "existing.py"])
        return workspace, candidate, selection

    def policy(self, adapter):
        return {"command": [adapter], "test_command": ["python3", "-B", "-m", "unittest", "verify"],
                "exclude": {"verify.py": "El arnés de pruebas no es código de producción del fixture"}}

    def assert_control(self, report, name):
        if name == "passed":
            self.assertEqual(report["status"], "passed", report)
            return
        self.assertEqual(report["status"], "findings", report)
        tool = "mutator" if name == "uncovered" else name
        self.assertEqual({item["tool"] for item in report["findings"]}, {tool}, report)
        observed = report["findings"]
        self.assertTrue(observed, report)
        if name == "crapper":
            self.assertTrue(any(item["score"] == 10 for item in observed), observed)
        if name == "dryer":
            self.assertTrue(any({item["left"], item["right"]} == {"app.py", "existing.py"}
                                and item["similarity"] == 0.8 for item in observed), observed)
        if name == "mutator":
            self.assertTrue(any(item["status"] == "survived" for item in observed), observed)
        if name == "uncovered":
            self.assertTrue(any(item["status"] == "uncovered" for item in observed), observed)


@unittest.skipUnless(os.environ.get("MASF_TEST_ENGINE") == "1" and TOOL_IMAGE,
                     "requires local Docker Engine and MASF_UB_MODE_TEST_IMAGE")
class UbModeEngine(QualityFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Inspect a local image first so the fixture never relies on registry access.
        image_id = command(["docker", "image", "inspect", "--format", "{{.Id}}", TOOL_IMAGE],
                           env=docker_env())
        print(f"ub-mode check image {TOOL_IMAGE} {image_id}", flush=True)

    def run_fixture(self, work, source, tests, *, compose, name, base_source=None, extra_files=None):
        policy = self.policy("/opt/masf-tools/ub-mode-check")
        workspace, candidate, selection = self.export(work, source, tests, policy,
                                                      base_source=base_source, extra_files=extra_files)
        if base_source is not None:
            self.assertEqual(selection["ranges"], {"app.py": [[2, 2]]})
        repo = {"runner_image": TOOL_IMAGE, "setup": [], "checks": [policy["test_command"]], "ub_mode": policy}
        if compose:
            profile = {
                "services": {"app": {
                    "image": TOOL_IMAGE, "user": f"{os.getuid()}:{os.getgid()}",
                    "working_dir": "/workspace", "command": ["sleep", "infinity"],
                    "volumes": [{"type": "bind", "source": "${MASF_WORKSPACE}", "target": "/workspace"}],
                }},
                "networks": {"default": {"internal": True}},
            }
            (work / "compose.yaml").write_text(json.dumps(profile), encoding="utf-8")
            repo["compose"] = {"files": ["compose.yaml"], "service": "app"}
        evidence = work / "evidence"
        result = checks.verify(repo, work / "factory.toml", workspace, candidate, evidence,
                               "ub-mode-acceptance", 180, quality=(selection, False),
                               policy=test_policy(), reservations=test_reservations(),
                               discard_workspace=True)
        self.assertFalse(workspace.exists())
        self.assertFalse((evidence / "cleanup.json").exists())
        self.assertIn("ub_mode", result, result)
        report = json.loads((evidence / "ub-mode.json").read_text(encoding="utf-8"))
        self.assertEqual(report["scope"]["candidate"], candidate)
        self.assert_control(report, name)
        self.assertEqual(result["passed"], name == "passed")
        if extra_files:
            self.assertEqual(report["scope"]["changed"], ["app.py"])
            self.assertEqual(report["unsupported_paths"], sorted(extra_files))
            self.assertEqual(result["ub_mode"]["unsupported_paths"], sorted(extra_files))

    def test_mixed_python_javascript_checks_on_runner_and_compose(self):
        with tempfile.TemporaryDirectory(dir=os.getenv("MASF_JOBS_DIR")) as directory:
            for compose in (False, True):
                for name in ("passed", "mutator"):
                    with self.subTest(compose=compose, scenario=name):
                        work = Path(directory) / f"{compose}-{name}"
                        self.run_fixture(work, *self.scenarios[name], compose=compose, name=name,
                                         extra_files={"app.js": "const value = 1;\n"})

    def test_python_quality_controls_on_runner_and_compose(self):
        with tempfile.TemporaryDirectory(dir=os.getenv("MASF_JOBS_DIR")) as directory:
            for compose in (False, True):
                for name, (source, tests) in self.scenarios.items():
                    with self.subTest(compose=compose, scenario=name):
                        work = Path(directory) / f"{'compose' if compose else 'runner'}-{name}"
                        self.run_fixture(work, source, tests, compose=compose, name=name)

    def test_deletion_only_checks_on_runner_and_compose(self):
        with tempfile.TemporaryDirectory(dir=os.getenv("MASF_JOBS_DIR")) as directory:
            for compose in (False, True):
                with self.subTest(compose=compose):
                    self.run_fixture(Path(directory) / str(compose), DELETION_CANDIDATE,
                                     DELETION_TESTS, compose=compose, name="passed",
                                     base_source=DELETION_BASE)


@unittest.skipUnless(os.getenv("MASF_UB_MODE_TEST_ADAPTER"), "requires a locally prepared ub-mode adapter")
class UbModeLocal(QualityFixture, unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.adapter = os.environ["MASF_UB_MODE_TEST_ADAPTER"]
        self.policy_config = self.policy(self.adapter)

    def observe(self, name, source, tests, *, overrides=None, alter=None):
        policy = self.policy_config | (overrides or {})
        workspace, _, selection = self.export(self.root / name, source, tests, policy)
        if alter:
            alter(workspace)
        before = {path.name: path.read_bytes() for path in workspace.iterdir()}

        def execute(argv, *, stdin, timeout):
            # Leave time to read an adapter timeout report independently of the controller deadline.
            return command(argv, cwd=workspace, stdin=stdin, timeout=timeout + 5,
                           env=os.environ | {"HOME": str(self.root / "empty-home")})

        report = ub_checks.run(policy, selection, execute, lambda: 120)
        self.assertEqual({path.name: path.read_bytes() for path in workspace.iterdir()}, before)
        return report

    def test_real_python_controls_without_docker(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(self.observe, name, *fixture) for name, fixture in self.scenarios.items()]
            runs = set()
            for name, attempt in zip(self.scenarios, attempts):
                with self.subTest(scenario=name):
                    report = attempt.result()
                    self.assert_control(report, name)
                    runs.add(report["report"]["run"])
            self.assertEqual(len(runs), len(self.scenarios))

    def test_real_failures_and_mutation_budget(self):
        cases = [
            ("baseline", TESTS.replace("True", "False"), {}, "technical_error", "Baseline"),
            ("coverage", "import unittest\n", {}, "technical_error", "Cobertura"),
            ("timeout", "import time\ntime.sleep(60)\n", {"timeout_seconds": 1}, "timeout", "plazo"),
            ("missing", TESTS, {"test_command": ["masf-offline-fixture-missing"]}, "missing_tool", "Falta"),
            ("budget", TESTS, {"max_mutation_sites": 1}, "technical_error", "presupuesto"),
        ]
        for name, tests, options, status, reason in cases:
            with self.subTest(scenario=name):
                report = self.observe(name, POSITIVE, tests, overrides=options)
                self.assertEqual(report["status"], status, report)
                self.assertIn(reason, report["reason"])
                self.assertEqual(report["scope"], report["report"]["scope"])
        changed = self.observe("mismatch", POSITIVE, TESTS,
                               alter=lambda copy: (copy / "app.py").write_text(POSITIVE + "\n"))
        self.assertEqual(changed["status"], "technical_error")
        self.assertIn("SHA candidato", changed["reason"])

    def test_project_startup_modules_do_not_shadow_coverage_hook(self):
        def decoys(workspace):
            for name in ("sitecustomize.py", "coverage.py"):
                (workspace / name).write_text("raise AssertionError('checkout startup decoy')\n")

        self.assert_control(self.observe("decoys", POSITIVE, TESTS + BOUNDARIES, alter=decoys), "passed")
