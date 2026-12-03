import http.client
import json
import tempfile
import threading
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from masf import configuration, queue
from masf.config import load_revision, read_document
from masf.observation_api import ObservationServer
from tests.test_config import CONFIG, SLUG


URL = "/v1/configuration"
SECOND = "example-org/second"


class ConfigurationAPI(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.folder / "state"
        self.config = self.folder / "factory.toml"
        self.config.write_text("".join(CONFIG.values()) + """
[observer.actions]
enabled = true
require_authentication = false
[observer.configuration]
enabled = true
""")
        self.config.chmod(0o600)
        self.db = self.enterContext(closing(queue.connect(self.root)))

    def start(self, **options):
        server = self.enterContext(ObservationServer(self.root, self.config, 0, **options))
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port

    def request(self, path=URL, payload=None, *, status=200, key=None, **headers):
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as connection:
            connection.request("GET" if payload is None else "POST", path,
                               None if payload is None else json.dumps(payload), headers)
            reply = connection.getresponse()
            body = json.loads(reply.read())
        self.assertEqual(reply.status, status, body)
        return body.get("data", body.get("error"))

    def test_validate_save_retry_and_conflict(self):
        self.start()
        original = self.config.read_bytes()
        revision = self.request()["revision"]
        draft = {"revision": revision, "changes": {
            "service": {"max_parallel_jobs": 3},
            "repositories": {SECOND: {
                "enabled": True, "label": "masf:ready", "setup": [], "checks": [["make", "test"]],
            }},
        }}
        with (patch.object(queue, "api", side_effect=AssertionError("unexpected GitHub call")),
              patch("masf.providers.invoke", side_effect=AssertionError("unexpected provider call")),
              patch("masf.checks.verify", side_effect=AssertionError("unexpected checks call"))):
            preview = self.request(URL + "/validate", draft)
            self.assertTrue(preview["summary"])
            self.assertEqual(self.config.read_bytes(), original)
            saved = self.request(URL + "/save", draft, key="first-request-key")
            self.assertEqual(self.request(URL + "/save", draft, key="first-request-key"), saved)
            self.request(URL + "/save", draft, status=409, key="other-request-key")
        current = self.request()
        self.assertEqual(current["service"]["max_parallel_jobs"], 3)
        self.assertEqual(current["repositories"][1]["slug"], SECOND)
        self.assertIsNone(current["controller"]["revision"])
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        external = {"revision": saved["revision"], "changes": {"service": {"max_parallel_jobs": 2}}}
        with self.config.open("a") as source:
            source.write("# external change\n")
        self.request(URL + "/save", external, status=409, key="external-conflict")

    def test_removal_preserves_history_and_rejects_pending_work(self):
        self.start()
        item = {"repo_id": 1, "slug": SLUG, "number": 7, "state": "queued"}
        with self.db:
            self.db.execute("INSERT INTO jobs VALUES (?,?,?,?,?)",
                            (1, 7, SLUG, "queued", json.dumps(item)))
        revision = self.request()["revision"]
        change = {"revision": revision, "changes": {"repositories": {SLUG: None}}}
        self.request(URL + "/save", change, key="remove-repository", status=409)
        self.request(URL + "/save", change | {"changes": {"repositories": {SLUG: {"enabled": False}}}},
                     key="disable-repository")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
        self.assertFalse(self.request()["repositories"][0]["enabled"])

    def test_readonly_and_origin_block_mutations(self):
        self.start(read_only=True)
        self.assertFalse(self.request()["access"]["writable"])
        self.request(URL + "/save", {}, key="disabled-request", status=403)

    def test_controller_application_history_survives_later_revision(self):
        self.start()
        initial = self.request()
        cfg, revision = load_revision(self.config)
        queue.acknowledge_configuration(self.db, revision, cfg["service"])
        self.assertEqual(self.request()["controller"]["status"], "applied")
        payload = {"revision": revision, "changes": {"service": {"max_parallel_jobs": 3}}}
        saved = self.request(URL + "/save", payload, key="application-audit")
        pending = self.request()["controller"]
        self.assertEqual((pending["status"], pending["limit"]), ("pending", 1))
        cfg, revision = load_revision(self.config)
        queue.acknowledge_configuration(self.db, revision, cfg["service"])
        self.assertEqual(self.request()["controller"]["limit"], 3)
        self.assertEqual(self.request()["controller"]["status"], "applied")
        history = self.db.execute("SELECT revision,parallel_jobs FROM configuration_applications ORDER BY rowid")
        self.assertEqual([tuple(row) for row in history], [(initial["revision"], 1), (saved["revision"], 3)])

    def test_diagnose_is_explicit_and_never_exposes_upstream_error(self):
        self.start()
        draft = {"slug": SECOND, "base_branch": None}
        with patch.object(queue, "api", side_effect=[{"default_branch": "release/next"}, {"name": "release/next"}]) as lookup:
            diagnostic = self.request(URL + "/diagnose", draft)
        self.assertEqual(diagnostic, {"access": "confirmed", "branch": "confirmed", "base_branch": "release/next"})
        self.assertEqual(lookup.call_args.args[0], f"repos/{SECOND}/branches/release%2Fnext")
        with patch.object(queue, "api", side_effect=RuntimeError("private content")):
            self.assertEqual(self.request(URL + "/diagnose", draft),
                             {"access": "unconfirmed", "branch": "unchecked"})
        with patch.object(queue, "api", side_effect=AssertionError("unexpected GitHub call")):
            self.request(URL + "/diagnose", draft, Origin="https://invalid.example", status=403)

    def test_privilege_is_separate_and_validation_omits_secrets(self):
        token = "test-config-token-0000000000000000"
        self.config.write_text(self.config.read_text().replace("require_authentication = false", "require_authentication = true")
                               .replace('checks = [["true"]]', f'checks = [["check", "--token", "{token}"]]'))
        credentials = self.folder / "operator.json"
        credentials.touch(mode=0o600)
        credentials.write_text(json.dumps({"operator": "Auditor", "token": token, "permissions": ["intervene"]}))
        self.start(actions_token_file=credentials)
        public = self.request()
        self.assertNotIn(token, json.dumps(public))
        self.request(URL + "/edit", Authorization="Bearer " + token, status=403)
        self.request(URL + "/save", {}, key="permission-denied", Authorization="Bearer " + token, status=403)
        credentials.write_text(json.dumps({"operator": "Operadora", "token": token, "permissions": ["configure"]}))
        # A new observer reads the configured credential and permission at startup.
        self.start(actions_token_file=credentials)
        headers = {"Authorization": "Bearer " + token}
        data = self.request(URL + "/edit", **headers)
        self.assertIn("checks", data["repositories"][0]["hidden"])
        self.assertNotIn(token, json.dumps(data))
        payload = {"revision": data["revision"], "changes": {"repositories": {SLUG: {"checks": [["ok"], token]}}}}
        error = self.request(URL + "/save", payload, status=422, key="validation-error", **headers)
        self.assertEqual(error["field"], f"repositories[{SLUG}].checks[1]")
        self.assertNotIn(token, json.dumps(error))

    def test_retry_after_save_crash_recovers_receipt(self):
        self.start()
        original = self.config.read_bytes()
        revision = self.request()["revision"]
        payload = {"revision": revision, "changes": {"service": {"max_parallel_jobs": 3}}}
        real_replace = configuration.os.replace

        def fail_before_replace(source, target):
            if target == self.config:
                raise OSError("interrupted before rename")
            return real_replace(source, target)

        with patch.object(configuration.os, "replace", side_effect=fail_before_replace):
            self.request(URL + "/save", payload, key="recoverable-attempt", status=503)
        self.assertEqual(self.config.read_bytes(), original)
        real_write = configuration.write_json

        def fail_after_replace(path, record):
            if record["state"] == "saved":
                raise OSError("interrupted before receipt")
            return real_write(path, record)

        with patch.object(configuration, "write_json", side_effect=fail_after_replace):
            self.request(URL + "/save", payload, key="recoverable-attempt", status=503)
        self.assertEqual(self.request()["service"]["max_parallel_jobs"], 3)
        self.assertEqual(self.request(URL + "/save", payload, key="recoverable-attempt")["previous_revision"], revision)
        self.assertEqual(len(list(self.folder.glob(".factory.toml.configuration/*.json"))), 1)
        self.assertEqual((self.folder / ".factory.toml.previous").read_bytes(), original)

    def test_two_writers_preserve_unedited_tables_and_inheritance(self):
        with self.config.open("a") as source:
            source.write('\n[custom]\nname = "keep"\ncreated = 2026-01-03T00:00:00Z\n')
        original, _, _ = read_document(self.config)
        self.start()
        revision = self.request()["revision"]

        def update(number):
            draft = {"revision": revision, "changes": {"service": {"max_parallel_jobs": number}}}
            try:
                self.request(URL + "/save", draft, key=f"parallel-edit-{number:04d}")
                return "saved"
            except AssertionError as error:
                self.assertIn("revision_conflict", str(error))
                return "conflict"

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(update, (2, 3)))
        self.assertCountEqual(outcomes, ["saved", "conflict"])
        saved, _, _ = read_document(self.config)
        self.assertEqual(original["custom"], saved["custom"])
        self.assertNotIn("routing", saved["repositories"][0])
        self.assertNotIn("max_recovery_attempts", saved["service"])

    def test_removal_waits_for_linked_pulls_operations_and_resources(self):
        item = {"repo_id": 1, "slug": SLUG, "number": 7, "state": "closed"}
        with self.db:
            self.db.execute("INSERT INTO jobs VALUES (?,?,?,?,?)", (1, 7, SLUG, "closed", json.dumps(item)))
            self.db.execute("INSERT INTO pull_requests VALUES (?,?,?,?,?,?)",
                            (1, 21, SLUG, "open", "head", "{}"))
            self.db.execute("INSERT INTO pull_links VALUES (?,?,?)", (1, 21, 7))
        self.start()
        revision = self.request()["revision"]
        change = {"revision": revision, "changes": {"repositories": {SLUG: None}}}
        self.assertIn("PR vinculados", self.request(
            URL + "/save", change, key="linked-open-pull", status=409)["message"])
        with self.db:
            self.db.execute("UPDATE pull_requests SET state='closed'")
        self.assertTrue(queue.claim(self.db, item, "cleanup-operation", 30))
        self.assertIn("reservas vigentes", self.request(
            URL + "/save", change, key="a-live-operation", status=409)["message"])
        with self.db:
            self.db.execute("DELETE FROM leases")
        cleanup = self.root / "evidence" / "1-7" / "attempt" / "cleanup.json"
        cleanup.parent.mkdir(parents=True)
        cleanup.touch()
        self.assertIn("recursos por recuperar", self.request(
            URL + "/save", change, key="cleanup-required", status=409)["message"])
        cleanup.unlink()
        self.request(URL + "/save", change, key="safe-removal-now")
        self.assertEqual(self.request()["repositories"], [])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM pull_requests").fetchone()[0], 1)

    def test_validates_limits_profiles_and_inherited_routes_with_no_write(self):
        self.start()
        original = self.config.read_bytes()
        revision = self.request()["revision"]
        for changes, field in (
            ({"service": {"max_parallel_jobs": 0}}, "service.max_parallel_jobs"),
            ({"service": {"poll_seconds": True}}, "service.poll_seconds"),
            ({"providers": {"codex": {"enabled": False}}}, f"repositories[{SLUG}].routing.plan"),
            ({"repositories": {SLUG: {"compose": {"files": ["private.yml"], "service": "app"}}}},
             f"repositories[{SLUG}].compose"),
            ({"repositories": {SLUG: {"runner_image": "--privileged"}}}, f"repositories[{SLUG}].runner_image"),
            ({"repositories": {SLUG: {"merge_policy": {"enabled": True}}}}, f"repositories[{SLUG}].merge_policy.method"),
        ):
            with self.subTest(field=field):
                error = self.request(URL + "/validate", {"revision": revision, "changes": changes}, status=422)
                self.assertEqual(error["field"], field)
                self.assertEqual(self.config.read_bytes(), original)
        valid_zeros = {"service": {"max_recovery_attempts": 0, "max_ci_technical_retries": 0, "ci_retry_seconds": 0}}
        self.request(URL + "/validate", {"revision": revision, "changes": valid_zeros})
        self.assertEqual(self.config.read_bytes(), original)
