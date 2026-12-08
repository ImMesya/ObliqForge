"""Read-only native DTO validation through the bridge transport; SDK/Codex runs are separate."""
import argparse
import asyncio
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from jsonschema import Draft202012Validator

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bridge3c_live", ROOT/"src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

async def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    gui = json.loads(args.gui_receipt.read_text(encoding="utf-8-sig"))
    assert gui["state"] == "passed"
    schema = json.loads((ROOT/"api/v1.schema.json").read_text(encoding="utf-8"))
    worker = bridge.Worker(args.runtime)
    project = gui["project_id"]
    ref = {key: gui["second_set"][key] for key in ("artifact_id", "manifest_sha256")}
    calls = [
        ("get_capabilities", {}),
        ("list_photos", {"project_id": project, "offset": 0, "limit": 1}),
        ("list_photos", {"project_id": project, "offset": 1, "limit": 1}),
        ("list_mask_sets", {"project_id": project, "offset": 0, "limit": 1}),
        ("mask_set_info", {"project_id": project, **ref, "offset": 0, "limit": 1}),
        ("mask_set_info", {"project_id": project, **ref, "offset": 1, "limit": 1}),
        ("artifact_info", {"project_id": project, "artifact_id": ref["artifact_id"]}),
        ("plan_mask_import", {"project_id": project, "directory": gui["export_directory"], "offset": 0, "limit": 1}),
        ("plan_pipeline", {"project_id": project, "profile": "cuda-masks-v1", "fixture": "custom", "mask_set": ref}),
        ("plan_pipeline", {"project_id": project, "profile": "cpu-masks-v1", "fixture": "custom", "mask_mode": "unmasked"}),
        ("job_status", {"project_id": project, "job_id": gui["worker_jobs"][0]["job_id"]}),
        ("list_artifacts", {"project_id": project, "limit": 20}),
    ]
    report = {"state": "running", "scope": "Native worker metadata through the MCP bridge Worker transport, not the SDK or installed Codex", "calls": [], "jobs_submitted": 0, "images_disclosed": 0}
    try:
        for index, (method, params) in enumerate(calls):
            native = await worker.call(method, params)
            selected = {**schema, "$ref": "#/$defs/"+method+"_result"}
            selected.pop("anyOf", None)
            errors = sorted(Draft202012Validator(selected).iter_errors(native), key=lambda e: str(e.path))
            file = args.output/f"{index:02}-{method}.json"
            file.write_text(json.dumps(native, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            record = {"method": method, "path": str(file), "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                      "metadata_envelope_bytes": len(bridge.metadata_text({"api_version": 1, "result": native}).encode("utf-8")),
                      "schema_passed": not errors}
            if errors:
                record["errors"] = [{"path": list(e.path), "message": e.message} for e in errors[:8]]
            report["calls"].append(record)
            assert not errors, record["errors"]
        report["state"] = "passed"
    except Exception as error:
        report.update(state="failed", error=repr(error))
    report["source_sha256"] = {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ("src/mcp/bridge.py", "api/v1.schema.json")}
    (args.output/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(args.output/"report.json")
    return report["state"] == "passed"

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("runtime", "gui-receipt", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    raise SystemExit(0 if asyncio.run(main(parser.parse_args())) else 1)
