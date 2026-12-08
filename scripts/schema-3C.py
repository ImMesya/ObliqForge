"""Versioned photo-mask DTO additions; retained API lanes and provenance are preserved."""
import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bridge3c", ROOT / "src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
path = ROOT / "api/v1.schema.json"
schema = json.loads(path.read_text(encoding="utf-8"))
defs = schema["$defs"]
model_result = defs.setdefault("artifact_info_model_result", copy.deepcopy(defs["artifact_info_result"]))
provenance = schema["x-provenance"]
provenance.setdefault("legacy_iteration_3B1_source_sha256", copy.deepcopy(provenance["source_sha256"]))
provenance["stage_3C_note"] = "Typed local photo-mask sets, EXIF-upright masks and explicit immutable reconstruction bindings. Metadata only; source hashes do not qualify backend execution or geometry."

obj = bridge.object_schema
sha = bridge.SHA256
identifier = bridge.ID
integer = {"type": "integer", "minimum": 0}
dimension = {"type": "integer", "minimum": 1, "maximum": 67108864}
version = {"type": "integer", "const": 1}
frame = {"const": "exif-upright-v1"}
transfer_image = {"oneOf": [
    obj({"image_id": sha, "state": {"const": "unmasked"}}),
    obj({"image_id": sha, "state": {"const": "masked"}, "mask_path": bridge.PATH,
        "mask_sha256": sha, "binary_policy": {"const": "strict"}},
        ["image_id", "state", "mask_path", "mask_sha256"]),
    obj({"image_id": sha, "state": {"const": "masked"}, "mask_path": bridge.PATH,
        "mask_sha256": sha, "binary_policy": {"const": "threshold"},
        "threshold": {"type": "integer", "minimum": 1, "maximum": 255}})]}
defs["photo_mask_transfer_manifest"] = obj({"schema_version": version, "coordinate_frame": frame,
    "name": {"type": "string", "maxLength": 200}, "parent": bridge.ARTIFACT_REFERENCE,
    "images": {"type": "array", "minItems": 1, "maxItems": 10000, "items": transfer_image}},
    ["schema_version", "coordinate_frame", "images"])
defs["photo_mask_transfer_manifest"]["description"] = "Local handoff only, not an RPC payload. Worker verifies every current image ID exactly once, strict PNG/header/dimensions/orientation, allowed roots and SHA; published versions are immutable. Image pixel arrays and base64 are not allowed."
page_fields = {"total": {"type": "integer", "minimum": 0, "maximum": 10000},
               "next_offset": {"type": ["integer", "null"], "minimum": 0}}
photo_fields = {"image_id": sha, "sha256": sha, "file": {"type": "string"},
    "display_path": {"type": "string"}, "thumbnail_path": {"type": ["string", "null"]},
    "width": dimension, "height": dimension, "raw_width": dimension, "raw_height": dimension,
    "qt_orientation": {"type": "integer", "minimum": 0, "maximum": 7}, "coordinate_frame": frame,
    "display_name": {"type": "string"}, "source_alias_count": integer}
defs["photo_record"] = obj(photo_fields, ["image_id", "sha256", "display_path", "width", "height", "raw_width", "raw_height", "qt_orientation", "coordinate_frame"])
defs["photo_mask_entry"] = obj({**photo_fields, "state": {"enum": ["masked", "unmasked"]},
    "mask_path": {"type": "string"}, "mask_sha256": sha, "path": {"type": "string"},
    "pixel_sha256": sha, "binary_policy": {"enum": ["strict", "threshold"]}, "threshold": {"type": ["integer", "null"], "minimum": 1, "maximum": 255}},
    ["image_id", "width", "height", "qt_orientation", "state"])
defs["photo_mask_entry"]["additionalProperties"] = True
defs["photo_mask_entry"]["allOf"] = [{"if": {"properties": {"state": {"const": "masked"}}},
    "then": {"required": ["mask_path", "mask_sha256"]}, "else": {"not": {"anyOf": [{"required": ["mask_path"]}, {"required": ["mask_sha256"]}]}}}]
defs["photo_mask_entry"]["allOf"].append({"if": {"properties": {"binary_policy": {"const": "threshold"}}, "required": ["binary_policy"]},
    "then": {"required": ["threshold"], "properties": {"threshold": {"type": "integer", "minimum": 1, "maximum": 255}}}})
mask_summary = {"artifact_id": identifier, "manifest_sha256": sha, "name": {"type": "string"},
    "revision": {"type": "integer", "minimum": 1}, "content_sha256": sha,
    "parent_artifact_id": {"type": ["string", "null"]}, "coordinate_frame": frame,
    "image_count": integer, "created_utc": {"type": "string"}, "integrity": {"$ref": "#/$defs/integrity_summary"}}
results = {
    "list_photos": obj({"api_version": version, "photos": {"type": "array", "maxItems": 100, "items": {"$ref": "#/$defs/photo_record"}}, **page_fields}),
    "list_mask_sets": obj({"api_version": version, "mask_sets": {"type": "array", "maxItems": 100,
        "items": obj({"artifact_id": identifier, "manifest_sha256": sha, "name": {"type": "string"},
            "revision": {"type": "integer", "minimum": 1}, "mask_content_sha256": sha,
            "state": {"type": "string"}, "integrity": {"$ref": "#/$defs/integrity_summary"}})}, **page_fields}),
    "mask_set_info": obj({"api_version": version, **mask_summary,
        "images": {"type": "array", "maxItems": 100, "items": {"$ref": "#/$defs/photo_mask_entry"}}, **page_fields},
        ["api_version", "artifact_id", "manifest_sha256", "revision", "coordinate_frame", "images", "total", "next_offset", "integrity"]),
    "plan_mask_import": obj({"api_version": version, "directory": {"type": "string"}, "coordinate_frame": frame,
        "images": {"type": "array", "maxItems": 100, "items": obj({**photo_fields,
            "mapping_status": {"enum": ["matched", "missing", "ambiguous", "invalid"]},
            "mask_path": {"type": "string"}, "mask_sha256": sha, "mask_width": dimension, "mask_height": dimension,
            "error": {"type": "string"}}, ["image_id", "sha256", "width", "height", "mapping_status"])},
        **page_fields, "missing_policy": {"type": "string"}, "candidate_manifest": obj({"path": {"type": "string"}, "sha256": sha})},
        ["api_version", "directory", "coordinate_frame", "images", "total", "next_offset"]),
}
methods = ["list_photos", "plan_mask_import", "import_mask_set", "edit_mask_set", "list_mask_sets", "mask_set_info", "export_mask_set"]
for name in methods:
    tool_schema = copy.deepcopy(bridge.BY_NAME[name].input_schema)
    defs["mcp_" + name + "_params"] = tool_schema
    native = copy.deepcopy(tool_schema)
    native["properties"]["api_version"] = version
    native["required"].append("api_version")
    defs[name + "_params"] = native
    request = copy.deepcopy(defs["list_jobs_request"])
    request["properties"]["method"] = {"const": name}
    request["properties"]["params"] = {"$ref": "#/$defs/" + name + "_params"}
    defs[name + "_request"] = request
    defs[name + "_result"] = copy.deepcopy(results.get(name, defs["import_photos_result"]))
    response = copy.deepcopy(defs["import_photos_response"])
    response["properties"]["result"] = {"$ref": "#/$defs/" + name + "_result"}
    defs[name + "_response"] = response
    schema["x-methods"][name] = {"request": {"$ref": "#/$defs/" + name + "_request"},
        "response": {"$ref": "#/$defs/" + name + "_response"}, "mcp_input": {"$ref": "#/$defs/mcp_" + name + "_params"}}
    for target, field, suffix in (("request", "oneOf", "_request"), ("success_response", "anyOf", "_response")):
        ref = {"$ref": "#/$defs/" + name + suffix}
        if ref not in defs[target][field]:
            defs[target][field].append(ref)

for name in ("plan_pipeline", "reconstruct"):
    defs["mcp_" + name + "_params"] = copy.deepcopy(bridge.BY_NAME[name].input_schema)
    native = defs[name + "_params"]
    native["properties"].update({"mask_set": bridge.ARTIFACT_REFERENCE, "mask_mode": bridge.MASK_MODE})
    native["allOf"] = copy.deepcopy(bridge.BY_NAME[name].input_schema["allOf"])

def extend_enums(value):
    if isinstance(value, dict):
        enum = value.get("enum", [])
        if "cpu-roi-off-v1" in enum:
            for item in ("cpu-masks-v1", "cuda-masks-v1"):
                if item not in enum: enum.append(item)
        if "get_capabilities" in enum:
            for item in methods:
                if item not in enum: enum.append(item)
        if "reconstruct" in enum and "import" in enum:
            for item in ("import_mask_set", "edit_mask_set", "export_mask_set"):
                if item not in enum: enum.append(item)
        if "asset_export" in enum and "photo_mask_set" not in enum:
            enum.append("photo_mask_set")
        for child in value.values(): extend_enums(child)
    elif isinstance(value, list):
        for child in value: extend_enums(child)
extend_enums(defs)
defs["get_capabilities_result"]["properties"]["photo_masks"] = {"type": "object", "description": "Local mask frame, allowlisted transfer/export roots and stage-specific support; availability is not execution qualification."}
defs["photo_mask_stage_support"] = {"type": "array", "maxItems": 5, "items": obj({
    "id": {"enum": ["feature_cpu", "orientation_warp_cpu", "dense_cpu", "dense_cuda", "texturing_cpu"]},
    "label": {"type": "string"}, "implemented": {"type": "boolean"},
    "execution_status": {"enum": ["unverified", "passed", "failed"]}, "scope": {"type": "string"},
    "evidence": {"type": ["object", "array", "string"]}}, ["id", "label", "implemented", "execution_status", "scope"])}
defs["get_capabilities_result"]["properties"]["photo_masks"]["properties"] = {
    "stage_support": {"$ref": "#/$defs/photo_mask_stage_support"}, "camera_limits": {"type": "string"}}
defs["artifact_record"]["properties"].update({"name": {"type": "string"}, "revision": {"type": "integer", "minimum": 1}, "mask_content_sha256": sha})
defs["photo_mask_set_manifest"] = {"type": "object", "properties": {
    "kind": {"const": "photo_mask_set"}, "coordinate_frame": frame, "entries_path": {"const": "mask-set.json"},
    "schema_version": version, "artifact_id": identifier, "manifest_sha256": sha, "content_sha256": sha},
    "required": ["schema_version", "artifact_id", "kind", "files", "coordinate_frame", "entries_path", "content_sha256"], "additionalProperties": True}
manifest = model_result["properties"]["manifest"]["anyOf"]
if {"$ref": "#/$defs/photo_mask_set_manifest"} not in manifest:
    manifest.append({"$ref": "#/$defs/photo_mask_set_manifest"})
defs["artifact_info_photo_mask_result"] = obj({"api_version": version, **mask_summary, **page_fields,
    "details_method": {"const": "mask_set_info"}}, ["api_version", "artifact_id", "manifest_sha256", "coordinate_frame", "details_method", "integrity"])
defs["artifact_info_result"] = {"anyOf": [{"$ref": "#/$defs/artifact_info_model_result"}, {"$ref": "#/$defs/artifact_info_photo_mask_result"}]}
for phase in ("photo_masks", "masks"):
    if phase not in defs["phase_report"]["properties"]["phase"]["enum"]:
        defs["phase_report"]["properties"]["phase"]["enum"].append(phase)
defs["plan_pipeline_result"]["properties"].update({
    "mask_mode": bridge.MASK_MODE, "mask_set": {"type": ["object", "null"]},
    "photo_masks": {"type": "object"}, "mask_support": {"type": "object"},
    "affected_stages": {"type": "array", "items": {"type": "string"}},
    "supported_camera_models": {"type": "array", "items": {"type": "string"}},
    "new_sfm_required": {"type": "boolean"}})
defs["plan_pipeline_result"]["properties"]["photo_masks"]["properties"] = {
    "stage_support": {"$ref": "#/$defs/photo_mask_stage_support"}, "camera_limits": {"type": "string"}}
for file in list(provenance["source_sha256"]) + ["src/runtime/photo_mask_job.cpp", "src/runtime/photo_mask_job.h", "src/photo_masks/mask_image.cpp", "src/photo_masks/mask_image.h", "src/photo_masks/photo_orientation.cpp", "src/photo_masks/photo_orientation.h", "src/runtime/cli.cpp"]:
    if (ROOT / file).exists():
        provenance["source_sha256"][file] = hashlib.sha256((ROOT / file).read_bytes()).hexdigest()
path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(path)
