"""Official-SDK acceptance driver: submit, kill clients, reconnect, inspect real worker output."""
import argparse
import asyncio
import base64
import ctypes
import json
import os
import runpy
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "src/mcp/bridge.py"
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}


def error_messages(error):
    if isinstance(error, BaseExceptionGroup):
        return "; ".join(error_messages(child) for child in error.exceptions)
    return str(error) or type(error).__name__


def save(path, value):
    temp = path.with_name(path.name + "." + str(uuid.uuid4()) + ".tmp")
    with temp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


@asynccontextmanager
async def session(args, label, pid_file=None):
    command = ["-I", str(BRIDGE), "--runtime", str(args.runtime)]
    if pid_file:
        command = ["-I", str(Path(__file__).resolve()), "--stdio-server", "--pid-file", str(pid_file), "--runtime", str(args.runtime)]
    if args.allow_previews:
        command.append("--allow-previews")
    with (args.output / (label + ".stderr.log")).open("w", encoding="utf-8") as log:
        async with stdio_client(StdioServerParameters(command=sys.executable, args=command), errlog=log) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=40) as client:
                await client.initialize()
                yield client


async def call(client, name, arguments):
    result = await client.call_tool(name, arguments)
    if result.is_error:
        raise RuntimeError(name + ": " + result.content[0].text)
    assert result.structured_content["api_version"] == 1
    return result.structured_content["result"]


async def wait_job(client, args, project_id, job_id, report, label):
    deadline = time.monotonic() + args.timeout
    cursor = 0
    previous = None
    job_event_count = 0
    while time.monotonic() < deadline:
        job = await call(client, "job_status", {"project_id": project_id, "job_id": job_id})
        state = job["state"]
        stage = job.get("progress", {}).get("stage")
        if (state, stage) != previous:
            report.setdefault("observed_states", []).append({"label": label, "job_id": job_id, "state": state, "stage": stage})
            previous = state, stage
            save(args.output / "report.json", report)
        events = await call(client, "job_events", {"project_id": project_id, "after": cursor, "limit": 100})
        if events.get("resync_required"):
            report.setdefault("event_resyncs", []).append(events.get("oldest_sequence"))
        sequence = [e["sequence"] for e in events["events"]]
        job_event_count += sum(e.get("job_id") == job_id for e in events["events"])
        assert sequence == sorted(set(sequence))
        assert not sequence or sequence[0] > cursor or events.get("resync_required")
        cursor = events["next_cursor"]
        report["event_cursor"] = cursor
        if state in TERMINAL:
            report[label] = job
            report[label + "_observed_event_count"] = job_event_count
            assert job_event_count > 0, "Completed job must have retrievable persisted events"
            logs = await call(client, "job_logs", {"project_id": project_id, "job_id": job_id, "offset": 0, "limit": 4096})
            report[label + "_logs"] = logs
            assert len(logs.get("text", "").encode("utf-8")) <= 16384
            if state != "succeeded":
                raise RuntimeError(f"{label} ended {state}: {job.get('error')}")
            return job
        await asyncio.sleep(1)
    raise TimeoutError("Test wait expired; the worker job was not cancelled")


async def hold(args):
    request = json.loads(args.request.read_text(encoding="utf-8"))
    async with session(args, "submit-client", args.output / "bridge-pid.json") as client:
        start = time.monotonic()
        job = await call(client, "reconstruct", request)
        save(args.output / "accepted.json", {"client_pid": os.getpid(), "job": job,
                                               "response_seconds": time.monotonic() - start})
        # The parent deliberately terminates this process while the worker continues.
        await asyncio.Event().wait()


def open_process(pid):
    if sys.platform != "win32":
        raise RuntimeError("This process-lifetime qualification requires Windows process handles")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000 | 0x0001, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, handle


async def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "state": "running", "scope": "synthetic driver test, no reconstruction" if args.test_synthetic_worker else "real worker through official MCP SDK stdio",
              "runtime": str(args.runtime), "project": str(args.project), "profile": args.profile,
              "preview_explicitly_enabled": args.allow_previews, "codex_integration": "not tested by this driver"}
    save(args.output / "report.json", report)
    try:
        async with session(args, "prepare-client") as client:
            report["tools"] = [t.name for t in (await client.list_tools()).tools]
            report["capabilities"] = await call(client, "get_capabilities", {})
            report["doctor"] = await call(client, "doctor", {})
            project = await call(client, "create_project", {"path": str(args.project), "name": args.project.name,
                                                           "idempotency_key": "mcp-project-" + str(uuid.uuid4())})
            project_id = project["project_id"]
            report["project_id"] = project_id
            imported = await call(client, "import_photos", {"project_id": project_id, "paths": [str(args.photos)],
                                                           "idempotency_key": "mcp-import-" + str(uuid.uuid4())})
            await wait_job(client, args, project_id, imported["job_id"], report, "import")
            report["plan"] = await call(client, "plan_pipeline", {"project_id": project_id, "profile": args.profile, "fixture": args.fixture})
        request = {"project_id": project_id, "profile": args.profile, "fixture": args.fixture,
                   "idempotency_key": "mcp-reconstruct-" + str(uuid.uuid4())}
        save(args.output / "request.json", request)
        child_command = [sys.executable, "-I", str(Path(__file__).resolve()), "--hold", "--runtime", str(args.runtime),
                         "--output", str(args.output), "--request", str(args.output / "request.json")]
        with (args.output / "client.stdout.log").open("w", encoding="utf-8") as stdout, (args.output / "client.stderr.log").open("w", encoding="utf-8") as stderr:
            child = subprocess.Popen(child_command, stdout=stdout, stderr=stderr)
            bridge_handle = None
            try:
                deadline = time.monotonic() + 45
                while not (args.output / "accepted.json").exists():
                    if child.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError("Submitting MCP client failed; inspect client logs")
                    await asyncio.sleep(0.1)
                accepted = json.loads((args.output / "accepted.json").read_text(encoding="utf-8"))
                report["accepted"] = accepted
                assert accepted["response_seconds"] < 10, "Job registration did not return within 10 seconds"
                job_id = accepted["job"]["job_id"]
                bridge_pid = json.loads((args.output / "bridge-pid.json").read_text(encoding="utf-8"))["pid"]
                kernel, bridge_handle = open_process(bridge_pid)
                async with session(args, "before-kill-client") as client:
                    status = await call(client, "job_status", {"project_id": project_id, "job_id": job_id})
                    assert status["state"] in {"queued", "running"}, "Job completed before forced client exit; lifetime check not qualified"
                    report["state_before_client_kill"] = status["state"]
                child.kill()
                child.wait(timeout=10)
                # Hold the process handle before killing the client: no later PID lookup/reuse.
                if kernel.WaitForSingleObject(bridge_handle, 3000) == 258:
                    if not kernel.TerminateProcess(bridge_handle, 79):
                        raise ctypes.WinError(ctypes.get_last_error())
                assert kernel.WaitForSingleObject(bridge_handle, 10000) == 0
                report["client_process_exit"] = child.returncode
                report["bridge_process_terminated"] = True
            finally:
                if bridge_handle:
                    if kernel.WaitForSingleObject(bridge_handle, 0) == 258:
                        kernel.TerminateProcess(bridge_handle, 79)
                        kernel.WaitForSingleObject(bridge_handle, 10000)
                    kernel.CloseHandle(bridge_handle)
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
        save(args.output / "report.json", report)
        async with session(args, "reconnected-client") as client:
            repeated = await call(client, "reconstruct", request)
            assert repeated["job_id"] == job_id
            report["idempotency_reconnect_same_job"] = True
            conflict = await client.call_tool("reconstruct", {**request, "profile": "cpu" if args.profile == "cuda" else "cuda"})
            assert conflict.is_error, "Changed parameters must not reuse a key successfully"
            report["idempotency_changed_parameters_rejected"] = True
            jobs = await call(client, "list_jobs", {"project_id": project_id, "limit": 100})
            assert sum(j["job_id"] == job_id for j in jobs["jobs"]) == 1
            assert len(jobs["jobs"]) == 2, "The fresh project must contain only its import and one reconstruction"
            report["no_duplicate_jobs"] = True
            final = await wait_job(client, args, project_id, job_id, report, "reconstruction")
            artifacts = await call(client, "list_artifacts", {"project_id": project_id})
            report["artifacts"] = artifacts
            artifact_id = final["artifact_id"]
            assert any(a["artifact_id"] == artifact_id for a in artifacts["artifacts"])
            report["artifact_info"] = await call(client, "artifact_info", {"project_id": project_id, "artifact_id": artifact_id})
            if not args.test_synthetic_worker:
                manifest = report["artifact_info"]["manifest"]
                assert manifest["units"] == "unknown" and manifest["validation"]["status"] == "passed"
                dense = manifest["reports"]["dense"]
                expected_device = "cuda:0" if args.profile == "cuda" else "cpu"
                assert dense["effective_device"] == expected_device
                assert dense["device_evidence"]["completed_maps"] > 0
                assert dense["projections"]["status"] == "passed"
                assert len(manifest["files"]) >= 10
                report["qualified_backend_evidence"] = dense["device_evidence"]
            if args.allow_previews:
                preview = await client.call_tool("get_preview", {"project_id": project_id, "artifact_id": artifact_id, "index": 0})
                assert not preview.is_error
                images = [block for block in preview.content if block.type == "image"]
                assert len(images) == 1
                (args.output / "preview.png").write_bytes(base64.b64decode(images[0].data, validate=True))
                report["preview"] = preview.structured_content["result"]
        report["state"] = "passed"
    except BaseException as error:
        report["state"] = "failed"
        report["error"] = error_messages(error)
        raise
    finally:
        save(args.output / "report.json", report)
        print(args.output / "report.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--photos", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/mcp/e2e" / str(uuid.uuid4()))
    parser.add_argument("--profile", choices=["cpu", "cuda"], default="cuda")
    parser.add_argument("--fixture", choices=["custom", "buddha"], default="buddha")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--allow-previews", action="store_true")
    parser.add_argument("--hold", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--request", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--stdio-server", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--pid-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--test-synthetic-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.runtime = args.runtime.resolve()
    args.output = args.output.resolve()
    if args.stdio_server:
        save(args.pid_file, {"pid": os.getpid()})
        sys.argv = [str(BRIDGE), "--runtime", str(args.runtime), *(["--allow-previews"] if args.allow_previews else [])]
        runpy.run_path(str(BRIDGE), run_name="__main__")
    elif args.hold:
        asyncio.run(hold(args))
    else:
        if not args.photos or not args.project:
            parser.error("--photos and --project are required")
        args.photos, args.project = args.photos.resolve(strict=True), args.project.resolve()
        asyncio.run(run(args))
