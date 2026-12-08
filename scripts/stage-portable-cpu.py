"""Stage a local Windows CPU package from the pinned ROI-off preparation output."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


SOURCE_PROFILE = "ed09d07a9d3675d1c8236629ceabf294a51665a806a70a4482255bdcce684449"
TOOLS = ("colmap", "InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "TextureMesh")
ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def collect(executable, directories, destination, files):
    pending = [executable]
    while pending:
        source = pending.pop()
        target = destination / source.name
        if target.exists():
            if digest(target) != digest(source):
                raise ValueError(f"Different libraries with the same name: {source.name}")
            continue
        shutil.copy2(source, target)
        files[f"{destination.name}/{target.name}"] = digest(target)
        result = subprocess.run(["dumpbin", "/nologo", "/dependents", "/exports", str(source)],
                                check=True, capture_output=True, text=True, errors="replace")
        imports = re.findall(r"^\s*([\w.+-]+\.dll)\s*$", result.stdout, re.I | re.M)
        # Conda BLAS shims forward their exports directly to OpenBLAS; these do
        # not appear in the import table of the shim.
        forwards = re.findall(r"\(forwarded to ([\w+-]+)(?:\.dll)?\.", result.stdout, re.I)
        for name in sorted(set(imports + [stem + ".dll" for stem in forwards])):
            local = next((d / name for d in directories if (d / name).is_file()), None)
            if local:
                pending.append(local)
            elif not (name.lower().startswith(("api-ms-", "ext-ms-")) or
                      (Path(os.environ["SystemRoot"]) / "System32" / name).is_file()):
                raise ValueError(f"Missing dependency {name} for {source.name}")


def include_notices(package, files):
    notices = package / "notices"
    notices.mkdir()
    for source in (ROOT / "dependencies/notices/COLMAP-COPYING.txt", ROOT / ".local/openmvs/src/LICENSE",
                   ROOT / ".local/openmvs/src/COPYRIGHT.md"):
        shutil.copy2(source, notices / source.name)
    shutil.copytree(ROOT / "patches", notices / "build-patches")
    for name in ("colmap", "openmvs-prepare", "openmvs-build", "openmvs-stage"):
        shutil.copy2(ROOT / "scripts" / (name + ".ps1"), notices)
    shutil.copy2(ROOT / "dependencies/colmap-packages.json", notices)
    shutil.copytree(ROOT / "dependencies/openmvs", notices / "openmvs")
    inventory = []
    binary_hashes = set(files.values())
    for env in (ROOT / ".local/colmap/cpu-deps", ROOT / ".local/openmvs/deps"):
        for meta in (env / "conda-meta").glob("*.json"):
            record = json.loads(meta.read_bytes())
            matched = [p["_path"] for p in record.get("paths_data", {}).get("paths", [])
                       if p.get("sha256") in binary_hashes]
            if not matched:
                continue
            inventory.append({k: record.get(k) for k in ("name", "version", "build", "sha256", "url", "license")} |
                             {"matched_files": matched})
            upstream = Path(record["link"]["source"]) / "info/licenses"
            if upstream.is_dir():
                shutil.copytree(upstream, notices / "conda" / meta.stem, dirs_exist_ok=True)
    (notices / "package-inventory.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")


def stage(profile_path, package, redist):
    if digest(profile_path) != SOURCE_PROFILE:
        raise ValueError("Expected the pinned CPU ROI-off v1 preparation output")
    profile = json.loads(profile_path.read_bytes())
    files = {}
    checks = {}
    package.mkdir(parents=True, exist_ok=False)
    for key in TOOLS:
        entry = profile["tools"][key]
        source = Path(entry["path"]).resolve(strict=True)
        if digest(source) != entry["sha256"]:
            raise ValueError(f"Original binary changed: {key}")
        target = package / ("colmap" if key == "colmap" else "openmvs")
        target.mkdir(exist_ok=True)
        directories = [source.parent, *map(Path, entry["runtime_dirs"]), redist, *redist.parent.glob("*.OpenMP")]
        collect(source, directories, target, files)
        entry.update(path=f"{target.name}/{source.name}", runtime_dirs=[target.name])
        env = dict(os.environ, PATH=str(Path(os.environ["SystemRoot"]) / "System32"))
        with tempfile.TemporaryDirectory() as work:
            probe = subprocess.run([str((target / source.name).resolve()), "--help"], cwd=work,
                                   env=env, capture_output=True, timeout=30)
            output = probe.stdout + probe.stderr
            for log in Path(work).glob("*.log"):
                output += log.read_bytes()
        signature = b"COLMAP" if key == "colmap" else b"OpenMVS"
        if probe.returncode not in (0, 1) or signature.lower() not in output.lower() or len(output) < 250:
            raise ValueError(f"Packaged {key} failed its standalone startup check ({probe.returncode})")
        checks[key] = {"argument": "--help", "exit_code": probe.returncode, "help_bytes": len(output)}
    del profile["probe_dir"]
    include_notices(package, files)
    profile["tools"]["blender"]["path"] = ""
    manifest = {"schema_version": 1, "source_profile_sha256": SOURCE_PROFILE,
                "files": files, "profile": profile, "standalone_startup": checks}
    (package / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("profile", "package", "redist"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    stage(args.profile, args.package, args.redist)
