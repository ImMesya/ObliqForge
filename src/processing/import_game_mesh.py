"""Import a self-contained static interchange mesh as a prepared source for Studio."""
import json
from pathlib import Path
import struct
import sys

import bpy
from bpy_extras import image_utils

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_io import clear, export_obj, render_previews, save_state
from geometry import active, require, stats, triangulate, write


def check_glb_uv(descriptor):
    # Blender fills missing coordinates with zeros when another primitive of
    # the same mesh has UVs. Validate texture bindings before that conversion.
    materials = descriptor.get('materials', [])
    for mesh in descriptor.get('meshes', []):
        for primitive in mesh.get('primitives', []):
            if 'material' not in primitive:
                continue
            index = primitive['material']
            require(isinstance(index, int) and 0 <= index < len(materials),
                    'INVALID_GLB: unknown material index')
            material = materials[index]
            groups = [material, material.get('pbrMetallicRoughness', {})]
            groups.extend(material.get('extensions', {}).values())
            for group in groups:
                for key, texture in group.items():
                    if not key.endswith('Texture') or not isinstance(texture, dict) or 'index' not in texture:
                        continue
                    transform = texture.get('extensions', {}).get('KHR_texture_transform', {})
                    channel = transform.get('texCoord', texture.get('texCoord', 0))
                    attribute = f'TEXCOORD_{channel}'
                    require(attribute in primitive.get('attributes', {}),
                            f'SOURCE_UV_MISSING: material {index} needs {attribute} for {key}')


def import_glb(source):
    with source.open('rb') as stream:
        magic, version, size, length, kind = struct.unpack('<4sIII4s', stream.read(20))
        require(magic == b'glTF' and version == 2 and size == source.stat().st_size
                and kind == b'JSON' and 0 < length <= min(size - 20, 16 * 1024**2),
                'INVALID_GLB: expected a self-contained glTF 2.0 binary')
        descriptor = json.loads(stream.read(length))
    require(all('uri' not in entry for key in ('images', 'buffers') for entry in descriptor.get(key, [])),
            'EXTERNAL_TEXTURES: export a GLB with embedded images and buffers')
    require(not descriptor.get('skins') and not descriptor.get('animations'),
            'STATIC_MESH_REQUIRED: GLB contains animation or skinning')
    check_glb_uv(descriptor)
    return bpy.ops.import_scene.gltf(filepath=str(source), import_pack_images=True)


def import_fbx(source):
    # Permit FBX Content blocks to populate Blender's placeholders. Never follow
    # absolute paths, relative traversal, or a texture search from model metadata.
    original = image_utils.load_image

    def embedded_only(path, **options):
        suffix = Path(path.replace('\\', '/')).suffix.lower()
        stub = source.parent / ('embedded-texture-placeholder' + (suffix if suffix[1:].isalnum() else '.png'))
        return original(str(stub), place_holder=True, recursive=False)

    try:
        image_utils.load_image = embedded_only
        return bpy.ops.import_scene.fbx(filepath=str(source), use_image_search=False, use_anim=False,
                                        use_custom_props=False)
    finally:
        image_utils.load_image = original


def prepare_source_uv(obj, textured_slots):
    layers = obj.data.uv_layers
    if not layers:
        require(not textured_slots or not any(p.material_index in textured_slots for p in obj.data.polygons),
                f'SOURCE_UV_MISSING: textured mesh "{obj.name}" has no UV coordinates')
        layers.new(name='UVMap', do_init=False)
    # Blender joins by layer name, so different FBX names can silently leave
    # whole objects with zero UVs. Preserve additional explicitly named maps.
    primary = next((layer for layer in layers if layer.active_render), layers.active)
    if primary.name != 'UVMap':
        if 'UVMap' in layers:
            layers['UVMap'].name = 'ObliqForgeSecondaryUV'
        primary.name = 'UVMap'
    require(primary.name == 'UVMap', 'SOURCE_UV_CONFLICT: cannot share the primary UV layer')
    layers.active_index = layers.find('UVMap')
    primary.active_render = True


def import_mesh(source, output):
    clear()
    imported = import_fbx(source) if source.suffix == '.fbx' else import_glb(source)
    require('FINISHED' in imported, 'MODEL_IMPORT_FAILED')
    objects = sorted((o for o in bpy.context.scene.objects if o.type == 'MESH'), key=lambda o: o.name)
    require(objects and all(o.type in {'MESH', 'EMPTY'} for o in bpy.context.scene.objects),
            'STATIC_MESH_REQUIRED: choose a file with polygon meshes only')
    require(all(o.data.polygons and o.data.shape_keys is None and not o.modifiers for o in objects),
            'STATIC_MESH_REQUIRED: export nonempty meshes with modifiers applied and no morph targets')
    require(sum(len(o.data.polygons) for o in objects) <= 2_000_000, 'MESH_TOO_LARGE: maximum 2 million faces')

    neutral = bpy.data.materials.new('Untextured source')
    neutral.use_nodes = True
    neutral.diffuse_color = (.36, .36, .36, 1)
    neutral.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value = neutral.diffuse_color
    embedded_images = set()
    source_uv = all(o.data.uv_layers.active is not None for o in objects)
    for obj in objects:
        if not obj.material_slots:
            obj.data.materials.append(neutral)
        textured_slots = set()
        for index, slot in enumerate(obj.material_slots):
            if slot.material is None:
                slot.material = neutral
            mat = slot.material
            if not mat.use_nodes or mat == neutral:
                continue
            for node in mat.node_tree.nodes:
                if node.type != 'TEX_IMAGE' or node.image is None:
                    continue
                image = node.image
                require(image.packed_file is not None, 'EXTERNAL_TEXTURES: embed the source images in FBX or GLB')
                require(min(image.size) > 0, 'SOURCE_TEXTURE_UNDECODABLE: ' + image.name)
                embedded_images.add(image.name)
                textured_slots.add(index)
        prepare_source_uv(obj, textured_slots)
        matrix = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = matrix

    active(objects[0])
    for obj in objects:
        obj.select_set(True)
    if len(objects) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    triangulate(obj)
    metrics = stats(obj)
    require(metrics['triangles'] <= 2_000_000, 'MESH_TOO_LARGE: maximum 2 million triangles')
    require(metrics['degenerate_triangles'] == 0, 'DEGENERATE_FACES: clean degenerate faces in the source mesh')

    output.mkdir()
    save_state(obj, output)
    display = export_obj(obj, output)
    (output / display['obj']).rename(output / 'master.obj')
    display['obj'] = 'master.obj'
    previews = render_previews(obj, output, ('solid', 'wireframe', 'captured'))
    write(output / 'mesh-import.json', {
        'statistics': metrics, 'mesh_objects': len(objects), 'source_uv': source_uv,
        'embedded_images': sorted(embedded_images), 'display': display,
        'physical_scale_known': False,
        'validation': {'status': 'passed', 'previews': previews,
                       'scope': 'Static source geometry, embedded images, and local model previews'},
    })


if __name__ == '__main__':
    source_path, output_path = map(Path, sys.argv[sys.argv.index('--') + 1:])
    import_mesh(source_path, output_path)
