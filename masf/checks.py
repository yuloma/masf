import hashlib
import ipaddress
import json
import os
import re
import shutil
import time
import uuid
from contextlib import nullcontext
from pathlib import Path

from .network_pool import (
    INSTALLATION, VERIFICATION, NetworkFailure, cleanup_action, docker_failure, fingerprint, inventory, lock,
    subnets, sync_directory, write_json,
)
from .system import CommandTimeout, TaskStopped, clean, command, docker_env, filtered
from . import ub_checks
from .evidence import digest, write_artifact
from .recovery import retryable


def allow_keys(data, keys, field):
    extra = set(data or {}) - set(keys.split())
    if extra:
        raise ValueError(f"Perfil {field}: campos no admitidos: {sorted(extra)}")


def compose_files(config, profile, folder, workspace):
    import yaml

    target = []
    for index, item in enumerate(profile["files"]):
        path = config.parent / item
        if path.resolve() != path.absolute() or not path.resolve().is_relative_to(
            config.parent.resolve()
        ):
            raise ValueError("Ruta de perfil fuera de la configuración")
        raw = path.read_text()
        doc = yaml.safe_load(raw)
        allow_keys(doc, "services networks volumes", item)
        for svc in doc.get("services", {}).values():
            allow_keys(
                svc,
                "image user command working_dir depends_on environment volumes healthcheck networks entrypoint build ports",
                item,
            )
            if "build" in svc and svc["build"] not in (
                "${MASF_WORKSPACE}",
                {"context": "${MASF_WORKSPACE}"},
            ):
                raise ValueError("build.context requiere MASF_WORKSPACE")
            if "build" in svc and "image" in svc:
                raise ValueError("build.image debe tener nombre por proyecto")
            for mount in svc.get("volumes", []):
                if isinstance(mount, str):
                    if not re.fullmatch(
                        r"[\w-]+:/[\w/.-]+(:ro)?", mount
                    ) or mount.split(":")[0] not in doc.get("volumes", {}):
                        raise ValueError("Volumen no permitido: " + mount)
                else:
                    allow_keys(mount, "type source target read_only bind", "mount")
                    if mount["type"] != "bind" or not re.fullmatch(
                        r"\$\{MASF_WORKSPACE(?::\?[^}]*)?\}", mount["source"]
                    ):
                        raise ValueError("Montaje fuera del checkout")
                    allow_keys(mount.get("bind"), "create_host_path", "bind")
            if any(not isinstance(p, int) for p in svc.get("ports", [])):
                raise ValueError("Solo se permiten puertos dinámicos")
        for network in (doc.get("networks") or {}).values():
            allow_keys(network, "internal ipam", "network")
            if network and "ipam" in network:
                ipam = network["ipam"] or {}
                allow_keys(ipam, "config", "ipam")
                for subnet in ipam.get("config") or []:
                    allow_keys(subnet, "subnet", "subnet")
        for volume in (doc.get("volumes") or {}).values():
            allow_keys(volume, "", "volume")
        out = folder / f"profile-{index}.yaml"
        out.write_text(raw)
        target.extend(["-f", str(out)])
    return target


def remove_profiles(stop, workspace):
    for index, arg in enumerate(stop[:-1]):
        if arg == "-f":
            folder = Path(stop[index + 1]).parent
            if (folder.parent == workspace.parent
                    and re.fullmatch(r"masf-check-[0-9a-f]{32}-profiles", folder.name)
                    and folder.is_dir()):
                shutil.rmtree(folder)


def verify(repo, config, workspace, sha, folder, owner, timeout, *, guard=None,
           policy=None, reservations=None, job=None, attempt=None, verification=None,
           quality=None, diagnostic=False, discard_workspace=False):
    deadline = time.monotonic() + timeout
    folder.mkdir()
    try:
        excluded = set()
        for index in range(3):
            try:
                return verify_once(
                    repo, config, workspace, sha, folder, owner, timeout, deadline,
                    guard=guard, policy=policy, reservations=reservations, job=job,
                    attempt=attempt, verification=verification, excluded=excluded, retry=index,
                    quality=quality, diagnostic=diagnostic, discard_workspace=discard_workspace,
                )
            except NetworkFailure as exc:
                if index == 2 or not getattr(exc, "retry_blocks", ()):
                    raise
                excluded.update(exc.retry_blocks)
                report = folder / "checks.json"
                report.rename(folder / f"checks-network-retry-{index + 1}.json")
    finally:
        if discard_workspace and not (folder / "cleanup.json").exists():
            shutil.rmtree(workspace, ignore_errors=True)


def verify_once(repo, config, workspace, sha, folder, owner, timeout, deadline, *,
                guard, policy, reservations, job, attempt, verification, excluded, retry,
                quality, diagnostic, discard_workspace):
    pool = policy if repo.get("compose") else None
    if pool:
        if reservations is None:
            raise ValueError("Falta el registro de reservas del controlador")
        try:
            reservations.reconcile(remove_profiles, timeout=max(0, deadline - time.monotonic()), guard=guard)
        except (NetworkFailure, TaskStopped) as exc:
            report = {"sha": sha, "passed": False, "commands": [], "network_pool": {"pool": pool}}
            note_failure(report, exc)
            write_json(folder / "checks.json", filtered(report))
            raise
    context = lock(folder / "network.lock", timeout=timeout, guard=guard) if pool else nullcontext()
    with context as fd:
        if pool:
            sync_directory(folder)
            sync_directory(folder.parent)
        return run_verification(
            repo, config, workspace, sha, folder, owner, timeout, deadline,
            guard, pool, reservations, job, attempt, verification, excluded, retry, fd,
            quality, diagnostic, discard_workspace,
        )


def run_verification(repo, config, workspace, sha, folder, owner, timeout, deadline,
                     guard, pool, reservations, job, attempt, verification, excluded, retry, fd,
                     quality, diagnostic, discard_workspace):

    def remaining():
        return max(0, deadline - time.monotonic())

    name = "masf-check-" + uuid.uuid4().hex
    env = docker_env() | {"MASF_WORKSPACE": str(workspace)}
    record = {"sha": sha, "name": name, "commands": [], "passed": False}
    report = folder / "checks.json"
    file = folder / "cleanup.json"
    compose = repo.get("compose")
    reservation_path = None
    generated = {}
    if pool:
        record["network_pool"] = {"pool": pool}
        if retry:
            record["network_retries"] = [f"checks-network-retry-{n}.json" for n in range(1, retry + 1)]
    quality_policy = repo.get("ub_mode") or {}
    process_budget = quality_policy.get("processes", 64)
    if compose:
        profiles_folder = workspace.parent / (name + "-profiles")
        profiles_folder.mkdir(mode=0o700)
        try:
            profiles = compose_files(config, compose, profiles_folder, workspace)
            if quality is not None and quality_policy:
                override = profiles_folder / "limits.yaml"
                override.write_text(json.dumps({
                    "services": {compose["service"]: {"pids_limit": process_budget}}
                }))
                profiles.extend(["-f", str(override)])
            stack = [
                "docker",
                "compose",
                "--env-file",
                "/dev/null",
                "--project-directory",
                str(folder),
                "-p",
                name,
                *profiles,
            ]

            def read_model(stack):
                return json.loads(command(
                    stack + ["config", "--format", "json"],
                    env=env, timeout=remaining(), guard=guard,
                ))

            model = read_model(stack)
            record["service"] = compose["service"]
            for svc in model["services"].values():
                if "build" in svc and (
                    "image" in svc or svc["build"]["context"] != str(workspace)
                ):
                    raise ValueError("La imagen construida debe ser exclusiva del proyecto")
                for mount in svc.get("volumes", []):
                    if mount["type"] == "bind" and mount["source"] != str(workspace):
                        raise ValueError("Montaje fuera del checkout")
            if compose["service"] not in model["services"]:
                raise ValueError("No existe el servicio " + compose["service"])
            model_has_build = any("build" in svc for svc in model["services"].values())

            def stop_command(stack):
                stop = stack + ["down", "--volumes", "--remove-orphans"]
                if model_has_build:
                    # Builds have no explicit image name, so only their project tags are local.
                    stop.extend(["--rmi", "local"])
                return stop

            if pool:
                # Compose includes the implicit default network in its effective model.
                definitions = model.get("networks", {})
                reservation = {
                    "project": name, "job": job, "attempt": attempt, "verification": verification or name,
                    "state": "reserved",
                    "lock": str(folder / "network.lock"), "evidence": str(report),
                    "workspace": str(workspace), "sha": sha,
                }

                def freeze(item, allocated):
                    nonlocal stack, model
                    generated.update(allocated)
                    labels = {INSTALLATION: item["installation"], VERIFICATION: name}
                    override = {
                        "networks": {
                            key: {"labels": labels} | (
                                {"ipam": {"config": [{"subnet": allocated[key]}]}}
                                if key in allocated else {}
                            ) for key in definitions
                        },
                        "services": {key: {"labels": labels} for key in model["services"]},
                        "volumes": {key: {"labels": labels} for key in model.get("volumes", {})},
                    }
                    # JSON is also a Compose-supported YAML document.
                    path = profiles_folder / "network-pool.yaml"
                    write_json(path, override)
                    stack += ["-f", str(path)]
                    model = read_model(stack)
                    if model.get("networks", {}).keys() != definitions.keys():
                        raise NetworkFailure("network_model_changed", "Revisa las redes efectivas del perfil")
                    for key, network in model.get("networks", {}).items():
                        if (network["ipam"]["config"] != [{"subnet": item["subnets"][key]}]
                                or network.get("internal") != definitions[key].get("internal")
                                or network.get("labels") != labels):
                            raise NetworkFailure("network_model_changed", f"Revisa el IPAM efectivo de {key}")
                    item["stop"] = stop_command(stack)
                    item["network_names"] = {key: definition["name"]
                                             for key, definition in model.get("networks", {}).items()}
                    item["volume_names"] = [volume["name"] for volume in model.get("volumes", {}).values()]
                    item["manifests"] = {filename: fingerprint(Path(filename))
                                         for filename in stack[stack.index("-f") + 1::2]}
                    sync_profiles(profiles_folder, item["manifests"])
                    record["network_pool"] = item["capacity"] | {"subnets": item["subnets"]}
                    record["manifest_sha256"] = item["manifests"]

                try:
                    reservation_path = reservations.reserve(
                        pool, reservation, definitions, freeze,
                        timeout=remaining(), guard=guard, excluded=excluded,
                    )
                finally:
                    record["network_pool"] = record["network_pool"] | reservation.get("capacity", {})
            record["profile_sha256"] = hashlib.sha256(
                json.dumps(model, sort_keys=True).encode()
            ).hexdigest()
            if quality is not None and quality_policy:
                service = model["services"][compose["service"]]
                if "build" in service:
                    raise ValueError("ub-mode requiere una imagen preparada para el servicio de checks")
                mounts = [mount for mount in service.get("volumes", []) if mount["target"] == "/workspace"]
                if len(mounts) != 1 or mounts[0]["type"] != "bind" or mounts[0]["source"] != str(workspace):
                    raise ValueError("ub-mode requiere montar la copia de checks en /workspace")
            start = stack + [
                "up",
                "-d",
                "--build",
                "--wait",
                "--wait-timeout",
                str(timeout),
            ]
            execute = stack + ["exec", "-T", compose["service"]]
            execute_control = stack + ["exec", "-T", "-w", "/workspace", compose["service"]]
            stop = stop_command(stack)
        except BaseException as exc:
            note_failure(record, exc)
            write_json(report, filtered(record))
            if reservation_path is None:
                shutil.rmtree(profiles_folder)
            raise
    else:
        start = [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--label",
            "masf.owner=" + owner,
            "--network",
            "none",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "-e",
            "HOME=/tmp",
            "-v",
            f"{workspace}:/workspace",
            "-w",
            "/workspace",
            *(["--pids-limit", str(process_budget)] if quality is not None and quality_policy else []),
            repo["runner_image"],
            "sleep",
            "infinity",
        ]
        execute = ["docker", "exec", name]
        execute_control = ["docker", "exec", "-i", "-w", "/workspace", name]
        stop = ["docker", "rm", "-f", name]
    if discard_workspace:
        record["discard_workspace"] = True
    original = None
    starting = True
    try:
        write_json(report, filtered(record))
        # Keep the legacy journal shape for tools that display the frozen command.
        write_json(file, [stop, str(workspace)])
        if remaining() <= 0:
            raise CommandTimeout("Se agotó el plazo de checks antes del arranque")
        options = {}
        if pool:
            reservation["state"] = "creating"
            write_json(reservation_path, reservation)
            options["pass_fds"] = (fd,)
        command(start, env=env, timeout=remaining(), guard=guard, **options)
        starting = False
        if pool:
            reservation["state"] = "running"
            write_json(reservation_path, reservation)
        for args in [] if diagnostic else repo["setup"] + repo["checks"]:
            then = time.monotonic()
            entry = {"argv": args}
            record["commands"].append(entry)
            try:
                output = command(
                    execute + args,
                    env=env,
                    timeout=remaining(),
                    combined=True,
                    guard=guard,
                )
                entry.update(code=0, log=clean(output)[-4000:])
            except TaskStopped:
                record["failure_kind"] = "cancelled"
                raise
            except RuntimeError as exc:
                error = str(exc)
                code = re.match(r"docker \((\d+)\)", error)
                entry.update(code=int(code[1]) if code else None, log=error)
                record["failure_kind"] = (
                    "infrastructure"
                    if entry["code"] in (None, 125, 126, 127)
                    else "functional"
                )
                if record["failure_kind"] == "infrastructure":
                    record["retryable"] = retryable(exc)
                break
            finally:
                entry["seconds"] = round(time.monotonic() - then, 3)
        else:
            if quality is None:
                record["passed"] = True
            else:
                selection, preflight = quality

                def execute_quality(args, **options):
                    return command(execute_control + args, env=env, guard=guard,
                                   output_limit=ub_checks.OUTPUT_LIMIT, **options)

                observed = ub_checks.run(quality_policy, selection, execute_quality, remaining, preflight=preflight)
                artefact = folder / "ub-mode.json"
                write_artifact(artefact, observed)
                record["ub_mode"] = {
                    key: value for key, value in observed.items() if key not in {"report", "scope", "prior_debt", "equivalent", "findings"}
                }
                record["ub_mode"]["paths"] = len(selection["changed"])
                record["ub_mode"]["findings"] = observed.get("findings", [])[:20]
                record["ub_mode"]["artifact"] = f"{folder.name}/{artefact.name}"
                record["ub_mode"]["configuration"] = digest(filtered(quality_policy))
                toolchain = observed.get("report", {}).get("toolchain")
                if isinstance(toolchain, dict):
                    record["ub_mode"]["toolchain"] = toolchain
                status = observed["status"]
                record["passed"] = status in {"available", "passed", "not_applicable", "disabled"}
                if not record["passed"]:
                    record["failure_kind"] = "functional" if status == "findings" else "infrastructure"
                    record["retryable"] = status == "timeout"
    except BaseException as exc:
        original = docker_failure(exc) if starting and not isinstance(exc, TaskStopped) else None
        original = original or exc
        note_failure(record, original)
        if original is exc:
            raise
        raise original from exc
    finally:
        try:
            write_json(report, filtered(record))
            if pool:
                reservations.cleanup(reservation_path, reservation, fd, timeout=timeout, run=command)
            else:
                command(stop, env=env, timeout=timeout)
                file.unlink(missing_ok=True)
            if compose:
                remove_profiles(stop, workspace)
        except Exception as exc:
            record.update(cleanup_pending=True, cleanup_error=clean(str(exc)),
                          cleanup_action=cleanup_action(exc), passed=False)
            write_json(report, filtered(record))
            if original is None:
                raise
        else:
            if (starting and isinstance(original, NetworkFailure)
                    and original.kind == "network_overlap" and generated and remaining() > 0):
                # A foreign network can appear after the allocation snapshot.
                blocks = list(map(ipaddress.IPv4Network, generated.values()))
                try:
                    others = list(subnets(inventory(env, timeout=remaining(), guard=guard)))
                except (OSError, RuntimeError):
                    pass  # Keep the original overlap if the retry inventory is unavailable.
                else:
                    overlapping = [block for block in blocks if any(block.overlaps(other) for other in others)]
                    original.retry_blocks = overlapping or blocks[:1]
    return record


def note_failure(record, exc):
    record["failure_kind"] = "cancelled" if isinstance(exc, TaskStopped) else "infrastructure"
    record["error"] = clean(str(exc))
    if isinstance(exc, NetworkFailure):
        record.update(network_failure=exc.kind, action=exc.action, retryable=exc.temporary)


def sync_profiles(folder, manifests):
    for filename in manifests:
        with open(filename, "rb") as stream:
            os.fsync(stream.fileno())
    sync_directory(folder)
    sync_directory(folder.parent)
