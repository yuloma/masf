import io
import json
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from masf import providers, ub_mode
from masf.system import command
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


    def test_legacy_identity_migrates_without_validating_unknown_policies(self):
        current = ub_mode.load().identity
        legacy = current | {"adaptation": ub_mode.LEGACY_ADAPTATION, "tools": ub_mode.LEGACY_TOOLS}
        self.assertEqual(ub_mode.load(legacy).identity, current)
        self.assertNotIn("tools", current)
        with self.assertRaises(ub_mode.PolicyUnavailable):
            ub_mode.load(legacy | {"adaptation": {"version": 1, "sha256": "untrusted"}})
        self.assertFalse(ub_mode.confirmed_attempt({
            "identity": legacy, "delivery": {"status": "transport_completed"},
            "declaration": DECLARATION}, current))
