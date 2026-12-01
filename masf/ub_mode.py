"""Controller-owned ub-mode bundle and build declaration contract."""

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

RESOURCE = Path(__file__).with_name("ub_mode")
ORIGIN = "https://github.com/unclebob/ub-mode"
COMMIT = "3da62bf3fcfd2034de41f30d920d2739e566171f"
ADAPTATION_VERSION = 2
ADAPTATION_SHA256 = "0c9f44006cd4127331dfbf1bd7be2fd3bca3ba222e24fc55ad41c5394941d5c4"
FILES = ("SKILL.md", "README.md", "LICENSE")
LEGACY_ADAPTATION = {
    "version": 1, "sha256": "c42740cc659fff4558902b51a3e31d4e9ed11db6ea229af5d4ea03880da155e3",
}
LEGACY_TOOLS = {
    "crapper": "fdd0c01387e4211c74b23c2cdd11c06d90883838",
    "dryer": "ad371d460854b937039410d2c3889a4da94a753a",
    "mutator": "264dc965fa79b60942018143e7e323b517635a69",
}
DECLARATION = (
    'Añade al JSON v1 el campo "ub_mode": {"activated":true,"actions":'
    '[{"action":"...","reason":"...","references":["..."]}],"tdd":'
    '{"status":"observed","expected_failure":"...","passing_test":"..."}}. '
    'Si TDD no es viable usa tdd={"status":"limited","reason":"...","verification":"..."}. '
    'Si no corresponde usa tdd={"status":"not_applicable","reason":"..."}. '
    'Registra de una a doce acciones y hasta cuatro referencias por acción.'
)


class PolicyUnavailable(RuntimeError):
    """The operator can restore the required bundle and resume the same job."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def git_id(kind, data):
    header = f"{kind} {len(data)}\0".encode()
    return hashlib.sha1(header + data, usedforsecurity=False).digest()


def verify_source(proof, upstream):
    commit = base64.b64decode(proof["commit"], validate=True)
    tree = base64.b64decode(proof["tree"], validate=True)
    if (git_id("commit", commit).hex() != COMMIT
            or commit.split(b"\n", 1)[0] != b"tree " + git_id("tree", tree).hex().encode()):
        raise ValueError("los objetos Git no corresponden a la revisión fijada")
    entries = {}
    while tree:
        descriptor, tree = tree.split(b"\0", 1)
        mode, name = descriptor.split(b" ", 1)
        if mode in (b"100644", b"100755"):
            entries[name] = tree[:20]
        tree = tree[20:]
    for name, contents in upstream.items():
        if entries.get(name.encode()) != git_id("blob", contents):
            raise ValueError(f"{name} no corresponde a la revisión fijada")


@dataclass(frozen=True)
class Bundle:
    identity: dict
    instructions: str


def load(expected=None):
    try:
        manifest = json.loads((RESOURCE / "manifest.json").read_bytes())
        if manifest["origin"] != ORIGIN or manifest["commit"] != COMMIT:
            raise ValueError("origen o revisión inesperados")
        upstream = {name: (RESOURCE / name).read_bytes() for name in FILES}
        hashes = {name: sha256(data) for name, data in upstream.items()}
        if hashes != manifest["sha256"]:
            raise ValueError("SHA-256 del original incorrecto")
        verify_source(manifest["source_proof"], upstream)
        adaptation = (RESOURCE / "adaptation.md").read_bytes()
        identity = {
            "origin": ORIGIN, "commit": COMMIT, "sha256": hashes["SKILL.md"],
            "resources": hashes,
            "adaptation": {"version": ADAPTATION_VERSION, "sha256": sha256(adaptation)},
        }
        if (identity["adaptation"] != manifest["adaptation"]
                or identity["adaptation"]["sha256"] != ADAPTATION_SHA256):
            raise ValueError("versión o SHA-256 de la adaptación incorrectos")
        legacy = identity | {"adaptation": LEGACY_ADAPTATION, "tools": LEGACY_TOOLS}
        if expected is not None and expected not in (identity, legacy):
            raise ValueError("la instalación contiene otra versión")
        return Bundle(identity, (
            adaptation.decode("utf-8") + "\n\n# Texto upstream completo\n\n"
            + upstream["SKILL.md"].decode("utf-8")
        ))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        required = json.dumps(expected, ensure_ascii=False, sort_keys=True) if expected else f"{ORIGIN}@{COMMIT}"
        raise PolicyUnavailable(
            f"Recursos ub-mode no disponibles o inválidos ({exc}). "
            f"Restaura el paquete fijado {required} y usa resume"
        ) from exc


def short_text(value):
    return isinstance(value, str) and 0 < len(value) <= 500 and bool(value.strip())


def declaration(value):
    if not isinstance(value, dict) or set(value) != {"activated", "actions", "tdd"} or value["activated"] is not True:
        raise ValueError("ub_mode: falta la declaración de activación")
    actions = value["actions"]
    if not isinstance(actions, list) or not 1 <= len(actions) <= 12:
        raise ValueError("ub_mode: cantidad inválida de acciones")
    for item in actions:
        if (not isinstance(item, dict) or set(item) != {"action", "reason", "references"}
                or not all(short_text(item[key]) for key in ("action", "reason"))
                or not isinstance(item["references"], list) or len(item["references"]) > 4
                or not all(short_text(ref) for ref in item["references"])):
            raise ValueError("ub_mode: acción inválida")
    tdd = value["tdd"]
    status = tdd.get("status") if isinstance(tdd, dict) else None
    fields = {
        "observed": {"expected_failure", "passing_test"},
        "limited": {"reason", "verification"},
        "not_applicable": {"reason"},
    }
    if (not isinstance(status, str) or status not in fields or set(tdd) != fields[status] | {"status"}
            or not all(short_text(tdd[key]) for key in fields[status])):
        raise ValueError("ub_mode: registro TDD inválido")
    return value


def confirmed_attempt(evidence, identity):
    if (not isinstance(evidence, dict) or evidence.get("identity") != identity
            or not isinstance(evidence.get("delivery"), dict)
            or evidence["delivery"].get("status") != "transport_completed"):
        return False
    try:
        declaration(evidence.get("declaration"))
    except ValueError:
        return False
    return True
