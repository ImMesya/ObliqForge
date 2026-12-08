"""Additive versioned unwrap contracts and structured 2.1 metadata."""
from __future__ import annotations

import copy
import importlib.util
import unittest

from jsonschema import Draft202012Validator
import desktop_stage2_contract as previous

BRIDGE, SCHEMA = previous.BRIDGE, previous.SCHEMA


class Stage21Contract(unittest.TestCase):
    def test_versioned_profiles_are_explicit_and_legacy_is_compatible(self):
        args = previous.Stage2Contract().arguments("unwrap_uv")
        BRIDGE.VALIDATORS["unwrap_uv"].validate(args)
        for profile in ("legacy-smart66-v1", "smart89-concave-v2", "angle-seams-v2", "smart66-concave-v2"):
            for shading in ("preserve", "smooth"):
                with self.subTest(profile=profile, shading=shading):
                    args["parameters"].update(uv_profile=profile, shading_policy=shading)
                    BRIDGE.VALIDATORS["unwrap_uv"].validate(args)
                    Draft202012Validator(SCHEMA).validate({"jsonrpc": "2.0", "id": "2.1", "method": "unwrap_uv", "params": {"api_version": 1, **args}})
        for field, value in (("uv_profile", "source-charts-angle-v2"), ("uv_profile", "custom_script.py"), ("shading_policy", "smooth_source"), ("shading_policy", True)):
            invalid = copy.deepcopy(args)
            invalid["parameters"][field] = value
            self.assertFalse(BRIDGE.VALIDATORS["unwrap_uv"].is_valid(invalid))

    def test_quality_reason_requires_metric_source_and_scope(self):
        schema = {"$ref": "#/$defs/quality_limitation", "$defs": SCHEMA["$defs"]}
        validator = Draft202012Validator(schema)
        reason = {"code": "NORMAL_FIDELITY", "stage": "bake_textures", "metric": "continuous_normal_p95_deg", "value": 28.4, "threshold": 25, "source_artifact_id": "fixture", "scope": "finite-resolution normal map; geometry unchanged"}
        validator.validate(reason)
        for field in reason:
            missing = dict(reason)
            missing.pop(field)
            self.assertFalse(validator.is_valid(missing), field)

    def test_representation_counts_do_not_conflate_topology(self):
        schema = {"$ref": "#/$defs/representation_statistics", "$defs": SCHEMA["$defs"]}
        validator = Draft202012Validator(schema)
        validator.validate({"geometry_vertices": 4, "render_vertices": 6, "corners": 6, "triangles": 2, "boundary_scope": "render indices; not physical holes"})
        self.assertFalse(validator.is_valid({"geometry_vertices": -1}))
        self.assertFalse(validator.is_valid({"render_vertices": "6"}))

    def test_engine_quality_metadata_matches_public_schema(self):
        spec = importlib.util.spec_from_file_location("quality_contract", previous.ROOT / "src/processing/quality.py")
        quality = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(quality)
        metadata = quality.build_quality("unwrap_uv", {"uv": {"status": "passed", "raster_coverage_fraction": 0.4, "raster_overlap_fraction": 0}}, {}, "fixture-source")
        validator = Draft202012Validator({"$ref": "#/$defs/processing_quality", "$defs": SCHEMA["$defs"]})
        validator.validate(metadata)
        self.assertEqual(metadata["uv_efficiency"]["status"], "measured")
        self.assertEqual(metadata["normal_fidelity"]["status"], "not_evaluated")


if __name__ == "__main__":
    unittest.main(verbosity=2)
