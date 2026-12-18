"""Local unit checks for game material transfer. No Blender process needed."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


script = Path(__file__).resolve().parents[2] / "src/processing/game_pbr.py"
spec = importlib.util.spec_from_file_location("game_pbr", script)
pbr = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"bpy": SimpleNamespace(),
                              "geometry": SimpleNamespace(require=require, sha=digest)}):
    spec.loader.exec_module(pbr)


class MaterialTest(unittest.TestCase):
    def test_linked_and_scalar_material_inputs(self):
        def linked(name):
            source = SimpleNamespace(type=name)
            return SimpleNamespace(is_linked=True, links=[
                SimpleNamespace(from_node=source, from_socket=object())])

        rough = linked("TEX_IMAGE")
        metal = SimpleNamespace(is_linked=False, default_value=.25)
        surface = linked("BSDF_PRINCIPLED")
        surface.links[0].from_node.inputs = {"Roughness": rough, "Metallic": metal}
        output = SimpleNamespace(inputs={"Surface": surface})
        ao = linked("SEPARATE_COLOR")
        pack = SimpleNamespace(inputs=[SimpleNamespace() for _ in range(3)], outputs=[object()])

        class Nodes(list):
            def new(self, name):
                assert name == "ShaderNodeCombineColor"
                return pack

        connections = []
        group = SimpleNamespace(type="GROUP", node_tree=SimpleNamespace(name="glTF Material Output"),
                                inputs={"Occlusion": ao})
        tree = SimpleNamespace(nodes=Nodes([group]), get_output_node=lambda target: output,
                               links=SimpleNamespace(new=lambda a, b: connections.append((a, b))))
        material = SimpleNamespace(use_nodes=True, node_tree=tree)
        high = SimpleNamespace(data=SimpleNamespace(materials=[material]))
        self.assertEqual(pbr.material_sources(high), [{
            "slot": 0, "ao": "authored", "roughness": {"kind": "shader", "node": "TEX_IMAGE"},
            "metallic": {"kind": "scalar", "value": .25}}])
        generated, target = object(), object()
        pbr.connect_projection(material, generated, target)
        self.assertEqual(connections, [(ao.links[0].from_socket, pack.inputs[0]),
                                       (rough.links[0].from_socket, pack.inputs[1]),
                                       (pack.outputs[0], target)])
        self.assertEqual(pack.inputs[2].default_value, .25)
        group.inputs.clear()
        surface.is_linked = False
        connections.clear()
        pbr.connect_projection(material, generated, target)
        self.assertEqual(connections, [(generated, pack.inputs[0]), (pack.outputs[0], target)])
        self.assertEqual([i.default_value for i in pack.inputs[1:]], [.8, 0.])

    def test_append_orm(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "asset.glb"
            source = bytes(range(32))
            for remainder in range(4):
                opaque = root / "orm.png"
                opaque.write_bytes(b"illustrative payload" + bytes(remainder))
                receipt = {"sha256": digest(opaque), "channels": pbr.CHANNELS}
                ao = {"index": 0, "texCoord": 0}
                obj = {"buffers": [{"byteLength": len(source)}],
                       "materials": [{"pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": .8},
                                      "occlusionTexture": ao}],
                       "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(source)}],
                       "images": [{"bufferView": 0}], "textures": [{"source": 0, "sampler": 1}]}
                pbr.embed_orm(path, lambda _: (obj, source))
                blob = path.read_bytes()
                magic, version, length, size, kind = struct.unpack_from("<4sIII4s", blob)
                self.assertEqual((magic, version, length, kind), (b"glTF", 2, len(blob), b"JSON"))
                doc = json.loads(blob[20:20 + size])
                binary_size, kind = struct.unpack_from("<I4s", blob, 20 + size)
                binary = blob[28 + size:]
                self.assertEqual((len(binary), kind, len(binary) % 4), (binary_size, b"BIN\0", 0))
                self.assertEqual(binary[:len(source)], source)
                material = doc["materials"][0]
                self.assertEqual(material["occlusionTexture"], ao)
                factors = material["pbrMetallicRoughness"]
                self.assertEqual((factors["roughnessFactor"], factors["metallicFactor"]), (1., 1.))
                tex = doc["textures"][factors["metallicRoughnessTexture"]["index"]]
                self.assertEqual(tex["sampler"], 1)
                view = doc["bufferViews"][doc["images"][tex["source"]]["bufferView"]]
                start = view["byteOffset"]
                opaque.write_bytes(binary[start:start + view["byteLength"]])
                pbr.verify_orm(opaque, receipt)
                opaque.write_bytes(b"modified")
                with self.assertRaisesRegex(ValueError, "ORM_BINDING_MISMATCH"):
                    pbr.verify_orm(opaque, receipt)
                with self.assertRaisesRegex(ValueError, "GLB_UNEXPECTED_METALLIC_ROUGHNESS"):
                    pbr.embed_orm(path, lambda _: (doc, binary))

    def test_orm_and_ao_coverage(self):
        written = {}
        img = SimpleNamespace(update=lambda: None)
        img.colorspace_settings = SimpleNamespace(name="Non-Color")
        img.pixels = SimpleNamespace(foreach_set=lambda data: written.update(current=data.copy()))
        img.save = lambda: written.update(orm=written["current"].copy())
        rgba = np.array([[[.7, .4, .2, 1], [0, .1, .9, 0]]], dtype=np.float32)
        pbr.save_projection(img, Path("unused"), rgba.copy())
        orm = written["orm"].reshape(rgba.shape)
        np.testing.assert_array_equal(orm[..., :3], rgba[..., :3])
        np.testing.assert_array_equal(orm[..., 3], 1)
        legacy = written["current"].reshape(rgba.shape)
        for channel in (0, 1, 2):
            np.testing.assert_array_equal(legacy[..., channel], rgba[..., 0])
        np.testing.assert_array_equal(legacy[..., 3], rgba[..., 3])


if __name__ == "__main__":
    unittest.main()
