"""Local Compose acceptance using the same reservations as the controller."""

import json
import os
import shutil
import tempfile
import threading
import time
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from .checks import verify
from .config import network_pool, table, xdg
from .network_pool import Reservations, inventory
from .system import ProcessError, TaskStopped, clean, command, docker_env

READY = "/tmp/masf-profile-ready"
RELEASE = "/tmp/masf-profile-release"
PSQL = ["psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-c"]


def test_policy():
    if os.getenv("MASF_SMOKE_BASE_SUBNET") or os.getenv("MASF_SMOKE_CANDIDATE_SUBNET"):
        raise ValueError("Sustituye MASF_SMOKE_*_SUBNET por MASF_TEST_NETWORK_CONFIG")
    config = os.environ.get("MASF_TEST_NETWORK_CONFIG")
    if config:
        with open(config, "rb") as stream:
            policy = table(tomllib.load(stream).get("docker"), "docker").get("network_pool")
        return network_pool(policy)
    return None


def test_reservations():
    state = os.environ.get("MASF_TEST_NETWORK_STATE_DIR")
    return Reservations(Path(state).resolve() if state else xdg("STATE", ".local/state").with_name("masf-test"),
                        docker_env())


@contextmanager
def live_profile(profile, workspace, service="app", *, setup=(), checks=(), policy=None):
    folder = workspace.parent / ("acceptance-" + uuid.uuid4().hex)
    repo = {
        "compose": {"files": [profile.name], "service": service},
        "setup": list(setup),
        "checks": [*checks, ["sh", "-ec",
                             f"touch {READY}; while ! test -f {RELEASE}; do sleep 0.1; done"]],
    }
    env = docker_env()
    stop = threading.Event()

    def guard():
        if stop.is_set():
            raise TaskStopped("Se interrumpió el perfil de aceptación")

    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(
            verify, repo, profile.parent / "factory.toml", workspace, "acceptance", folder,
            "acceptance", 240, policy=policy, reservations=test_reservations(), guard=guard,
            job={"acceptance": str(folder)},
        )
        container = None
        project = None
        try:
            deadline = time.monotonic() + 90
            report = folder / "checks.json"
            while time.monotonic() < deadline:
                if future.done():
                    result = future.result()
                    raise RuntimeError(clean(f"El perfil no alcanzó el punto de prueba: {result}"))
                try:
                    project = json.loads(report.read_text()).get("name")
                except FileNotFoundError:
                    project = None
                if project:
                    ids = command(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
                                   "--filter", f"label=com.docker.compose.service={service}"],
                                  env=env, timeout=10).split()
                    if len(ids) == 1:
                        container = ids[0]
                        try:
                            command(["docker", "exec", container, "test", "-f", READY], env=env, timeout=10)
                        except ProcessError:
                            pass
                        else:
                            break
                time.sleep(0.1)
            else:
                raise RuntimeError("Tiempo agotado esperando al perfil")
            yield project, lambda *args: command(["docker", "exec", container, *args], env=env)
        finally:
            if not future.done():
                if not container:
                    stop.set()
                else:
                    try:
                        command(["docker", "exec", container, "touch", RELEASE], env=env, timeout=10)
                    except (OSError, RuntimeError):
                        stop.set()
                        raise
            result = future.result()
            if not result["passed"]:
                raise RuntimeError(clean(f"Falló el perfil de aceptación: {result}"))
            for kind in ("container", "network", "volume"):
                flags = "-aq" if kind == "container" else "-q"
                if command(["docker", kind, "ls", flags, "--filter",
                            f"label=com.docker.compose.project={project}"], env=env):
                    raise RuntimeError(f"Quedaron recursos de {kind} para {project}")


def main():
    if os.environ.get("MASF_DOCKER_SOCKET"):
        os.environ["DOCKER_HOST"] = "unix://" + os.environ["MASF_DOCKER_SOCKET"]
    policy = test_policy()
    env = docker_env()
    command(["docker", "compose", "version"], env=env)
    command(["docker", "image", "inspect", "postgres:17-alpine"], env=env)
    scratch = Path(tempfile.mkdtemp(prefix="masf-smoke-", dir=os.environ.get("MASF_JOBS_DIR"))).resolve()
    try:
        profile = scratch / "postgres.yaml"
        profile.write_bytes((Path(__file__).resolve().parents[1] / "examples/profiles/postgres.yaml").read_bytes())
        workspaces = [scratch / stage for stage in ("base", "candidate")]
        for workspace in workspaces:
            workspace.mkdir(mode=0o755)
        setup = [PSQL + ["CREATE TABLE probe (id integer PRIMARY KEY)"]]
        with live_profile(profile, workspaces[0], setup=setup, policy=policy) as (base, base_exec):
            base_exec(*PSQL, "INSERT INTO probe VALUES (1)")
            with live_profile(profile, workspaces[1], setup=setup, policy=policy) as (candidate, candidate_exec):
                if candidate_exec(*PSQL, "SELECT count(*) FROM probe") != "0":
                    raise RuntimeError("El candidato no empezó vacío")
                if base_exec(*PSQL, "SELECT count(*) FROM probe") != "1":
                    raise RuntimeError("La base perdió el dato de control")
                addresses = {}
                for net in inventory(env):
                    owner = (net.get("Labels") or {}).get("com.docker.compose.project")
                    if owner in (base, candidate):
                        addresses[owner] = net["IPAM"]["Config"][0]["Subnet"]
                if set(addresses) != {base, candidate} or len(set(addresses.values())) != 2:
                    raise RuntimeError("La base y el candidato deben usar subredes distintas")
                print(json.dumps(addresses))
        print("El candidato empezó vacío y la base conserva su dato de control.")
    finally:
        pending = any(json.loads(path.read_text()).get("cleanup_pending")
                      for path in scratch.glob("acceptance-*/checks.json"))
        if pending or any(scratch.glob("acceptance-*/cleanup.json")):
            print(f"Evidencia conservada en {scratch}")
        else:
            shutil.rmtree(scratch)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(clean(str(exc))) from None
