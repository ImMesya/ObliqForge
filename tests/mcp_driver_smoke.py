"""Test client-process kill/reconnect driver with a synthetic worker; never qualifies geometry."""
import argparse
import asyncio
import base64
import hashlib
import json
import secrets
import sys
import time
import uuid
from pathlib import Path

from websockets.asyncio.server import serve

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jVn8AAAAASUVORK5CYII=")


async def run(output):
    output.mkdir(parents=True, exist_ok=False)
    token = secrets.token_hex(32)
    (output / "token").write_text(token, encoding="utf-8")
    (output / "photos").mkdir()
    project_id, import_id, job_id, artifact_id = [str(uuid.uuid4()) for _ in range(4)]
    accepted = None
    finish = None
    reconnects = 0

    async def worker(ws):
        nonlocal accepted, finish, reconnects
        assert ws.request.headers.get("Authorization") == "Bearer " + token
        req = json.loads(await ws.recv())
        method, params = req["method"], req["params"]
        data = {"api_version": 1}
        error = None
        if method in {"get_capabilities", "doctor"}:
            data["synthetic_worker"] = True
        elif method == "create_project":
            data["project_id"] = project_id
        elif method == "import_photos":
            data["job_id"] = import_id
        elif method == "plan_pipeline":
            data["stages"] = ["synthetic_wait"]
        elif method == "reconstruct":
            if accepted and accepted != params:
                error = {"code": -32009, "message": "Idempotency conflict"}
            else:
                if accepted:
                    reconnects += 1
                accepted = params
                finish = finish or time.monotonic() + 10
                data.update(job_id=job_id, state="running")
        elif method == "job_status":
            state = "succeeded" if params["job_id"] == import_id or time.monotonic() >= finish else "running"
            data.update(job_id=params["job_id"], project_id=project_id, state=state,
                        progress={"stage": "synthetic_wait"}, artifact_id=artifact_id)
        elif method == "list_jobs":
            data["jobs"] = [{"job_id": import_id}, {"job_id": job_id}]
        elif method == "job_events":
            records = [{"sequence": 1, "job_id": import_id, "type": "job.succeeded", "payload": {}}]
            if accepted:
                records.append({"sequence": 2, "job_id": job_id, "type": "job.running", "payload": {}})
            records = [record for record in records if record["sequence"] > params.get("after", 0)]
            data.update(events=records, next_cursor=records[-1]["sequence"] if records else params.get("after", 0), resync_required=False)
        elif method == "job_logs":
            data.update(log_id="synthetic", text="synthetic driver test", next_offset=21, eof=True, logs=[])
        elif method == "list_artifacts":
            data["artifacts"] = [{"artifact_id": artifact_id}]
        elif method == "artifact_info":
            data.update(artifact_id=artifact_id, synthetic=True)
        elif method == "get_preview":
            data.update(artifact_id=artifact_id, index=0, width=1, height=1, mime_type="image/png",
                        data=base64.b64encode(PNG).decode(), sha256=hashlib.sha256(PNG).hexdigest())
        else:
            raise AssertionError(method)
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": req["id"], **({"error": error} if error else {"result": data})}))

    async with serve(worker, "127.0.0.1", 0, compression=None) as server:
        (output / "discovery.json").write_text(json.dumps({"api_version": 1,
            "url": f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/rpc", "token_file": str(output / "token")}), encoding="utf-8")
        with (output / "driver.stdout.log").open("w", encoding="utf-8") as stdout, (output / "driver.stderr.log").open("w", encoding="utf-8") as stderr:
            process = await asyncio.create_subprocess_exec(sys.executable, "-I", str(ROOT / "tests/mcp_client.py"),
                "--runtime", str(output), "--photos", str(output / "photos"), "--project", str(output / "project"),
                "--output", str(output / "client"), "--allow-previews", "--test-synthetic-worker", stdout=stdout, stderr=stderr)
            code = await asyncio.wait_for(process.wait(), 50)
        assert code == 0, f"Driver exited {code}; see {output}"
        result = json.loads((output / "client/report.json").read_text(encoding="utf-8"))
        assert result["state"] == "passed" and result["bridge_process_terminated"] and reconnects == 1
        (output / "report.json").write_text(json.dumps({"state": "passed", "scope": __doc__, "reconnects": reconnects,
                                                       "driver_report": "client/report.json"}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/mcp/driver-tests" / str(uuid.uuid4()))
    args = parser.parse_args()
    asyncio.run(run(args.output.resolve()))
    print(args.output / "report.json")
