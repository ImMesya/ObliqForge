"""Stage 3A additive worker/MCP contracts, without a synthetic remesh success claim."""
import copy
import unittest
from jsonschema import Draft202012Validator
import desktop_stage2_contract as previous

BRIDGE, SCHEMA = previous.BRIDGE, previous.SCHEMA


class Stage3AContract(unittest.TestCase):
    def arguments(self):
        return {"project_id": previous.UUID, "source_artifact_id": previous.UUID,
                "idempotency_key": "quad-contract", "parameters": {"target_faces": 25000}}

    def test_remesh_schema_and_defaults(self):
        self.assertEqual(BRIDGE.BY_NAME["remesh_quad"].input_schema, SCHEMA["$defs"]["mcp_remesh_quad_params"])
        for policy in ("smooth", "flat"):
            args = self.arguments()
            args["parameters"].update(seed=17, preserve_boundary=True, preserve_sharp=False, symmetry=False, shading_policy=policy)
            BRIDGE.VALIDATORS["remesh_quad"].validate(args)
            Draft202012Validator(SCHEMA).validate({"jsonrpc": "2.0", "id": "3A", "method": "remesh_quad", "params": {"api_version": 1, **args}})
        BRIDGE.VALIDATORS["remesh_quad"].validate(self.arguments())
        self.assertFalse(BRIDGE.BY_NAME["remesh_quad"].annotations.read_only_hint)

    def test_remesh_invalid_counts_booleans_and_payload(self):
        for field, value in (("target_faces", 15), ("target_faces", 1000001), ("target_faces", 16.2), ("target_faces", True),
                             ("seed", -1), ("preserve_boundary", 1), ("preserve_sharp", "false"), ("symmetry", "X"),
                             ("shading_policy", "preserve"), ("python", "arbitrary_script")):
            args = self.arguments()
            args["parameters"][field] = value
            self.assertFalse(BRIDGE.VALIDATORS["remesh_quad"].is_valid(args), field)

    def test_export_formats_are_additive(self):
        for fmt in ("glb", "obj", "both", "blend", "all"):
            args = previous.Stage2Contract().arguments("export_asset")
            args["parameters"]["format"] = fmt
            BRIDGE.VALIDATORS["export_asset"].validate(args)
            Draft202012Validator(SCHEMA).validate({"jsonrpc": "2.0", "id": "3A", "method": "export_asset", "params": {"api_version": 1, **args}})
        self.assertNotIn("import_blend", BRIDGE.BY_NAME)

    def test_native_wire_is_explicit_and_bounded(self):
        validate = Draft202012Validator({"$ref": "#/$defs/native_wire", "$defs": SCHEMA["$defs"]})
        wire = {"path": "native-edges.bin", "format": "float32le xyzxyz per native undirected polygon edge", "edge_count": 4, "space": "display coordinates"}
        validate.validate(wire)
        for field, value in (("format", "triangle edges"), ("edge_count", 4000001), ("edge_count", 3.5), ("space", "untransformed source")):
            changed = copy.deepcopy(wire); changed[field] = value
            self.assertFalse(validate.is_valid(changed))

    def test_desktop_uses_prepared_source_and_quad_lineage(self):
        panel = (previous.ROOT / "src/desktop/ProcessingPanel.qml").read_text(encoding="utf-8")
        controller = (previous.ROOT / "src/desktop/controller.cpp").read_text(encoding="utf-8")
        self.assertIn('panel.run("remesh_quad"', panel)
        self.assertIn('"remesh_quad"', controller)
        self.assertIn("quad_artifact_id", panel)
        self.assertNotIn("QProcess", controller)
        self.assertNotIn("subprocess", (previous.ROOT / "src/mcp/bridge.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
