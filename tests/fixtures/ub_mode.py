"""Synthetic data for the controller and CLI adapters. This is not upstream."""

import base64
import hashlib
import json

from masf import ub_mode


DECLARATION = {
    "activated": True,
    "actions": [{"action": "Edit the greeting", "reason": "Implement AC1", "references": ["AC1"]}],
    "tdd": {"status": "limited", "reason": "Fake agent", "verification": "Configured checks"},
}


UPSTREAM = {"SKILL.md": b"# Full synthetic upstream text\nLast upstream line\n",
                "README.md": b"Synthetic fixture\n", "LICENSE": b"Synthetic fixture\n"}
TREE = b"".join(b"100644 " + name.encode() + b"\0" + ub_mode.git_id("blob", contents)
                for name, contents in sorted(UPSTREAM.items()))
COMMIT = b"tree " + ub_mode.git_id("tree", TREE).hex().encode() + b"\n\nTest bundle\n"
TEST_COMMIT = ub_mode.git_id("commit", COMMIT).hex()


def write_bundle(folder):
    folder.mkdir()
    adaptation = (ub_mode.RESOURCE / "adaptation.md").read_bytes()
    (folder / "adaptation.md").write_bytes(adaptation)
    for name, contents in UPSTREAM.items():
        (folder / name).write_bytes(contents)
    manifest = {
        "origin": ub_mode.ORIGIN, "commit": TEST_COMMIT,
        "source_proof": {key: base64.b64encode(value).decode()
                         for key, value in (("commit", COMMIT), ("tree", TREE))},
        "sha256": {name: hashlib.sha256(value).hexdigest() for name, value in UPSTREAM.items()},
        "adaptation": {"version": ub_mode.ADAPTATION_VERSION,
                       "sha256": hashlib.sha256(adaptation).hexdigest()},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


def observe_delivery(job, callback):
    if callback:
        callback({"event": "ub_mode_delivery", "status": "transport_completed",
                  "transport": "stdin"})
