import copy
import ipaddress
import json
import os
import signal
import subprocess
import sys
import time
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import yaml

from masf.checks import remove_profiles, verify, write_json
from masf.config import ConfigError, load, network_pool
from masf.network_pool import (
    INSTALLATION, NETWORK, PROJECT, NetworkFailure, Reservations, host_preflight, lock,
)
from masf.system import CommandTimeout, ProcessError, TaskStopped
from masf.worker import Worker


POOL = {"cidr": "10.250.0.0/28", "prefix_length": 30}


class Engine:
    def __init__(self):
        self.networks = {}
        self.volumes = {}
        self.containers = {}
        self.collision = False
        self.start_error = None
        self.down_error = None
        self.keep_network = False
        self.exec_hook = lambda: ""
        self.created = []
        self.downs = []
        self.automatic_exhausted = True
        self.identity = "test-engine"

    def foreign(self, subnet, name="other_default"):
        self.networks[name] = {
            "Id": name, "Name": name, "IPAM": {"Config": [{"Subnet": subnet}]},
            "Labels": {PROJECT: "other", NETWORK: "default"},
        }

    def model(self, args):
        project = args[args.index("-p") + 1]
        files = [Path(args[i + 1]) for i, arg in enumerate(args) if arg == "-f"]
        result = {"services": {}, "networks": {}, "volumes": {}}
        for path in files:
            for section, items in yaml.safe_load(path.read_text()).items():
                for key, value in items.items():
                    result[section].setdefault(key, {}).update(value or {})
            if path == files[0] and any(not svc.get("networks") for svc in result["services"].values()):
                result["networks"].setdefault("default", {})
        for section in ("networks", "volumes"):
            for key, value in result[section].items():
                value["name"] = f"{project}_{key}"
        return result

    def __call__(self, args, **kwargs):
        if args[:2] == ["ip", "-j"]:
            return json.dumps([{"dst": "default"}, {"dst": "10.250.0.0/24", "dev": "vpn0"}])
        _, kind, *rest = args
        if kind == "info":
            return self.identity
        if kind == "compose":
            project = args[args.index("-p") + 1]
            if "config" in rest:
                return json.dumps(self.model(args))
            if "up" in rest:
                model = self.model(args)
                for key, definition in model["networks"].items():
                    configs = definition.get("ipam", {}).get("config", [])
                    if not configs and self.automatic_exhausted:
                        raise ProcessError("all predefined address pools have been fully subnetted")
                    subnet = configs[0]["subnet"] if configs else "172.16.0.0/24"
                    if self.collision:
                        self.collision = False
                        self.foreign(subnet)
                    if any(ipaddress.ip_network(subnet).overlaps(
                        ipaddress.ip_network(net["IPAM"]["Config"][0]["Subnet"])
                    ) for net in self.networks.values()):
                        raise ProcessError("Pool overlaps with other one on this address space")
                    name = definition["name"]
                    self.networks[name] = {
                        "Id": name, "Name": name, "Internal": definition.get("internal", False),
                        "Labels": definition.get("labels", {}) | {PROJECT: project, NETWORK: key},
                        "IPAM": {"Config": [{"Subnet": subnet}]},
                    }
                    if self.start_error:
                        raise self.start_error
                for definition in model["volumes"].values():
                    self.volumes[definition["name"]] = {"Labels": definition.get("labels", {}) | {PROJECT: project}}
                for service, definition in model["services"].items():
                    self.containers[f"{project}-{service}-1"] = {
                        "Config": {"Labels": definition.get("labels", {}) | {PROJECT: project}},
                    }
                self.created.append((project, copy.deepcopy(model)))
                return ""
            if "down" in rest:
                self.downs.append(project)
                if self.down_error:
                    raise self.down_error
                for resources in (self.networks, self.volumes, self.containers):
                    if self.keep_network and resources is self.networks:
                        continue
                    for ident, item in list(resources.items()):
                        if item.get("Config", item).get("Labels", {}).get(PROJECT) == project:
                            del resources[ident]
                return ""
            if "exec" in rest:
                return self.exec_hook()
        resources = {"network": self.networks, "container": self.containers, "volume": self.volumes}[kind]
        if rest[0] == "inspect":
            return json.dumps([resources[name] for name in rest[1:]])
        assert rest[0] == "ls", args
        if "--filter" not in rest:
            return "\n".join(resources)
        selector = rest[-1]
        if selector.startswith("name="):
            return selector[6:-1] if selector[6:-1] in resources else ""
        key, project = selector.removeprefix("label=").split("=", 1)
        return "\n".join(name for name, item in resources.items()
                         if item.get("Config", item).get("Labels", {}).get(key) == project)


class ComposeAllocation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = Engine()
        self.profile = self.root / "profile.yaml"
        self.definition = {"services": {"app": {"image": "local"}}, "volumes": {"data": {}}}
        self.profile.write_text(json.dumps(self.definition))
        self.reservations = Reservations(self.root, {})
        self.job = {"repo_id": 1, "number": 2}
        self.repo = {"compose": {"files": ["profile.yaml"], "service": "app"},
                     "setup": [], "checks": [["true"]]}
        patches = self.enterContext(ExitStack())
        patches.enter_context(patch("masf.checks.command", self.engine))
        patches.enter_context(patch("masf.network_pool.command", self.engine))

    def run_profile(self, stage, *, policy=POOL, timeout=3, guard=None, discard_workspace=False):
        workspace = self.root / stage
        workspace.mkdir()
        return verify(self.repo, self.root / "factory.toml", workspace, stage,
                      self.root / f"evidence-{stage}", "owner", timeout,
                      policy=policy, reservations=self.reservations, job=self.job,
                      attempt="current", guard=guard, discard_workspace=discard_workspace)

    def recover(self):
        self.reservations.reconcile(remove_profiles, strict=True, run=self.engine)

    def evidence(self, stage):
        return json.loads((self.root / f"evidence-{stage}/checks.json").read_text())

    def assert_clean(self):
        self.assertFalse(list(self.reservations.records()))
        self.assertFalse(self.engine.networks)
        self.assertFalse(self.engine.containers)
        self.assertFalse(self.engine.volumes)

    def test_concurrent_multi_network_implicit_default_and_reuse(self):
        self.definition["services"]["worker"] = {"image": "local", "networks": ["private"]}
        self.definition["networks"] = {"private": {"internal": True}}
        self.profile.write_text(json.dumps(self.definition))
        barrier = threading.Barrier(2)
        self.engine.exec_hook = lambda: (barrier.wait(2), "")[1]
        with ThreadPoolExecutor(2) as executor:
            first = executor.submit(self.run_profile, "base")
            second = executor.submit(self.run_profile, "candidate")
            results = [first.result(), second.result()]
        blocks = [block for result in results for block in result["network_pool"]["subnets"].values()]
        self.assertEqual(len(set(blocks)), 4)
        self.assertEqual(len({project for project, _ in self.engine.created}), 2)
        self.assertTrue(all(model["networks"]["private"]["internal"] for _, model in self.engine.created))
        for result in results:
            self.assertTrue(result["passed"])
            self.assertEqual(len(result["manifest_sha256"]), 2)
            self.assertEqual(set(result["network_pool"]["subnets"]), {"private", "default"})
        self.assert_clean()
        self.engine.exec_hook = lambda: ""
        for i in range(3):
            result = self.run_profile(f"repeat-{i}")
            self.assertEqual(set(result["network_pool"]["subnets"].values()), set(sorted(blocks, key=ipaddress.IPv4Network)[:2]))
            self.assert_clean()

    def test_lost_race_retries_with_new_project_and_leaves_foreign_network(self):
        self.engine.collision = True
        result = self.run_profile("race")
        retry = json.loads((self.root / "evidence-race/checks-network-retry-1.json").read_text())
        self.assertEqual(retry["network_failure"], "network_overlap")
        self.assertNotEqual(retry["name"], result["name"])
        self.assertNotEqual(retry["network_pool"]["subnets"], result["network_pool"]["subnets"])
        self.assertEqual(set(self.engine.networks), {"other_default"})
        self.assertFalse(list(self.reservations.records()))

    def test_discard_waits_for_network_retry_to_finish(self):
        self.engine.collision = True
        workspace = self.root / "discard-race"

        def check_checkout():
            self.assertTrue(workspace.is_dir())
            return ""

        self.engine.exec_hook = check_checkout
        result = self.run_profile("discard-race", discard_workspace=True)
        self.assertTrue(result["passed"])
        self.assertFalse(workspace.exists())
        self.assertFalse(list(self.reservations.records()))
        self.assertEqual(set(self.engine.networks), {"other_default"})

    def test_small_pool_wait_is_bounded_and_protects_live_reservation(self):
        policy = {"cidr": "10.250.0.0/30", "prefix_length": 30}
        running = threading.Event()
        release = threading.Event()

        def wait():
            running.set()
            if not release.wait(3):
                raise CommandTimeout("test")
            return ""

        self.engine.exec_hook = wait
        with ThreadPoolExecutor(1) as executor:
            active = executor.submit(self.run_profile, "active", policy=policy)
            try:
                self.assertTrue(running.wait(2))
                with self.assertRaisesRegex(NetworkFailure, "masf_pool_exhausted"):
                    self.run_profile("blocked", policy=policy)
                evidence = self.evidence("blocked")
                self.assertEqual(evidence["network_pool"]["reserved"], 1)
                self.assertEqual(evidence["network_pool"]["available"], 0)
                self.assertEqual(evidence["network_pool"]["cleanup_pending"], [])
                self.assertEqual(len(self.engine.networks), 1)
                self.assertEqual(self.engine.downs, [])
            finally:
                release.set()
            self.assertTrue(active.result()["passed"])
        self.engine.exec_hook = lambda: ""
        self.assertTrue(self.run_profile("released", policy=policy)["passed"])

    def test_engine_overlap_and_approved_ipam(self):
        self.engine.foreign("10.250.0.0/29")
        self.definition["networks"] = {"default": {"internal": True, "ipam": {"config": [
            {"subnet": "10.250.0.8/30"},
        ]}}}
        self.profile.write_text(json.dumps(self.definition))
        self.assertEqual(self.run_profile("approved")["network_pool"]["subnets"], {"default": "10.250.0.8/30"})
        self.definition["networks"]["default"]["ipam"]["config"][0]["subnet"] = "10.250.0.4/30"
        self.profile.write_text(json.dumps(self.definition))
        with self.assertRaisesRegex(NetworkFailure, "network_overlap"):
            self.run_profile("occupied")
        self.definition["networks"]["default"]["ipam"]["config"][0]["subnet"] = "10.251.0.0/30"
        self.profile.write_text(json.dumps(self.definition))
        with self.assertRaisesRegex(NetworkFailure, "incompatible_ipam"):
            self.run_profile("incompatible")
        self.assertEqual(set(self.engine.networks), {"other_default"})

    def test_legacy_auto_reports_daemon_exhaustion_and_legacy_ipam_still_works(self):
        with self.assertRaisesRegex(NetworkFailure, "daemon_pool_exhausted"):
            self.run_profile("legacy-failure", policy=None)
        self.definition["networks"] = {"default": {"ipam": {"config": [{"subnet": "10.222.0.0/24"}]}}}
        self.profile.write_text(json.dumps(self.definition))
        result = self.run_profile("legacy-ipam", policy=None)
        self.assertTrue(result["passed"])
        self.assertNotIn("network_pool", result)
        self.assert_clean()

    def test_partial_start_keeps_original_error_and_failed_cleanup_reservation(self):
        self.engine.start_error = ProcessError("permission denied", stderr="permission denied")
        self.engine.down_error = RuntimeError("cleanup unavailable")
        with self.assertRaisesRegex(NetworkFailure, "docker_permissions"):
            self.run_profile("partial")
        [(path, pending)] = list(self.reservations.records())
        self.assertEqual(pending["state"], "cleanup_pending")
        self.assertEqual(pending["job"], self.job)
        self.assertEqual(pending["attempt"], "current")
        self.assertTrue(all(Path(name).is_file() for name in pending["manifests"]))
        report = self.evidence("partial")
        self.assertIn("permission denied", report["error"])
        self.assertIn("cleanup unavailable", report["cleanup_error"])
        self.assertTrue(path.exists())
        self.engine.down_error = None
        self.recover()
        self.assert_clean()
        self.assertFalse(self.evidence("partial")["cleanup_pending"])

    def test_keep_after_unverified_absence_and_reject_wrong_ownership(self):
        self.engine.keep_network = True
        with self.assertRaisesRegex(NetworkFailure, "network_cleanup_pending"):
            self.run_profile("pending")
        [network] = list(self.engine.networks.values())
        labels = network["Labels"]
        owner = labels.pop(INSTALLATION)
        self.engine.keep_network = False
        with self.assertRaisesRegex(NetworkFailure, "network_ownership"):
            self.recover()
        self.assertEqual(len(self.engine.downs), 1)
        labels[INSTALLATION] = owner
        self.recover()
        self.assert_clean()

    def test_reconcile_crash_windows_and_verify_frozen_manifest(self):
        for when in ("reserved", "creating", "running", "retired"):
            with self.subTest(when=when):
                if when == "reserved":
                    def interrupt(path, value):
                        if path.name == "checks.json":
                            raise KeyboardInterrupt
                        write_json(path, value)

                    with patch("masf.checks.write_json", side_effect=interrupt):
                        with self.assertRaises(KeyboardInterrupt):
                            self.run_profile(when)
                else:
                    # Leave the reservation just as a process exit before cleanup would.
                    with patch.object(Reservations, "cleanup", side_effect=KeyboardInterrupt):
                        self.engine.start_error = RuntimeError("partial up") if when == "creating" else None
                        with self.assertRaises(KeyboardInterrupt):
                            self.run_profile(when)
                    if when == "retired":
                        self.engine.networks.clear()
                        self.engine.volumes.clear()
                        self.engine.containers.clear()
                [(path, item)] = list(self.reservations.records())
                if when == "reserved":
                    self.assertEqual(item["state"], "reserved")
                    self.assertFalse(self.engine.networks)
                else:
                    manifest = Path(next(iter(item["manifests"])))
                    original = manifest.read_bytes()
                    manifest.write_text("modified")
                    with self.assertRaisesRegex(NetworkFailure, "network_manifest_changed"):
                        self.recover()
                    self.assertTrue(path.exists())
                    manifest.write_bytes(original)
                self.recover()
                self.assert_clean()

    def test_recovery_rejects_other_engine_or_lease(self):
        self.engine.down_error = RuntimeError("unavailable")
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            self.run_profile("abandoned")
        self.engine.down_error = None
        self.reservations.active = lambda item: item["attempt"] == "current"
        with self.assertRaisesRegex(NetworkFailure, "network_project_active"):
            self.recover()
        self.reservations.active = lambda item: False
        self.engine.identity = "other-engine"
        with self.assertRaisesRegex(NetworkFailure, "network_engine_changed"):
            self.recover()
        self.assertEqual(len(self.engine.downs), 1)
        self.engine.identity = "test-engine"
        self.recover()
        self.assert_clean()

    def test_worker_recovers_legacy_cleanup_record(self):
        worker = Worker(None, {}, self.root / "factory.toml", self.root, self.root / "jobs",
                        self.job | {"slug": "local/test"})
        workspace = worker.root / "checkout"
        project = "masf-check-" + "a" * 32
        frozen = worker.root / (project + "-profiles")
        frozen.mkdir()
        manifest = frozen / "profile-0.yaml"
        manifest.write_text(self.profile.read_text())
        folder = worker.evidence / "verification"
        folder.mkdir()
        stop = ["docker", "compose", "-p", project, "-f", str(manifest), "down", "--volumes"]
        marker = folder / "cleanup.json"
        marker.write_text(json.dumps([stop, str(workspace)]))
        with patch("masf.worker.command", return_value="") as run:
            worker.recover()
        self.assertEqual(run.call_args.args, (stop,))
        self.assertFalse(marker.exists())
        self.assertFalse(frozen.exists())

    def test_cancel_and_timeout_release_network(self):
        self.engine.exec_hook = lambda: (_ for _ in ()).throw(TaskStopped("cancelled"))
        with self.assertRaises(TaskStopped):
            self.run_profile("cancel")
        self.assert_clean()
        self.engine.exec_hook = lambda: (_ for _ in ()).throw(CommandTimeout("timed out"))
        report = self.run_profile("timeout")
        self.assertEqual(report["failure_kind"], "infrastructure")
        self.assert_clean()


class NetworkConfiguration(unittest.TestCase):
    def test_invalid_fields_and_legacy_example(self):
        for key, value in (("cidr", False), ("cidr", "10.1.0.1/24"), ("cidr", "::/64"),
                           ("cidr", "10.1.0.0"), ("prefix_length", True),
                           ("prefix_length", 24), ("prefix_length", 31)):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ConfigError, key):
                network_pool(POOL | {key: value})
        self.assertNotIn("docker", load(Path("examples/factory.toml")))
        self.assertEqual(network_pool(POOL), POOL)

    def test_preflight_uses_engine_and_host_routes_or_operator_inventory(self):
        engine = Engine()
        with patch("masf.network_pool.command", engine):
            with self.assertRaisesRegex(NetworkFailure, "fuera"):
                host_preflight(POOL, {}, controller="10.250.0.0/30", host_networks=["192.168.0.0/24"])
            with self.assertRaisesRegex(NetworkFailure, "ruta del host"):
                host_preflight(POOL, {})
            range_status = host_preflight(POOL, {}, controller="10.251.0.0/24",
                                          host_networks=["192.168.0.0/24"])
            self.assertEqual(range_status["MASF_CONTROL_SUBNET"], "10.251.0.0/24")
            engine.foreign("10.251.0.0/24", name="masf-control_default")
            with self.assertRaisesRegex(NetworkFailure, "controller_network_exists"):
                host_preflight(POOL, {}, controller="10.251.0.0/24", host_networks=["192.168.0.0/24"])
            engine.networks["masf-control_default"]["Labels"][PROJECT] = "masf-control"
            self.assertEqual(host_preflight(POOL, {}, controller="10.251.0.0/24",
                                          host_networks=["192.168.0.0/24"]), range_status)
            engine.foreign("10.250.0.0/24")
            with self.assertRaisesRegex(NetworkFailure, "other_default"):
                host_preflight(POOL, {}, host_networks=["192.168.0.0/24"])

    def test_subprocess_holds_verification_lock_until_exit(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "lock"
            ready = Path(root) / "ready"
            release = Path(root) / "release"
            src = (
                "import pathlib, sys, time\n"
                "pathlib.Path(sys.argv[1]).touch()\n"
                "while not pathlib.Path(sys.argv[2]).exists(): time.sleep(0.01)\n"
            )
            owner = (
                "import pathlib, sys\n"
                "from masf.network_pool import lock\n"
                "from masf.system import command\n"
                "with lock(pathlib.Path(sys.argv[1])) as fd:\n"
                " command([sys.executable, '-c', sys.argv[2], *sys.argv[3:]], pass_fds=(fd,), timeout=10)\n"
            )
            with subprocess.Popen([sys.executable, "-c", owner, str(path), src, str(ready), str(release)]) as process:
                try:
                    deadline = time.monotonic() + 5
                    while not ready.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(ready.exists())
                    process.send_signal(signal.SIGKILL)
                    process.wait(timeout=5)
                    with lock(path, immediate=True) as fd:
                        self.assertIsNone(fd)
                finally:
                    release.touch()
                with lock(path, timeout=5) as fd:
                    self.assertIsNotNone(fd)
