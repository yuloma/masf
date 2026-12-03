import http.client
import json
import os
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

    def test_installation_settings_persist_and_observer_changes_wait_for_restart(self):
        self.start()
        initial = self.request(URL + "/edit")
        pool = {"cidr": "10.250.0.0/16", "prefix_length": 24}
        changes = {"runner": {"image": "masf-runner:next"}, "docker": {"network_pool": pool},
                   "observer": {"actions": {"enabled": True, "require_authentication": True}}}
        payload = {"revision": initial["revision"], "changes": changes}
        original = self.config.read_bytes()
        with (patch.object(queue, "api", side_effect=AssertionError("unexpected GitHub call")),
              patch("masf.system.command", side_effect=AssertionError("unexpected command"))):
            preview = self.request(URL + "/validate", payload)
            self.assertCountEqual(preview["summary"], ["runner.image", "docker.network_pool",
                                                     "observer.actions.require_authentication"])
            self.assertEqual(self.config.read_bytes(), original)
            saved = self.request(URL + "/save", payload, key="installation-settings")
            self.assertEqual(self.request(URL + "/save", payload, key="installation-settings"), saved)
        document, _, _ = read_document(self.config)
        self.assertEqual(document["runner"]["image"], "masf-runner:next")
        self.assertEqual(document["docker"]["network_pool"], pool)
        current = self.request(URL + "/edit")
        self.assertTrue(current["pending_restart"])
        self.assertEqual(current["access"]["actions_mode"], "local")
        self.assertEqual(current["observer_actions"]["configured_mode"], "authenticated")
        self.assertFalse(current["observer_actions"]["credential_available"])
        self.assertTrue(current["observer_actions"]["restart_steps"])
        credentials = self.folder / "operator.json"
        credentials.touch(mode=0o600)
        token = "installation-test-token-0000000000"
        credentials.write_text(json.dumps({"operator": "Operadora", "token": token, "permissions": ["configure"]}))
        self.start(actions_token_file=credentials)
        current = self.request()
        self.assertFalse(current["pending_restart"])
        self.assertEqual(current["access"]["actions_mode"], "authenticated")
        self.request(URL + "/edit", status=401)
        payload = {"revision": current["revision"], "changes": {
            "observer": {"actions": {"require_authentication": False}}}}
        self.request(URL + "/save", payload, key="local-after-restart", Authorization="Bearer " + token)
        self.assertEqual(self.request(URL + "/edit", Authorization="Bearer " + token)["access"]["actions_mode"],
                         "authenticated")
        self.start()
        current = self.request()
        self.assertEqual(current["access"]["actions_mode"], "local")
        payload = {"revision": current["revision"], "changes": {
            "observer": {"actions": {"enabled": False, "require_authentication": False}}}}
        self.request(URL + "/save", payload, key="disable-after-restart")
        self.assertEqual(self.request(URL + "/edit")["access"]["actions_mode"], "local")
        self.start()
        self.assertEqual(self.request()["access"]["actions_mode"], "disabled")
        self.request(URL + "/edit", status=403)

    def test_pool_edits_keep_existing_reservations_and_repository_image_exceptions(self):
        with self.config.open("a") as source:
            source.write('\n[docker.network_pool]\ncidr = "10.250.0.0/16"\nprefix_length = 24\n')
        raw = self.config.read_text().replace('setup = []', 'runner_image = "project:fixed"\nsetup = []')
        self.config.write_text(raw)
        running, _ = load_revision(self.config)
        reservation = self.root / "network-pool" / "masf-check-active.json"
        reservation.parent.mkdir()
        reservation.write_text(json.dumps({"subnets": {"default": "10.250.0.0/24"},
                                           "capacity": {"pool": running["docker"]["network_pool"], "available": 255}}))
        original = reservation.read_bytes()
        self.start()
        for index, pool in enumerate(({"cidr": "10.251.0.0/16", "prefix_length": 25}, None)):
            payload = {"revision": self.request()["revision"], "changes": {
                "docker": {"network_pool": pool}, "runner": {"image": "global:next"}}}
            self.request(URL + "/save", payload, key=f"pool-transition-{index}")
            self.assertEqual(reservation.read_bytes(), original)
            cfg, _ = load_revision(self.config)
            self.assertEqual(cfg.get("docker", {}).get("network_pool"), pool)
            self.assertEqual(cfg["repositories"][0]["runner_image"], "project:fixed")
        self.assertEqual(running["docker"]["network_pool"], {"cidr": "10.250.0.0/16", "prefix_length": 24})

    @unittest.skipUnless(os.environ.get("MASF_TEST_ENGINE") == "1", "requires local Docker Engine")
    def test_pool_changes_preserve_live_networks_and_their_normal_cleanup(self):
        from masf.network_smoke import PSQL, live_profile, test_policy
        from masf.network_pool import Reservations

        policy = test_policy()
        if not policy or policy["prefix_length"] >= 30:
            self.skipTest("requires a test pool with room to increase its prefix")
        self.start()

        def save_pool(pool, key):
            self.request(URL + "/save", {"revision": self.request()["revision"],
                                        "changes": {"docker": {"network_pool": pool}}}, key=key)

        profile = self.folder / "postgres.yaml"
        profile.write_bytes((Path(__file__).resolve().parents[1] / "examples/profiles/postgres.yaml").read_bytes())
        base, following = self.folder / "base", self.folder / "following"
        base.mkdir(mode=0o755)
        following.mkdir(mode=0o755)
        setup = [PSQL + ["CREATE TABLE probe (id integer PRIMARY KEY)"]]
        with patch.dict(os.environ, {"MASF_TEST_NETWORK_STATE_DIR": str(self.root)}):
            save_pool(policy, "live-original-pool")
            with live_profile(profile, base, setup=setup, policy=policy) as (_, execute):
                execute(*PSQL, "INSERT INTO probe VALUES (1)")
                record, _ = next(Reservations(self.root, {}).records())
                frozen = record.read_bytes()
                next_policy = policy | {"prefix_length": policy["prefix_length"] + 1}
                save_pool(next_policy, "live-resize-pool")
                with live_profile(profile, following, setup=setup, policy=next_policy):
                    self.assertEqual(self.request()["network_pool_diagnostic"]["reserved"], 2)
                    self.assertEqual(record.read_bytes(), frozen)
                    self.assertEqual(execute(*PSQL, "SELECT count(*) FROM probe"), "1")
                save_pool(None, "live-remove-pool")
                self.assertEqual(record.read_bytes(), frozen)
                self.assertEqual(self.request()["network_pool_diagnostic"]["reserved"], 1)
                self.assertEqual(execute(*PSQL, "SELECT count(*) FROM probe"), "1")
            self.assertEqual(list(Reservations(self.root, {}).records()), [])

    def test_installation_validation_identifies_fields_and_never_writes(self):
        self.start()
        revision = self.request()["revision"]
        original = self.config.read_bytes()
        for changes, field in (
            ({"runner": {"image": "-invalid"}}, "runner.image"),
            ({"docker": {"network_pool": {"cidr": "10.250.0.1/16", "prefix_length": 24}}},
             "docker.network_pool.cidr"),
            ({"docker": {"network_pool": {"cidr": "10.250.0.0/16", "prefix_length": 31}}},
             "docker.network_pool.prefix_length"),
            ({"observer": {"actions": {"require_authentication": "false"}}},
             "observer.actions.require_authentication"),
            ({"observer": {"actions": {"token": "never-accepted"}}}, "observer.actions"),
            ({"observer": {"configuration": {"enabled": False}}}, "observer"),
        ):
            with self.subTest(field=field):
                error = self.request(URL + "/validate", {"revision": revision, "changes": changes}, status=422)
                self.assertEqual(error["field"], field)
                self.assertEqual(self.config.read_bytes(), original)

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
                               .replace('checks = [["true"]]', f'checks = [["check", "--token", "{token}"]]')
                               .replace('image = "masf-runner:local"', f'image = "runner:{token}"'))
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
        self.assertIn("image", data["runner"]["hidden"])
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
