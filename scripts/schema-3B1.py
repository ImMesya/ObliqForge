"""Update only the typed clearance/reuse API lane and current source provenance."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bridge", ROOT / "src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
path = ROOT / "api/v1.schema.json"
schema = json.loads(path.read_text(encoding="utf-8"))
defs = schema["$defs"]
provenance = schema["x-provenance"]
provenance.setdefault("legacy_iteration_3B_source_sha256", copy.deepcopy(provenance["source_sha256"]))
provenance["iteration_3B1_note"] = "Explicit verified export/native-geometry reuse and versioned final-UV clearance with distinct required padding, dilation and guard. Source hashes do not qualify runtime execution or fidelity."
for suffix in ("params", "request", "result", "response"):
    defs["lod_generate_" + suffix] = json.loads(json.dumps(defs["remesh_quad_" + suffix]).replace("remesh_quad", "lod_generate"))
defs["mcp_lod_generate_params"] = copy.deepcopy(bridge.BY_NAME["lod_generate"].input_schema)
defs["mcp_unwrap_uv_params"] = copy.deepcopy(bridge.BY_NAME["unwrap_uv"].input_schema)
native = copy.deepcopy(bridge.PROCESSING_PARAMETERS["lod_generate"])
native["required"] = ["levels"]
for name in ("uv", "bake", "export", "switching"):
    native["properties"][name]["required"] = []
    native["properties"][name].pop("anyOf", None)
defs["lod_generate_params"]["properties"]["parameters"] = native
schema["x-methods"]["lod_generate"] = {
    "request": {"$ref": "#/$defs/lod_generate_request"},
    "response": {"$ref": "#/$defs/lod_generate_response"},
    "mcp_input": {"$ref": "#/$defs/mcp_lod_generate_params"}}
for name, field, ref in (("request", "oneOf", "lod_generate_request"), ("success_response", "anyOf", "lod_generate_response")):
    value = {"$ref": "#/$defs/" + ref}
    if value not in defs[name][field]:
        defs[name][field].append(value)

def extend_enums(value):
    if isinstance(value, dict):
        values = value.get("enum", [])
        if "remesh_quad" in values:
            for item in ["lod_generate"] + (["lod_optimize"] if "import" in values else []):
                if item not in values:
                    values.append(item)
        if "asset_export" in values and "lod_set" not in values:
            values.append("lod_set")
        for child in value.values():
            extend_enums(child)
    elif isinstance(value, list):
        for child in value:
            extend_enums(child)
extend_enums(defs)
defs["get_capabilities_result"]["properties"]["lod"] = {"type": "object"}
if "lod" not in defs["phase_report"]["properties"]["phase"]["enum"]:
    defs["phase_report"]["properties"]["phase"]["enum"].append("lod")
defs["lod_set_manifest"] = {
    "type": "object", "properties": {"schema_version": {"const": 1}, "kind": {"const": "lod_set"},
        "lods_path": {"const": "lods.json"}, "lods": {"type": "object"}, "files": {"type": "object"}},
    "required": ["schema_version", "kind", "artifact_id", "job_id", "files", "lods_path", "lods", "validation"],
    "additionalProperties": True}
manifest_options = defs["artifact_info_result"]["properties"]["manifest"]["anyOf"]
ref = {"$ref": "#/$defs/lod_set_manifest"}
if ref not in manifest_options:
    manifest_options.append(ref)
def extend_clearance(value):
    if isinstance(value, dict):
        props=value.get("properties", {})
        if "uv_profile" in props and "padding_px" in props:
            props.update(copy.deepcopy(bridge.UV_FIELDS))
        enum=value.get("enum", [])
        if "smart66-concave-v2" in enum and "smart66-clearance-v1" not in enum:
            enum.append("smart66-clearance-v1")
        for item in value.values(): extend_clearance(item)
    elif isinstance(value, list):
        for item in value: extend_clearance(item)
extend_clearance(defs)
for file in list(provenance["source_sha256"]) + ["src/runtime/lod_job.cpp"]:
    provenance["source_sha256"][file] = hashlib.sha256((ROOT / file).read_bytes()).hexdigest()
path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(path)
