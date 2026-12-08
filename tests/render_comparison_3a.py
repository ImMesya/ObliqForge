"""Bounded, local-only rendering of two already exported Stage 3A comparison inputs."""
import argparse
import json
import shutil
import struct
import subprocess
import time
from pathlib import Path

from processing_3a_route import available, gpu_sample, process_sample, sha, write


def main(a):
    a.output = a.output.resolve()
    a.output.mkdir(parents=True, exist_ok=False)
    config = json.loads(a.config.read_text(encoding="utf-8-sig"))["processing"]
    blender = Path(config["blender"]["path"])
    assert sha(blender) == config["blender"]["sha256"]
    assert available() >= 6 * 1024**3
    assert shutil.disk_usage(a.output).free >= 20 * 1024**3
    helper = Path(__file__).with_name("processing_3a_previews.py").resolve()
    sources = [a.old.resolve(), a.new.resolve()]
    before = {str(p / "asset.glb"): sha(p / "asset.glb") for p in sources}
    command = [str(blender), "--background", "--factory-startup", "--disable-autoexec",
               "--offline-mode", "--debug-cycles", "--threads", "6", "--python-exit-code", "1",
               "--python", str(helper), "--", "--old", str(sources[0]), "--new", str(sources[1]),
               "--output", str(a.output / "renders"), "--size", "1600", "--device", "gpu"]
    report = {"state": "running", "scope": "Local diagnostic renders of existing public GLB; not a replacement for worker export or manual visual acceptance",
              "command": command, "helper_sha256": sha(helper), "blender_sha256": sha(blender),
              "input_hashes": before, "resource_samples": [], "timeout_seconds": a.timeout,
              "minimum_available_ram_bytes": 2 * 1024**3, "unverified": ["Manual visual approval"]}
    start = time.monotonic()
    process = None
    try:
        with (a.output / "blender.log").open("wb") as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            report["pid"] = process.pid
            low_samples = 0
            while process.poll() is None:
                elapsed = time.monotonic() - start
                free = available()
                sample = {"elapsed_seconds": elapsed, "available_ram_bytes": free,
                          "owned_blender": process_sample(process.pid), "gpu": gpu_sample()}
                report["resource_samples"].append(sample)
                write(a.output / "report.json", report)
                low_samples = low_samples + 1 if free is not None and free < 2 * 1024**3 else 0
                if elapsed > a.timeout or low_samples >= 2:
                    # Popen retains the owned process HANDLE; no PID/name-wide cancellation.
                    process.kill()
                    process.wait(timeout=30)
                    raise TimeoutError("Owned preview process stopped at declared time/memory bound")
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        report["exit_code"] = process.returncode
        assert process.returncode == 0
        native_log = (a.output / "blender.log").read_text(errors="replace")
        cuda_lines = [line for line in native_log.splitlines() if "Path tracing on" in line and "(CUDA)" in line]
        assert cuda_lines, "Native CUDA render device log missing"
        report["native_cuda_lines"] = cuda_lines
        comparison_path = a.output / "renders/comparison.json"
        comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
        assert set(comparison["variants"]) == {"old", "new"}
        previews = []
        for variant in comparison["variants"].values():
            assert variant["device"]["effective"].upper() == "CUDA"
            assert len(variant["previews"]) == 4
            for preview in variant["previews"]:
                path = Path(preview["path"])
                assert sha(path) == preview["sha256"]
                header = path.read_bytes()[:24]
                assert header[:8] == b"\x89PNG\r\n\x1a\n"
                assert struct.unpack(">II", header[16:24]) == (1600, 1600)
                previews.append(preview)
        assert {str(p / "asset.glb"): sha(p / "asset.glb") for p in sources} == before
        report.update(state="passed", inputs_unchanged=True, comparison=str(comparison_path),
                      comparison_sha256=sha(comparison_path), previews=previews)
    except Exception as error:
        report.update(state="failed", error=repr(error))
        raise
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=30)
        report["elapsed_seconds"] = time.monotonic() - start
        write(a.output / "report.json", report)
        print(a.output / "report.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("config", "old", "new", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=1800)
    main(parser.parse_args())
