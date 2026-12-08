"""Read actual FBX DTOs through bridge transport; no SDK/Codex substitution or jobs."""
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
spec = importlib.util.spec_from_file_location("fbx_live_bridge", ROOT/"src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

async def main(args):
    args.output.mkdir(parents=True,exist_ok=False)
    schema=json.loads((ROOT/"api/v1.schema.json").read_text())
    worker=bridge.Worker(args.runtime)
    params={"format":"fbx","export_profile":"fbx-static-interchange-v1","units":{"mode":"source_units_unknown","acknowledge":True},"source_axes":"z_up_y_forward","uniform_scale":1}
    calls=[("list_export_profiles",{}),("get_capabilities",{}),
           ("plan_export",{"project_id":args.project_id,"source_artifact_id":args.source_artifact_id,"parameters":params}),
           ("plan_export",{"project_id":args.project_id,"source_artifact_id":args.source_artifact_id,"parameters":{**params,"export_profile":"fbx-unreal-static-v1","units":{"mode":"user_declared_units","meters_per_source_unit":0.01},"source_axes":"y_up_minus_z_forward"}})]
    if args.artifact_id:
        calls.extend([("artifact_info",{"project_id":args.project_id,"artifact_id":args.artifact_id}),("list_artifacts",{"project_id":args.project_id,"limit":10})])
    report={"state":"running","scope":"Native DTO validation via bridge transport; not SDK or installed Codex","calls":[],"jobs_submitted":0,"images_disclosed":0}
    try:
        for index,(method,arguments) in enumerate(calls):
            result=await worker.call(method,arguments)
            selected={"$ref":"#/$defs/"+method+"_result","$defs":schema["$defs"]}
            errors=list(Draft202012Validator(selected).iter_errors(result))
            path=args.output/f"{index:02}-{method}.json";path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            entry={"method":method,"path":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"metadata_envelope_bytes":len(bridge.metadata_text({"api_version":1,"result":result}).encode()),"schema_passed":not errors}
            if errors:entry["errors"]=[{"path":list(e.path),"message":e.message} for e in errors[:8]]
            report["calls"].append(entry);assert not errors,entry.get("errors")
        report["state"]="passed"
    except Exception as error:report.update(state="failed",error=repr(error))
    report["source_sha256"]={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in ("src/mcp/bridge.py","api/v1.schema.json")}
    (args.output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");print(args.output/"report.json")
    return report["state"]=="passed"

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--runtime",type=Path,required=True);parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--project-id",required=True);parser.add_argument("--source-artifact-id",required=True);parser.add_argument("--artifact-id")
    raise SystemExit(0 if asyncio.run(main(parser.parse_args())) else 1)
