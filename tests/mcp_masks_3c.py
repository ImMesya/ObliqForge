"""Bounded metadata-only schema regression; no worker jobs or image disclosure."""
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
spec = importlib.util.spec_from_file_location("mask_bridge", ROOT / "src/mcp/bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    schema = json.loads((ROOT / "api/v1.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    identifier = "1bdf4b78-e2c2-4e24-b8ec-123456789abc"
    project = {"project_id": identifier}
    ref = {"artifact_id": identifier, "manifest_sha256": "a" * 64}
    base = {**project, "profile": "cuda-masks-v1", "fixture": "custom"}
    edit = {"image_id": "b" * 64, "operation": "brush", "mode": "exclude", "radius_px": 2.5,
            "points": [[1.5, 2.5], [8.5, 9.5]]}
    good = {
        "list_photos": {**project, "offset": 0, "limit": 50},
        "plan_mask_import": {**project, "directory": "D:/allowed/masks", "offset": 0, "limit": 50},
        "import_mask_set": {**project, "manifest_path": "D:/allowed/masks/transfer.json", "manifest_sha256": "c" * 64, "idempotency_key": "import-3c"},
        "edit_mask_set": {**project, "parent": ref, "edits": [edit], "idempotency_key": "edit-3c"},
        "list_mask_sets": project,
        "mask_set_info": {**project, **ref, "offset": 0, "limit": 25},
        "export_mask_set": {**project, **ref, "output_directory": "D:/allowed/new-mask-export", "idempotency_key": "export-3c"},
        "plan_pipeline": {**base, "mask_set": ref},
        "reconstruct": {**base, "mask_set": ref, "idempotency_key": "reconstruct-3c"},
    }
    rows = []
    def test(name, method, value, expected):
        valid = bridge.VALIDATORS[method].is_valid(value)
        assert valid == expected, (name, list(bridge.VALIDATORS[method].iter_errors(value)))
        native = {**value, "api_version": 1}
        native_schema = {**schema, "$ref": "#/$defs/" + method + "_params"}
        native_schema.pop("anyOf", None)
        assert Draft202012Validator(native_schema).is_valid(native) == expected, name + ": native/MCP mismatch"
        rows.append({"case": name, "method": method, "expected_valid": expected, "passed": True})
    try:
        for method, value in good.items():
            test(method + ":typed-positive", method, value, True)
            test(method + ":reject-arbitrary-code", method, {**value, "script": "print(1)"}, False)
            assert schema["$defs"]["mcp_" + method + "_params"] == bridge.BY_NAME[method].input_schema
        for mode in ("full", "unmasked"):
            value = {**base, "mask_mode": mode}
            if mode == "full": value["mask_set"] = ref
            test("explicit-mode-" + mode, "plan_pipeline", value, True)
        test("mask-profile-no-implicit-fallback", "plan_pipeline", base, False)
        test("unmasked-cannot-carry-mask-set", "plan_pipeline", {**base, "mask_set": ref, "mask_mode": "unmasked"}, False)
        test("historical-Buddha-not-reconstructed", "plan_pipeline", {**base, "mask_set": ref, "fixture": "buddha"}, False)
        for profile in ("cpu", "cuda", "cpu-roi-off-v1", "cuda-roi-off-v1"):
            test(profile + ":legacy-unchanged", "plan_pipeline", {**base, "profile": profile}, True)
            test(profile + ":reject-silent-mask-ignore", "plan_pipeline", {**base, "profile": profile, "mask_set": ref}, False)
        for operation in ("reset", "invert", "unmasked"):
            value = {**good["edit_mask_set"], "edits": [{"image_id": "b" * 64, "operation": operation}]}
            test(operation + ":typed-edit", "edit_mask_set", value, True)
            value["edits"][0]["radius_px"] = 2
            test(operation + ":reject-unused-params", "edit_mask_set", value, False)
        polygon = {"image_id": "b" * 64, "operation": "polygon", "mode": "restore", "points": [[0, 0], [3, 1], [1, 5]]}
        test("polygon-filled", "edit_mask_set", {**good["edit_mask_set"], "edits": [polygon]}, True)
        for key, value in (("radius_px", 0), ("radius_px", 8193), ("mode", "threshold"), ("image_id", identifier), ("points", [[-1, 2]]), ("points", [])):
            invalid = copy.deepcopy(edit); invalid[key] = value
            test("brush-reject-" + key + "-" + str(value), "edit_mask_set", {**good["edit_mask_set"], "edits": [invalid]}, False)
        for value in (0, 101): test("bounded-page-" + str(value), "list_photos", {**project, "limit": value}, False)
        test("SHA-case-exact", "mask_set_info", {**project, "artifact_id": identifier, "manifest_sha256": "A" * 64}, False)
        assert bridge.MAX_METADATA == 256 * 1024
        assert bridge.MAX_REQUEST == 64 * 1024
        try:
            bridge.metadata_text({"text": "я" * (128 * 1024)})
            raise AssertionError("Oversized UTF-8 response was accepted")
        except bridge.BridgeError as error:
            assert error.code == "RESPONSE_LIMIT"
        rows.append({"case": "unchanged-256KiB-UTF8-metadata-limit", "passed": True})
        for method in good:
            assert "image" not in bridge.BY_NAME[method].output_schema["properties"]
        report = {"state": "passed", "count": len(rows), "cases": rows, "worker_jobs_submitted": 0,
                  "images_disclosed": 0, "methods": len(bridge.TOOLS), "metadata_limit": bridge.MAX_METADATA,
                  "source_sha256": {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                     for name in ("src/mcp/bridge.py", "api/v1.schema.json", "tests/mcp_masks_3c.py")}}
    except Exception as error:
        report = {"state": "failed", "error": repr(error), "cases": rows}
    (args.output/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(args.output/"report.json")
    return 0 if report["state"] == "passed" else 1

if __name__ == "__main__":
    raise SystemExit(main())
