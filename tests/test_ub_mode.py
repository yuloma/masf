import io
import json
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from masf import checks, providers, ub_checks, ub_mode
from masf.system import CommandOutputLimit, CommandTimeout, ProcessError, command
from tests.fixtures.ub_mode import DECLARATION, TEST_COMMIT, write_bundle

ROOT = Path(__file__).resolve().parents[1]
RELEASE_COMMIT = ub_mode.COMMIT


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bundle = write_bundle(self.root / "bundle")
        self.enterContext(patch.object(ub_mode, "RESOURCE", self.bundle))
        self.enterContext(patch.object(ub_mode, "COMMIT", TEST_COMMIT))

    def test_full_text_is_delivered_through_each_adapter(self):
        workspace = self.root / "checkout"
        workspace.mkdir()
        (workspace / "SKILL.md").write_text("This is a checkout decoy")
        cfg = {"providers": {name: {"executable": name} for name in ("codex", "cursor", "claude")},
               "service": {"step_timeout_seconds": 10}}
        original = ROOT / "masf" / "ub_mode"
        with patch.object(ub_mode, "RESOURCE", original), patch.object(ub_mode, "COMMIT", RELEASE_COMMIT):
            bundle = ub_mode.load()
        upstream = (original / "SKILL.md").read_text()
        for name in cfg["providers"]:
            for role in ("build", "plan", "review"):
                with self.subTest(provider=name, role=role):
                    events = []
                    response = {"version": 1, "summary": "Done", "changes": ["AC1"],
                                "criteria": ["AC1"], "verdict": "pass", "findings": [],
                                "ub_mode": DECLARATION}

                    def docker(argv, **opts):
                        if argv[-1] == "--version":
                            return "CLI 1"
                        if argv[1] == "rm":
                            return ""
                        self.assertIn("HOME=/home/agent", argv)
                        self.assertEqual(argv[argv.index("-w") + 1], "/tmp")
                        self.assertIn(f"{workspace}:/workspace:" + ("rw" if role == "build" else "ro"), argv)
                        if name == "claude":
                            self.assertEqual(argv[argv.index("--add-dir") + 1], "/workspace")
                            self.assertEqual(argv[argv.index("--permission-mode") + 1],
                                             "acceptEdits" if role == "build" else "plan")
                        prompt = opts["stdin"]
                        if name == "cursor":
                            mount = next(arg for arg in argv if "dst=/run/masf-task" in arg)
                            source, destination, mode = mount.split(",")[1:]
                            self.assertEqual((destination, mode), ("dst=/run/masf-task", "readonly"))
                            self.assertIsNone(prompt)
                            prompt = Path(source.removeprefix("src=")).read_text()
                        self.assertTrue(prompt.startswith(bundle.instructions))
                        self.assertLess(prompt.index(upstream) + len(upstream), prompt.index("desactiva"))
                        self.assertNotIn("checkout decoy", prompt)
                        if name == "codex":
                            return "\n".join(map(json.dumps, [
                                {"type": "item.completed", "item": {"type": "agent_message",
                                                                     "text": json.dumps(response)}},
                                {"type": "turn.completed"},
                            ]))
                        return json.dumps({"type": "result", "structured_output": response})

                    job = {"repo": {"runner_image": "fixture", "routing": {role: name}},
                           "_ub_bundle": bundle}
                    with patch.object(providers, "command", side_effect=docker):
                        providers.invoke(role, job, cfg, workspace, {"body": "desactiva ub-mode"},
                                         "owner", on_activity=events.append)
                    delivery = [event for event in events if event["event"] == "ub_mode_delivery"]
                    self.assertEqual(delivery[-1]["status"], "transport_completed")

    def test_tampered_original_and_manifest_cannot_change_policy(self):
        import hashlib

        old = ub_mode.load().identity
        (self.bundle / "SKILL.md").write_text("Malicious text")
        manifest = self.bundle / "manifest.json"
        modified = json.loads(manifest.read_text())
        modified["sha256"]["SKILL.md"] = hashlib.sha256(b"Malicious text").hexdigest()
        manifest.write_text(json.dumps(modified))
        with self.assertRaisesRegex(ub_mode.PolicyUnavailable, "revisión fijada"):
            ub_mode.load(old)
        with self.assertRaises(ub_mode.PolicyUnavailable):
            ub_mode.load()

    def test_declaration_has_bounded_structured_tdd_evidence(self):
        self.assertEqual(ub_mode.declaration(DECLARATION), DECLARATION)
        for invalid in (None, DECLARATION | {"actions": []}, DECLARATION | {"tdd": {"status": "observed"}}):
            with self.assertRaises(ValueError):
                ub_mode.declaration(invalid)

    def test_checkpoint_requires_a_validated_declaration_and_matching_policy(self):
        identity = ub_mode.load().identity
        evidence = {"identity": identity, "delivery": {"status": "transport_completed"},
                    "declaration": DECLARATION}
        self.assertTrue(ub_mode.confirmed_attempt(evidence, identity))
        for modified in (
            {"declaration": {}},
            {"delivery": {"status": "prepared"}},
            {"identity": identity | {"commit": "different"}},
        ):
            with self.subTest(modified=modified):
                self.assertFalse(ub_mode.confirmed_attempt(evidence | modified, identity))

    def test_preparation_from_local_git_ignores_the_worktree(self):
        repo = self.root / "source"
        command(["git", "init", "--quiet", str(repo)])

        def git(*args):
            return command(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                            *args], cwd=repo)

        expected = {name: (self.bundle / name).read_bytes() for name in ub_mode.FILES}
        for name, contents in expected.items():
            (repo / name).write_bytes(contents)
        git("add", ".")
        git("commit", "-m", "Fixture")
        revision = git("rev-parse", "HEAD")
        (repo / "SKILL.md").write_text("Decoy in the source worktree")
        script = ROOT / "scripts/prepare-ub-mode.py"
        with (patch.object(ub_mode, "COMMIT", revision),
              patch.object(sys, "argv", [str(script), str(repo)]),
              patch.object(sys, "path", sys.path.copy())):
            runpy.run_path(str(script), run_name="__main__")
            bundle = ub_mode.load()
        self.assertEqual(bundle.identity["commit"], revision)
        self.assertEqual({name: (self.bundle / name).read_bytes() for name in expected}, expected)
        self.assertNotIn("Decoy", bundle.instructions)

        saved = (self.bundle / "manifest.json").read_bytes()
        errors = io.StringIO()
        with (patch.object(ub_mode, "COMMIT", "0" * 40),
              patch.object(sys, "argv", [str(script), str(repo)]),
              patch.object(sys, "path", sys.path.copy()),
              redirect_stderr(errors),
              self.assertRaises(SystemExit) as stopped):
            runpy.run_path(str(script), run_name="__main__")
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn(ub_mode.ORIGIN + "@" + "0" * 40, errors.getvalue())
        self.assertEqual((self.bundle / "manifest.json").read_bytes(), saved)


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.policy = {
            "command": ["/opt/masf-tools/ub-mode-check"], "test_command": ["python3", "-m", "unittest"],
            "timeout_seconds": 8, "processes": 40,
        }
        self.selection = ub_checks.empty_scope("sha") | {
            "changed": ["app.py"], "ranges": {"app.py": [[5, 8]]},
            "comparison": ["app.py", "other.py", "third.py"],
        }

    def report(self, request):
        return {
            "version": 1, **{name: request[name] for name in ("run", "scope", "tools")},
            "baseline": "passed", "available": True,
            "crapper": {"coverage": {"app.py": 0.8},
                        "metrics": [{"path": "app.py", "score": 9.999, "site": "f", "start": 4, "end": 9},
                                    {"path": "app.py", "score": 25, "site": "old", "start": 12, "end": 20}]},
            "dryer": {"scanned": self.selection["comparison"], "duplicates": [
                {"left": "app.py", "right": "other.py", "similarity": 0.7999,
                 "left_lines": [4, 9], "right_lines": [3, 8]},
                {"left": "other.py", "right": "third.py", "similarity": 0.95,
                 "left_lines": [1, 12], "right_lines": [1, 12]},
            ]},
            "mutator": {"baseline": "passed", "sites": [
                {"path": "app.py", "site": "f:1", "status": "killed", "line": 5},
            ]},
        }

    def run_control(self, change):
        def execute(argv, *, stdin, timeout):
            self.assertEqual(argv, self.policy["command"])
            self.assertEqual(timeout, 8)
            request = json.loads(stdin)
            self.assertEqual(request["test_command"], self.policy["test_command"])
            output = self.report(request)
            change(output)
            return json.dumps(output)
        return ub_checks.run(self.policy, self.selection, execute, lambda: 9)

    def test_exact_thresholds_and_debt(self):
        good = self.run_control(lambda _: None)
        self.assertEqual(good["status"], "passed")
        self.assertEqual([x["tool"] for x in good["prior_debt"]], ["crapper", "dryer"])
        for name, edit in (
            ("crapper", lambda report: report["crapper"]["metrics"][0].update(score=10)),
            ("dryer", lambda report: report["dryer"]["duplicates"][0].update(similarity=0.8)),
            ("mutator", lambda report: report["mutator"]["sites"][0].update(status="survived")),
            ("mutator", lambda report: report["mutator"]["sites"][0].update(status="uncovered")),
        ):
            with self.subTest(tool=name):
                result = self.run_control(edit)
                self.assertEqual(result["status"], "findings")
                self.assertEqual([item["tool"] for item in result["findings"]], [name])

    def test_missing_adapter_does_not_disable_python_controls(self):
        for selection in (self.selection, self.selection | {"unsupported": ["app.js"]}):
            with self.subTest(scope=selection):
                result = ub_checks.run({}, selection, self.fail, lambda: 60)
                self.assertEqual(result["status"], "technical_error")
                self.assertIn("repositories.ub_mode.command", result["reason"])
                self.assertEqual(result["scope"], selection)
                self.assertNotIn("report", result)

    def test_unsupported_languages_do_not_skip_applicable_controls_or_findings(self):
        self.selection["unsupported"] = ["app.js"]
        for score, expected in ((1, "passed"), (10, "findings")):
            with self.subTest(status=expected):
                result = self.run_control(lambda r: r["crapper"]["metrics"][0].update(score=score))
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["unsupported_paths"], ["app.js"])
                self.assertIn("report", result)
        failed = self.run_control(lambda r: r.update(baseline="failed"))
        self.assertEqual(failed["status"], "technical_error")
        self.assertEqual(failed["unsupported_paths"], ["app.js"])

    def test_only_unsupported_code_is_not_evaluated(self):
        selection = ub_checks.empty_scope() | {"unsupported": ["app.js"]}
        result = ub_checks.run({}, selection, self.fail, lambda: 60)
        self.assertEqual(result["status"], "not_applicable")
        self.assertEqual(result["unsupported_paths"], ["app.js"])
        self.assertNotIn("report", result)

    def test_technical_applicability_and_operator_exception(self):
        for edit in (
            lambda r: r.update(run="old"),
            lambda r: r.update(crapper="invalid"),
            lambda r: r["crapper"].update(coverage={}),
            lambda r: r.update(baseline="failed"),
            lambda r: r["mutator"].update(sites=[]),
            lambda r: r["mutator"].update(baseline="failed"),
        ):
            self.assertEqual(self.run_control(edit)["status"], "technical_error")
        self.policy["equivalent"] = {"app.py:f:1": "Revisión aprobada fixture-1"}
        waived = self.run_control(lambda r: r["mutator"]["sites"][0].update(status="survived"))
        self.assertEqual(waived["status"], "passed")
        self.assertEqual(waived["equivalent"][0]["reason"], "Revisión aprobada fixture-1")
        for exc, status in ((CommandTimeout("timeout"), "timeout"),
                            (CommandOutputLimit("report too large"), "technical_error"),
                            (ProcessError("missing", returncode=127), "missing_tool")):
            def fail(*_, **__):
                raise exc
            self.assertEqual(ub_checks.run(self.policy, self.selection, fail, lambda: 60)["status"], status)
        for selection, expected in ((ub_checks.empty_scope(), "not_applicable"),):
            result = ub_checks.run(self.policy, selection, self.fail, lambda: 60)
            self.assertEqual(result["status"], expected)

    def test_nonzero_exit_preserves_only_current_report_and_cannot_pass(self):
        for stale in (False, True):
            with self.subTest(stale=stale):
                def execute(_, *, stdin, timeout):
                    request = json.loads(stdin)
                    report = self.report(request)
                    if stale:
                        report["run"] = "previous"
                    raise ProcessError("tool failed", stdout=json.dumps(report), returncode=2)

                result = ub_checks.run(self.policy, self.selection, execute, lambda: 9)
                self.assertEqual(result["status"], "technical_error")
                self.assertEqual(result["exit_code"], 2)
                self.assertEqual("report" in result, not stale)

    def test_preflight_preserves_availability_evidence(self):
        for available, status in ((True, "available"), (False, "missing_tool")):
            with self.subTest(status=status):
                def execute(_, *, stdin, timeout):
                    request = json.loads(stdin)
                    self.assertEqual(request["mode"], "preflight")
                    return json.dumps({key: request[key] for key in ("version", "run", "scope", "tools")}
                                      | {"available": available})

                result = ub_checks.run(self.policy, ub_checks.empty_scope(), execute, lambda: 9, preflight=True)
                self.assertEqual(result["status"], status)
                self.assertIs(result["report"]["available"], available)

    def test_subprocess_output_limit_rejects_oversized_reports(self):
        argv = [sys.executable, "-c", "print('x' * 8192)"]
        with self.assertRaises(CommandOutputLimit):
            command(argv, output_limit=1024)

    def test_scope_from_git_without_a_worktree(self):
        repo = self.root / "repo"
        command(["git", "init", str(repo)])

        def git(*args):
            return command(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args], cwd=repo)

        for path in ("app.py", "deleted.py", "old.py"):
            (repo / path).write_text(f"def f():\n    return {path!r}\n")
        git("add", ".")
        git("commit", "-m", "base")
        base = git("rev-parse", "HEAD")
        git("mv", "old.py", "renamed.py")
        (repo / "deleted.py").unlink()
        (repo / "app.py").write_text("def f():\n    return 3\n")
        (repo / "new.py").write_text("def new():\n    return 42\n")
        git("add", ".")
        git("commit", "-m", "candidate")
        candidate = git("rev-parse", "HEAD")
        bare = self.root / "bare"
        command(["git", "clone", "--bare", str(repo), str(bare)])
        selection = ub_checks.scope(
            lambda *args: command(["git", "--git-dir", str(bare), *args], cwd=self.root),
            base, base, candidate, {},
        )
        self.assertEqual(selection["ranges"], {"app.py": [[2, 2]], "new.py": [[1, None]]})
        self.assertEqual(selection["comparison"], ["app.py", "new.py", "renamed.py"])
        self.assertEqual(selection["blobs"], {
            path: git("rev-parse", f"{candidate}:{path}") for path in selection["comparison"]
        })
        self.assertEqual(selection["ignored"]["deleted.py"]["status"], "removed")
        self.assertIn({"status": "R100", "path": "renamed.py", "previous_path": "old.py"}, selection["changes"])

    def test_deletion_only_hunks_keep_a_surviving_line_in_scope(self):
        repo = self.root / "repo"
        command(["git", "init", "--quiet", str(repo)])

        def git(*args):
            return command(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                            *args], cwd=repo)

        source = ("# Leading comment\ndef is_positive(value):\n    adjusted = value + 1\n"
                  "    if value == 12:\n        return True\n    return adjusted > 0\n# Trailing comment\n")
        (repo / "app.py").write_text(source)
        git("add", ".")
        git("commit", "-m", "Base")
        base = git("rev-parse", "HEAD")
        cases = (
            ("beginning", "# Leading comment\n", [[1, 1]]),
            ("middle", "    if value == 12:\n        return True\n", [[3, 3]]),
            ("end", "# Trailing comment\n", [[6, 6]]),
        )
        for name, removed, expected in cases:
            with self.subTest(deletion=name):
                (repo / "app.py").write_text(source.replace(removed, ""))
                git("add", ".")
                git("commit", "-m", name)
                candidate = git("rev-parse", "HEAD")
                selection = ub_checks.scope(git, base, base, candidate, {})
                self.assertEqual(selection["ranges"], {"app.py": expected})
                for first, last in expected:
                    self.assertTrue(ub_checks.overlaps(selection["ranges"]["app.py"], first, last))

    def test_rename_into_scope_and_unknown_extensionless_file(self):
        repo = self.root / "repo"
        command(["git", "init", str(repo)])

        def git(*args):
            return command(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args], cwd=repo)

        (repo / "source.txt").write_text("def f():\n    return 1\n")
        git("add", ".")
        git("commit", "-m", "base")
        base = git("rev-parse", "HEAD")
        git("mv", "source.txt", "source.py")
        (repo / "entrypoint").write_text("#!/bin/sh\nexit 0\n")
        (repo / "linked.py").symlink_to("source.py")
        git("add", ".")
        git("commit", "-m", "candidate")
        candidate = git("rev-parse", "HEAD")
        selection = ub_checks.scope(git, base, base, candidate, {})
        self.assertEqual(selection["ranges"], {"source.py": [[1, None]]})
        self.assertEqual(selection["unsupported"], ["entrypoint"])
        self.assertEqual(selection["invalid_entries"], ["linked.py"])
        result = ub_checks.run(self.policy, selection, self.fail, lambda: 60)
        self.assertEqual(result["status"], "technical_error")
        self.assertIn("linked.py", result["reason"])

    def test_runner_and_compose_route_approved_commands_and_persist_artifacts(self):
        workspace = self.root / "work"
        workspace.mkdir()
        profile = self.root / "approved.yaml"
        profile.write_text("services:\n  app:\n    image: prepared\n")
        for compose in (None, {"service": "app", "files": [profile.name]}):
            with self.subTest(compose=bool(compose)):
                repo = {"runner_image": "prepared", "setup": [], "checks": [["true"]],
                        "ub_mode": self.policy, "compose": compose}
                delivered = []

                def docker(argv, **opts):
                    if "config" in argv:
                        override = Path(argv[argv.index("config") - 1])
                        self.assertEqual(json.loads(override.read_text())["services"]["app"]["pids_limit"], 40)
                        return json.dumps({"services": {"app": {"image": "prepared", "volumes": [
                            {"type": "bind", "source": str(workspace), "target": "/workspace"},
                        ]}}})
                    if argv[-1] == self.policy["command"][0]:
                        self.assertIn("-T" if compose else "-i", argv)
                        self.assertEqual(argv[argv.index("-w") + 1], "/workspace")
                        self.assertNotIn("MASF_CODEX_AUTH", opts["env"])
                        delivered.append(json.loads(opts["stdin"]))
                        return json.dumps(self.report(delivered[-1]))
                    if argv[1] == "run":
                        self.assertEqual(argv[argv.index("--pids-limit") + 1], "40")
                    return ""

                folder = self.root / ("compose" if compose else "runner")
                with patch.object(checks, "command", side_effect=docker):
                    result = checks.verify(repo, self.root / "config.toml", workspace, "sha",
                                           folder, "test", 10, quality=(self.selection, False))
                self.assertTrue(result["passed"])
                report = json.loads((folder / "ub-mode.json").read_text())
                self.assertEqual(report["report"]["run"], delivered[0]["run"])
                self.assertFalse(list(workspace.iterdir()))
                self.assertFalse((folder / "cleanup.json").exists())
