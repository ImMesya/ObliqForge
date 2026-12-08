"""Real official-SDK stdio tests against a labelled synthetic worker, not reconstruction."""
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

from jsonschema import Draft202012Validator
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from websockets.asyncio.server import serve

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "src/mcp/bridge.py"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jVn8AAAAASUVORK5CYII=")
PROCESSING = {
    "analyze_mesh": {"recipe": {"remove_components": ["component-0002"], "planes": []}},
    "prepare_mesh": {"recipe": {"keep_components": ["component-0001"], "planes": [{"normal": [0, 0, 1], "offset": .2, "keep": "positive"}]}},
    "optimize_mesh": {"triangle_budget": 10000},
    "unwrap_uv": {"resolution": 2048, "padding_px": 16},
    "bake_textures": {"resolution": 2048, "padding_px": 16, "maps": ["color", "normal", "ao"], "device_policy": "gpu_required", "allow_cpu_fallback": False, "ray_distance_ratio": .01, "cage_extrusion_ratio": .005, "ao_distance_ratio": .05, "samples": 32, "seed": 17},
    "export_asset": {"format": "both", "allow_unknown_scale": True, "scale": 1, "roughness": .8, "metallic": 0},
}


async def run(directory):
    directory.mkdir(parents=True, exist_ok=False)
    token = secrets.token_hex(32)
    token_file = directory / "token"
    token_file.write_text(token, encoding="utf-8")
    calls = []
    switches = {"preview": "normal"}

    async def worker(ws):
        if ws.request.headers.get("Authorization") != "Bearer " + token:
            await ws.close(1008, "unauthorized")
            return
        assert ws.request.headers.get("Origin") is None
        request = json.loads(await ws.recv())
        calls.append(request)
        assert request["params"]["api_version"] == 1
        result = {"api_version": 1, "synthetic_transport_fixture": True}
        error = None
        if request["method"] == "doctor":
            result["status"] = "synthetic"
        elif request["method"] == "create_project":
            error = {"code": -32004, "message": "Outside allowed project root"}
        elif request["method"] == "get_preview":
            data = PNG if switches["preview"] != "oversized" else PNG + b"x" * (1024 * 1024)
            result.update(mime_type="image/png", data=base64.b64encode(data).decode(), width=1, height=1,
                          sha256=hashlib.sha256(data).hexdigest(), index=0, artifact_id=request["params"]["artifact_id"])
            if switches["preview"] == "bad_hash":
                result["sha256"] = "0" * 64
        elif request["method"] == "artifact_info":
            result["unexpected_large_metadata"] = "x" * (256 * 1024)
        elif request["method"] in PROCESSING:
            if request["params"]["idempotency_key"] == "deny-kind":
                error = {"code": -32602, "message": "Synthetic invalid source kind"}
            else:
                result.update(job_id="77777777-7777-4777-8777-777777777777", project_id=request["params"]["project_id"], state="queued")
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": request["id"], **({"error": error} if error else {"result": result})}))

    report = {"schema_version": 1, "scope": "official MCP SDK stdio; synthetic worker; no reconstruction", "checks": []}

    def passed(name, **detail):
        report["checks"].append({"name": name, "state": "passed", **detail})

    def write_discovery(url, version=1):
        (directory / "discovery.json").write_text(json.dumps({"api_version": version, "url": url, "token_file": str(token_file)}), encoding="utf-8")

    async with serve(worker, "127.0.0.1", 0, compression=None) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/rpc"
        write_discovery(url)
        for previews in (False, True):
            with (directory / f"bridge-{previews}.stderr.log").open("w", encoding="utf-8") as errlog:
                params = StdioServerParameters(command=sys.executable, args=["-I", str(BRIDGE), "--runtime", str(directory), *(["--allow-previews"] if previews else [])])
                async with stdio_client(params, errlog=errlog) as (read, write):
                    async with ClientSession(read, write, read_timeout_seconds=20) as client:
                        init = await client.initialize()
                        tools = (await client.list_tools()).tools
                        tool_names = {tool.name for tool in tools}
                        assert len(tools) == len(tool_names)
                        required = {*PROCESSING, "doctor", "create_project", "job_status",
                                    "job_events", "artifact_info", "get_preview"}
                        assert required <= tool_names, required - tool_names
                        for t in tools:
                            assert t.input_schema["additionalProperties"] is False
                            Draft202012Validator.check_schema(t.input_schema)
                            Draft202012Validator.check_schema(t.output_schema)
                            assert t.annotations.open_world_hint is False
                        passed("initialize_and_tools_list", previews_enabled=previews, protocol=init.protocol_version, count=len(tools))
                        good = await client.call_tool("doctor", {})
                        assert not good.is_error and good.structured_content["result"]["status"] == "synthetic"
                        assert all(c.type == "text" for c in good.content)
                        passed("tools_call_structured_metadata", previews_enabled=previews)
                        processing_base = {"project_id": str(uuid.uuid4()), "source_artifact_id": str(uuid.uuid4()), "idempotency_key": "stage2-transport"}
                        for operation, parameters in PROCESSING.items():
                            arguments = {**processing_base, "parameters": parameters}
                            result = await client.call_tool(operation, arguments)
                            assert not result.is_error and result.structured_content["result"]["state"] == "queued", operation
                            assert all(content.type == "text" for content in result.content)
                            assert calls[-1]["method"] == operation and calls[-1]["params"] == {"api_version": 1, **arguments}
                            before_processing = len(calls)
                            for changed in ({**arguments, "parameters": {**parameters, "command": "unapproved"}}, {**arguments, "source_artifact_id": "C:/model.obj"}):
                                assert (await client.call_tool(operation, changed)).is_error, operation
                            assert len(calls) == before_processing
                        denied_processing = await client.call_tool("optimize_mesh", {**processing_base, "idempotency_key": "deny-kind", "parameters": PROCESSING["optimize_mesh"]})
                        assert denied_processing.is_error and json.loads(denied_processing.content[0].text)["error"]["code"] == -32602
                        passed("stage2_six_typed_tools_forwarding_and_errors", previews_enabled=previews, operations=list(PROCESSING), geometry_or_images_disclosed=False)
                        before = len(calls)
                        for name, args in [("shell_exec", {}), ("doctor", {"command": "x"}),
                                           ("job_status", {"project_id": "bad", "job_id": "bad"}),
                                           ("job_events", {"project_id": str(uuid.uuid4()), "limit": 100000}),
                                           ("get_preview", {"project_id": str(uuid.uuid4()), "artifact_id": str(uuid.uuid4()), "index": True})]:
                            invalid = await client.call_tool(name, args)
                            assert invalid.is_error, name
                        assert len(calls) == before
                        passed("strict_schema_unknown_tools_bounds", previews_enabled=previews)
                        denied = await client.call_tool("create_project", {"path": "C:/outside", "name": "test", "idempotency_key": "deny"})
                        assert denied.is_error and json.loads(denied.content[0].text)["error"]["code"] == -32004
                        passed("worker_errors_preserved", previews_enabled=previews)
                        preview_args = {"project_id": str(uuid.uuid4()), "artifact_id": str(uuid.uuid4()), "index": 0}
                        preview = await client.call_tool("get_preview", preview_args)
                        if previews:
                            assert not preview.is_error and preview.content[1].type == "image"
                            assert "data" not in preview.structured_content["result"]
                            for mode in ("bad_hash", "oversized"):
                                switches["preview"] = mode
                                assert (await client.call_tool("get_preview", preview_args)).is_error
                            passed("explicit_preview_integrity_and_size")
                        else:
                            assert preview.is_error and "PREVIEW_DISABLED" in preview.content[0].text
                            passed("preview_default_denied")
                        large = await client.call_tool("artifact_info", {k: v for k, v in preview_args.items() if k != "index"})
                        assert large.is_error and "RESPONSE_LIMIT" in large.content[0].text
                        passed("metadata_size_bound", previews_enabled=previews)
                        write_discovery(url, 2)
                        assert (await client.call_tool("doctor", {})).is_error
                        write_discovery("ws://example.com:80/rpc")
                        assert (await client.call_tool("doctor", {})).is_error
                        write_discovery(url)
                        token_file.write_text("0" * 64, encoding="utf-8")
                        wrong = await client.call_tool("doctor", {})
                        assert wrong.is_error and token not in str(wrong)
                        token_file.write_text(token, encoding="utf-8")
                        assert not (await client.call_tool("doctor", {})).is_error
                        passed("version_loopback_auth_rotation_reconnect", previews_enabled=previews)
    report["state"] = "passed"
    report["request_count"] = len(calls)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/mcp/tests" / str(uuid.uuid4()))
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new directory; prior test reports are preserved")
    started = time.monotonic()
    try:
        result = asyncio.run(run(args.output.resolve()))
    except Exception as exc:
        result = {"state": "failed", "error": repr(exc)}
        raise
    finally:
        result["elapsed_seconds"] = time.monotonic() - started
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(args.output / "report.json")
