"""Stage and archive the built application and the locked Qt runtime."""

import argparse
import hashlib
import json
from pathlib import Path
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


def package(stage, qt, sdk, output, platform, version, redist, local_cpu_profile=None):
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
        dlls = sorted((qt / "bin").glob("*.dll"))
        if not redist or not (redist / "vcruntime140.dll").is_file():
            raise ValueError("Pass the MSVC x64 CRT redistributable directory")
        for dll in dlls + sorted(redist.glob("*.dll")):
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
    lock = json.loads((ROOT / "dependencies/qt-1b.lock.json").read_text(encoding="utf-8"))
    for module in lock["modules"]:
        licenses = qt / "share" / "obliqforge" / "licenses" / module["name"]
        if not licenses.is_dir():
            licenses = sdk / f"{module['name']}-everywhere-src-{lock['version']}" / "LICENSES"
        copy_tree(licenses, stage / "licenses" / module["name"])
    STAGE_SCAN(stage)
    if local_cpu_profile:
        if not windows:
            raise ValueError("The local CPU preparation output requires Windows")
        import_module("stage-portable-cpu").stage(local_cpu_profile, stage / "native-cpu", redist)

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
    parser.add_argument("--local-cpu-profile", type=Path, help="Include the pinned local Windows CPU preparation output")
    package(**vars(parser.parse_args()))
