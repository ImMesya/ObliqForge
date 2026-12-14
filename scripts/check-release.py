"""Verify a fresh extraction with a private runtime and no processing tools."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
import zipfile


def check_release(archive, desktop_only=False):
    windows = archive.suffix == ".zip"
    extension = ".exe" if windows else ""
    scratch = Path(tempfile.mkdtemp(prefix="release-smoke-", dir=archive.parent.parent))
    if windows:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(scratch)
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(scratch, filter="data")
    install = next(scratch.iterdir())
    env = {key: value for key, value in os.environ.items()
           if key not in {"QT_PLUGIN_PATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH"}}
    env.update(QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1", OBLIQFORGE_NO_UPDATE_CHECK="1")
    if windows:
        system = Path(os.environ["SystemRoot"])
        env["PATH"] = os.pathsep.join((str(system / "System32"), str(system)))
    else:
        xdg = Path(tempfile.mkdtemp(prefix="obliqforge-user-run-"))
        env["XDG_RUNTIME_DIR"] = str(xdg)
    runtime = scratch / "runtime"
    config = runtime / "config.json"

    def run(binary, log_name, *arguments):
        result = subprocess.run([str(install / (binary + extension)), *arguments], cwd=scratch, env=env,
                                text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=20, check=False)
        (scratch / (log_name + ".txt")).write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
        return result

    version = run("obliqforge", "version", "--version")
    expected = archive.name.split("-")[1]
    if version.returncode or version.stdout.strip() != f"ObliqForge {expected}":
        raise RuntimeError(f"Unexpected packaged version. See {scratch / 'version.txt'}")

    desk = run("obliqforge", "desktop", "--runtime", str(runtime), "--release-smoke-test")
    if desk.returncode or any(word in desk.stderr for word in ("ReferenceError:", "TypeError:", "QQmlApplicationEngine failed")):
        raise RuntimeError(f"Studio startup failed. See {scratch / 'desktop.txt'}")
    if not config.is_file():
        raise RuntimeError(f"Studio did not create {config}. Build the archive with the release-x64 preset.")
    settings = json.loads(config.read_text(encoding="utf-8"))
    projects = scratch / "projects"
    if (settings["schema_version"] != 1 or Path(settings["runtime_dir"]).resolve() != runtime.resolve()
            or [Path(root).resolve() for root in settings["write_roots"]] != [projects.resolve()] or not projects.is_dir()):
        raise RuntimeError(f"Studio prepared an unexpected workspace. See {config}")

    if desktop_only:
        print(f"Verified {archive.name}: extracted Studio version, fresh workspace, and QML startup")
        return
    with (scratch / "worker.log").open("w", encoding="utf-8") as log:
        worker = subprocess.Popen([str(install / ("obliqforge-worker" + extension)), "--config", str(config)],
                                  cwd=scratch, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(200):
                if (runtime / "discovery.json").is_file() or worker.poll() is not None:
                    break
                time.sleep(0.05)
            if not (runtime / "discovery.json").is_file():
                raise RuntimeError(f"Worker did not publish discovery. See {scratch / 'worker.log'}")
            caps = run("obliqforge-cli", "capabilities", "--runtime", str(runtime), "get_capabilities", "--json")
            if caps.returncode or "create_project" not in json.loads(caps.stdout)["methods"]:
                raise RuntimeError(f"Worker and CLI smoke failed. See {scratch / 'capabilities.txt'}")
            project = projects / "Release smoke"
            params = json.dumps({"name": project.name, "path": project.as_posix(), "idempotency_key": "release-smoke-project"})
            created = run("obliqforge-cli", "create-project", "--runtime", str(runtime), "create_project", "--params", params, "--json")
            if created.returncode or not (project / "project.json").is_file():
                raise RuntimeError(f"Project creation failed. See {scratch / 'create-project.txt'}")
        finally:
            if worker.poll() is None:
                worker.terminate()
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=10)
    print(f"Verified {archive.name}: extracted Studio, fresh workspace, worker, CLI, and project creation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--desktop-only", action="store_true", help="Check Studio without starting a second worker")
    args = parser.parse_args()
    check_release(args.archive.resolve(strict=True), args.desktop_only)
