#!/usr/bin/env python3
"""Build or verify a prepared ub-mode installation using only local inputs."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import venv


HERE = Path(__file__).resolve().parent
LOCK = HERE / "toolchain.json"
BUILD_REQUIREMENTS = ["setuptools==84.2.1", "wheel==0.48.0"]


def probe(prefix):
    manifest = json.loads((prefix / "toolchain.json").read_bytes())
    request = {
        "version": 1, "run": "image-preparation", "mode": "preflight", "scope": {},
        "tools": {name: tool["commit"] for name, tool in manifest["tools"].items()},
        "test_command": ["python3"], "timeout_seconds": 30,
    }
    result = subprocess.run(
        [str(prefix / "ub-mode-check")], input=json.dumps(request),
        text=True, capture_output=True, check=True, timeout=35,
    )
    report = json.loads(result.stdout)
    if report.get("available") is not True:
        raise SystemExit(report.get("error", "Herramientas no disponibles"))
    print(json.dumps(report["toolchain"], sort_keys=True))


def prepare(prefix, git_sources, wheelhouse, parser_cache):
    lock = json.loads(LOCK.read_bytes())
    with tempfile.TemporaryDirectory(prefix="masf-ub-prepare-") as directory:
        root = Path(directory)
        install = root / "installation"
        install.mkdir()
        sources = install / "upstream"
        sources.mkdir()
        for name, tool in lock["tools"].items():
            source = sources / name
            source.mkdir()
            archive = root / (name + ".tar")
            with archive.open("wb") as output:
                subprocess.run(
                    ["git", "-C", str(git_sources / name), "archive", "--format=tar", tool["commit"]],
                    env=os.environ | {"GIT_NO_LAZY_FETCH": "1"}, stdout=output, check=True,
                )
            with tarfile.open(archive) as contents:
                contents.extractall(source, filter="data")
        for name in lock["parser_files"]:
            target = install / lock["parser_cache"] / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(parser_cache / name, target)

        # Install the venv at its permanent path so generated executable paths stay valid.
        prefix.mkdir(mode=0o755)
        try:
            shutil.copytree(install, prefix, dirs_exist_ok=True)
            venv.create(prefix / "venv", with_pip=True)
            interpreter = prefix / "venv/bin/python3"
            pip = [str(interpreter), "-I", "-m", "pip", "--isolated", "install",
                   "--no-index", "--disable-pip-version-check", "--find-links", str(wheelhouse),
                   "--no-deps", "--no-build-isolation"]
            runtime = [f"{name}=={version}" for name, version in lock["dependencies"].items()]
            subprocess.run(pip + ["--only-binary=:all:", *BUILD_REQUIREMENTS, *runtime], check=True)
            subprocess.run(pip + [str(prefix / "upstream" / name) for name in lock["tools"]], check=True)
            subprocess.run([str(interpreter), "-I", "-m", "pip", "--isolated", "check"], check=True)
            adapter = prefix / "ub-mode-check"
            source = (HERE / "ub-mode-check").read_text()
            adapter.write_text(f"#!{interpreter} -I\n" + source.split("\n", 1)[1])
            adapter.chmod(0o755)
            shutil.copyfile(LOCK, prefix / LOCK.name)
            probe(prefix)
        except BaseException:
            shutil.rmtree(prefix)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--git-sources", type=Path)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--parser-cache", type=Path)
    args = parser.parse_args()
    prefix = args.prefix.resolve()
    if args.verify:
        probe(prefix)
    elif not all((args.git_sources, args.wheelhouse, args.parser_cache)):
        parser.error("Se requieren --git-sources, --wheelhouse y --parser-cache")
    elif prefix.exists():
        parser.error(f"El destino debe ser nuevo: {prefix}")
    else:
        prepare(prefix, args.git_sources.resolve(), args.wheelhouse.resolve(), args.parser_cache.resolve())


if __name__ == "__main__":
    main()
