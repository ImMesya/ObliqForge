"""Run only an owned hidden four-level desktop acceptance; never submit processing."""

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
    args.output = args.output.resolve()
    args.exe = args.exe.resolve(strict=True)
    expected_sha = args.expected_exe_sha.lower()
    assert sha(args.exe) == expected_sha, "Executable differs from the frozen GUI"
    if args.lods:
        assert not any((args.runtime, args.project, args.artifact, args.switch_project)), "Standalone mode must not access a worker/project"
        mode = "standalone"
        command = [str(args.exe), "--lods", str(args.lods.resolve(strict=True))]
    else:
        assert all((args.runtime, args.project, args.artifact, args.switch_project)), "Registered mode needs runtime, source project/artifact and separate switch project"
        assert args.project.resolve() != args.switch_project.resolve()
        mode = "registered"
        command = [str(args.exe), "--runtime", str(args.runtime.resolve(strict=True)),
                   "--project", str(args.project.resolve(strict=True)), "--artifact", args.artifact,
                   "--lod-acceptance-switch-project", str(args.switch_project.resolve(strict=True))]
    args.output.mkdir(parents=True, exist_ok=False)
    command += ["--lod-acceptance-3b1", "--lod-acceptance-output", str(args.output / "capture"),
                "--capture-timeout", str(args.timeout)]
    report = dict(schema_version=1, state="running", mode=mode, argv=command,
                  started_utc=datetime.now(timezone.utc).isoformat(), executable=str(args.exe),
                  executable_sha256=expected_sha, launcher_sha256=sha(Path(__file__)),
                  backend_jobs_submitted=0, os_input_sent=False, resource_samples=[],
                  resource_method="1-second Windows PID+creation-time GetProcessMemoryInfo/GetProcessTimes samples; only the spawned GUI",
                  per_process_vram="not_measured; frontend resource accounting is separately reported by the application")
    process = None
    started = time.monotonic()
    write(args.output / "report.json", report)
    try:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        with (args.output / "stdout.log").open("wb") as stdout, (args.output / "stderr.log").open("wb") as stderr:
            process = subprocess.Popen(command, stdout=stdout, stderr=stderr,
                                       startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
            report["pid"] = process.pid
            print(json.dumps(dict(pid=process.pid, mode=mode, output=str(args.output))), flush=True)
            creation = None
            low_memory_samples = 0
            while process.poll() is None:
                elapsed = time.monotonic() - started
                if elapsed > args.timeout + 30:
                    raise TimeoutError("Owned GUI exceeded its application deadline plus30-second exit allowance")
                sample = process_sample(process.pid)
                if sample:
                    if creation is None:
                        creation = sample["creation_filetime"]
                        report["creation_filetime"] = creation
                    assert sample["creation_filetime"] == creation, "PID identity changed"
                    sample.update(elapsed_seconds=elapsed, available_ram_bytes=available())
                    report["resource_samples"].append(sample)
                    free = sample["available_ram_bytes"]
                    low_memory_samples = low_memory_samples + 1 if free is not None and free < 2 * 1024**3 else 0
                    if low_memory_samples >= 2:
                        raise RuntimeError("Owned GUI resource guard: two observations below2GiB available RAM")
                write(args.output / "report.json", report)
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            report["exit_code"] = process.returncode
        capture_path = args.output / "capture/report.json"
        capture = json.loads(capture_path.read_text(encoding="utf-8-sig"))
        report["capture_receipt"] = dict(path=str(capture_path), sha256=sha(capture_path))
        report["capture_state"] = capture["state"]
        report["capture_error"] = capture.get("error")
        assert process.returncode == 0 and capture["state"] == "passed", capture.get("error")
        assert capture["executable_sha256"] == expected_sha == sha(args.exe)
        assert capture["full_buddha_3b1"]["state"] == "passed"
        assert capture["qml_request_controls"]["state"] == "passed"
        assert not capture["os_input_sent"] and not capture["os_windows_shown"] and not capture["job_evidence"]
        expected_release = "project-release" if mode == "registered" else "selection-release"
        assert capture["release_scope"] == expected_release and capture["resident_after_release"] == 0
        errors = [text for text in ("ReferenceError:", "TypeError:", "SyntaxError:", "Cannot assign [undefined]")
                  if text in (args.output / "stderr.log").read_text(encoding="utf-8", errors="replace")]
        assert not errors, errors
        report.update(state="passed", actual_triangles=[item["level"]["actual_triangles"] for item in capture["manual_switches"]],
                      resident_before_release=capture["resident_before_release"], resident_after_release=0,
                      capture_elapsed_ms=capture["elapsed_ms"])
    except Exception as error:
        report.update(state="failed", error=repr(error))
        raise
    finally:
        if process is not None and process.poll() is None:
            # Popen retains the original process handle; never signal a worker or a PID lookup.
            process.terminate()
            process.wait(timeout=15)
            report["owned_gui_terminated"] = True
            report["exit_code"] = process.returncode
        samples = report["resource_samples"]
        report["resource_summary"] = dict(
            samples=len(samples),
            maximum_sampled_working_set_bytes=max((s["working_set_bytes"] for s in samples), default=None),
            maximum_sampled_private_bytes=max((s["private_bytes"] for s in samples), default=None),
            kernel_peak_working_set_bytes=max((s["peak_working_set_bytes"] for s in samples), default=None),
            maximum_observed_cpu_seconds=max((s["cpu_seconds"] for s in samples), default=None))
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        report["elapsed_seconds"] = time.monotonic() - started
        report["owned_gui_exited"] = process is not None and process.poll() is not None
        write(args.output / "report.json", report)
        print(args.output / "report.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("exe", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("runtime", "project", "switch-project", "lods"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--artifact")
    parser.add_argument("--expected-exe-sha", required=True)
    parser.add_argument("--timeout", type=int, default=240)
    main(parser.parse_args())
