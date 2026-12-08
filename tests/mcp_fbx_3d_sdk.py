"""Official MCP SDK integration with the real worker; read-only, no images/jobs."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from jsonschema import Draft202012Validator
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT=Path(__file__).resolve().parents[1]
MAX_METADATA=256*1024

def sha(path):
    with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()

async def main(args):
    args.output=args.output.resolve();args.output.mkdir(parents=True,exist_ok=False)
    runtime=args.runtime.resolve(strict=True)
    schema=json.loads((ROOT/"api/v1.schema.json").read_text(encoding="utf-8"))
    report={"schema_version":1,"state":"running","scope":"Official MCP Python ClientSession/stdio transport against the real local worker; separate from installed Codex",
        "calls":[],"checks":[],"sessions":[],"worker_jobs_submitted":0,"images_disclosed":0,"global_configuration_changed":False,
        "new_fbx_artifact_checks":"not_requested_metadata_only" if args.metadata_only else "pending",
        "bridge_sha256":sha(ROOT/"src/mcp/bridge.py"),"schema_sha256":sha(ROOT/"api/v1.schema.json"),"runner_sha256":sha(Path(__file__))}
    def save():
        (args.output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    @asynccontextmanager
    async def session(label):
        server=StdioServerParameters(command=sys.executable,args=["-I",str(ROOT/"src/mcp/bridge.py"),"--runtime",str(runtime)])
        with (args.output/(label+"-bridge.stderr.log")).open("w",encoding="utf-8") as error_log:
            async with stdio_client(server,errlog=error_log) as (read,write):
                async with ClientSession(read,write,read_timeout_seconds=180) as client:
                    initialized=await client.initialize()
                    report["sessions"].append({"label":label,"server_info":initialized.server_info.model_dump(mode="json",by_alias=True),"protocol_version":initialized.protocol_version})
                    save();yield client
    async def call(client,method,arguments):
        result=await client.call_tool(method,arguments)
        assert not result.is_error, result.model_dump(mode="json",by_alias=True)
        assert len(result.content)==1 and result.content[0].type=="text","Unexpected image, resource or binary content"
        text=result.content[0].text;envelope=result.structured_content
        assert isinstance(envelope,dict) and json.loads(text)==envelope,"Text and structured metadata differ"
        assert len(text.encode("utf-8"))<=MAX_METADATA and envelope["api_version"]==1
        native=envelope["result"]
        response={"jsonrpc":"2.0","id":"sdk-metadata-check","result":native}
        validator=Draft202012Validator({"$ref":schema["x-methods"][method]["response"]["$ref"],"$defs":schema["$defs"]})
        errors=list(validator.iter_errors(response))
        path=args.output/f"{len(report['calls']):02}-{method}.json"
        path.write_text(json.dumps(envelope,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        entry={"method":method,"parameters":arguments,"path":str(path),"sha256":sha(path),"metadata_envelope_bytes":len(text.encode("utf-8")),"schema_passed":not errors}
        if errors:entry["errors"]=[{"path":list(e.path),"message":e.message} for e in errors[:8]]
        report["calls"].append(entry);save()
        return native
    try:
        base={"format":"fbx","export_profile":"fbx-static-interchange-v1","units":{"mode":"source_units_unknown","acknowledge":True},"source_axes":"z_up_y_forward","uniform_scale":1}
        source={"project_id":args.project_id,"source_artifact_id":args.source_artifact_id}
        async with session("first") as client:
            tools=(await client.list_tools()).tools
            by_name={tool.name:tool for tool in tools};assert len(tools)==len(by_name)
            for name in ("list_export_profiles","plan_export","export_asset","artifact_info"):
                assert name in by_name
                typed=by_name[name].input_schema
                assert typed==schema["$defs"]["mcp_"+name+"_params"],name+" advertised input differs from versioned schema"
            assert by_name["list_export_profiles"].annotations.read_only_hint and by_name["plan_export"].annotations.read_only_hint
            assert not by_name["export_asset"].annotations.read_only_hint
            report["tool_count"]=len(tools);report["checks"].append({"case":"actual-tools-list-typed-contract-and-readonly-annotations","state":"passed"})
            profiles=await call(client,"list_export_profiles",{})
            assert {p["export_profile"] for p in profiles["profiles"]}=={"fbx-static-interchange-v1","fbx-unreal-static-v1"}
            capabilities=await call(client,"get_capabilities",{})
            assert capabilities["export_profiles"]["profiles"]==profiles["profiles"]
            first_plan=await call(client,"plan_export",{**source,"parameters":base})
            assert first_plan["source_artifact_id"]==args.source_artifact_id and first_plan["parameters"]["units"]["mode"]=="source_units_unknown"
            declared=await call(client,"plan_export",{**source,"parameters":{**base,"export_profile":"fbx-unreal-static-v1","units":{"mode":"user_declared_units","meters_per_source_unit":0.01},"source_axes":"y_up_minus_z_forward"}})
            assert declared["parameters"]["units"]["mode"]=="user_declared_units" and declared["parameters"]["units"]["meters_per_source_unit"]==0.01
            for label,bad in (("unknown-profile",{**base,"export_profile":"invented-profile"}),("arbitrary-kwargs",{**base,"kwargs":{"global_scale":100}})):
                result=await client.call_tool("plan_export",{**source,"parameters":bad})
                assert result.is_error and len(result.content)==1 and result.content[0].type=="text"
                error=json.loads(result.content[0].text);assert error["error"]["code"]=="INVALID_ARGUMENTS"
                report["checks"].append({"case":label,"state":"passed","error":error})
        async with session("reconnected") as client:
            repeated=await call(client,"list_export_profiles",{})
            assert repeated["profiles"]==profiles["profiles"],"Pinned profiles changed across metadata-only clients"
            source_info=await call(client,"artifact_info",{"project_id":args.project_id,"artifact_id":args.source_artifact_id})
            assert source_info["artifact_id"]==args.source_artifact_id and source_info["kind"] in ("asset_export","lod_set") and source_info["effective_usability"] is True
            report["checks"].append({"case":"new-SDK-session-current-source-artifact-metadata","state":"passed"})
            for artifact_id in args.artifact_id:
                info=await call(client,"artifact_info",{"project_id":args.project_id,"artifact_id":artifact_id})
                assert info["artifact_id"]==artifact_id and info["kind"] in ("fbx_asset","fbx_lod_set") and info["effective_usability"] is True
            for job_id in args.job_id:
                job=await call(client,"job_status",{"project_id":args.project_id,"job_id":job_id})
                assert job["job_id"]==job_id and job["state"]=="succeeded" and job["type"]=="export_asset"
            if not args.metadata_only:
                report["checks"].append({"case":"new-SDK-session-current-FBX-usability-and-original-job-state","state":"passed"})
        assert all(item["schema_passed"] for item in report["calls"]),"Actual DTO schema failures retained in calls"
        if not args.metadata_only:report["new_fbx_artifact_checks"]="passed"
        report.update(state="passed",largest_metadata_envelope_bytes=max(x["metadata_envelope_bytes"] for x in report["calls"]))
    except Exception as error:report.update(state="failed",error=repr(error))
    finally:save();print(args.output/"report.json",flush=True)
    return report["state"]=="passed"

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("runtime","output"):parser.add_argument("--"+name,type=Path,required=True)
    for name in ("project-id","source-artifact-id"):parser.add_argument("--"+name,required=True)
    parser.add_argument("--artifact-id",action="append",default=[])
    parser.add_argument("--job-id",action="append",default=[])
    parser.add_argument("--metadata-only",action="store_true",help="Profiles/plans/reconnect and existing source only; does not qualify new FBX artifacts")
    args=parser.parse_args()
    if args.metadata_only and (args.artifact_id or args.job_id):parser.error("--metadata-only cannot claim new artifact/job checks")
    if not args.metadata_only and not args.artifact_id:parser.error("Require at least one --artifact-id or explicit --metadata-only")
    raise SystemExit(0 if asyncio.run(main(args)) else 1)
