"""Package ub-mode from an already available local Git object database."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from masf.ub_mode import ADAPTATION_SHA256, ADAPTATION_VERSION, COMMIT, FILES, ORIGIN, RESOURCE, verify_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    if not args.checkout.is_dir():
        parser.error("se requiere un repositorio Git local existente")
    git = ["git", "--no-replace-objects", "-C", str(args.checkout)]
    env = os.environ | {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
                        "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}

    def read(kind, obj):
        return subprocess.check_output([*git, "cat-file", kind, obj], env=env, stderr=subprocess.PIPE)

    try:
        upstream = {name: read("blob", f"{COMMIT}:{name}") for name in FILES}
        source_proof = {
            kind: base64.b64encode(read(kind, obj)).decode()
            for kind, obj in (("commit", COMMIT), ("tree", COMMIT + "^{tree}"))
        }
        verify_source(source_proof, upstream)
        upstream["SKILL.md"].decode("utf-8")
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        parser.error(f"recursos locales inválidos o incompletos para {ORIGIN}@{COMMIT} ({exc})")
    if hashlib.sha256((RESOURCE / "adaptation.md").read_bytes()).hexdigest() != ADAPTATION_SHA256:
        parser.error("actualiza la identidad fijada de la adaptación antes de empaquetar")
    for name, contents in upstream.items():
        (RESOURCE / name).write_bytes(contents)
    manifest = {
        "origin": ORIGIN,
        "commit": COMMIT,
        "source_proof": source_proof,
        "sha256": {name: hashlib.sha256(contents).hexdigest() for name, contents in upstream.items()},
        "adaptation": {
            "version": ADAPTATION_VERSION,
            "sha256": ADAPTATION_SHA256,
        },
    }
    (RESOURCE / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
