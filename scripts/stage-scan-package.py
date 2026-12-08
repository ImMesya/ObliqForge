"""Stage an immutable scan backend next to a local worker build."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage(build):
    source = build / "processing"
    files = {p.name: digest(p) for p in sorted(source.iterdir()) if p.suffix in {".py", ".json"}}
    identifier = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    packages = build / "scan-packages"
    packages.mkdir(exist_ok=True)
    destination = packages / identifier
    if not destination.exists():
        with tempfile.TemporaryDirectory(dir=packages) as tmp:
            pending = Path(tmp) / "package"
            pending.mkdir()
            for name in files:
                shutil.copyfile(source / name, pending / name)
            try:
                pending.rename(destination)
            except FileExistsError:
                if not destination.is_dir():
                    raise
    if any(digest(destination / name) != expected for name, expected in files.items()):
        raise ValueError("Scan package content differs from its receipt")
    receipt = {"package": identifier, "files": files, "uv_overlap_repair": "scan-split-overlap-v1"}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=build, delete=False) as f:
        json.dump(receipt, f)
    os.replace(f.name, build / "scan-package.json")


if __name__ == "__main__":
    stage(Path(sys.argv[1]).resolve(strict=True))
