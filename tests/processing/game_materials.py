"""Blender regression for mixed UVs, normal-only materials and glTF unlit colors."""
import argparse
import json
from pathlib import Path
import struct
import sys
import zlib

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/processing'))
from artifact_io import clear, display_color, export_obj, load
from baking import restore_materials, set_source_mode
from game_transfer import destinations
from geometry import active, require, sha, write
from import_game_mesh import import_glb, import_mesh, prepare_source_uv


def png(rgb):
    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 2, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\0' + bytes(rgb) * 2) * 2)) + chunk(b'IEND', b''))


def fixture(path, missing_uv=False):
    # The first object has a constant material and no UVs. Another object uses
    # two GLB primitives so a missing TEXCOORD_0 cannot hide behind Blender's
    # generated placeholder UVs on the second primitive.
    binary = bytearray()
    views = []

    def view(data):
        binary.extend(b'\0' * (-len(binary) % 4))
        views.append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(data)})
        binary.extend(data)
        return len(views) - 1

    accessors = [
        {'bufferView': view(struct.pack('<9f', x, 0, 0, x+1, 0, 0, x, 1, 0)),
         'componentType': 5126, 'count': 3, 'type': 'VEC3', 'min': [x, 0, 0], 'max': [x+1, 1, 0]}
        for x in (0, 2, 4)
    ]
    accessors.append({'bufferView': view(struct.pack('<6f', 0, 1, 1, 1, 0, 0)),
                      'componentType': 5126, 'count': 3, 'type': 'VEC2'})
    images = [{'name': name, 'bufferView': view(png(color)), 'mimeType': 'image/png'}
              for name, color in (('Albedo', (255, 255, 0)), ('Normal', (128, 128, 255)))]
    unlit = {'POSITION': 2}
    if not missing_uv:
        unlit['TEXCOORD_0'] = 3
    doc = {
        'asset': {'version': '2.0'}, 'extensionsUsed': ['KHR_materials_unlit'],
        'scene': 0, 'scenes': [{'nodes': [0, 1]}],
        'nodes': [{'name': 'A_plain', 'mesh': 0}, {'name': 'B_mapped', 'mesh': 1}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'material': 0}]},
                   {'primitives': [{'attributes': {'POSITION': 1, 'TEXCOORD_0': 3}, 'material': 1},
                                   {'attributes': unlit, 'material': 2}]}],
        'materials': [
            {'name': 'Plain', 'pbrMetallicRoughness': {'baseColorFactor': [0, 1, 0, 1]}},
            {'name': 'NormalOnly', 'pbrMetallicRoughness': {'baseColorFactor': [1, 0, 0, 1]},
             'normalTexture': {'index': 1}},
            {'name': 'TintedUnlit', 'extensions': {'KHR_materials_unlit': {}},
             'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}, 'baseColorFactor': [1, .25, .5, 1]}},
        ],
        'images': images, 'textures': [{'source': 0}, {'source': 1}],
        'accessors': accessors, 'bufferViews': views, 'buffers': [{'byteLength': len(binary)}],
    }
    descriptor = json.dumps(doc).encode('utf-8')
    descriptor += b' ' * (-len(descriptor) % 4)
    binary.extend(b'\0' * (-len(binary) % 4))
    length = 28 + len(descriptor) + len(binary)
    path.write_bytes(struct.pack('<4sIII4s', b'glTF', 2, length, len(descriptor), b'JSON') + descriptor
                     + struct.pack('<I4s', len(binary), b'BIN\0') + binary)


def check_join():
    clear()
    objects = []
    for i, name in enumerate(('UV0', 'TextureLayer')):
        bpy.ops.mesh.primitive_plane_add(location=(i*3, 0, 0))
        part = bpy.context.object
        layer = part.data.uv_layers.active
        layer.name = name
        for item in layer.data:
            item.uv.x += i * 2
        prepare_source_uv(part, {0})
        objects.append(part)
    active(objects[0])
    objects[1].select_set(True)
    bpy.ops.object.join()
    layers = objects[0].data.uv_layers
    require(len(layers) == 1 and layers.active.active_render, 'JOIN_UV_LAYOUT')
    require(sorted(v.uv.x for v in layers.active.data) == [0, 0, 1, 1, 2, 2, 3, 3], 'JOIN_UV_LOSS')


def check_colors(out):
    clear()
    obj = load(out)
    slots = {mat.name.split('.')[0]: i for i, mat in enumerate(obj.data.materials)}
    expected = {'NormalOnly': (1, 0, 0), 'Plain': (0, 1, 0), 'TintedUnlit': (1, 1, 0)}
    kd = [tuple(map(float, line.split()[1:])) for line in (out/'model.mtl').read_text().splitlines()
          if line.startswith('Kd ')]
    for name, rgb in expected.items():
        index = slots[name]
        image = bpy.data.images.load(str(out/f'source_material_{index:03d}.png'), check_existing=False)
        require(np.allclose(image.pixels[:3], rgb, atol=.01), f'WRONG_DISPLAY_COLOR: {name}')
        bpy.data.images.remove(image)
        require(kd[index] == ((1, .25, .5) if name == 'TintedUnlit' else (1, 1, 1)), 'WRONG_DISPLAY_TINT')
    for face in obj.data.polygons:
        if face.material_index != slots['Plain']:
            uv = obj.data.uv_layers.active.data
            require(sorted(tuple(uv[i].uv) for i in face.loop_indices) == [(0, 0), (0, 1), (1, 0)],
                    'TEXTURED_UV_CHANGED')
    original = list(obj.data.materials)
    saved, copies = set_source_mode(obj, 'color', .1, 1)
    try:
        for name, index in slots.items():
            tree = copies[index].node_tree
            output = next(n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL')
            emission = output.inputs['Surface'].links[0].from_node
            require(emission.type == 'EMISSION', 'COLOR_SHADER_MISSING')
            color = emission.inputs['Color']
            if name == 'TintedUnlit':
                node = color.links[0].from_node
                require(node.type == 'MIX' and node.blend_type == 'MULTIPLY', 'BAKE_TINT_MISSING')
                require(node.inputs[6].links[0].from_node.image == display_color(original[index])[0],
                        'BAKE_UNLIT_IMAGE_MISSING')
            else:
                require(not color.is_linked and tuple(color.default_value[:3]) == expected[name],
                        'BAKE_CONSTANT_CHANGED')
    finally:
        restore_materials(obj, saved, copies)
    require(list(obj.data.materials) == original, 'SOURCE_MATERIALS_CHANGED')
    # Test a non-primary value. Both linear and sRGB encode 0 and 1 identically.
    slot = slots['Plain']
    shader = next(n for n in original[slot].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    shader.inputs['Base Color'].default_value = (.36, .25, .5, 1)
    export_obj(obj, out / 'midtone')
    swatch = bpy.data.images.load(str(out / 'midtone' / f'source_material_{slot:03d}.png'), check_existing=False)
    # Inspect encoded PNG bytes, independent of the loader's display transform.
    swatch.colorspace_settings.name = 'Non-Color'
    encoded = np.rint(255 * (1.055 * np.array([.36, .25, .5]) ** (1 / 2.4) - .055))
    actual = np.rint(255 * np.array(swatch.pixels[:3]))
    require(np.array_equal(actual, encoded), f'CONSTANT_COLOR_GAMMA: {actual} != {encoded}')
    bpy.data.images.remove(swatch)


def check_supplement():
    valid = np.zeros(64, bool)
    valid[9] = True  # This could be a legitimate black sample.
    locations = np.array([[1.5, 1.5], [3.5, 1.5], [.1, 7.9]])
    targets, indices = destinations(locations, valid, 8, 2)
    winners = dict(zip(targets, indices))
    require(9 not in winners and winners[10] == 0 and winners[11] == 1, 'OVERWROTE_HIT_OR_WRONG_TIE')
    require(winners[56] == 2 and 63 not in winners, 'ATLAS_WRAPPED')
    require(not len(destinations(locations[:0], valid, 8, 2)[0]), 'EMPTY_MASK_WROTE_COLOR')


def main(out):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    invalid = out / 'missing-uv.glb'
    fixture(invalid, missing_uv=True)
    try:
        import_glb(invalid)
    except ValueError as exc:
        require('SOURCE_UV_MISSING' in str(exc), 'WRONG_UV_ERROR')
    else:
        raise AssertionError('Accepted a textured primitive with missing UVs')
    source = out / 'mixed.glb'
    fixture(source)
    before = sha(source)
    import_mesh(source, out / 'master')
    report = json.loads((out/'master/mesh-import.json').read_text())
    require(sha(source) == before and report['mesh_objects'] == 2 and not report['source_uv'],
            'MIXED_IMPORT_FAILED')
    check_colors(out / 'master')
    check_supplement()
    check_join()
    write(out/'report.json', {'status': 'passed', 'input_sha256': before, 'blender': bpy.app.version_string,
                              'checks': ['missing primitive UV rejected', 'mixed UVs', 'constant color',
                                         'normal only', 'unlit texture and factor', 'bake shader and restoration',
                                         'constant sRGB preview', 'sparse sample bounds and mask protection',
                                         'joined objects with different UV layer names']})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    main(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]).output)
