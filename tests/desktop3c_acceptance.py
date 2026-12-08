"""Run an owned hidden production photo editor; never send OS input or start reconstruction."""
import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
from processing_3a_route import available, process_sample, write

def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def main(args):
    assert 1 <= args.timeout <= 600
    args.exe = args.exe.resolve(strict=True)
    args.output = args.output.resolve()
    expected = args.expected_exe_sha.lower()
    assert sha(args.exe) == expected, "Desktop executable differs from the frozen build"
    args.output.mkdir(parents=True, exist_ok=False)
    command = [str(args.exe), "--runtime", str(args.runtime.resolve(strict=True)),
               "--project", str(args.project.resolve(strict=True)),
               "--photo-mask-acceptance-output", str(args.output/"capture"),
               "--capture-timeout", str(args.timeout)]
    report = {"schema_version": 1, "state": "running", "argv": command,
              "executable_sha256": expected, "launcher_sha256": sha(Path(__file__)),
              "started_utc": datetime.now(timezone.utc).isoformat(), "os_input_sent": False,
              "reconstruction_jobs_submitted": 0, "resource_samples": [],
              "resource_scope": "Only the spawned GUI PID+creation-time; Windows memory/CPU samples. No worker process is signalled.",
              "per_process_vram": "not measured; photo editing math is CPU; Qt presents the editor via D3D11"}
    process = None
    started = time.monotonic()
    write(args.output/"report.json", report)
    try:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        with (args.output/"stdout.log").open("wb") as stdout, (args.output/"stderr.log").open("wb") as stderr:
            process = subprocess.Popen(command, stdout=stdout, stderr=stderr,
                startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
            report["pid"] = process.pid
            print(json.dumps({"pid": process.pid, "output": str(args.output)}), flush=True)
            creation = None
            low_memory = 0
            while process.poll() is None:
                elapsed = time.monotonic()-started
                if elapsed > args.timeout+30:
                    raise TimeoutError("Owned GUI exceeded application deadline and30-second exit allowance")
                sample = process_sample(process.pid)
                if sample:
                    if creation is None:
                        creation = sample["creation_filetime"]
                        report["creation_filetime"] = creation
                    assert creation == sample["creation_filetime"], "Owned GUI PID identity changed"
                    sample.update(elapsed_seconds=elapsed, available_ram_bytes=available())
                    report["resource_samples"].append(sample)
                    free = sample["available_ram_bytes"]
                    low_memory = low_memory+1 if free is not None and free < 2*1024**3 else 0
                    if low_memory >= 2:
                        raise RuntimeError("Owned GUI guard observed free RAM below2GiB twice")
                write(args.output/"report.json", report)
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            report["exit_code"] = process.returncode
        capture_path = args.output/"capture/report.json"
        capture = json.loads(capture_path.read_text(encoding="utf-8-sig"))
        report["capture_receipt"] = {"path": str(capture_path), "sha256": sha(capture_path)}
        report["capture_state"] = capture["state"]
        report["capture_error"] = capture.get("error")
        assert process.returncode == 0 and capture["state"] == "passed", capture.get("error")
        assert capture["executable_sha256"] == expected == sha(args.exe)
        assert not capture["os_input_sent"] and not capture["os_windows_shown"]
        jobs = capture["worker_jobs"]
        assert len(jobs) == 3 and all(job["state"] == "succeeded" for job in jobs)
        assert [job["type"] for job in jobs] == ["import_mask_set", "import_mask_set", "export_mask_set"]
        assert capture["source_rgb_unchanged"] and capture["old_parent_mask_unchanged"]
        assert capture["first_set"]["artifact_id"] != capture["second_set"]["artifact_id"]
        errors = [value for value in ("ReferenceError:", "TypeError:", "SyntaxError:", "Cannot assign [undefined]", "Binding loop detected")
                  if value in (args.output/"stderr.log").read_text(encoding="utf-8", errors="replace")]
        assert not errors, errors
        report.update(state="passed", mask_jobs=[job["job_id"] for job in jobs],
                      capture_elapsed_ms=capture["elapsed_ms"], first_set=capture["first_set"], second_set=capture["second_set"])
    except Exception as error:
        report.update(state="failed", error=repr(error))
        raise
    finally:
        if process is not None and process.poll() is None:
            process.terminate()  # Original Popen handle only. Never kill a worker or search by PID.
            process.wait(timeout=15)
            report["owned_gui_terminated"] = True
        samples = report["resource_samples"]
        report["resource_summary"] = {
            "samples": len(samples),
            "maximum_sampled_working_set_bytes": max((s["working_set_bytes"] for s in samples), default=None),
            "maximum_sampled_private_bytes": max((s["private_bytes"] for s in samples), default=None),
            "kernel_peak_working_set_bytes": max((s["peak_working_set_bytes"] for s in samples), default=None),
            "maximum_observed_cpu_seconds": max((s["cpu_seconds"] for s in samples), default=None)}
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        report["elapsed_seconds"] = time.monotonic()-started
        report["owned_gui_exited"] = process is not None and process.poll() is not None
        write(args.output/"report.json", report)
        print(args.output/"report.json", flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("exe", "runtime", "project", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--expected-exe-sha", required=True)
    parser.add_argument("--timeout", type=int, default=240)
    main(parser.parse_args())
