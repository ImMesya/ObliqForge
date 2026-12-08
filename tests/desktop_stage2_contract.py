"""Closed MCP/native Stage 2 schemas and production desktop routing checks."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("bridge_stage2", ROOT / "src/mcp/bridge.py")
BRIDGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BRIDGE)
SCHEMA = json.loads((ROOT / "api/v1.schema.json").read_text(encoding="utf-8"))
UUID = "33333333-3333-4333-8333-333333333333"
PARAMETERS = {
    "analyze_mesh": {"recipe": {"keep_components": ["component-abc"], "planes": [{"normal": [0, 1, 0], "offset": 0.2, "keep": "positive"}]}},
    "prepare_mesh": {"recipe": {"remove_components": [], "planes": []}},
    "optimize_mesh": {"triangle_budget": 10000},
    "unwrap_uv": {"resolution": 2048, "padding_px": 16},
    "bake_textures": {"resolution": 2048, "padding_px": 16, "maps": ["color", "normal", "ao"], "device_policy": "gpu_required", "allow_cpu_fallback": False, "ray_distance_ratio": 0.01, "cage_extrusion_ratio": 0.005, "ao_distance_ratio": 0.05, "samples": 32, "seed": 17},
    "export_asset": {"format": "both", "allow_unknown_scale": True, "scale": 1, "roughness": 0.8, "metallic": 0},
}


class Stage2Contract(unittest.TestCase):
    def arguments(self, operation):
        return {"project_id": UUID, "source_artifact_id": UUID, "idempotency_key": "stage2-test", "parameters": copy.deepcopy(PARAMETERS[operation])}

    def test_processing_mcp_and_native_requests_agree(self):
        Draft202012Validator.check_schema(SCHEMA)
        native = Draft202012Validator(SCHEMA)
        for operation in PARAMETERS:
            with self.subTest(operation=operation):
                tool = BRIDGE.BY_NAME[operation]
                self.assertEqual(tool.input_schema, SCHEMA["$defs"]["mcp_" + operation + "_params"])
                args = self.arguments(operation)
                BRIDGE.VALIDATORS[operation].validate(args)
                native.validate({"jsonrpc": "2.0", "id": "test", "method": operation, "params": {"api_version": 1, **args}})
                self.assertFalse(tool.annotations.read_only_hint)
                self.assertFalse(tool.annotations.open_world_hint)

    def test_extra_paths_and_commands_rejected(self):
        for operation in PARAMETERS:
            for level in ("top", "parameters"):
                with self.subTest(operation=operation, level=level):
                    args = self.arguments(operation)
                    target = args if level == "top" else args["parameters"]
                    target["executable"] = "unapproved.exe"
                    self.assertFalse(BRIDGE.VALIDATORS[operation].is_valid(args))

    def test_explicit_scale_device_and_maps(self):
        for field, bad_value in (("allow_unknown_scale", False), ("scale", 0), ("metallic", 1.1)):
            args = self.arguments("export_asset");args["parameters"][field] = bad_value
            self.assertFalse(BRIDGE.VALIDATORS["export_asset"].is_valid(args))
        for field, bad_value in (("device_policy", "cuda_if_possible"), ("maps", ["ai_albedo"]), ("maps", ["normal", "normal"]), ("samples", 513), ("ray_distance_ratio", 0.26)):
            args = self.arguments("bake_textures");args["parameters"][field] = bad_value
            self.assertFalse(BRIDGE.VALIDATORS["bake_textures"].is_valid(args))

    def test_recipe_and_resolution_are_typed(self):
        for recipe in ({"delete_largest": True}, {"planes": [{"normal": [1, 0], "offset": 0, "keep": "positive"}]}, {"remove_components": ["a", "a"]}):
            args = self.arguments("prepare_mesh");args["parameters"]["recipe"] = recipe
            self.assertFalse(BRIDGE.VALIDATORS["prepare_mesh"].is_valid(args))
        for resolution in (1024, 4095, "2048"):
            args = self.arguments("unwrap_uv");args["parameters"]["resolution"] = resolution
            self.assertFalse(BRIDGE.VALIDATORS["unwrap_uv"].is_valid(args))

    def test_desktop_uses_worker_only(self):
        controller = (ROOT / "src/desktop/controller.cpp").read_text(encoding="utf-8")
        panel = "\n".join(
            (ROOT / "src/desktop" / name).read_text(encoding="utf-8")
            for name in ("ProcessingPanel.qml", "StudioLegacyExport.qml")
        )
        for operation in PARAMETERS:
            self.assertIn('"' + operation + '"', controller)
            self.assertIn('"' + operation + '"', panel)
        self.assertIn('"parameters",QJsonObject::fromVariantMap(parameters)', controller)
        for code in (controller, panel, (ROOT / "src/mcp/bridge.py").read_text(encoding="utf-8")):
            self.assertNotIn("QProcess", code)
            self.assertNotIn("subprocess", code)


if __name__ == "__main__":
    unittest.main(verbosity=2)
