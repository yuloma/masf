"""Persistent reservations for Compose projects on a shared Docker Engine."""

import fcntl
import hashlib
import ipaddress
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .system import ProcessError, clean, command, filtered


PROJECT = "com.docker.compose.project"
NETWORK = "com.docker.compose.network"
INSTALLATION = "masf.installation"
VERIFICATION = "masf.verification"


class NetworkFailure(RuntimeError):
    def __init__(self, kind, action, detail="", *, temporary=False):
        self.kind = kind
        self.action = action
        self.temporary = temporary
        super().__init__(f"{kind}. {action}" + (f" ({detail})" if detail else ""))


def docker_failure(exc):
    description = " ".join((str(exc), getattr(exc, "stderr", ""))).lower()
    for kind, markers, action in (
        ("daemon_pool_exhausted", ("all predefined address pools", "could not find an available, non-overlapping ipv4 address pool"),
         "Configura docker.network_pool o revisa default-address-pools con el administrador"),
        ("network_overlap", ("pool overlaps", "overlapping pool", "address already in use"),
         "Comprueba las redes del Engine y los rangos de LAN y VPN"),
        ("docker_permissions", ("permission denied", "access denied", "operation not permitted", "authorization denied"),
         "Comprueba los permisos del socket Docker y la política del Engine"),
    ):
        if any(marker in description for marker in markers):
            return NetworkFailure(kind, action, clean(str(exc)))
    return None


def cleanup_action(exc):
    if isinstance(exc, NetworkFailure):
        return exc.action
    failure = docker_failure(exc)
    return failure.action if failure else "Revisa el error de limpieza y reanuda el trabajo"


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def lock(path, *, immediate=False, timeout=120, guard=None, existing=False):
    deadline = time.monotonic() + timeout
    with path.open("rb" if existing else "ab") as stream:
        while True:
            if guard:
                guard()
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if immediate:
                    yield None
                    return
                if time.monotonic() >= deadline:
                    raise NetworkFailure("network_lock_timeout", "Revisa el controlador que mantiene el bloqueo de red",
                                         temporary=True)
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        # Closing preserves the lock until any inherited Docker CLI descriptor also closes.
        yield stream.fileno()


def engine_id(env, *, timeout, guard=None):
    try:
        identity = command(["docker", "info", "--format", "{{.ID}}"], env=env, timeout=timeout, guard=guard)
    except ProcessError as exc:
        failure = docker_failure(exc)
        if failure:
            raise failure from exc
        raise
    if not identity or identity == "<no value>":
        raise NetworkFailure("docker_engine_unknown", "Comprueba la identidad del Engine antes de gestionar reservas")
    return identity



def inventory(env, *, timeout=120, guard=None):
    deadline = time.monotonic() + timeout

    def run(*args):
        try:
            return command(["docker", "network", *args], env=env,
                           timeout=max(0, deadline - time.monotonic()), guard=guard)
        except ProcessError as exc:
            failure = docker_failure(exc)
            if failure:
                raise failure from exc
            raise

    for _ in range(3):
        ids = run("ls", "-q", "--no-trunc").split()
        if not ids:
            return []
        try:
            return json.loads(run("inspect", *ids))
        except ProcessError as exc:
            if "not found" not in str(exc).lower() and "no such network" not in str(exc).lower():
                raise
    raise NetworkFailure("network_inventory_changed", "Reintenta cuando se estabilice el inventario del Engine",
                         temporary=True)


def subnets(networks):
    for network in networks:
        for item in (network.get("IPAM") or {}).get("Config") or []:
            if item.get("Subnet"):
                block = ipaddress.ip_network(item["Subnet"], strict=False)
                if block.version == 4:
                    yield block


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Capacity:
    def __init__(self, policy, occupied):
        self.network = ipaddress.IPv4Network(policy["cidr"])
        self.prefix = policy["prefix_length"]
        self.size = 1 << (32 - self.prefix)
        self.total = 1 << (self.prefix - self.network.prefixlen)
        self.start = int(self.network.network_address)
        self.blocked = []
        for other in occupied:
            if other.overlaps(self.network):
                first = max(0, (int(other.network_address) - self.start) // self.size)
                last = min(self.total - 1, (int(other.broadcast_address) - self.start) // self.size)
                self.blocked.append((first, last))
        self.blocked.sort()

    def free(self):
        end = 0
        for first, last in self.blocked:
            if first > end:
                yield end, first
            end = max(end, last + 1)
        if end < self.total:
            yield end, self.total

    def count(self):
        return sum(last - first for first, last in self.free())

    def allocate(self, names):
        blocks = (index for first, last in self.free() for index in range(first, last))
        return {
            name: str(ipaddress.IPv4Network((self.start + index * self.size, self.prefix)))
            for name, index in zip(names, blocks)
        }


class Reservations:
    def __init__(self, state, env, *, active=None):
        self.root = state / "network-pool"
        self.env = env
        self.active = active or (lambda record: False)

    def records(self):
        for path in sorted(self.root.glob("masf-check-*.json")):
            try:
                content = path.read_text()
            except FileNotFoundError:
                continue
            yield path, json.loads(content)

    def status(self, policy, networks, records):
        reserved = [block for _, item in records for block in item["subnets"].values()]
        occupied = list(subnets(networks))
        engine_capacity = Capacity(policy, occupied)
        capacity = Capacity(policy, [*occupied, *map(ipaddress.IPv4Network, reserved)])
        available = capacity.count()
        return {
            "pool": policy, "total": capacity.total, "available": available,
            "reserved": len(reserved), "excluded_by_engine": engine_capacity.total - engine_capacity.count(),
            "cleanup_pending": [item["project"] for _, item in records
                                if item["state"] == "cleanup_pending" or not self.is_active(item)],
            "action": "Espera a los trabajos vigentes o revisa las limpiezas pendientes y el rango del operador"
                      if not available else "Hay bloques disponibles para checks Compose",
        }

    def reserve(self, policy, record, definitions, freeze, *, timeout, guard=None, excluded=()):
        deadline = time.monotonic() + timeout

        def remaining():
            return max(0, deadline - time.monotonic())

        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        sync_directory(self.root.parent)
        for attempt in range(3):
            with lock(self.root / "allocator.lock", timeout=remaining(), guard=guard):
                identity = self.root / "installation.json"
                if not identity.exists():
                    write_json(identity, uuid.uuid4().hex)
                record["installation"] = json.loads(identity.read_text())
                networks = inventory(self.env, timeout=remaining(), guard=guard)
                records = list(self.records())
                status = self.status(policy, networks, records)
                record["capacity"] = status
                approved = {}
                managed = []
                pool = ipaddress.IPv4Network(policy["cidr"])
                for name, definition in definitions.items():
                    ipam = definition.get("ipam") or {}
                    if not ipam.get("config"):
                        managed.append(name)
                        continue
                    configs = ipam.get("config") or []
                    try:
                        block = ipaddress.IPv4Network(configs[0]["subnet"])
                        if (len(configs) != 1 or not block.subnet_of(pool)
                                or block.prefixlen != policy["prefix_length"]):
                            raise ValueError
                    except (IndexError, KeyError, ValueError, TypeError):
                        raise NetworkFailure(
                            "incompatible_ipam",
                            f"El IPAM de {name} requiere un bloque /{policy['prefix_length']} de {pool}",
                        ) from None
                    if block in approved.values():
                        raise NetworkFailure("incompatible_ipam", f"El bloque aprobado de {name} está repetido")
                    approved[name] = block

                occupied = list(subnets(networks)) + list(excluded)
                reserved = [ipaddress.IPv4Network(block) for _, item in records
                            for block in item["subnets"].values()]
                conflict = next((name for name, block in approved.items()
                                 if any(block.overlaps(other) for other in occupied + reserved)), None)
                capacity = Capacity(policy, occupied + reserved + list(approved.values()))
                allocated = capacity.allocate(managed)
                if not conflict and len(allocated) == len(managed):
                    record["subnets"] = allocated | {name: str(block) for name, block in approved.items()}
                    record["engine"] = engine_id(self.env, timeout=remaining(), guard=guard)
                    freeze(record, allocated)
                    path = self.root / (record["project"] + ".json")
                    write_json(path, record)
                    return path
                active = {item["project"]: item["installation"]
                          for _, item in records if self.is_active(item)}

                def stationary_network(network):
                    labels = network.get("Labels") or {}
                    project = labels.get(PROJECT)
                    return project not in active or active[project] != labels.get(INSTALLATION)

                stationary = [*excluded, *subnets(filter(stationary_network, networks))]
                stationary.extend(ipaddress.IPv4Network(block) for _, item in records
                                  if item["project"] not in active for block in item["subnets"].values())
                eventually_free = (
                    not any(block.overlaps(other) for block in approved.values() for other in stationary)
                    and Capacity(policy, stationary + list(approved.values())).count() >= len(managed)
                )
                temporary = eventually_free and bool(active)
                if not (temporary and attempt < 2 and remaining() > 0.25):
                    if conflict:
                        raise NetworkFailure(
                            "network_overlap", f"Libera o cambia el bloque aprobado de {conflict}",
                            temporary=temporary,
                        )
                    action = ("Espera a que terminen los trabajos vigentes" if temporary else
                              "Revisa las limpiezas pendientes y los solapamientos o amplía el pool")
                    raise NetworkFailure(
                        "masf_pool_exhausted", action,
                        f"{capacity.count()} bloques disponibles para {len(managed)} redes",
                        temporary=temporary,
                    )
            time.sleep(0.25)

    def is_active(self, record):
        try:
            with lock(Path(record["lock"]), immediate=True, existing=True) as fd:
                return fd is None or self.active(record)
        except FileNotFoundError:
            # Another verifier may have completed and removed its temporary work directory.
            return self.active(record)

    def check_ownership(self, record, networks, remaining, *, expect_absent=False):
        project = record["project"]
        expected = {INSTALLATION: record["installation"], VERIFICATION: project, PROJECT: project}

        def owned(labels):
            return all(labels.get(key) == value for key, value in expected.items())

        def check_absent(kind):
            if expect_absent:
                raise NetworkFailure("network_cleanup_pending", f"Reintenta la retirada de {kind} del proyecto {project}")

        names = record["network_names"]
        for network in networks:
            labels = network.get("Labels") or {}
            if labels.get(PROJECT) != project and network["Name"] not in names.values():
                continue
            check_absent("las redes")
            logical = labels.get(NETWORK)
            if (not owned(labels) or names.get(logical) != network["Name"]
                    or list(subnets([network])) != [ipaddress.IPv4Network(record["subnets"][logical])]):
                raise NetworkFailure("network_ownership", f"Revisa la identidad de la red {network['Name']}")
        for kind, list_args, label_field in (
            ("container", ["ls", "-aq", "--no-trunc"], None),
            ("volume", ["ls", "-q"], "Labels"),
        ):
            selectors = [["--filter", f"label={PROJECT}={project}"]]
            if kind == "volume":
                selectors.extend([["--filter", f"name=^{name}$"] for name in record["volume_names"]])
            ids = {item for selector in selectors for item in command(
                ["docker", kind, *list_args, *selector], env=self.env, timeout=remaining(),
            ).split()}
            if ids:
                check_absent("los contenedores" if kind == "container" else "los volúmenes")
                resources = json.loads(command(
                    ["docker", kind, "inspect", *sorted(ids)], env=self.env, timeout=remaining(),
                ))
                for item in resources:
                    labels = item.get(label_field) if label_field else item.get("Config", {}).get("Labels")
                    if not owned(labels or {}):
                        raise NetworkFailure("network_ownership", f"Revisa la identidad de {kind} del proyecto {project}")

    def cleanup(self, path, record, fd, *, timeout=120, run=command):
        deadline = time.monotonic() + timeout

        def remaining():
            return max(0, deadline - time.monotonic())

        report = Path(record["evidence"])
        try:
            started = record["state"] != "reserved"
            if record["engine"] != engine_id(self.env, timeout=remaining()):
                raise NetworkFailure("network_engine_changed", "Conecta el Engine registrado antes de recuperar el proyecto")
            if started:
                record["state"] = "cleanup_pending"
                write_json(path, record)
                for filename, expected in record["manifests"].items():
                    if fingerprint(Path(filename)) != expected:
                        raise NetworkFailure("network_manifest_changed", "Restaura el manifiesto congelado antes de limpiar")
                networks = inventory(self.env, timeout=remaining())
                self.check_ownership(record, networks, remaining)
                run(record["stop"], env=self.env | {"MASF_WORKSPACE": record["workspace"]},
                    timeout=remaining(), pass_fds=(fd,))
            # Require a fresh, successful inventory even if up did not start.
            networks = inventory(self.env, timeout=remaining())
            self.check_ownership(record, networks, remaining, expect_absent=True)
            self.update_evidence(report, cleanup_pending=False)
            report.with_name("cleanup.json").unlink(missing_ok=True)
            sync_directory(report.parent)
            path.unlink()
            sync_directory(path.parent)
        except Exception as exc:
            if started:
                record["state"] = "cleanup_pending"
            write_json(path, record)
            self.update_evidence(report, cleanup_pending=True, cleanup_error=clean(str(exc)),
                                 cleanup_action=cleanup_action(exc))
            raise

    @staticmethod
    def update_evidence(report, **fields):
        if report.exists():
            details = json.loads(report.read_text())
            write_json(report, filtered(details | fields))

    def reconcile(self, remove_profiles, *, job=None, strict=False, timeout=120, guard=None, run=command):
        deadline = time.monotonic() + timeout
        for path, snapshot in self.records():
            if job is not None and snapshot["job"] != job:
                continue
            if guard:
                guard()
            try:
                with lock(Path(snapshot["lock"]), immediate=True, existing=True) as fd:
                    if fd is None or self.active(snapshot):
                        if strict:
                            raise NetworkFailure("network_project_active", "Espera a que termine el cliente Docker anterior",
                                                 temporary=True)
                        continue
                    try:
                        record = json.loads(path.read_text())
                    except FileNotFoundError:
                        continue
                    self.cleanup(path, record, fd, timeout=max(0, deadline - time.monotonic()), run=run)
                    remove_profiles(record["stop"], Path(record["workspace"]))
            except (OSError, RuntimeError) as exc:
                if isinstance(exc, FileNotFoundError) and not path.exists():
                    continue
                if strict:
                    raise
                print(clean(f"{snapshot['project']}: {exc}"), flush=True)


def host_preflight(policy, env, *, controller=None, project="masf-control", host_networks=None):
    from .config import ipv4_cidr

    ranges = {}
    if policy:
        ranges["docker.network_pool.cidr"] = ipaddress.IPv4Network(policy["cidr"])
    if controller:
        ranges["MASF_CONTROL_SUBNET"] = ipv4_cidr(controller, "MASF_CONTROL_SUBNET")
        if ranges["MASF_CONTROL_SUBNET"].prefixlen > 30:
            raise NetworkFailure("controller_subnet_invalid", "Usa una subred IPv4 con prefijo máximo /30")
    if not ranges:
        return {}
    if len(ranges) == 2 and ranges["MASF_CONTROL_SUBNET"].overlaps(ranges["docker.network_pool.cidr"]):
        raise NetworkFailure("network_overlap", "Elige MASF_CONTROL_SUBNET fuera de docker.network_pool.cidr")

    existing = inventory(env)
    control_routes = set()
    for network in existing:
        blocks = list(subnets([network]))
        control_block = ranges.get("MASF_CONTROL_SUBNET")
        if control_block and network["Name"] == project + "_default":
            labels = network.get("Labels") or {}
            if labels.get(PROJECT) != project or labels.get(NETWORK) != "default" or blocks != [control_block]:
                raise NetworkFailure(
                    "controller_network_exists",
                    f"Comprueba la red vigente {network['Name']} y selecciona su CIDR si corresponde al controlador",
                )
            options = network.get("Options") or {}
            control_routes.add((control_block, options.get("com.docker.network.bridge.name") or
                                "br-" + network["Id"][:12]))
            continue
        for block in blocks:
            for field, planned in ranges.items():
                if block.overlaps(planned):
                    raise NetworkFailure("network_overlap", f"Cambia {field} o resuelve el solapamiento con {network['Name']} ({block})")
    if host_networks is None:
        try:
            routes = json.loads(command(["ip", "-j", "-4", "route", "show", "table", "all"]))
        except (OSError, ProcessError) as exc:
            raise NetworkFailure("host_routes_unavailable",
                                 "Ejecuta el preflight desde el host o declara sus redes con --host-network") from exc
        host_networks = [
            route["dst"] for route in routes
            if route.get("dst", "default") not in ("default", "0.0.0.0/0")
            and route.get("type", "unicast") == "unicast"
            and (ipaddress.IPv4Network(route["dst"], strict=False), route.get("dev")) not in control_routes
        ]
        host_networks = [str(ipaddress.IPv4Network(block, strict=False)) for block in host_networks]
    for item in host_networks:
        block = ipv4_cidr(item, "--host-network")
        for field, planned in ranges.items():
            if planned.overlaps(block):
                raise NetworkFailure("network_overlap", f"Cambia {field} para evitar el solapamiento con la ruta del host {block}")
    return {field: str(block) for field, block in ranges.items()}
