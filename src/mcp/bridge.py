"""Official MCP stdio adapter. Only the independently started worker owns jobs."""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import re
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, ImageContent, ListToolsResult, TextContent, Tool, ToolAnnotations
from websockets.asyncio.client import connect

API_VERSION = 1
MAX_METADATA = 256 * 1024
MAX_PREVIEW = 1024 * 1024
MAX_WIRE = 2 * 1024 * 1024
MAX_REQUEST = 64 * 1024
ID = {"type": "string", "pattern": "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"}
PATH = {"type": "string", "minLength": 1, "maxLength": 4096}
KEY = {"type": "string", "minLength": 1, "maxLength": 128}
PROFILE = {"type": "string", "enum": ["cpu", "cuda", "cpu-roi-off-v1", "cuda-roi-off-v1", "cpu-masks-v1", "cuda-masks-v1"]}
FIXTURE = {"type": "string", "enum": ["custom", "buddha"]}
PROJECT = {"project_id": ID}
JOB = {**PROJECT, "job_id": ID}
PIPELINE = {**PROJECT, "profile": PROFILE, "fixture": FIXTURE}
MESH_OPTIONS = {
    "mesh_profile": {"type": "string", "enum": ["balanced", "game", "quality"], "default": "balanced"},
    "triangle_limit": {"type": "integer", "minimum": 500, "maximum": 1000000},
    "texture_size": {"type": "integer", "enum": [1024, 2048, 4096]},
}


def object_schema(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required, "additionalProperties": False}


# The worker owns the versioned DTO inside result; the transport envelope is closed.
OUTPUT = object_schema({"api_version": {"type": "integer", "const": API_VERSION},
                        "result": {"type": "object"}})

COMPONENT_IDS = {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 128}, "uniqueItems": True, "maxItems": 4096}
PLANE = object_schema({"normal": {"type": "array", "items": {"type": "number", "minimum": -1000000, "maximum": 1000000}, "minItems": 3, "maxItems": 3,
                                   "description": "Nonzero source-frame normal; magnitude is checked by the worker."},
                       "offset": {"type": "number", "minimum": -1000000000, "maximum": 1000000000}, "keep": {"type": "string", "enum": ["positive", "negative"]}})
RECIPE = object_schema({"keep_components": COMPONENT_IDS, "remove_components": COMPONENT_IDS,
                        "planes": {"type": "array", "items": PLANE, "maxItems": 12}}, [])
RESOLUTION = {"type": "integer", "enum": [2048, 4096, 8192]}
PADDING = {"type": "integer", "minimum": 2, "maximum": 128}
UV_PROFILE = {"type": "string", "enum": ["legacy-smart66-v1", "smart89-concave-v2", "angle-seams-v2", "smart66-concave-v2", "smart66-clearance-v1"], "default": "legacy-smart66-v1"}
UV_FIELDS = {"uv_profile": UV_PROFILE, "padding_px": PADDING,
    "required_padding_px": {**PADDING, "description": "New clearance profile only; alias of required padding_px, both must agree."},
    "bake_dilation_px": {"type": "integer", "minimum": 0, "maximum": 128, "description": "New clearance profile only; defaults to required padding and cannot exceed it."},
    "packing_guard_px": {"type": "integer", "minimum": 0, "maximum": 16, "description": "New clearance profile only; extra builder margin per side, never changes required gap or bake dilation."}}
ARTIFACT_REFERENCE = object_schema({"artifact_id": ID, "manifest_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}})
SHA256 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
MASK_MODE = {"type": "string", "enum": ["full", "unmasked"]}
PIPELINE.update({"mask_set": ARTIFACT_REFERENCE, "mask_mode": MASK_MODE})
PAGE = {"offset": {"type": "integer", "minimum": 0, "maximum": 10000},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100}}
MASK_POINT = {"type": "array", "minItems": 2, "maxItems": 2,
              "items": {"type": "number", "minimum": 0, "maximum": 67108864}}
MASK_EDIT = {"oneOf": [
    object_schema({"image_id": SHA256, "operation": {"enum": ["reset", "invert", "unmasked"]}}),
    object_schema({"image_id": SHA256, "operation": {"const": "brush"},
                   "mode": {"enum": ["exclude", "restore"]},
                   "radius_px": {"type": "number", "minimum": 0.5, "maximum": 8192},
                   "points": {"type": "array", "minItems": 1, "maxItems": 4096, "items": MASK_POINT}}),
    object_schema({"image_id": SHA256, "operation": {"const": "polygon"},
                   "mode": {"enum": ["exclude", "restore"]},
                   "points": {"type": "array", "minItems": 3, "maxItems": 4096, "items": MASK_POINT}})]}
SHADING_POLICY = {"type": "string", "enum": ["preserve", "smooth"], "default": "preserve"}
BAKE_DEVICE_POLICIES = ["cpu_only", "gpu_required", "gpu_preferred", "cuda_required", "hip_required"]
PROCESSING_PARAMETERS = {
    "analyze_mesh": object_schema({"recipe": RECIPE}, []),
    "prepare_mesh": object_schema({"recipe": RECIPE}),
    "optimize_mesh": object_schema({"triangle_budget": {"type": "integer", "minimum": 1, "maximum": 10000000}}),
    "remesh_quad": object_schema({
        "target_faces": {"type": "integer", "minimum": 16, "maximum": 1000000},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 17},
        "preserve_boundary": {"type": "boolean", "default": True},
        "preserve_sharp": {"type": "boolean", "default": False},
        "symmetry": {"type": "boolean", "default": False, "description": "Explicit X-axis symmetry only when true; false does not impose symmetry."},
        "shading_policy": {"type": "string", "enum": ["smooth", "flat"], "default": "smooth"}}, ["target_faces"]),
    "unwrap_uv": object_schema({"resolution": RESOLUTION, **UV_FIELDS,
                                "shading_policy": SHADING_POLICY}, ["resolution"]),
    "bake_textures": object_schema({
        "resolution": RESOLUTION, "padding_px": {"type": "integer", "minimum": 0, "maximum": 128},
        "maps": {"type": "array", "items": {"type": "string", "enum": ["color", "normal", "ao"]}, "minItems": 1, "maxItems": 3, "uniqueItems": True},
        "device_policy": {"type": "string", "enum": BAKE_DEVICE_POLICIES},
        "allow_cpu_fallback": {"type": "boolean"},
        "ray_distance_ratio": {"type": "number", "minimum": 0, "maximum": 0.25},
        "cage_extrusion_ratio": {"type": "number", "minimum": 0, "maximum": 0.1},
        "ao_distance_ratio": {"type": "number", "minimum": 0.000001, "maximum": 1},
        "samples": {"type": "integer", "minimum": 1, "maximum": 512},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647}}),
    "export_asset": object_schema({"format": {"type": "string", "enum": ["glb", "obj", "both", "blend", "all"]},
        "allow_unknown_scale": {"type": "boolean", "const": True},
        "scale": {"type": "number", "minimum": 0.000001, "maximum": 1000000},
        "roughness": {"type": "number", "minimum": 0, "maximum": 1},
        "metallic": {"type": "number", "minimum": 0, "maximum": 1}}),
}
PROCESSING_DESCRIPTIONS = {
    "analyze_mesh": "Queue source-frame component analysis with stable IDs, area and bounds. Optional explicit recipe creates colored kept/removed preview; preview is not a prepared high-poly. Never assumes the largest component is the object.",
    "prepare_mesh": "Queue an immutable prepared high-poly from master/prepared source and explicit component/plane recipe. Planes use dot(normal, source_point)>=offset for positive, <= for negative. Cuts remain open. Does not modify master or rerun reconstruction.",
    "optimize_mesh": "Queue an independent triangle-budget derivative of a prepared high-poly. Every budget must use that prepared source, not another optimized variant. Actual count, shape error and quality status are reported; no exact count guarantee.",
    "remesh_quad": "Queue real native CPU QuadriFlow from a prepared high-poly, producing a new editable quad-dominant mesh and independently measured render surface. target_faces is approximate native face count, not triangle budget. Preserve boundaries by default, optional sharp preservation, symmetry false by default (true explicitly X axis), new mesh smooth/flat shading. Input high-poly and earlier variants are immutable. Returns job_id; worker survives client disconnect. Inspect actual quads/triangles/ngons, shape/topology limitations and device evidence. Does not promise animation edge flow, exact count or physical accuracy.",
    "unwrap_uv": "Queue a new versioned UV derivative of optimized triangular or native quad geometry. uv_profile defaults to legacy-smart66-v1; newer profiles must be explicitly selected. shading_policy defaults to preserve for UV-only comparisons; smooth creates a separate low-poly shading branch, invalidating tangents and normal bake without smoothing the source high-poly. Select lineage.quad_artifact_id for quads or lineage.optimized_artifact_id for triangles to repack without remeshing. No reconstruction or decimation. 8K is unqualified and never silently reduced. Inspect structured quality limitations and editable/render representation counts via artifact_info.",
    "bake_textures": "Queue color, OpenGL tangent normal and/or AO from prepared high-poly. GPU choice tries CUDA then HIP. cuda_required and hip_required pin one backend. Only gpu_preferred with allow_cpu_fallback permits CPU fallback. Inspect map reuse and device evidence in the job report.",
    "export_asset": "Queue GLB/OBJ/both/BLEND/all export from baked source with explicit arbitrary-scale acceptance and neutral roughness/metallic. For quad assets, all produces editable Quad OBJ and portable packed BLEND plus fixed-triangulation runtime GLB; GLB does not contain native quad topology. Worker validates independent reimport before ready. No arbitrary BLEND import is exposed. Returns paths/metadata, never model or texture bytes.",
}

PROCESSING_PARAMETERS["lod_generate"] = object_schema({
    "strategy": {"const": "independent_rebake"},
    "levels": {"type": "array", "minItems": 1, "maxItems": 3, "items": object_schema({
        "index": {"type": "integer", "minimum": 1, "maximum": 3},
        "target_triangles": {"type": "integer", "minimum": 1, "maximum": 10000000},
        "texture_resolution": {"type": "integer", "enum": [256, 512, 1024, 2048, 4096]},
        "uv": object_schema(UV_FIELDS, []),
        "reuse_export": ARTIFACT_REFERENCE,
        "source_geometry": ARTIFACT_REFERENCE},
        ["index", "target_triangles", "texture_resolution"])},
    "shading_policy": {"const": "smooth"},
    "hard_boundary_policy": {"const": "preserve_marked"},
    "uv": object_schema(UV_FIELDS, ["uv_profile"]),
    "bake": object_schema({key: value for key, value in PROCESSING_PARAMETERS["bake_textures"]["properties"].items()
                           if key not in {"resolution", "padding_px", "maps"}}),
    "export": object_schema({**PROCESSING_PARAMETERS["export_asset"]["properties"],
                              "format": {"enum": ["both", "glb"]}, "scale": {"const": 1}}),
    "switching": object_schema({"thresholds": {"type": "array", "minItems": 3, "maxItems": 3,
        "items": {"type": "number", "exclusiveMinimum": 0, "maximum": 1}},
        "hysteresis": {"type": "number", "minimum": 0, "maximum": 0.2}})})
for padding_schema in (PROCESSING_PARAMETERS["unwrap_uv"], PROCESSING_PARAMETERS["lod_generate"]["properties"]["uv"]):
    padding_schema["anyOf"] = [{"required": ["padding_px"]}, {"required": ["required_padding_px"]}]
PROCESSING_DESCRIPTIONS["lod_generate"] = (
    "Queue one independently owned LOD set from a verified asset_export LOD0 and its original prepared high-poly. "
    "Reuse LOD0 bytes; each new level decimates its native fixed surface independently, receives fresh UV and color/normal/AO "
    "baked directly from prepared high-poly, then separate GLB/triangle OBJ import and portable ZIP verification. "
    "Indices must be contiguous 1..N and budgets strictly decrease. Resolutions 256/512 are analytic fixture sizes; no 8K. "
    "Unit export transform only. Keep source material constants. Returns job_id immediately; disconnect never cancels. "
    "Per-level progress and verified stage cache survive parent retry. Quality limitations are preserved. "
    "No photogrammetry or QuadriFlow. Switching hints affect only the set, not geometry/maps. lods.json is ObliqForge's own schema.")
PROCESSING_DESCRIPTIONS["lod_generate"] += (
    " A level may explicitly reuse_export by artifact_id and original manifest_sha256, retaining its own maps and pinned version without member processing; "
    "or source_geometry to skip decimation and run only UV/bake/export. References must share this LOD0/high lineage, frame, shading and declared budget/resolution. "
    "These modes are mutually exclusive; reuse_export forbids a per-level UV override. smart66-clearance-v1 separates required padding, bake dilation and internal packing guard, "
    "with final serialized clearance verification. A guard changes the builder request, never the quality threshold.")

EXPORT_PROFILE = {"type": "string", "enum": ["fbx-static-interchange-v1", "fbx-unreal-static-v1"]}
FBX_PARAMETERS = object_schema({
    "format": {"const": "fbx"}, "export_profile": EXPORT_PROFILE,
    "units": {"oneOf": [
        object_schema({"mode": {"const": "source_units_unknown"}, "acknowledge": {"const": True, "type": "boolean"}}),
        object_schema({"mode": {"const": "user_declared_units"}, "meters_per_source_unit": {"type": "number", "exclusiveMinimum": 0}})]},
    "source_axes": {"enum": ["z_up_y_forward", "y_up_minus_z_forward"]},
    "uniform_scale": {"type": "number", "exclusiveMinimum": 0, "default": 1}},
    ["format", "export_profile", "units", "source_axes"])
# Preserve the original lane, including the previously captured LOD export schema.
PROCESSING_PARAMETERS["export_asset"] = {"oneOf": [PROCESSING_PARAMETERS["export_asset"], FBX_PARAMETERS]}
PROCESSING_DESCRIPTIONS["export_asset"] += (
    " The explicit format=fbx lane accepts an existing verified asset_export or complete lod_set and a fixed export_profile, units, source_axes and positive uniform_scale. "
    "It transfers the frozen runtime triangles/maps only: no reconstruction, remesh, decimation, UV or rebake. Profiles fix material and normal convention; "
    "unknown units require acknowledge=true, user_declared_units remain a declaration, not a measurement. Separate FBX reimport is required; Unreal import is separately qualified. "
    "Read list_export_profiles and plan_export first. Old formats/defaults are unchanged.")


def tool(name, description, properties, required=None, *, write=False, destructive=False):
    return Tool(name=name, description=description,
                input_schema=object_schema(properties, required), output_schema=OUTPUT,
                annotations=ToolAnnotations(read_only_hint=not write, destructive_hint=destructive,
                                            idempotent_hint=True, open_world_hint=False))


TOOLS = [
    tool("get_capabilities", "Get worker capabilities, fixed profile ROI policies, qualification status and recommended profiles. Candidate is not qualified; task success does not establish geometric accuracy. No computation.", {}),
    tool("list_export_profiles", "Read compact versioned export profiles, availability, fixed axes/material/normal policies and scoped qualification. No export or engine launch; Blender roundtrip and Unreal import are separate statuses.", {}),
    tool("plan_export", "Verify a registered asset_export or complete lod_set and read its FBX export plan: source identity/SHA, unit declaration, one shared transform, reused maps, required export/validation/packaging stages and warnings. No processing is started. Public parameters are typed, never Blender kwargs or executable paths.",
         {**PROJECT, "source_artifact_id": ID, "parameters": FBX_PARAMETERS}),
    tool("doctor", "Inspect local dependencies, profile availability and worker health. Installs nothing; does not run heavy CUDA qualification.", {}),
    tool("create_project", "Create a managed project under the worker's allowed write root. Reuse the same idempotency_key after an uncertain response.",
         {"path": PATH, "name": {"type": "string", "minLength": 1, "maxLength": 200}, "idempotency_key": KEY}, write=True),
    tool("open_project", "Open/register an existing project under allowed roots; does not reconstruct it.", {"path": PATH}, write=True),
    tool("list_projects", "List projects known to the local worker. Metadata only.", {}),
    tool("import_photos", "Queue copying and validating photos from allowed local files/directories; originals are unchanged. Returns job_id immediately. Never uploads photos.",
         {**PROJECT, "paths": {"type": "array", "items": PATH, "minItems": 1, "maxItems": 256}, "idempotency_key": KEY}, write=True),
    tool("import_mesh", "Snapshot and import a static self-contained FBX or GLB from an allowed local path. Embedded textures are supported. Returns a job ID; use its completed artifact as the optimization source.",
         {**PROJECT, "path": PATH, "idempotency_key": KEY}, write=True),
    tool("optimize_game_asset", "Optimize an imported static mesh, create UVs, bake color, normal and AO, and verify GLB and OBJ by reimport. gpu_preferred tries CUDA, HIP, then CPU. gpu_required excludes CPU. cuda_required and hip_required pin one backend. Poll job_status for quality limits and the artifact ID.",
         {**PROJECT, **MESH_OPTIONS, "source_artifact_id": ID, "idempotency_key": KEY,
          "bake_device": {"enum": BAKE_DEVICE_POLICIES}},
         ["project_id", "source_artifact_id", "idempotency_key"], write=True),
    tool("plan_pipeline", "Read the fixed-profile reconstruction plan, ROI policy, mask binding, affected stages and stage-specific support without computation. For a masks-v1 profile, provide a pinned mask_set or explicitly mask_mode=unmasked; old profiles reject mask fields. Timing/VRAM remain unknown unless measured. Capability is not proof of feature/dense/texturing execution.", PIPELINE, ["project_id", "profile", "fixture"]),
    tool("reconstruct", "Queue the real photograph-to-textured-master pipeline. Returns job_id immediately; the worker continues after this client closes. Reuse idempotency_key on reconnect.",
         {**PIPELINE, "idempotency_key": KEY}, ["project_id", "profile", "fixture", "idempotency_key"], write=True),
    tool("build_scan_model", "Build a finished static model from overlapping photographs in one worker job. Select an acquisition profile and output mesh profile (balanced by default), optionally a triangle limit and map size. On success artifact_id identifies the checked GLB/OBJ export; result.master_artifact_id identifies the scan master. Scale is unmeasured. Poll job_status for progress and quality limitations.",
         {**PIPELINE, **MESH_OPTIONS, "idempotency_key": KEY}, ["project_id", "profile", "fixture", "idempotency_key"], write=True),
    tool("build_reference_model", "Build a quality-limited textured model from named views. Include front, back, left_front and right_front. Left, right, top, bottom and high_angle provide additional silhouettes. Optional reference_calibration requires exactly eight centered, orthographic views at the named angles, with both obliques taken at 45 degrees horizontally. The common frame width is the full image width in the object's units. Returns a worker job for checked GLB, FBX, and OBJ.",
         {**PROJECT, "idempotency_key": KEY, **MESH_OPTIONS,
          "reference_calibration": {
              "type": "object", "additionalProperties": False,
              "required": ["width_mm", "depth_mm", "height_mm", "frame_width_mm"],
              "properties": {name: {"type": "number", "exclusiveMinimum": 0}
                             for name in ("width_mm", "depth_mm", "height_mm", "frame_width_mm")},
          }}, ["project_id", "idempotency_key"], write=True),
    tool("list_photos", "Read paginated stable image IDs, original SHA, raw/upright sizes, EXIF policy and local paths. Metadata only; never reads image bytes into the model. Prefer limit<=50.",
         {**PROJECT, **PAGE}, ["project_id"]),
    tool("plan_mask_import", "Preview a local PNG directory mapping to stable photo IDs or full original filenames including extensions. Reports matched/missing/ambiguous/invalid; missing never means unmasked. Strict binary preview rejects gray, color, alpha, wrong size or frame. Metadata only; no publication.",
         {**PROJECT, "directory": PATH, **PAGE}, ["project_id", "directory"]),
    tool("import_mask_set", "Queue verified immutable publication from a local transfer JSON manifest and its SHA. The manifest explicitly binds every project image as masked or unmasked; masks use EXIF-upright single-channel binary PNG,255 keep/0 ignore. Worker owns permanent writes and checks paths, hashes, dimensions and policy. Does not modify original photos or launch reconstruction; no base64/image upload.",
         {**PROJECT, "manifest_path": PATH, "manifest_sha256": SHA256, "idempotency_key": KEY}, write=True),
    tool("edit_mask_set", "Queue a new immutable child of a pinned mask version using typed CPU brush/polygon/reset/invert or explicit unmasked edits. Image IDs are original photo SHA256, not filenames. Coordinates are EXIF-upright image pixel edges, centers x+.5/y+.5; radius is image pixels. Parent and running reconstruction inputs stay unchanged. No arbitrary code or AI.",
         {**PROJECT, "parent": ARTIFACT_REFERENCE, "edits": {"type": "array", "minItems": 1, "maxItems": 512, "items": MASK_EDIT},
          "name": {"type": "string", "maxLength": 200}, "idempotency_key": KEY}, ["project_id", "parent", "edits", "idempotency_key"], write=True),
    tool("list_mask_sets", "Read paginated immutable mask versions and current integrity summaries. Does not load pixels; historical publication is separate from current usability.",
         {**PROJECT, **PAGE}, ["project_id"]),
    tool("mask_set_info", "Read current verified mask version metadata and a bounded page of photo/mask bindings. Returns local paths and SHA only, not pixels or stroke history; missing or corrupt published masks are errors. Optional expected manifest SHA pins the selected version.",
         {**PROJECT, "artifact_id": ID, "manifest_sha256": SHA256, **PAGE}, ["project_id", "artifact_id"]),
    tool("export_mask_set", "Queue a portable local copy of a pinned immutable mask version, binary PNGs and binding/import manifests into a new allowed output directory. Original images and published masks remain unchanged. No network transfer.",
         {**PROJECT, "artifact_id": ID, "manifest_sha256": SHA256, "output_directory": PATH, "idempotency_key": KEY}, write=True),
    tool("job_status", "Read current job state, stage and output references. Does not cancel or start work.", JOB),
    tool("list_jobs", "List recent jobs with compact phase-report summaries and a bounded page size. Use job_status for full reports; small pages keep metadata bounded.",
         {**PROJECT, "limit": {"type": "integer", "minimum": 1, "maximum": 100},
          "before": {"type": "string", "minLength": 1, "maxLength": 64, "description": "next_cursor returned by the preceding list_jobs page"}}, ["project_id"]),
    tool("job_events", "Read ordered project events after a cursor, bounded to 100 events. A gap must be handled by refreshing job_status.",
         {**PROJECT, "after": {"type": "integer", "minimum": 0, "maximum": 9007199254740991}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}, "job_id": ID}, ["project_id"]),
    tool("job_logs", "Read bounded log metadata or a byte range of an identified job log; paths cannot be used as log_id.",
         {**JOB, "log_id": {"type": "string", "minLength": 1, "maxLength": 512},
          "offset": {"type": "integer", "minimum": 0, "maximum": 9007199254740991}, "limit": {"type": "integer", "minimum": 1, "maximum": 65536}}, list(JOB)),
    tool("cancel_job", "Explicitly request cancellation of this job and its owned process tree. Poll job_status until confirmed cancelled; a disconnected reader never cancels work.",
         JOB, write=True, destructive=True),
    tool("retry_job", "Retry an interrupted/failed job from verified completed stages; invalid checkpoints rerun. Creates a new job and preserves earlier attempts.",
         {**JOB, "resume": {"type": "boolean", "const": True}, "idempotency_key": KEY}, write=True),
    tool("list_artifacts", "List recent artifact metadata. Set include_imports to also find earlier imported source models in older_imports.",
         {**PROJECT, "limit": {"type": "integer", "minimum": 1, "maximum": 100},
          "include_imports": {"type": "boolean"}}, ["project_id"]),
    tool("verify_artifact", "Queue a full current integrity check anchored to the original publication receipt. Returns job_id; inspect job_status.result.integrity state, effective_usability, timestamp and per-file hashes. Records a separate integrity event without rewriting historical job or quality status. Does not repair files or run photogrammetry/remesh/bake.",
         {**PROJECT, "artifact_id": ID, "idempotency_key": KEY}, write=True),
    tool("artifact_info", "Read artifact statistics, hashes, provenance and validation metadata. Does not return model or texture bytes.", {**PROJECT, "artifact_id": ID}),
    tool("get_preview", "Explicit image disclosure: read one existing PNG preview (maximum 1 MiB) into the MCP client, whose external model may process it. Requires bridge --allow-previews; never returns original photos or geometry.",
         {**PROJECT, "artifact_id": ID, "index": {"type": "integer", "minimum": 0, "maximum": 5}}),
]
TOOLS.extend(tool(name, PROCESSING_DESCRIPTIONS[name],
                  {**PROJECT, "source_artifact_id": ID, "idempotency_key": KEY, "parameters": parameters}, write=True)
             for name, parameters in PROCESSING_PARAMETERS.items())
BY_NAME = {t.name: t for t in TOOLS}
for name in ("plan_pipeline", "reconstruct", "build_scan_model"):
    BY_NAME[name].input_schema["allOf"] = [{
        "if": {"properties": {"profile": {"enum": ["cpu-masks-v1", "cuda-masks-v1"]}}, "required": ["profile"]},
        "then": {"properties": {"fixture": {"const": "custom"}}, "oneOf": [
            {"required": ["mask_set"], "properties": {"mask_mode": {"const": "full"}}},
            {"required": ["mask_mode"], "properties": {"mask_mode": {"const": "unmasked"}}, "not": {"required": ["mask_set"]}}]},
        "else": {"not": {"anyOf": [{"required": ["mask_set"]}, {"required": ["mask_mode"]}]}}}]
VALIDATORS = {t.name: Draft202012Validator(t.input_schema) for t in TOOLS}


class BridgeError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def metadata_text(envelope):
    # Bound the exact UTF-8 JSON text sent to the client, without formatting spaces.
    encoded = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_METADATA:
        raise BridgeError("RESPONSE_LIMIT", "Metadata response exceeds 256 KiB; use a smaller page")
    return encoded


class Worker:
    def __init__(self, runtime: Path, timeout=30.0):
        self.runtime = runtime.resolve(strict=True)
        self.timeout = timeout
        self.slots = asyncio.Semaphore(4)

    def discovery(self):
        path = self.runtime / "discovery.json"
        if path.stat().st_size > 16384:
            raise BridgeError("DISCOVERY_INVALID", "Worker discovery is too large")
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if type(data.get("api_version")) is not int or data["api_version"] != API_VERSION:
            raise BridgeError("API_VERSION", "Worker discovery API version is incompatible")
        parsed = urlsplit(data["url"])
        if (parsed.scheme != "ws" or parsed.hostname not in {"127.0.0.1", "::1"}
                or not parsed.port or parsed.path != "/rpc" or parsed.query or parsed.fragment
                or parsed.username is not None or parsed.password is not None):
            raise BridgeError("DISCOVERY_INVALID", "Worker must be a numeric loopback ws:// endpoint at /rpc")
        token_path = Path(data["token_file"])
        if not token_path.is_absolute():
            raise BridgeError("DISCOVERY_INVALID", "Worker token path must be absolute")
        token_path = token_path.resolve(strict=True)
        if not token_path.is_relative_to(self.runtime) or token_path.stat().st_size > 4096:
            raise BridgeError("DISCOVERY_INVALID", "Worker token must be a bounded file inside the runtime directory")
        token = token_path.read_text(encoding="utf-8-sig").strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-+/=]{32,1024}", token):
            raise BridgeError("DISCOVERY_INVALID", "Invalid worker token format")
        return data["url"], token

    async def call(self, method, arguments):
        # Re-read discovery for every call so restart and token rotation are supported.
        # A fresh request is never retried automatically: idempotency belongs to worker.
        if self.slots.locked():
            raise BridgeError("REQUEST_LIMIT", "At most four worker requests may be active; retry later")
        async with self.slots:
            try:
                url, token = self.discovery()
                request_id = str(uuid.uuid4())
                request = {"jsonrpc": "2.0", "id": request_id, "method": method,
                           "params": {"api_version": API_VERSION, **arguments}}
                wire = json.dumps(request, ensure_ascii=False, allow_nan=False)
                if len(wire.encode("utf-8")) > MAX_REQUEST:
                    raise BridgeError("REQUEST_LIMIT", "Worker request exceeds 64 KiB")
                async with asyncio.timeout(max(self.timeout, 120.0) if method == "plan_export" else self.timeout):
                    async with connect(url, additional_headers={"Authorization": "Bearer " + token},
                                       origin=None, proxy=None, compression=None, open_timeout=5,
                                       close_timeout=1, max_size=MAX_WIRE, max_queue=4) as ws:
                        await ws.send(wire)
                        response = json.loads(await ws.recv())
                if (not isinstance(response, dict) or response.get("jsonrpc") != "2.0"
                        or response.get("id") != request_id
                        or ("result" in response) == ("error" in response)):
                    raise BridgeError("WORKER_PROTOCOL", "Invalid worker JSON-RPC response")
                if "error" in response:
                    error = response["error"]
                    message = str(error.get("message", "Worker request failed"))[:2048].replace(token, "[redacted]")
                    raise BridgeError(error.get("code", "WORKER_ERROR"), message)
                result = response["result"]
                if (not isinstance(result, dict) or type(result.get("api_version")) is not int
                        or result["api_version"] != API_VERSION):
                    raise BridgeError("API_VERSION", "Worker result API version is incompatible")
                if method != "get_preview":
                    metadata_text({"api_version": API_VERSION, "result": result})
                return result
            except BridgeError:
                raise
            except TimeoutError:
                raise BridgeError("WORKER_TIMEOUT", "Worker response timed out; job state is unknown. Reconnect using the same idempotency_key.") from None
            except (OSError, ValueError, KeyError, TypeError):
                raise BridgeError("WORKER_UNAVAILABLE", "Cannot read/connect to the prepared local worker; start it explicitly and check discovery.") from None
            except Exception:
                # Transport exceptions may include request headers: never forward their repr.
                raise BridgeError("WORKER_TRANSPORT", "Local worker connection failed; no job cancellation was requested.") from None


def make_server(runtime: Path, *, allow_previews=False, timeout=30.0):
    worker = Worker(runtime, timeout)

    async def list_tools(ctx, params):
        return ListToolsResult(tools=TOOLS)

    async def call_tool(ctx, params):
        try:
            if params.name not in BY_NAME:
                raise BridgeError("UNKNOWN_TOOL", "Unknown or unimplemented tool")
            arguments = params.arguments if params.arguments is not None else {}
            errors = list(VALIDATORS[params.name].iter_errors(arguments))
            if errors:
                # Do not echo user-provided paths or arbitrary payloads into diagnostics.
                raise BridgeError("INVALID_ARGUMENTS", "Arguments do not match the advertised JSON Schema: " + errors[0].validator)
            if params.name == "get_preview" and not allow_previews:
                raise BridgeError("PREVIEW_DISABLED", "Explicit preview disclosure is disabled; enable --allow-previews in the local bridge configuration first")
            result = await worker.call(params.name, arguments)
            images = []
            if params.name == "get_preview":
                result = dict(result)
                encoded = result.pop("data", None)
                if result.get("mime_type") != "image/png" or not isinstance(encoded, str) or len(encoded) > ((MAX_PREVIEW + 2) // 3) * 4:
                    raise BridgeError("PREVIEW_INVALID", "Expected a bounded PNG preview")
                try:
                    decoded = base64.b64decode(encoded, validate=True)
                except ValueError:
                    raise BridgeError("PREVIEW_INVALID", "Invalid preview encoding") from None
                if not decoded.startswith(b"\x89PNG\r\n\x1a\n") or len(decoded) > MAX_PREVIEW:
                    raise BridgeError("PREVIEW_INVALID", "Expected a PNG preview of at most 1 MiB")
                if hashlib.sha256(decoded).hexdigest() != result.get("sha256"):
                    raise BridgeError("PREVIEW_INVALID", "Preview hash mismatch")
                images.append(ImageContent(type="image", data=encoded, mime_type="image/png"))
            envelope = {"api_version": API_VERSION, "result": result}
            serialized = metadata_text(envelope)
            return CallToolResult(content=[TextContent(type="text", text=serialized), *images],
                                  structured_content=envelope, is_error=False)
        except BridgeError as error:
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(
                {"api_version": API_VERSION, "error": {"code": error.code, "message": str(error)}}))], is_error=True)

    return Server("obliqforge", version="3D", on_list_tools=list_tools, on_call_tool=call_tool,
                  instructions="ObliqForge optimizes existing static game models locally. Use import_mesh with an FBX or GLB, then optimize_game_asset for preset-driven triangle reduction, new UVs, baked maps, and verified GLB/OBJ. Use artifact_info to inspect the result and the FBX profile tools for interchange. Photo-mask tools manage paginated local metadata and immutable EXIF-upright binary PNG sets without AI or image uploads. The masks-v1 reconstruction profiles require a pinned mask_set or explicit unmasked mode; verify feature, undistortion, dense and texturing evidence independently. Local reconstruction and asset jobs belong to an independently started worker. Tools queue registered-source analysis/preparation, triangle optimization, CPU QuadriFlow remeshing, UV, captured color/normal/AO baking, and GLB/OBJ/packed BLEND export. Explicit FBX profiles transfer existing fixed surfaces and maps with independent reimport; Unreal compatibility is a separate qualification. Long operations return job_id; reuse idempotency_key after a lost response and poll job_status. Closing this MCP connection never cancels work; cancel_job is explicit. Outputs contain metadata only unless get_preview explicitly discloses an existing image to the client/external model with local opt-in. Geometry, textures and exported files stay local. Use verify_artifact for a current receipt-anchored check; historical ready publication and geometric quality are separate from effective_usability. Corrupt results are blocked and never silently repaired. Unknown units require explicit acknowledgement; declared units are not measured dimensions. Ready publication does not imply every quality criterion passed. No network downloads, arbitrary code, shell execution, external executable paths or arbitrary BLEND import are provided.")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="Prepared worker runtime containing discovery.json")
    parser.add_argument("--allow-previews", action="store_true", help="Permit explicit get_preview image disclosure to the MCP client")
    args = parser.parse_args()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    server = make_server(args.runtime, allow_previews=args.allow_previews)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
