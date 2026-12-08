"""Typed FBX contract and legacy-lane regression, without worker/jobs/images."""
import argparse
import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from jsonschema import Draft202012Validator

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fbx_bridge", ROOT/"src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    schema = json.loads((ROOT/"api/v1.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    identifier = "1bdf4b78-e2c2-4e24-b8ec-123456789abc"
    source = {"project_id": identifier, "source_artifact_id": identifier}
    base = {"format": "fbx", "export_profile": "fbx-static-interchange-v1", "units": {"mode": "source_units_unknown", "acknowledge": True}, "source_axes": "z_up_y_forward", "uniform_scale": 1}
    cases = []
    def check(label, method, params, valid=True, native=True):
        errors = list(bridge.VALIDATORS[method].iter_errors(params))
        assert (not errors) == valid, (label, [e.message for e in errors])
        if native:
            validator = Draft202012Validator({"$ref": "#/$defs/"+method+"_params", "$defs": schema["$defs"]})
            errors = list(validator.iter_errors({**params, "api_version": 1}))
            assert (not errors) == valid, (label, [e.message for e in errors])
        cases.append({"case": label, "passed": True})
    report = {"state": "running", "worker_jobs_submitted": 0, "images_disclosed": 0, "cases": cases}
    try:
        check("profile-list", "list_export_profiles", {})
        check("profile-list-reject-project", "list_export_profiles", {"project_id": identifier}, False)
        for profile in bridge.EXPORT_PROFILE["enum"]:
            for axis in bridge.FBX_PARAMETERS["properties"]["source_axes"]["enum"]:
                for units in ({"mode":"source_units_unknown","acknowledge":True}, {"mode":"user_declared_units","meters_per_source_unit":0.01}):
                    params = {**base,"export_profile":profile,"source_axes":axis,"units":units}
                    label = profile+"/"+axis+"/"+units["mode"]
                    check(label+"/plan", "plan_export", {**source,"parameters":params})
                    check(label+"/submit", "export_asset", {**source,"parameters":params,"idempotency_key":label})
        check("default-uniform-scale", "plan_export", {**source,"parameters":{k:v for k,v in base.items() if k!="uniform_scale"}})
        invalid = [
            ("unknown-profile", {**base,"export_profile":"fbx-unreal-latest"}),
            ("missing-ack", {**base,"units":{"mode":"source_units_unknown"}}),
            ("false-ack", {**base,"units":{"mode":"source_units_unknown","acknowledge":False}}),
            ("numeric-ack", {**base,"units":{"mode":"source_units_unknown","acknowledge":1}}),
            ("unknown-physical-measurement", {**base,"units":{"mode":"measured_units","meters_per_source_unit":1}}),
            ("unit-mode-conflict", {**base,"units":{"mode":"source_units_unknown","acknowledge":True,"meters_per_source_unit":1}}),
            ("zero-units", {**base,"units":{"mode":"user_declared_units","meters_per_source_unit":0}}),
            ("negative-units", {**base,"units":{"mode":"user_declared_units","meters_per_source_unit":-1}}),
            ("boolean-units", {**base,"units":{"mode":"user_declared_units","meters_per_source_unit":True}}),
            ("zero-scale", {**base,"uniform_scale":0}), ("negative-scale", {**base,"uniform_scale":-1}),
            ("nonuniform-scale", {**base,"uniform_scale":[1,2,1]}), ("non-enum-axes", {**base,"source_axes":"left-handed"}),
            ("normal-override", {**base,"normal_convention":"DirectX"}), ("material-override", {**base,"roughness":0.2}),
            ("kwargs", {**base,"blender_kwargs":{"global_scale":100}}), ("code", {**base,"python":"print(1)"}),
            ("executable", {**base,"executable":"D:/Blender.exe"}), ("old-scale", {**base,"scale":1})]
        for name, params in invalid:
            check(name, "export_asset", {**source,"parameters":params,"idempotency_key":name}, False)
        old = {"format":"both","allow_unknown_scale":True,"scale":1,"roughness":0.8,"metallic":0}
        for format_name in ("glb","obj","both","blend","all"):
            check("legacy-"+format_name,"export_asset",{**source,"idempotency_key":"old","parameters":{**old,"format":format_name}})
        check("legacy-reject-fbx-profile","export_asset",{**source,"idempotency_key":"old","parameters":{**old,"export_profile":base["export_profile"]}},False)
        native = Draft202012Validator({"$ref":"#/$defs/export_asset_params","$defs":schema["$defs"]})
        assert not list(native.iter_errors({**source,"api_version":1,"idempotency_key":"old-defaults","parameters":{"allow_unknown_scale":True}}))
        assert bridge.PROCESSING_PARAMETERS["lod_generate"]["properties"]["export"]["properties"]["format"]["enum"] == ["both","glb"]
        cases.append({"case":"legacy-native-defaults-and-LOD-export-unchanged","passed":True})
        for number in (float("inf"),float("nan"),float("-inf")):
            try: json.dumps({"uniform_scale":number},allow_nan=False)
            except ValueError: pass
            else: raise AssertionError("Nonfinite wire number accepted")
        cases.append({"case":"nonfinite-JSON-wire-rejected","passed":True})
        assert bridge.MAX_METADATA==256*1024 and bridge.MAX_REQUEST==64*1024
        assert all(bridge.BY_NAME[x].annotations.read_only_hint for x in ("list_export_profiles","plan_export"))
        assert not bridge.BY_NAME["export_asset"].annotations.read_only_hint
        cases.append({"case":"metadata-limits-and-operation-annotations-unchanged","passed":True})
        catalog={"profiles":[{"export_profile":"fbx-static-interchange-v1","label":"Static interchange","version":1,"available":True}],
                 "unreal_import":"unverified","scope":"test catalog","available":True,"error":""}
        for label,definition,value,valid in (
            ("profile-catalog-RPC-version","list_export_profiles_result",{**catalog,"api_version":1},True),
            ("profile-catalog-capability-no-nested-RPC-version","export_profile_catalog",catalog,True),
            ("profile-catalog-closed-top-level","export_profile_catalog",{**catalog,"unknown_property":True},False),
            ("profile-label-required-for-production-picker","export_profile_record",{k:v for k,v in catalog["profiles"][0].items() if k!="label"},False),
        ):
            validator=Draft202012Validator({"$ref":"#/$defs/"+definition,"$defs":schema["$defs"]})
            assert (not list(validator.iter_errors(value)))==valid,label
            cases.append({"case":label,"passed":True})
        for label,phase,valid in (("export-job-report-phase","export",True),("unknown-job-report-phase-rejected","arbitrary",False)):
            validator=Draft202012Validator({"$ref":"#/$defs/phase_report","$defs":schema["$defs"]})
            assert (not list(validator.iter_errors({"phase":phase,"report":{}})))==valid,label
            cases.append({"case":label,"passed":True})
        report.update(state="passed",count=len(cases),methods=len(bridge.TOOLS))
    except Exception as error:
        report.update(state="failed",error=repr(error))
    report["source_sha256"]={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in ("src/mcp/bridge.py","api/v1.schema.json","tests/mcp_fbx_3d.py")}
    (args.output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(args.output/"report.json")
    return report["state"]=="passed"

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--output",type=Path,required=True)
    raise SystemExit(0 if main(parser.parse_args()) else 1)
