"""Capacity acceptance using real worker threads, leases and temporary Git repositories."""

import os
import queue as messages
import shutil
import tempfile
import threading
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from masf import cli, queue, worker
from masf.config import load
from masf.system import command
from tests.test_config import CONFIG, SLUG


@unittest.skipUnless(shutil.which("git"), "requires local Git")
class ConfigurationWorkers(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.path = self.root / "registry.toml"
        second = CONFIG["repositories"].replace(SLUG, "example-org/second")
        self.path.write_text("".join(CONFIG.values()) + second)
        self.cfg = load(self.path)
        self.repos = {repo["slug"]: index for index, repo in enumerate(self.cfg["repositories"], 20)}
        self.sources = {}
        self.heads = {}
        for slug, repo_id in self.repos.items():
            source = self.root / f"source-{repo_id}"
            command(["git", "init", "-b", "main", str(source)])
            command(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                     "commit", "--allow-empty", "-m", "base"], cwd=source)
            self.sources[slug] = source
            self.heads[slug] = command(["git", "rev-parse", "HEAD"], cwd=source)

        self.started = messages.Queue()
        self.gates = {identity: threading.Event() for identity in ((20, 1), (21, 1), (21, 2))}
        self.pool = cli.Workers()

        class TestWorker(worker.Worker):
            def __init__(instance, *args):
                super().__init__(*args)
                instance.url = str(self.sources[instance.job["slug"]])

            def recover(self):
                pass

            def test(self, sha):
                return {"sha": sha, "passed": True}

        self.enterContext(patch.object(cli, "Worker", TestWorker))
        self.enterContext(patch.object(queue, "api", self.github))
        self.enterContext(patch.object(worker, "api", self.github))
        self.enterContext(patch.object(worker.providers, "invoke", self.provider))
        self.enterContext(patch.dict(os.environ, {"MASF_JOBS_DIR": str(self.root / "jobs")}))
        self.db = self.enterContext(closing(queue.connect(self.state)))
        self.addCleanup(self.finish)
        self.assertEqual(queue.scan(self.cfg, self.db), 0)

    def finish(self):
        for gate in self.gates.values():
            gate.set()
        self.pool.close()

    def github(self, endpoint):
        prefix, owner, name, *route = endpoint.split("/")
        self.assertEqual(prefix, "repos")
        slug = f"{owner}/{name}"
        repo_id = self.repos[slug]
        numbers = (1,) if repo_id == 20 else (1, 2)

        def issue(number):
            return {"number": number, "state": "open", "labels": [{"name": "masf:ready"}],
                    "title": f"Issue {number}", "body": "Fixture"}

        if not route:
            return {"id": repo_id, "default_branch": "main"}
        if route[0].startswith("issues?"):
            return [issue(number) for number in numbers]
        if route[0] == "issues":
            return issue(int(route[1]))
        if route == ["commits", "main"]:
            return {"sha": self.heads[slug]}
        self.fail(f"unexpected GitHub request: {endpoint}")

    def provider(self, role, job, *_args, **_kwargs):
        self.assertEqual(role, "plan")
        identity = job["repo_id"], job["number"]
        self.started.put(identity)
        if not self.gates[identity].wait(10):
            raise TimeoutError("test gate did not open")
        return {"result": {"question": "¿Continuar?"}}

    def dispatch(self, limit):
        cfg = deepcopy(self.cfg)
        cfg["service"]["max_parallel_jobs"] = limit
        queue.acknowledge_configuration(self.db, f"revision-{limit}", cfg["service"])
        self.assertEqual(self.pool.dispatch(self.db, cfg, self.path, self.state), 0)

    def release(self, *identities):
        for identity in identities:
            self.gates[identity].set()
            self.assertEqual(self.pool.running[identity].result(timeout=6), 0)

    def test_limit_two_overlaps_distinct_repositories_and_third_waits(self):
        self.dispatch(2)
        pair = {(20, 1), (21, 1)}
        self.assertEqual({self.started.get(timeout=6), self.started.get(timeout=6)}, pair)
        self.assertEqual(queue.execution_occupancy(self.db), (2, 0))
        self.assertEqual(set(self.pool.running), pair)
        self.release(*pair)
        self.dispatch(2)
        self.assertEqual(self.started.get(timeout=6), (21, 2))
        self.release((21, 2))
        self.assertEqual(queue.scan(self.cfg, self.db), 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 3)

    def test_limit_one_runs_in_series(self):
        for identity in ((20, 1), (21, 1), (21, 2)):
            self.dispatch(1)
            self.assertEqual(self.started.get(timeout=6), identity)
            self.assertEqual(set(self.pool.running), {identity})
            self.release(identity)

    def test_raise_then_lower_while_active_and_recover_lease_after_restart(self):
        first, second, third = (20, 1), (21, 1), (21, 2)
        self.dispatch(1)
        self.assertEqual(self.started.get(timeout=6), first)
        self.dispatch(2)
        self.assertEqual(self.started.get(timeout=6), second)
        self.dispatch(1)
        self.assertEqual(set(self.pool.running), {first, second})
        self.assertEqual(queue.execution_occupancy(self.db), (2, 0))
        self.release(first)
        self.dispatch(1)
        self.assertEqual(set(self.pool.running), {second})
        self.release(second)

        with closing(queue.connect(self.state)) as reopened:
            self.assertEqual(reopened.execute("SELECT parallel_jobs FROM controller_configuration").fetchone()[0], 1)
            job = {"repo_id": third[0], "number": third[1]}
            self.assertTrue(queue.claim(reopened, job, "interrupted", 60, 1))
            self.dispatch(1)
            self.assertEqual(self.pool.running, {})
            with reopened:
                reopened.execute("UPDATE leases SET expires=unixepoch()-1 WHERE token='interrupted'")
            operation = {"repo_id": first[0], "number": first[1]}
            self.assertTrue(queue.claim(reopened, operation, "poll-operation", 30))
            self.assertEqual(queue.execution_occupancy(reopened), (0, 0))
            self.dispatch(1)
            self.assertEqual(self.started.get(timeout=6), third)
            self.release(third)
        self.assertEqual(queue.scan(self.cfg, self.db), 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 3)

    def test_disable_keeps_active_worker_and_reenable_keeps_identity(self):
        first = (20, 1)
        self.dispatch(1)
        self.assertEqual(self.started.get(timeout=6), first)
        target = self.cfg["repositories"][0]
        self.cfg["repositories"] = [target | {"enabled": False}, self.cfg["repositories"][1]]
        with patch.object(queue, "api", wraps=self.github) as github:
            self.assertEqual(queue.scan(self.cfg, self.db), 0)
            self.assertFalse(any(f"repos/{target['slug']}" in call.args[0] for call in github.call_args_list))
        self.dispatch(1)
        self.assertEqual(set(self.pool.running), {first})
        self.assertEqual(queue.execution_occupancy(self.db), (1, 0))
        self.release(first)
        self.cfg["repositories"][0]["enabled"] = True
        self.assertEqual(queue.scan(self.cfg, self.db), 0)
        row = self.db.execute("SELECT state FROM jobs WHERE repo_id=20 AND number=1").fetchone()
        self.assertEqual(row["state"], "needs_input")
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 3)
