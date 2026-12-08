"""Versioned FBX-only contract lane; preserve all historical parameter defaults."""
import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bridge3d", ROOT / "src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
path = ROOT / "api/v1.schema.json"
schema = json.loads(path.read_text(encoding="utf-8"))
defs = schema["$defs"]
provenance = schema["x-provenance"]
provenance.setdefault("legacy_stage_3C_source_sha256", copy.deepcopy(provenance["source_sha256"]))
provenance["stage_3D_note"] = "Explicit FBX profile lane exports existing fixed surfaces/maps; independent reimport and Unreal qualification remain separate. Legacy format/default semantics are retained."
obj = bridge.object_schema
version = {"type": "integer", "const": 1}
defs["fbx_export_parameters"] = copy.deepcopy(bridge.FBX_PARAMETERS)
old = defs["export_asset_params"]["properties"]["parameters"]
if "oneOf" not in old:
    defs["export_asset_params"]["properties"]["parameters"] = {"oneOf": [old, {"$ref": "#/$defs/fbx_export_parameters"}]}
defs["mcp_export_asset_params"] = copy.deepcopy(bridge.BY_NAME["export_asset"].input_schema)
defs["export_profile_record"] = {"type": "object", "properties": {
    "export_profile": bridge.EXPORT_PROFILE, "label": {"type": "string", "minLength": 1}, "version": version,
    "available": {"type": "boolean"}, "unreal_import": {"type": "string"}},
    "required": ["export_profile", "label", "version", "available"], "additionalProperties": True}
defs["export_profile_catalog"] = obj({
    "profiles": {"type": "array", "maxItems": 2, "items": {"$ref": "#/$defs/export_profile_record"}},
    "unreal_import": {"type": "string"}, "scope": {"type": "string"},
    "available": {"type": "boolean"}, "error": {"type": "string"}},
    ["profiles", "unreal_import", "scope"])
catalog_result = copy.deepcopy(defs["export_profile_catalog"])
catalog_result["properties"]["api_version"] = version
catalog_result["required"].append("api_version")
results = {
    "list_export_profiles": catalog_result,
    "plan_export": {"type": "object", "properties": {
        "api_version": version, "operation": {"const": "export_asset"}, "format": {"const": "fbx"},
        "source_artifact_id": bridge.ID, "source_manifest_sha256": bridge.SHA256,
        "source_kind": {"enum": ["asset_export", "lod_set"]}, "parameters": {"$ref": "#/$defs/fbx_export_parameters"},
        "profile": {"$ref": "#/$defs/export_profile_record"}, "units": {"type": "object"},
        "input_frame": {"type": ["object", "string"]}, "output_frame": {"type": ["object", "string"]},
        "operations": {"type": "array", "maxItems": 16}, "reused_stages": {"type": "array", "maxItems": 16},
        "members": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "object"}},
        "unreal_import": {"type": "string"}, "warnings": {"type": "array", "maxItems": 64},
        "qualification_scope": {"type": "string"}},
        "required": ["api_version", "operation", "format", "source_artifact_id", "source_manifest_sha256", "source_kind", "parameters", "profile", "units", "operations", "reused_stages", "members", "unreal_import", "warnings", "qualification_scope"], "additionalProperties": True}}
for name in results:
    typed = copy.deepcopy(bridge.BY_NAME[name].input_schema)
    defs["mcp_"+name+"_params"] = typed
    native = copy.deepcopy(typed)
    native["properties"]["api_version"] = version
    native["required"].append("api_version")
    defs[name+"_params"] = native
    request = copy.deepcopy(defs["list_jobs_request"])
    request["properties"].update({"method": {"const": name}, "params": {"$ref": "#/$defs/"+name+"_params"}})
    defs[name+"_request"] = request
    defs[name+"_result"] = results[name]
    response = copy.deepcopy(defs["import_photos_response"])
    response["properties"]["result"] = {"$ref": "#/$defs/"+name+"_result"}
    defs[name+"_response"] = response
    schema["x-methods"][name] = {"request": {"$ref": "#/$defs/"+name+"_request"}, "response": {"$ref": "#/$defs/"+name+"_response"}, "mcp_input": {"$ref": "#/$defs/mcp_"+name+"_params"}}
    for target, field, suffix in (("request", "oneOf", "_request"), ("success_response", "anyOf", "_response")):
        reference = {"$ref": "#/$defs/"+name+suffix}
        if reference not in defs[target][field]: defs[target][field].append(reference)

# New manifests have their own units/format semantics; do not relax legacy units="unknown".
defs["fbx_export_manifest"] = {"type": "object", "properties": {
    "schema_version": version, "artifact_id": bridge.ID, "kind": {"enum": ["fbx_asset", "fbx_lod_set"]},
    "files": {"type": "object", "additionalProperties": bridge.SHA256}, "display": {"type": "object"},
    "source_artifact_id": bridge.ID, "source_manifest_sha256": bridge.SHA256},
    "required": ["schema_version", "artifact_id", "kind", "files", "display", "source_artifact_id"], "additionalProperties": True}
variants = defs["artifact_info_model_result"]["properties"]["manifest"]["anyOf"]
reference = {"$ref": "#/$defs/fbx_export_manifest"}
if reference not in variants: variants.append(reference)
for name in ("artifact_info_model_result", "artifact_record"):
    kinds = defs[name]["properties"]["kind"].get("enum", [])
    for kind in ("fbx_asset", "fbx_lod_set"):
        if kinds and kind not in kinds: kinds.append(kind)
defs["get_capabilities_result"]["properties"]["export_profiles"] = {"$ref": "#/$defs/export_profile_catalog"}
phases = defs["phase_report"]["properties"]["phase"]["enum"]
if "export" not in phases: phases.append("export")
def methods(value):
    if isinstance(value, dict):
        enum = value.get("enum", [])
        if "get_capabilities" in enum:
            for name in results:
                if name not in enum: enum.append(name)
        for child in value.values(): methods(child)
    elif isinstance(value, list):
        for child in value: methods(child)
methods(defs)
for name in list(provenance["source_sha256"])+["src/runtime/export_job.cpp", "src/runtime/export_job.h"]:
    if (ROOT/name).is_file(): provenance["source_sha256"][name] = hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
path.write_text(json.dumps(schema, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
print(path)
