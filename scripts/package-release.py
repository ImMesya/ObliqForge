"""Stage and archive the built application and the locked Qt runtime."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import tarfile
import zipfile
from importlib import import_module


ROOT = Path(__file__).resolve().parents[1]
STAGE_SCAN = import_module("stage-scan-package").stage


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_tree(source, target, *, libraries_only=False):
    if not source.is_dir():
        raise ValueError(f"Runtime directory is missing: {source}")
    ignore = None
    if libraries_only:
        def ignore(folder, names):
            return [name for name in names if (Path(folder) / name).is_file()
                    and not (name.endswith(".dll") or ".so" in name)]
    shutil.copytree(source, target, ignore=ignore, symlinks=True)


def stage_qt_notices(licenses, archives):
    lock = json.loads((ROOT / "dependencies/qt-1b.lock.json").read_text(encoding="utf-8"))
    for module in lock["modules"]:
        name = module["name"]
        source = archives / f"{name}-{lock['version']}.tar.xz"
        if digest(source) != module["sha256"]:
            raise ValueError(f"Qt source archive checksum mismatch: {source.name}")
        prefix = f"{name}-everywhere-src-{lock['version']}/"
        with tarfile.open(source, "r:xz") as bundle:
            files = {member.name: member for member in bundle if member.isfile() and member.name.startswith(prefix)}
            notices = {path for path in files if path.startswith(prefix + "LICENSES/")}
            if not notices:
                raise ValueError(f"Qt module license texts missing: {name}")
            for path, member in files.items():
                if PurePosixPath(path).name != "qt_attribution.json":
                    continue
                notices.add(path)
                # Some upstream notices contain literal control characters inside JSON strings.
                records = json.loads(bundle.extractfile(member).read().decode("utf-8-sig"), strict=False)
                for record in records if isinstance(records, list) else [records]:
                    for field in ("LicenseFile", "LicenseFiles", "CopyrightFile"):
                        references = record.get(field) or []
                        for reference in [references] if isinstance(references, str) else references:
                            notice = posixpath.normpath(posixpath.join(posixpath.dirname(path), reference))
                            if notice not in files:
                                raise ValueError(f"Missing {field} in Qt attribution: {notice}")
                            notices.add(notice)
            for path, member in files.items():
                if path in notices:
                    destination = licenses / name / path.removeprefix(prefix)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.extractfile(member) as stream, destination.open("xb") as out:
                        shutil.copyfileobj(stream, out)


def write_inventory(stage):
    files = []
    for file in sorted(stage.rglob("*")):
        path = file.relative_to(stage).as_posix()
        if file.is_symlink():
            target = file.readlink()
            if target.is_absolute() or not file.resolve(strict=True).is_relative_to(stage.resolve()):
                raise ValueError(f"Runtime link escapes package: {path}")
            files.append({"path": path, "link_target": target.as_posix()})
        elif file.is_file():
            files.append({"path": path, "bytes": file.stat().st_size, "sha256": digest(file)})
    (stage / "FILE-INVENTORY.json").write_text(json.dumps(files, indent=2) + "\n", encoding="utf-8")


def package(stage, qt, sdk, output, platform, version, redist, local_cpu_profile=None, qt_archives=None):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version):
        raise ValueError("Expected a stable release version in MAJOR.MINOR.PATCH format")
    declared = re.search(r"(?m)^project\(ObliqForge VERSION ([0-9.]+) ", (ROOT / "CMakeLists.txt").read_text(encoding="utf-8"))
    if not declared or declared[1] != version:
        raise ValueError("Archive and application versions must match")

    windows = platform == "windows-x64"
    exe_suffix = ".exe" if windows else ""
    name = f"ObliqForge-{version}-{platform}"
    archive = output / (name + (".zip" if windows else ".tar.gz"))
    if archive.exists():
        raise FileExistsError(archive)
    for binary in ("obliqforge", "obliqforge-worker", "obliqforge-cli", "obliqforge-reconstruct"):
        if not (stage / (binary + exe_suffix)).is_file():
            raise ValueError(f"Missing installed executable: {binary}")
    if windows:
        for dll in sorted((qt / "bin").glob("Qt6*.dll")):
            shutil.copy2(dll, stage / dll.name)
        required = (stage / "Qt6Core.dll", qt / "plugins/platforms/qwindows.dll", qt / "plugins/tls/qschannelbackend.dll")
    else:
        library = stage / "lib"
        library.mkdir()
        for path in sorted((qt / "lib").glob("libQt6*.so*")):
            shutil.copy2(path, library / path.name, follow_symlinks=False)
        required = (library / "libQt6Core.so.6", qt / "plugins/platforms/libqxcb.so", qt / "plugins/tls/libqopensslbackend.so")
    if not all(path.is_file() for path in required):
        raise ValueError(f"Qt platform or TLS runtime is incomplete: {[str(path) for path in required if not path.is_file()]}")

    copy_tree(qt / "plugins", stage / "plugins", libraries_only=True)
    copy_tree(qt / "qml", stage / "qml")
    (stage / "qt.conf").write_text("[Paths]\nPrefix=.\nPlugins=plugins\nQmlImports=qml\n", encoding="ascii")
    stage_qt_notices(stage / "licenses" / "qt", qt_archives or sdk / "downloads")
    STAGE_SCAN(stage)
    if local_cpu_profile:
        if not windows:
            raise ValueError("The local CPU preparation output requires Windows")
        if not redist or not (redist / "vcruntime140.dll").is_file():
            raise ValueError("The local CPU preparation output requires the MSVC x64 CRT directory")
        import_module("stage-portable-cpu").stage(local_cpu_profile, stage / "native-cpu", redist)

    write_inventory(stage)

    output.mkdir(parents=True, exist_ok=True)
    temporary = archive.with_name(archive.name + ".part")
    if windows:
        with zipfile.ZipFile(temporary, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for entry in sorted(stage.rglob("*")):
                if entry.is_file():
                    bundle.write(entry, Path(name) / entry.relative_to(stage))
        with zipfile.ZipFile(temporary) as bundle:
            if bundle.testzip() is not None:
                raise ValueError("ZIP CRC verification failed")
    else:
        with tarfile.open(temporary, "x:gz", compresslevel=6) as bundle:
            bundle.add(stage, arcname=name)
    temporary.rename(archive)
    print(f"{digest(archive)}  {archive.name}")
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("stage", "qt", "sdk", "output"):
        parser.add_argument(f"--{argument}", required=True, type=Path)
    parser.add_argument("--platform", required=True, choices=("windows-x64", "linux-x64"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--redist", type=Path)
    parser.add_argument("--qt-archives", type=Path)
    parser.add_argument("--local-cpu-profile", type=Path, help="Include the pinned local Windows CPU preparation output")
    package(**vars(parser.parse_args()))
