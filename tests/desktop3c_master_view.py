"""View a registered textured master using existing hidden production acceptance; read-only."""
import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
from processing_3a_route import available, process_sample, write

def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def main(args):
    assert 1 <= args.timeout <= 600
    exe = args.exe.resolve(strict=True)
    assert sha(exe) == args.expected_exe_sha.lower()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    command = [str(exe), "--runtime", str(args.runtime.resolve(strict=True)), "--project", str(args.project.resolve(strict=True)),
               "--artifact", args.artifact, "--acceptance-output", str(output/"capture"),
               "--acceptance-material-smoke", "--capture-timeout", str(args.timeout)]
    report = {"schema_version": 1, "state": "running", "scope": "Existing production pan/orbit/zoom/Fit/captured-texture/solid controls, registered immutable master; no reload investigation or processing",
              "argv": command, "executable_sha256": sha(exe), "launcher_sha256": sha(Path(__file__)),
              "os_input_sent": False, "worker_jobs_submitted": 0, "resource_samples": [], "per_process_vram": "not measured"}
    process = None
    started = time.monotonic()
    write(output/"report.json", report)
    try:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        with (output/"stdout.log").open("wb") as stdout, (output/"stderr.log").open("wb") as stderr:
            process = subprocess.Popen(command, stdout=stdout, stderr=stderr, startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
            report["pid"] = process.pid
            print(json.dumps({"pid": process.pid, "output": str(output)}), flush=True)
            identity = None
            low_memory = 0
            while process.poll() is None:
                if time.monotonic()-started > args.timeout+30:
                    raise TimeoutError("Owned master viewer deadline exceeded")
                sample = process_sample(process.pid)
                if sample:
                    if identity is None:
                        identity = sample["creation_filetime"]
                    assert identity == sample["creation_filetime"]
                    sample.update(elapsed_seconds=time.monotonic()-started, available_ram_bytes=available())
                    report["resource_samples"].append(sample)
                    free = sample["available_ram_bytes"]
                    low_memory = low_memory+1 if free is not None and free < 2*1024**3 else 0
                    if low_memory >= 2:
                        raise RuntimeError("Owned viewer observed available RAM below2GiB twice")
                write(output/"report.json", report)
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            report["exit_code"] = process.returncode
        capture_path = output/"capture/report.json"
        capture = json.loads(capture_path.read_text(encoding="utf-8-sig"))
        report["capture_receipt"] = {"path": str(capture_path), "sha256": sha(capture_path)}
        assert process.returncode == 0 and capture["state"] == "passed", capture.get("error")
        assert capture["executable_sha256"] == sha(exe) == args.expected_exe_sha.lower()
        assert capture["artifact_id"] == args.artifact and not capture["os_windows_shown"]
        assert capture["artifact_hashes_before"] == capture["artifact_hashes_after"]
        assert capture["programmatic_checks"] == ["pan", "orbit", "zoom", "fit", "textures/solid", "immutable-files-and-geometry"]
        stderr = (output/"stderr.log").read_text(encoding="utf-8", errors="replace")
        for error in ("ReferenceError:", "TypeError:", "SyntaxError:", "Cannot assign [undefined]", "Binding loop detected"):
            assert error not in stderr, error
        report.update(state="passed", capture_elapsed_ms=capture["elapsed_ms"], statistics=capture["statistics"], geometry_buffer_sha256=capture["geometry_buffer_sha256"])
    except Exception as error:
        report.update(state="failed", error=repr(error))
        raise
    finally:
        if process is not None and process.poll() is None:
            process.terminate()  # Only the original owned process handle; never the worker.
            process.wait(timeout=15)
            report["owned_gui_terminated"] = True
        samples = report["resource_samples"]
        report["resource_summary"] = {"samples": len(samples),
            "maximum_sampled_working_set_bytes": max((s["working_set_bytes"] for s in samples), default=None),
            "maximum_sampled_private_bytes": max((s["private_bytes"] for s in samples), default=None),
            "kernel_peak_working_set_bytes": max((s["peak_working_set_bytes"] for s in samples), default=None),
            "maximum_observed_cpu_seconds": max((s["cpu_seconds"] for s in samples), default=None)}
        report["elapsed_seconds"] = time.monotonic()-started
        report["owned_gui_exited"] = process is not None and process.poll() is not None
        write(output/"report.json", report)
        print(output/"report.json", flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("exe", "runtime", "project", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--expected-exe-sha", required=True)
    parser.add_argument("--timeout", type=int, default=240)
    main(parser.parse_args())
