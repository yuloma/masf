"""Private registry administration. The TOML remains the source of settings."""

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from copy import deepcopy
from datetime import date, datetime, time as local_time
from urllib.parse import quote

from . import observation_data as public
from . import queue
from .actions import ActionError, KEY
from .config import MERGE_REVIEW, ROLES as WORK_ROLES
from .config import ConfigError, observer_settings, read_document, required, table, validate
from .evidence import timestamp
from .network_pool import Reservations, lock, sync_directory, write_json
from .system import filtered, secret_key


SERVICE = {
    "max_parallel_jobs": None, "poll_seconds": None, "step_timeout_seconds": None,
    "max_build_rounds": None, "max_recovery_attempts": 2, "recovery_backoff_seconds": 30,
    "max_ci_technical_retries": 2, "ci_retry_seconds": 60,
}
ROLES = (*WORK_ROLES, MERGE_REVIEW)
PROVIDERS = ("codex", "cursor", "claude")
PROVIDER_FIELDS = ("enabled", "executable", "model")
REPOSITORY_FIELDS = (
    "enabled", "label", "base_branch", "runner_image", "routing", "setup", "checks",
    "protected_paths", "compose", "merge_policy",
)
NESTED_FIELDS = {
    "routing": ROLES,
    "compose": ("files", "service"),
    "merge_policy": ("enabled", "method", "automatic_deploy", "critical_paths",
                     "human_only_paths", "allowed_risks", "required_ci", "proof_checks"),
}
TERMINAL = ("closed", "merged", "cancelled")
SLUG = re.compile(r"[\w.-]+/[\w.-]+")


def settings(cfg):
    return observer_settings(cfg).get("configuration", {})


def toml_value(value):
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{toml_value(key)} = {toml_value(item)}"
                                 for key, item in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if type(value) is bool:
        return "true" if value else "false"
    if isinstance(value, (datetime, date, local_time)):
        return value.isoformat()
    return repr(value)


def document_bytes(document):
    # Keep ordinary tables and repository entries readable to an external editor.
    lines = []
    for key, value in document.items():
        if isinstance(value, dict) or key == "repositories":
            continue
        lines.append(f"{toml_value(key)} = {toml_value(value)}")
    if not document["repositories"]:
        lines.append("repositories = []")
    for key, value in document.items():
        if isinstance(value, dict):
            lines.extend(("", f"[{toml_value(key)}]"))
            lines.extend(f"{toml_value(name)} = {toml_value(item)}" for name, item in value.items())
    for repo in document["repositories"]:
        lines.extend(("", "[[repositories]]"))
        lines.extend(f"{toml_value(key)} = {toml_value(value)}" for key, value in repo.items())
    return ("\n".join(lines) + "\n").encode()


def revision_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def write_private(path, raw, *, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = path.with_name(os.path.basename(output.name))
        try:
            os.fchmod(output.fileno(), mode)
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def config_error(field, message="Valor inválido para este campo."):
    error = ActionError(422, "invalid_configuration", f"{field}: {message}")
    error.field = field
    return error


def slug_is_valid(slug):
    return (SLUG.fullmatch(slug) and not {".", ".."}.intersection(slug.split("/")))


def patch_fields(target, changes, allowed, field):
    required(isinstance(changes, dict) and set(changes) <= set(allowed), field,
             "campos editables inválidos")
    for key, value in changes.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value


def compose_selection(value):
    return {key: value[key] for key in ("files", "service") if key in value}


def compose_profiles(document):
    candidates = [*settings(document).get("compose_profiles", []),
                  *(repo["compose"] for repo in document["repositories"] if "compose" in repo)]
    profiles = []
    for item in candidates:
        if isinstance(item, dict):
            selection = compose_selection(item)
            if selection not in profiles:
                profiles.append(selection)
    return profiles


def candidate_document(current, changes):
    required(isinstance(changes, dict) and set(changes) <= {
        "service", "providers", "routing", "repositories", "runner", "docker", "observer"},
             "changes", "secciones editables inválidas")
    document = deepcopy(current)
    for name, allowed in (("service", SERVICE), ("routing", ROLES)):
        if name in changes:
            patch_fields(document[name], changes[name], allowed, name)
    providers = table(changes.get("providers", {}), "providers")
    required(set(providers) <= set(PROVIDERS), "providers", "proveedor desconocido")
    for name, fields in providers.items():
        patch_fields(document["providers"].setdefault(name, {}), fields, PROVIDER_FIELDS, f"providers.{name}")

    if "runner" in changes:
        patch_fields(document["runner"], changes["runner"], ("image",), "runner")
    for section, nested, allowed in (("docker", "network_pool", ("cidr", "prefix_length")),
                                     ("observer", "actions", ("enabled", "require_authentication"))):
        if section not in changes:
            continue
        fields = table(changes[section], section)
        required(set(fields) <= {nested}, section, "campos editables inválidos")
        if nested not in fields:
            continue
        target = document.setdefault(section, {})
        if fields[nested] is None:
            target.pop(nested, None)
        else:
            patch_fields(target.setdefault(nested, {}), fields[nested], allowed, f"{section}.{nested}")

    repos = {repo["slug"].lower(): repo for repo in document["repositories"]}
    edited = set()
    for slug, fields in table(changes.get("repositories", {}), "repositories").items():
        required(slug_is_valid(slug) and slug.lower() not in edited, "repositories.slug",
                 "se requiere un identificador único propietario/repositorio")
        key = slug.lower()
        edited.add(key)
        field = f"repositories[{slug}]"
        if fields is None:
            required(key in repos, field, "repositorio desconocido")
            del repos[key]
            continue
        repo = repos.setdefault(key, {"slug": slug})
        required(isinstance(fields, dict) and set(fields) <= set(REPOSITORY_FIELDS), field,
                 "campos editables inválidos")
        for name, value in fields.items():
            name_field = f"{field}.{name}"
            if value is None:
                repo.pop(name, None)
            elif name == "compose":
                required(isinstance(value, dict) and value in compose_profiles(current),
                         name_field, "selecciona archivos y servicio de un perfil aprobado")
                repo[name] = repo.get(name, {}) | value
            elif name in NESTED_FIELDS:
                patch_fields(repo.setdefault(name, {}), value, NESTED_FIELDS[name], name_field)
            else:
                repo[name] = value
    document["repositories"] = list(repos.values())
    return document


def installation_values(document):
    actions = document.get("observer", {}).get("actions", {})
    return {"runner.image": document.get("runner", {}).get("image"),
            "docker.network_pool": document.get("docker", {}).get("network_pool"),
            **{f"observer.actions.{key}": actions.get(key) for key in ("enabled", "require_authentication")}}


def changes_summary(current, candidate):
    summary = []
    for section in ("service", "routing", "providers"):
        before, after = current[section], candidate[section]
        for field in sorted(before.keys() | after.keys()):
            if before.get(field) != after.get(field):
                summary.append(f"{section}.{field}")
    before_installation, after_installation = installation_values(current), installation_values(candidate)
    summary.extend(field for field in before_installation if before_installation[field] != after_installation[field])
    before = {repo["slug"]: repo for repo in current["repositories"]}
    after = {repo["slug"]: repo for repo in candidate["repositories"]}
    for slug in sorted(before.keys() | after.keys()):
        if slug not in after:
            summary.append(f"repositories[{slug}]: retirada")
        elif slug not in before:
            summary.append(f"repositories[{slug}]: alta")
        else:
            summary.extend(f"repositories[{slug}].{key}" for key in REPOSITORY_FIELDS
                           if before[slug].get(key) != after[slug].get(key))
    return summary


def preview_values(before, after):
    previous, proposed = installation_values(before), installation_values(after)
    changes = [{"field": field, "before": previous[field], "after": proposed[field]}
               for field in previous if previous[field] != proposed[field]]
    for section in ("service", "routing"):
        changes.extend({"field": f"{section}.{key}", "before": before[section].get(key),
                        "after": after[section].get(key)}
                       for key in sorted(before[section].keys() | after[section].keys())
                       if before[section].get(key) != after[section].get(key))
    for provider in PROVIDERS:
        previous = before["providers"].get(provider, {})
        proposed = after["providers"].get(provider, {})
        if previous.get("enabled") != proposed.get("enabled"):
            changes.append({"field": f"providers.{provider}.enabled",
                            "before": previous.get("enabled"), "after": proposed.get("enabled")})
    repos = {repo["slug"]: repo for repo in before["repositories"]}
    for repo in after["repositories"]:
        previous = repos.get(repo["slug"], {})
        for key in ("enabled", "label", "base_branch"):
            if previous.get(key) != repo.get(key):
                changes.append({"field": f"repositories[{repo['slug']}].{key}",
                                "before": previous.get(key), "after": repo.get(key)})
    return changes

def repository_activity(db, tables, root, slug):
    jobs = db.execute("SELECT repo_id,number,state,data FROM jobs WHERE lower(slug)=lower(?)",
                      (slug,)).fetchall()
    linked_open = 0
    if {"pull_requests", "pull_links"} <= tables:
        linked_open = db.execute(
            """SELECT count(*) FROM pull_requests p LEFT JOIN pull_links l USING(repo_id,number)
            WHERE lower(p.slug)=lower(?) AND p.state='open'
            AND (l.job_number IS NOT NULL OR json_type(p.data,'$.job')='object' OR EXISTS (
                SELECT 1 FROM jobs j WHERE j.repo_id=p.repo_id AND json_extract(j.data,'$.pr_number')=p.number
            ))""", (slug,),
        ).fetchone()[0]
    pending_decisions = 0
    if "pending_actions" in tables:
        pending_decisions = db.execute(
            """SELECT count(*) FROM pending_actions JOIN jobs USING(repo_id,number)
            WHERE lower(slug)=lower(?)""", (slug,),
        ).fetchone()[0]
    active_leases = db.execute(
        """SELECT count(*) FROM leases JOIN jobs USING(repo_id,number)
        WHERE lower(slug)=lower(?) AND expires>unixepoch()""", (slug,),
    ).fetchone()[0] if "leases" in tables else 0
    pending = sum(row["state"] not in TERMINAL for row in jobs)
    recoveries = 0
    for row in jobs:
        data = json.loads(row["data"])
        pending_decisions += (any(data.get(field) for field in ("merge_intent", "repair_intent")) or
                              bool(data.get("intent") and not data.get("pr_number") and not data.get("pr")))
        if row["state"] == "cancelled" and data.get("pr_number"):
            # A cancelled issue may still have a published PR without a current observation.
            pull = db.execute("SELECT 1 FROM pull_requests WHERE repo_id=? AND number=?",
                              (row["repo_id"], data["pr_number"])).fetchone() if "pull_requests" in tables else None
            linked_open += not pull
        if "stage_attempts" in tables:
            recoveries += db.execute(
                """SELECT count(*) FROM stage_attempts WHERE repo_id=? AND number=? AND status='active'""",
                (row["repo_id"], row["number"]),
            ).fetchone()[0]
        folder = root / "evidence" / f"{row['repo_id']}-{row['number']}"
        recoveries += sum(1 for _ in folder.glob("*/cleanup.json"))
    identities = {(row["repo_id"], row["number"]) for row in jobs}
    for _, record in Reservations(root, {}).records():
        job = record.get("job") or {}
        recoveries += (job.get("repo_id"), job.get("number")) in identities
    return {"jobs": len(jobs), "pending_jobs": pending, "open_linked_pulls": linked_open,
            "active_leases": active_leases, "pending_operations": pending_decisions,
            "resources_pending": recoveries}


def tables_in(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}


def controller_status(db, tables, revision):
    row = db.execute("SELECT * FROM controller_configuration WHERE id=1").fetchone() \
        if "controller_configuration" in tables else None
    executing, unknown = (0, 0)
    if "leases" in tables:
        executing, unknown = queue.execution_occupancy(db)
    if row is None:
        return {"revision": None, "limit": None, "status": "unconfirmed", "executing": executing,
                "unknown_leases": unknown}
    fresh = time.time() <= row["next_poll"] + max(15, row["poll_seconds"])
    return {"revision": row["revision"], "limit": row["parallel_jobs"], "observed_at": row["observed_at"],
            "status": "stale" if not fresh else ("applied" if row["revision"] == revision else "pending"),
            "executing": executing, "unknown_leases": unknown}


def observed_model(db, tables, name):
    if "stage_attempts" not in tables:
        return None
    row = db.execute(
        """SELECT json_extract(data,'$.model.effective'), json_extract(data,'$.model.source'),
                  coalesce(json_extract(data,'$.finished_at'), json_extract(data,'$.started_at'))
        FROM stage_attempts WHERE json_extract(data,'$.provider')=?
        AND json_extract(data,'$.model.availability')='reported'
        AND json_type(data,'$.model.effective')='text' ORDER BY rowid DESC LIMIT 1""", (name,),
    ).fetchone()
    return dict(zip(("effective", "source", "at"), row)) if row else None



def last_observed_branch(db, slug):
    row = db.execute(
        """SELECT json_extract(data,'$.branch') FROM jobs WHERE lower(slug)=lower(?)
        AND coalesce(json_extract(data,'$.repo.base_branch'),'')=''
        AND json_type(data,'$.branch')='text' ORDER BY rowid DESC LIMIT 1""", (slug,),
    ).fetchone()
    return public.scalar(row[0]) if row else None


def public_repo(repo, document):
    routes = public.mapping(document.get("routing"))
    local = public.mapping(repo.get("routing"))
    return public.fields(repo, "slug enabled label base_branch") | {
        "runner_image": public.scalar(repo.get("runner_image", public.mapping(document.get("runner")).get("image"))),
        "runner_origin": "local" if "runner_image" in repo else "global",
        "compose": bool(repo.get("compose")),
        "roles": {role: {"provider": public.scalar(local.get(role, routes.get(role))),
                         "origin": "local" if role in local else "global" if role in routes else "default"}
                  for role in ROLES},
    }


def editable_fields(source, names):
    # Omit an entire field if projecting it would change a value used by the engine.
    return ({key: source[key] for key in names if key in source and source[key] == filtered(source[key])},
            [key for key in names if key in source and source[key] != filtered(source[key])])


class Configuration:
    def __init__(self, path, root, status, redact):
        self.path, self.root, self.access = path, root, status
        credentials = {value for key, value in os.environ.items() if secret_key(key) and len(value) >= 8}
        private_paths = {str(path.parent), str(root)}
        if os.environ.get("MASF_JOBS_DIR"):
            private_paths.add(os.environ["MASF_JOBS_DIR"])
        hidden = sorted(credentials | {item for item in private_paths if len(item) > 1}, key=len, reverse=True)

        def redact_value(value):
            value = redact(value)
            for item in hidden:
                value = value.replace(item, "[redacted]")
            return value

        self.redact = redact_value
        self.journal = path.with_name(f".{path.name}.configuration")
        self.backup = path.with_name(f".{path.name}.previous")
        self.writer_lock = path.with_name(f".{path.name}.lock")

    def access_status(self):
        if not self.access["writable"]:
            return self.access
        mode = self.path.lstat().st_mode
        if not stat.S_ISREG(mode) or not os.access(self.path.parent, os.W_OK | os.X_OK):
            return self.access | {"writable": False, "reason": "El directorio del registro no permite escritura atómica."}
        return self.access

    def safe(self, value):
        if isinstance(value, dict):
            return {self.redact(key): self.safe(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.safe(item) for item in value]
        if isinstance(value, str):
            return self.redact(value)
        return value

    def edit_fields(self, source, names):
        shown, hidden = editable_fields(source, names)
        for key in tuple(shown):
            if self.safe(shown[key]) != shown[key]:
                hidden.append(key)
                del shown[key]
        return shown, hidden

    def observer_actions(self, document):
        declared = document.get("observer", {}).get("actions", {})
        has_token = self.access["has_token"]
        enabled = declared.get("enabled", has_token)
        authenticated = declared.get("require_authentication", True)
        mode = "disabled" if not enabled else "authenticated" if authenticated else "local"
        if mode == "authenticated":
            steps = ["Reinicia el observador con --actions-token-file y una credencial privada con permiso configure."]
            if not has_token:
                steps.insert(0, "Provisiona la credencial del operador antes de reiniciar; el token se administra fuera de la web.")
        else:
            steps = ["Reinicia el observador sin --actions-token-file para aplicar el modo guardado."]
        return {"enabled": enabled, "require_authentication": authenticated, "configured_mode": mode,
                "credential_available": has_token, "restart_steps": steps}

    def view(self, db, *, editable=False):
        document, revision, _ = read_document(self.path)
        if editable:
            self.validated(document)
        tables = tables_in(db)
        repos = []
        for repo in document["repositories"]:
            summary = public_repo(repo, document)
            summary["activity"] = repository_activity(db, tables, self.root, repo["slug"])
            summary["diagnostic"] = "unchecked"
            if not summary["base_branch"]:
                summary["last_observed_branch"] = last_observed_branch(db, repo["slug"])
            if "pull_sources" in tables:
                error = db.execute("SELECT error FROM pull_sources WHERE lower(slug)=lower(?)",
                                   (repo["slug"],)).fetchone()
                if error and error[0]:
                    summary["diagnostic"] = "poll_error"
            if editable:
                editable_repo = repo | ({"compose": compose_selection(repo["compose"])} if "compose" in repo else {})
                summary["editable"], summary["hidden"] = self.edit_fields(editable_repo, REPOSITORY_FIELDS)
            repos.append(summary)

        service = document["service"]
        declared_pool = public.mapping(public.mapping(document.get("docker")).get("network_pool"))
        pool = public.fields(declared_pool, "cidr prefix_length") if declared_pool else None
        observer_settings = document.get("observer", {})
        pending_restart = observer_settings != self.access["observer_settings"]
        result = {
            "revision": revision, "access": {key: value for key, value in self.access_status().items()
                                               if key not in ("observer_settings", "has_token")},
            "service": {key: service[key] if type(service.get(key)) is int else default
                        for key, default in SERVICE.items()},
            "service_inherited": [key for key in SERVICE if key not in service],
            "controller": controller_status(db, tables, revision),
            "repositories": repos,
            "routing": {key: public.scalar(public.mapping(document.get("routing")).get(key)) for key in ROLES},
            "providers": {},
            "runner_image": public.scalar(public.mapping(document.get("runner")).get("image")),
            "network_pool": pool,
            "network_pool_diagnostic": self.pool_status(pool),
            "pending_restart": pending_restart,
            "observer_actions": self.observer_actions(document),
        }
        for name in PROVIDERS:
            provider = public.mapping(public.mapping(document.get("providers")).get(name))
            info = {"enabled": public.scalar(provider.get("enabled")),
                    "requested": public.scalar(provider.get("model")),
                    "observed": observed_model(db, tables, name), "configured": bool(provider)}
            if editable:
                info["editable"], info["hidden"] = self.edit_fields(provider, PROVIDER_FIELDS)
            result["providers"][name] = info
        if editable:
            shown, hidden = self.edit_fields(document.get("runner", {}), ("image",))
            result["runner"] = {"editable": shown, "hidden": hidden}
            result["compose_profiles"] = [profile for profile in compose_profiles(document)
                                          if filtered(profile) == profile and self.safe(profile) == profile]
        return self.safe(filtered(result))

    def pool_status(self, pool):
        records = [record for _, record in Reservations(self.root, {}).records()]
        if not pool and not records:
            return None
        snapshots = [item["capacity"] for item in records if pool and item.get("capacity", {}).get("pool") == pool]
        return {"reserved": sum(len(item.get("subnets", {})) for item in records),
                "available_at_last_diagnostic": min(
                    (item["available"] for item in snapshots), default=None)}

    def invalid_candidate(self, exc):
        field = self.safe(filtered(getattr(exc, "field", "TOML")))
        return config_error(field)

    def validated(self, document):
        try:
            # Startup flags and credentials belong to the running observer; saved
            # action settings are staged until its next explicit restart.
            validate(deepcopy(document), self.path.parent)
        except ConfigError as exc:
            # Validators can include private paths and argument values in their diagnostics.
            raise self.invalid_candidate(exc) from None

    def prepare(self, payload, expected, raw, current):
        if not isinstance(payload, dict) or set(payload) != {"revision", "changes"}:
            raise config_error("changes")
        if expected != payload["revision"]:
            raise ActionError(409, "revision_conflict", "El TOML cambió. Revisa la versión actual.")
        try:
            candidate = candidate_document(current, payload["changes"])
        except ConfigError as exc:
            raise self.invalid_candidate(exc) from None
        self.validated(candidate)
        summary = self.safe(filtered(changes_summary(current, candidate)))
        return candidate, document_bytes(candidate) if summary else raw, summary

    def reject_busy_removals(self, db, current, candidate):
        kept = {repo["slug"].lower() for repo in candidate["repositories"]}
        tables = tables_in(db)
        for repo in current["repositories"]:
            slug = repo["slug"]
            if slug.lower() in kept:
                continue
            activity = repository_activity(db, tables, self.root, slug)
            blockers = {
                "pending_jobs": "trabajos pendientes", "open_linked_pulls": "PR vinculados abiertos",
                "active_leases": "reservas vigentes", "pending_operations": "operaciones en curso",
                "resources_pending": "recursos por recuperar",
            }
            reasons = [description for key, description in blockers.items() if activity[key]]
            if reasons:
                raise ActionError(409, "repository_busy", self.safe(filtered(
                    f"{slug}: quedan {', '.join(reasons)}. Puedes deshabilitarlo y conservar el historial."
                )))

    def preview(self, db, payload):
        current, expected, raw = read_document(self.path)
        candidate, _, summary = self.prepare(payload, expected, raw, current)
        self.reject_busy_removals(db, current, candidate)
        return {"revision": expected, "summary": summary,
                "values": self.safe(filtered(preview_values(current, candidate))),
                "pending_restart": candidate.get("observer", {}) != self.access["observer_settings"],
                "observer_actions": self.observer_actions(candidate)}

    def diagnose(self, payload):
        if not isinstance(payload, dict) or set(payload) != {"slug", "base_branch"}:
            raise config_error("repositories")
        slug, branch = payload["slug"], payload["base_branch"]
        if not isinstance(slug, str) or not slug_is_valid(slug):
            raise config_error("repositories.slug")
        if branch is not None and (not isinstance(branch, str) or len(branch) > 1024):
            raise config_error("repositories.base_branch")
        try:
            meta = queue.api(f"repos/{slug}")
            effective = branch or meta["default_branch"]
            if not isinstance(effective, str) or not effective:
                return {"access": "confirmed", "branch": "unchecked"}
        except (RuntimeError, ValueError, OSError, TypeError, KeyError):
            return {"access": "unconfirmed", "branch": "unchecked"}
        try:
            queue.api(f"repos/{slug}/branches/{quote(effective, safe='')}")
        except (RuntimeError, ValueError, OSError, TypeError, KeyError):
            return {"access": "confirmed", "branch": "unconfirmed",
                    "base_branch": self.safe(filtered(effective))}
        return {"access": "confirmed", "branch": "confirmed", "base_branch": self.safe(filtered(effective))}

    def save(self, db, payload, key, operator, origin):
        if not KEY.fullmatch(key or ""):
            raise config_error("Idempotency-Key")
        # Match the controller's admission and dispatch lock before taking the registry writer lock.
        with lock(self.root / "worker.lock", timeout=4), lock(self.writer_lock, timeout=4):
            return self.store(db, payload, key, self.redact(operator), origin)

    def receipt(self, journal, stage):
        record = json.loads(journal.read_text())
        if record["state"] == "prepared":
            if stage.exists():
                return None
            # A missing staging file is the durable witness of the rename. Its name
            # is private and a prepared transaction never unlinks it.
            sync_directory(self.path.parent)
            record["state"] = "saved"
            write_json(journal, record)
        if record["state"] == "conflicted":
            raise ActionError(409, "revision_conflict", "El TOML cambió durante el guardado.")
        return record

    def store(self, db, payload, key, operator, origin):
        self.journal.mkdir(mode=0o700, exist_ok=True)
        sync_directory(self.path.parent)
        signature = revision_bytes(json.dumps([operator, origin, payload], sort_keys=True).encode())
        identifier = revision_bytes(key.encode())
        journal = self.journal / (identifier + ".json")
        stage = self.path.with_name(f".{self.path.name}.{identifier}.pending")
        if journal.exists():
            prior = json.loads(journal.read_text())
            if prior["signature"] != signature:
                raise ActionError(409, "idempotency_conflict", "La clave ya corresponde a otro envío.")
            saved = self.receipt(journal, stage)
            if saved:
                return saved["receipt"]
        current, expected, raw = read_document(self.path)
        candidate, updated, summary = self.prepare(payload, expected, raw, current)
        self.reject_busy_removals(db, current, candidate)
        receipt = {"status": "saved", "operator": operator, "origin": origin, "at": timestamp(),
                   "previous_revision": expected, "revision": revision_bytes(updated), "summary": summary,
                   "pending_restart": candidate.get("observer", {}) != self.access["observer_settings"],
                   "application": "pending" if summary else "unchanged"}
        record = {"signature": signature, "state": "saved", "receipt": receipt}
        if summary:
            metadata = self.path.lstat()
            private_mode = stat.S_IMODE(metadata.st_mode) & 0o700
            write_private(stage, updated, mode=private_mode)
            write_private(self.backup, raw)
            write_json(journal, record | {"state": "prepared"})
            if revision_bytes(self.path.read_bytes()) != expected:
                record["state"] = "conflicted"
                write_json(journal, record)
                stage.unlink(missing_ok=True)
                raise ActionError(409, "revision_conflict", "El TOML cambió durante el guardado.")
            os.replace(stage, self.path)
            sync_directory(self.path.parent)
        write_json(journal, record)
        return receipt
