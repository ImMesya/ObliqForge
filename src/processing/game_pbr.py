"""Transfer Blender material inputs to the low mesh in the AO projection pass."""
import json
from pathlib import Path
import struct

import bpy
import numpy as np

from geometry import require, sha


CHANNELS = {"r": "occlusion", "g": "roughness", "b": "metallic"}


def source_inputs(material):
    tree = material.node_tree if material.use_nodes else None
    output = tree.get_output_node("CYCLES") if tree else None
    surface = output.inputs.get("Surface") if output else None
    shader = surface.links[0].from_node if surface and surface.is_linked else None
    principled = shader and shader.type == "BSDF_PRINCIPLED"
    # The glTF importer records authored occlusion in a disconnected output
    # group. Preserve it when present. Other materials use geometric AO.
    ao = next((node.inputs["Occlusion"] for node in tree.nodes
               if node.type == "GROUP" and node.node_tree
               and node.node_tree.name.startswith(("glTF Material Output", "glTF Settings"))
               and node.inputs.get("Occlusion") and node.inputs["Occlusion"].is_linked), None) if tree else None
    return ao, shader.inputs["Roughness"] if principled else None, shader.inputs["Metallic"] if principled else None


def material_sources(high):
    def channel(socket, fallback):
        if socket is None:
            return {"kind": "fallback", "value": fallback}
        if socket.is_linked:
            return {"kind": "shader", "node": socket.links[0].from_node.type}
        return {"kind": "scalar", "value": float(socket.default_value)}

    result = []
    for index, material in enumerate(high.data.materials):
        ao, rough, metal = source_inputs(material)
        result.append({"slot": index, "ao": "authored" if ao else "geometric",
                       "roughness": channel(rough, .8), "metallic": channel(metal, 0.)})
    return result


def connect_projection(material, generated_ao, destination):
    """Keep the original shader graph intact on the temporary material copy."""
    tree = material.node_tree
    ao, rough, metal = source_inputs(material)
    pack = tree.nodes.new("ShaderNodeCombineColor")
    pack.mode = "RGB"
    tree.links.new(ao.links[0].from_socket if ao else generated_ao, pack.inputs[0])
    for i, socket, fallback in ((1, rough, .8), (2, metal, 0.)):
        if socket and socket.is_linked:
            tree.links.new(socket.links[0].from_socket, pack.inputs[i])
        else:
            pack.inputs[i].default_value = socket.default_value if socket else fallback
    tree.links.new(pack.outputs[0], destination)


def save_projection(image, out, values):
    """Store linear ORM and restore the legacy greyscale AO sidecar."""
    require(image.colorspace_settings.name == "Non-Color", "ORM_NOT_LINEAR")
    # The alpha left by selected-to-active is coverage, never transparency.
    # Preserve its value in the compatibility AO. ORM is explicitly opaque.
    alpha = values[..., 3].copy()
    values[..., 3] = 1.
    image.pixels.foreach_set(values.ravel())
    image.update()
    image.filepath_raw = str(Path(out) / "orm.png")
    image.file_format = "PNG"
    image.save()
    values[..., 1] = values[..., 0]
    values[..., 2] = values[..., 0]
    values[..., 3] = alpha
    image.pixels.foreach_set(values.ravel())
    image.update()


def bind_material(tree, shader, path):
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = bpy.data.images.load(str(path), check_existing=False)
    texture.image.colorspace_settings.name = "Non-Color"
    texture.label = "ORM"
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    separate.mode = "RGB"
    tree.links.new(texture.outputs["Color"], separate.inputs[0])
    tree.links.new(separate.outputs[1], shader.inputs["Roughness"])
    tree.links.new(separate.outputs[2], shader.inputs["Metallic"])


def embed_orm(path, read_glb):
    """Append a byte-exact linear PNG without letting glTF repack the AO.

    The native exporter has already written the mesh, normal, color and
    standalone AO. Preserve their original bytes, offsets and identities.
    """
    doc, binary = read_glb(path)
    require(len(doc["buffers"]) == 1 and len(doc["materials"]) == 1 and len(binary) % 4 == 0,
            "GLB_ORM_LAYOUT")
    mat = doc["materials"][0]
    pbr = mat["pbrMetallicRoughness"]
    require("metallicRoughnessTexture" not in pbr, "GLB_UNEXPECTED_METALLIC_ROUGHNESS")
    png = path.with_name("orm.png").read_bytes()
    views, textures, images = doc["bufferViews"], doc["textures"], doc["images"]
    views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(png)})
    images.append({"name": "ORM", "mimeType": "image/png", "bufferView": len(views)-1})
    ao = mat["occlusionTexture"]
    texture = {"source": len(images)-1}
    sampler = textures[ao["index"]].get("sampler")
    if sampler is not None:
        texture["sampler"] = sampler
    textures.append(texture)
    pbr.update(metallicRoughnessTexture={"index": len(textures)-1, "texCoord": ao.get("texCoord", 0)},
               roughnessFactor=1., metallicFactor=1.)
    doc["buffers"][0]["byteLength"] = len(binary) + len(png)
    payload = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    payload += b" " * (-len(payload) % 4)
    padding = b"\0" * (-len(png) % 4)
    size = len(binary) + len(png) + len(padding)
    with path.open("wb") as stream:
        stream.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(payload) + size, len(payload), b"JSON"))
        stream.write(payload)
        stream.write(struct.pack("<I4s", size, b"BIN\0"))
        stream.write(binary)
        stream.write(png)
        stream.write(padding)


def verify_orm(path, descriptor):
    require(descriptor.get("channels") == CHANNELS and descriptor.get("sha256") == sha(path),
            "ORM_BINDING_MISMATCH")
