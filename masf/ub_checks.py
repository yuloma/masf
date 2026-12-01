"""Controller protocol for prepared quality tools in an approved check environment."""

import fnmatch
import json
import math
import re
import uuid
from pathlib import PurePosixPath

from .system import CommandOutputLimit, CommandTimeout, ProcessError, clean
from .ub_mode import TOOLS

DEFAULT_SUFFIXES = [".py"]
OUTPUT_LIMIT = 1_000_000
NON_CODE = {".md", ".rst", ".txt", ".toml", ".json", ".yaml", ".yml", ".ini", ".cfg",
            ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pdf"}
NON_CODE_NAMES = {"README", "LICENSE", "COPYING", "NOTICE", "CHANGELOG", "AUTHORS",
                  ".gitignore", ".dockerignore", ".gitattributes", ".editorconfig"}


HUNK = re.compile(r"^@@ -[0-9,]+ \+([0-9]+)(?:,([0-9]+))? @@", re.MULTILINE)


def line_ranges(git, base, candidate, change):
    path = change["path"]
    if change["status"] == "A":
        return [[1, None]]
    original = change.get("previous_path", path)
    patch = git("diff", "--no-ext-diff", "--no-textconv", "--unified=0",
                f"{base}:{original}", f"{candidate}:{path}")
    ranges = []
    for start, count in HUNK.findall(patch):
        start, count = max(1, int(start)), max(1, int(count or 1))
        # Anchor deletions to the preceding surviving line, or line 1 at the start.
        ranges.append([start, start + count - 1])
    if not ranges and patch and not change["status"].startswith("T"):
        raise ValueError(f"No se pudo determinar el ámbito textual de {path}")
    return ranges


def overlaps(ranges, start, end):
    return any(end >= first and (last is None or start <= last) for first, last in ranges)


def location(start, end=None):
    return type(start) is int and start > 0 and (end is None or type(end) is int and end >= start)


def empty_scope(sha=None):
    return {"base": sha, "input_sha": sha, "candidate": sha, "changes": [],
            "changed": [], "ranges": {}, "comparison": [], "blobs": {},
            "ignored": {}, "unsupported": [], "invalid_entries": []}


def scope(git, base, input_sha, candidate, policy):
    fields = git("diff", "--no-ext-diff", "--name-status", "--find-renames", "-z", base, candidate).split("\0")
    entries = iter(fields[:-1])
    changes = []
    for status in entries:
        first = next(entries)
        second = next(entries) if status.startswith(("R", "C")) else None
        changes.append({"status": status, "path": second or first,
                        **({"previous_path": first} if second else {})})
    tracked = {}
    for entry in git("ls-tree", "-r", "-z", candidate).split("\0"):
        if entry:
            info, path = entry.split("\t", 1)
            mode, _, blob = info.split()
            tracked[path] = (mode, blob)
    suffixes = policy.get("suffixes", DEFAULT_SUFFIXES)
    excludes = policy.get("exclude", {})
    changed, ignored, unsupported, invalid_entries = {}, {}, [], []
    for change in changes:
        path = change["path"]
        suffix = PurePosixPath(path).suffix.lower()
        reason = next((why for pattern, why in excludes.items() if fnmatch.fnmatchcase(path, pattern)), None)
        if reason:
            ignored[path] = {"status": "excluded", "reason": reason}
        elif change["status"] == "D":
            ignored[path] = {"status": "removed", "reason": "Sin contenido en el SHA candidato"}
        elif suffix in suffixes and tracked[path][0] in {"100644", "100755"}:
            original = change.get("previous_path", path)
            old_mode = (git("ls-tree", "-z", base, "--", ":(literal)" + original)
                        .split(" ", 1)[0])
            previously_applicable = (
                old_mode in {"100644", "100755"}
                and PurePosixPath(original).suffix.lower() in suffixes
                and not any(fnmatch.fnmatchcase(original, pattern) for pattern in excludes)
            )
            ranges = line_ranges(git, base, candidate, change) if previously_applicable else [[1, None]]
            if ranges:
                changed[path] = ranges
            else:
                ignored[path] = {"status": "not_applicable", "reason": "Contenido idéntico en base y candidato"}
        elif tracked[path][0] not in {"100644", "100755"}:
            invalid_entries.append(path)
        elif suffix not in NON_CODE and PurePosixPath(path).name not in NON_CODE_NAMES:
            unsupported.append(path)
        else:
            ignored[path] = {"status": "not_applicable", "reason": "Fuera de las extensiones de código configuradas y conocidas"}
    comparison = [
        path for path, (mode, _) in tracked.items()
        if mode in {"100644", "100755"} and PurePosixPath(path).suffix.lower() in suffixes
        and not any(fnmatch.fnmatchcase(path, pattern) for pattern in excludes)
    ]
    return {"base": base, "input_sha": input_sha, "candidate": candidate, "changes": changes,
            "changed": sorted(changed), "ranges": changed, "comparison": sorted(comparison),
            "blobs": {path: tracked[path][1] for path in comparison},
            "ignored": ignored, "unsupported": sorted(unsupported), "invalid_entries": sorted(invalid_entries)}


def number(value, minimum, maximum=None):
    return (type(value) in (int, float) and (type(value) is int or math.isfinite(value))
            and value >= minimum and (maximum is None or value <= maximum))


def findings(report, request, equivalent):
    selected = set(request["scope"]["changed"])
    comparison = set(request["scope"]["comparison"])
    ranges = request["scope"]["ranges"]
    if report["baseline"] != "passed":
        raise ValueError("baseline del control sin pruebas correctas")
    result, debt, waived = [], [], []
    for key in TOOLS:
        if not isinstance(report[key], dict):
            raise ValueError(f"informe {key} inválido")
    crap = report["crapper"]
    coverage = crap["coverage"]
    metrics = crap["metrics"]
    if (not isinstance(coverage, dict) or set(coverage) != selected
            or not all(number(value, 0, 1) for value in coverage.values())
            or not isinstance(metrics, list) or not metrics):
        raise ValueError("crapper: faltan métricas o cobertura válida")
    measured = set()
    for metric in metrics:
        path, score, site = metric["path"], metric["score"], metric["site"]
        start, end = metric["start"], metric["end"]
        if (path not in selected or not number(score, 0) or not isinstance(site, str) or not site
                or not location(start, end) or end is None):
            raise ValueError("crapper: métrica inválida")
        measured.add(path)
        if score >= 10:
            target = result if overlaps(ranges[path], start, end) else debt
            target.append({"tool": "crapper", "path": path, "site": site, "score": score,
                           "start": start, "end": end})
    if measured != selected:
        raise ValueError("crapper: ámbito incompleto")
    dryer = report["dryer"]
    if (not isinstance(dryer["scanned"], list) or set(dryer["scanned"]) != comparison
            or not isinstance(dryer["duplicates"], list)):
        raise ValueError("dryer: comparación incompleta")
    for match in dryer["duplicates"]:
        left, right, score = match["left"], match["right"], match["similarity"]
        spans = match["left_lines"], match["right_lines"]
        if (left not in comparison or right not in comparison or not number(score, 0, 1)
                or any(not isinstance(span, list) or len(span) != 2 or span[1] is None
                       or not location(*span) for span in spans)):
            raise ValueError("dryer: duplicación inválida")
        if score >= 0.8:
            affected = any(overlaps(ranges.get(path, []), *span)
                           for path, span in zip((left, right), spans))
            target = result if affected else debt
            target.append({"tool": "dryer", "left": left, "right": right, "similarity": score,
                           "left_lines": spans[0], "right_lines": spans[1]})
    mutation = report["mutator"]
    if (mutation["baseline"] != "passed" or not isinstance(mutation["sites"], list)
            or not 0 < len(mutation["sites"]) <= request["max_mutation_sites"]):
        raise ValueError("mutator: baseline inválido o sitios fuera del presupuesto")
    measured = set()
    sites = set()
    for item in mutation["sites"]:
        path, site, status = item["path"], item["site"], item["status"]
        line = item["line"]
        if (path not in selected or not isinstance(site, str) or not site
                or not location(line) or not overlaps(ranges[path], line, line)
                or status not in ("killed", "survived", "uncovered") or (path, site) in sites):
            raise ValueError("mutator: sitio inválido")
        sites.add((path, site))
        measured.add(path)
        if status != "killed":
            entry = {"tool": "mutator", "path": path, "site": site, "status": status, "line": line}
            reason = equivalent.get(f"{path}:{site}") if status == "survived" else None
            if reason:
                waived.append(entry | {"reason": reason})
            else:
                result.append(entry)
    if measured != selected:
        raise ValueError("mutator: ámbito incompleto")
    return {"status": "findings" if result else "passed", "findings": result,
            "prior_debt": debt, "equivalent": waived}


def bound_report(output, request):
    if len(output.encode("utf-8")) > OUTPUT_LIMIT:
        raise ValueError("informe demasiado grande")
    report = json.loads(output)
    if (not isinstance(report, dict) or type(report.get("version")) is not int
            or any(report.get(field) != request[field] for field in ("version", "run", "scope", "tools"))):
        raise ValueError("informe obsoleto o contrato incompatible")
    return report


def run(policy, selection, execute, remaining, *, preflight=False):
    result = {"scope": selection, "unsupported_paths": selection["unsupported"]}
    if not preflight and selection.get("invalid_entries"):
        return result | {"status": "technical_error", "reason": "Entradas Git no analizables: "
                         + ", ".join(selection["invalid_entries"])}
    if not preflight and not selection["changed"]:
        return result | {"status": "not_applicable", "reason": "Sin código aplicable en el candidato"}
    result["tools"] = TOOLS
    argv = policy.get("command")
    if not argv:
        return result | {"status": "technical_error", "reason": "Falta repositories.ub_mode.command"}
    budget = policy.get("timeout_seconds", 120)
    request = {
        "version": 1, "run": uuid.uuid4().hex,
        "mode": "preflight" if preflight else "check", "scope": selection, "tools": TOOLS,
        "test_command": policy["test_command"], "processes": policy.get("processes", 64),
        "timeout_seconds": budget, "crap_limit": 10, "duplicate_threshold": 0.8,
        "max_mutation_sites": policy.get("max_mutation_sites", 500),
    }
    if (len(selection["changed"]) > policy.get("max_changed_paths", 50)
            or len(selection["comparison"]) > policy.get("max_comparison_paths", 2000)):
        return result | {"status": "technical_error", "reason": "Ámbito superior al presupuesto aprobado"}
    try:
        output = execute(argv, stdin=json.dumps(request), timeout=min(remaining(), budget))
        report = bound_report(output, request)
        result.update(report=report, exit_code=0)
        if preflight:
            if report.get("available") is False:
                reason = report.get("error")
                return result | {"status": "missing_tool", "reason": (
                    clean(reason)[:1000] if isinstance(reason, str) and reason else "Herramientas no disponibles"
                )}
            if report.get("available") is not True:
                raise ValueError("herramientas no disponibles")
            return result | {"status": "available"}
        observed = findings(report, request, policy.get("equivalent", {}))
        return result | observed
    except CommandTimeout as exc:
        return result | {"status": "timeout", "reason": str(exc)}
    except ProcessError as exc:
        kind = {124: "timeout", 126: "missing_tool", 127: "missing_tool"}.get(exc.returncode, "technical_error")
        if exc.stdout:
            try:
                result["report"] = bound_report(exc.stdout, request)
            except ValueError:
                pass
        if exc.returncode == 3 and "report" in result:
            kind = "unsupported"
        diagnostic = result.get("report", {}).get("error")
        reason = diagnostic if isinstance(diagnostic, str) and diagnostic else str(exc)
        return result | {"status": kind, "reason": clean(reason)[:1000], "exit_code": exc.returncode}
    except OSError as exc:
        return result | {"status": "missing_tool", "reason": clean(str(exc))[:1000]}
    except (CommandOutputLimit, KeyError, TypeError, ValueError) as exc:
        return result | {"status": "technical_error", "reason": clean(str(exc))[:1000]}
