"""Pinned FBX CPU serialization, raw attributes and order-independent checks."""
import hashlib
import importlib
import json
import math
import os
import re
from pathlib import Path, PurePosixPath

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

from fbx_profiles import require, digest


def relative_path(value):
    require(isinstance(value, str) and value and '\\' not in value and ':' not in value,
            'FBX_NONPORTABLE_PATH')
    path = PurePosixPath(value)
    require(not path.is_absolute() and all(part not in ('..', '.', '') for part in path.parts),
            'FBX_PATH_ESCAPE')
    require(str(path) == value, 'FBX_NONCANONICAL_PATH')
    return value


def contained(root, value):
    root = Path(root).resolve()
    path = (root / relative_path(value)).resolve()
    require(path.is_relative_to(root) and path.is_file(), 'FBX_DEPENDENCY_MISSING: ' + value)
    return path


def normalized(values):
    length = np.linalg.norm(values, axis=-1, keepdims=True)
    require(np.isfinite(values).all() and np.all(length > 1e-12), 'FBX_INVALID_BASIS')
    return values / length


def surface(obj, world=False):
    mesh = obj.data
    sizes = np.empty(len(mesh.polygons), np.int32); mesh.polygons.foreach_get('loop_total', sizes)
    require(len(sizes) and np.all(sizes == 3), 'FBX_FROZEN_TRIANGLES_REQUIRED')
    require(len(mesh.uv_layers) == 1 and mesh.uv_layers.active, 'FBX_SINGLE_UV_REQUIRED')
    starts = np.empty(len(mesh.polygons), np.int32); mesh.polygons.foreach_get('loop_start', starts)
    loops = (starts[:, None] + np.arange(3)).ravel()
    indices = np.empty(len(mesh.loops), np.int32); mesh.loops.foreach_get('vertex_index', indices)
    xyz = np.empty(len(mesh.vertices) * 3, np.float32); mesh.vertices.foreach_get('co', xyz)
    uv = np.empty(len(mesh.loops) * 2, np.float32); mesh.uv_layers.active.data.foreach_get('uv', uv)
    normals = np.empty(len(mesh.loops) * 3, np.float32); mesh.corner_normals.foreach_get('vector', normals)
    mesh.calc_tangents(uvmap=mesh.uv_layers.active.name)
    tangents = np.empty(len(mesh.loops) * 3, np.float32); mesh.loops.foreach_get('tangent', tangents)
    bitangents = np.empty(len(mesh.loops) * 3, np.float32); mesh.loops.foreach_get('bitangent', bitangents)
    materials = np.empty(len(mesh.polygons), np.int32); mesh.polygons.foreach_get('material_index', materials)
    result = {'vertices': xyz.reshape(-1, 3).astype(np.float64), 'triangles': indices[loops].reshape(-1, 3),
              'uv': uv.reshape(-1, 2)[loops].reshape(-1, 3, 2).astype(np.float64),
              'normals': normals.reshape(-1, 3)[loops].reshape(-1, 3, 3).astype(np.float64),
              'tangents': tangents.reshape(-1, 3)[loops].reshape(-1, 3, 3).astype(np.float64),
              'bitangents': bitangents.reshape(-1, 3)[loops].reshape(-1, 3, 3).astype(np.float64),
              'materials': materials,
              'material_names': np.array([slot.material.name if slot.material else '' for slot in obj.material_slots])}
    if world:
        result = transformed(result, np.asarray(obj.matrix_world, dtype=float))
    return result


def transformed(data, matrix):
    matrix = np.asarray(matrix, float)
    rotation = matrix[:3, :3]
    require(np.linalg.det(rotation) > 0, 'FBX_REFLECTION_UNSUPPORTED')
    result = {key: value.copy() for key, value in data.items()}
    result['vertices'] = data['vertices'] @ rotation.T + matrix[:3, 3]
    normal_matrix = np.linalg.inv(rotation).T
    for key in ('normals', 'tangents', 'bitangents'):
        result[key] = normalized(data[key] @ normal_matrix.T)
    return result


def imported_world_surface(obj):
    """Keep invalid native importer basis observable; never use it as a fallback."""
    result=surface(obj,world=False);matrix=np.asarray(obj.matrix_world,dtype=float)
    require(np.isfinite(matrix).all() and np.linalg.det(matrix[:3,:3])>0,'FBX_IMPORT_TRANSFORM_INVALID')
    result['vertices']=result['vertices']@matrix[:3,:3].T+matrix[:3,3]
    normal_matrix=np.linalg.inv(matrix[:3,:3]).T
    for key in ('normals','tangents','bitangents'):
        values=result[key]@normal_matrix.T;length=np.linalg.norm(values,axis=-1)
        valid=np.isfinite(values).all(axis=-1)&(length>1e-12)
        values[valid]/=length[valid,None]
        result[key]=values
    return result


def statistics(data):
    xyz = data['vertices']; lo = xyz.min(axis=0); hi = xyz.max(axis=0)
    return {'vertices': len(xyz), 'triangles': len(data['triangles']), 'corners': len(data['triangles']) * 3,
            'material_slots': len(data['material_names']), 'bounds_min': lo.tolist(), 'bounds_max': hi.tolist(),
            'diagonal': float(np.linalg.norm(hi-lo))}


def child(node, name, required=True):
    found = [item for item in node.elems if item.id == name]
    require(len(found) <= 1 and (found or not required), 'FBX_ELEMENT_LAYOUT: ' + name.decode())
    return found[0] if found else None


def prop(node, name):
    value = child(node, name)
    require(len(value.props) == 1, 'FBX_PROPERTY_LAYOUT')
    return value.props[0]


def text(value):
    return value.decode('utf-8') if isinstance(value, bytes) else str(value)


def layer(geometry, layer_name, values_name, index_name, width, triangles):
    record = child(geometry, layer_name)
    values = np.asarray(prop(record, values_name), float).reshape(-1, width)
    mapping = prop(record, b'MappingInformationType')
    reference = prop(record, b'ReferenceInformationType')
    count = triangles.size
    if mapping == b'ByPolygonVertex': indices = np.arange(count)
    elif mapping in (b'ByVertice', b'ByVertex'): indices = triangles.ravel()
    elif mapping == b'ByPolygon': indices = np.repeat(np.arange(len(triangles)), 3)
    elif mapping == b'AllSame': indices = np.zeros(count, np.int64)
    else: raise ValueError('FBX_ATTRIBUTE_MAPPING_UNSUPPORTED')
    if reference == b'IndexToDirect':
        lookup = np.asarray(prop(record, index_name), np.int64)
        indices = lookup[indices]
    else: require(reference == b'Direct', 'FBX_ATTRIBUTE_REFERENCE_UNSUPPORTED')
    require(np.all(indices >= 0) and np.all(indices < len(values)), 'FBX_ATTRIBUTE_INDEX_RANGE')
    return values[indices].reshape(len(triangles), 3, width)


def raw_fbx(path):
    parser = importlib.import_module('io_scene_fbx.parse_fbx')
    document, version = parser.parse(str(path))
    known_placeholders=[];strings_checked=0
    def audit_strings(node, ancestry=()):
        nonlocal strings_checked
        for value in node.props:
            if not isinstance(value,bytes):continue
            try:value=value.decode('utf-8')
            except UnicodeDecodeError:continue
            strings_checked+=1
            if value=='/foobar.fbx':
                require(b'FBXHeaderExtension' in ancestry,'FBX_UNEXPECTED_PLACEHOLDER_PATH')
                known_placeholders.append('/'.join(part.decode(errors='replace') for part in ancestry+(node.id,)))
            else:
                require(not value.startswith(('/', '\\\\')) and re.search(r'[A-Za-z]:[\\/]',value) is None,
                        'FBX_ABSOLUTE_PROPERTY_PATH')
        for item in node.elems:audit_strings(item,ancestry+(node.id,))
    audit_strings(document)
    objects = child(document, b'Objects')
    geometries = [entry for entry in objects.elems if entry.id == b'Geometry' and entry.props[2] == b'Mesh']
    require(len(geometries) == 1, 'FBX_SINGLE_MESH_REQUIRED')
    geometry = geometries[0]
    smoothing = child(geometry, b'LayerElementSmoothing', False)
    edge_flags = None
    if smoothing is not None and prop(smoothing, b'MappingInformationType') == b'ByEdge':
        values = np.asarray(prop(smoothing, b'Smoothing'))
        require(prop(smoothing, b'ReferenceInformationType') == b'Direct'
                and len(values) == len(prop(geometry, b'Edges')) > 0
                and np.all((values == 0) | (values == 1)), 'FBX_INVALID_EDGE_SMOOTHING')
        edge_flags = {'edges': len(values), 'smooth': int(np.count_nonzero(values)),
                      'sha256': hashlib.sha256(values.astype(np.uint8).tobytes()).hexdigest()}
    xyz = np.asarray(prop(geometry, b'Vertices'), float).reshape(-1, 3)
    encoded = np.asarray(prop(geometry, b'PolygonVertexIndex'), np.int64)
    ends = np.where(encoded < 0)[0]
    require(len(encoded) > 0 and len(encoded) % 3 == 0 and np.array_equal(ends, np.arange(2, len(encoded), 3)),
            'FBX_POLYGON_TRIANGULATION_CHANGED')
    triangles = np.where(encoded < 0, -encoded - 1, encoded).reshape(-1, 3)
    require(triangles.min() >= 0 and triangles.max() < len(xyz), 'FBX_VERTEX_INDEX_RANGE')
    result = {'vertices': xyz, 'triangles': triangles}
    for key, layer_name, values, indices, width in (
            ('normals', b'LayerElementNormal', b'Normals', b'NormalsIndex', 3),
            ('tangents', b'LayerElementTangent', b'Tangents', b'TangentsIndex', 3),
            ('bitangents', b'LayerElementBinormal', b'Binormals', b'BinormalsIndex', 3),
            ('uv', b'LayerElementUV', b'UV', b'UVIndex', 2)):
        result[key] = layer(geometry, layer_name, values, indices, width, triangles)
    materials = child(geometry, b'LayerElementMaterial')
    mapping = prop(materials, b'MappingInformationType')
    slots = np.asarray(prop(materials, b'Materials'), np.int32)
    require(mapping in (b'AllSame', b'ByPolygon'), 'FBX_MATERIAL_MAPPING')
    result['materials'] = np.repeat(slots, len(triangles)) if mapping == b'AllSame' else slots
    connections = child(document, b'Connections')
    models = [entry for entry in objects.elems if entry.id == b'Model' and entry.props[2] == b'Mesh']
    require(len(models) == 1, 'FBX_SINGLE_MODEL_REQUIRED')
    by_id = {entry.props[0]: entry for entry in objects.elems}
    material_ids = [entry.props[1] for entry in connections.elems if entry.props[0] == b'OO'
                    and entry.props[2] == models[0].props[0] and by_id.get(entry.props[1]) is not None
                    and by_id[entry.props[1]].id == b'Material']
    result['material_names'] = np.array([text(by_id[key].props[1]).split('\x00')[0] for key in material_ids])
    require(len(result['materials']) == len(triangles) and result['materials'].min() >= 0
            and result['materials'].max() < len(material_ids), 'FBX_MATERIAL_SLOT_RANGE')
    settings = child(child(document, b'GlobalSettings'), b'Properties70')
    settings = {text(entry.props[0]): text(entry.props[-1]) if isinstance(entry.props[-1], bytes)
                else entry.props[-1] for entry in settings.elems}
    paths = []
    for entry in objects.elems:
        if entry.id not in (b'Texture', b'Video'): continue
        for key in (b'FileName', b'Filename', b'RelativeFilename'):
            record = child(entry, key, False)
            if record: paths.append({'property': key.decode(), 'path': text(record.props[0]).replace('\\', '/')})
    for item in paths: contained(Path(path).parent, item['path'])
    return result, {'version': version, 'settings': settings, 'texture_paths': paths, 'edge_smoothing': edge_flags,
                    'parser_module_sha256': digest(parser.__file__),
                    'absolute_property_audit':{'status':'passed','strings_checked':strings_checked,
                        'unused_pinned_header_placeholder':'/foobar.fbx','placeholder_locations':known_placeholders,
                        'working_texture_references':'relative, contained and existing'}}


def compare_attributes(expected, actual, criteria, check_basis=True):
    require(len(expected['triangles']) == len(actual['triangles']), 'FBX_TRIANGLE_COUNT_CHANGED')
    require(all(np.isfinite(data[key]).all() for data in (expected,actual) for key in ('vertices','uv')),
            'FBX_NONFINITE_GEOMETRY_OR_UV')
    diagonal = statistics(expected)['diagonal']; require(diagonal > 0, 'FBX_ZERO_DIAGONAL')
    tolerance = diagonal * criteria['direct_expected_position_diagonal_max']
    expected_xyz = expected['vertices'][expected['triangles']]
    actual_xyz = actual['vertices'][actual['triangles']]
    centers = expected_xyz.mean(axis=1); tree = KDTree(len(centers))
    for index, center in enumerate(centers): tree.insert(Vector(center), index)
    tree.balance(); used = set(); matching = []; maximum = {'positions_diagonal': 0., 'uv': 0., 'normals_l2': 0., 'tangents_l2': 0., 'bitangents_l2': 0.}
    for face, corners in enumerate(actual_xyz):
        candidates = tree.find_range(Vector(corners.mean(axis=0)), tolerance * 2)
        best = None
        for _, other, _ in candidates:
            if other in used: continue
            if actual['material_names'][actual['materials'][face]] != expected['material_names'][expected['materials'][other]]: continue
            for shift in range(3):
                order = (np.arange(3) + shift) % 3
                error = np.linalg.norm(corners - expected_xyz[other, order], axis=1).max()
                uv_error = np.max(np.abs(actual['uv'][face] - expected['uv'][other, order]))
                if error > tolerance or uv_error > criteria['corner_uv_absolute_max']: continue
                basis = {key: float(np.linalg.norm(actual[key][face] - expected[key][other, order], axis=1).max())
                         for key in ('normals', 'tangents', 'bitangents')} if check_basis else {}
                score = max(basis.values()) if check_basis else error/tolerance+uv_error/criteria['corner_uv_absolute_max']
                if best is None or score < best[0]: best = (score, other, order, error, uv_error, basis)
        require(best is not None, 'FBX_CORNER_MAPPING_OR_WINDING_CHANGED: triangle ' + str(face))
        _, other, order, error, uv_error, basis = best
        used.add(other); matching.append([other, int(order[0])])
        maximum['positions_diagonal'] = max(maximum['positions_diagonal'], float(error / diagonal))
        maximum['uv'] = max(maximum['uv'], float(uv_error))
        for key, value in basis.items(): maximum[key + '_l2'] = max(maximum[key + '_l2'], value)
        if check_basis:
            for data in (actual, expected):
                index = face if data is actual else other
                require(all(np.isfinite(data[key][index]).all() and np.all(np.linalg.norm(data[key][index],axis=1)>1e-12)
                            for key in ('normals','tangents','bitangents')),'FBX_INVALID_BASIS')
                signs = np.sign(np.sum(np.cross(data['normals'][index], data['tangents'][index]) * data['bitangents'][index], axis=1))
                require(np.all(np.abs(signs)==1),'FBX_INVALID_BASIS')
                if data is actual: actual_signs = signs
                else: require(np.array_equal(actual_signs, signs[order]), 'FBX_TANGENT_HANDEDNESS_CHANGED')
    if check_basis:
        require(maximum['normals_l2'] <= criteria['corner_normal_l2_max'], 'FBX_NORMALS_CHANGED: ' + str(maximum))
        require(maximum['tangents_l2'] <= criteria['corner_tangent_l2_max'] and maximum['bitangents_l2'] <= criteria['corner_tangent_l2_max'],
                'FBX_TANGENT_BASIS_CHANGED: ' + str(maximum))
    if not check_basis:maximum={key:maximum[key] for key in ('positions_diagonal','uv')}
    return {'status': 'passed', 'triangles': len(matching), 'maximum_errors': maximum,
            'scope': 'All attributes' if check_basis else 'Imported geometry, UV, material and winding only; native basis and handedness measured separately',
            'mapping': 'Bijective triangle/cyclic-corner mapping by positions, UV and material, with exact winding'+
                (' and handedness' if check_basis else '; handedness measured separately')+'; no positional welding'}, np.asarray(matching, np.int32)


def export_native(obj, destination, profile, expected_exporter_sha, source_to_blender=None):
    module = importlib.import_module('io_scene_fbx.export_fbx_bin')
    require(digest(module.__file__) == expected_exporter_sha, 'FBX_EXPORTER_CHANGED')
    original = module._gen_vid_path
    original_save = module.save
    source_matrix = Matrix.Identity(4) if source_to_blender is None else Matrix(source_to_blender)
    def save_in_source_frame(operator, context, **keywords):
        # Transform native float geometry and basis arrays inside the pinned
        # exporter. Re-setting Blender custom normals would quantize them again.
        keywords['global_matrix'] = keywords['global_matrix'] @ source_matrix
        return original_save(operator, context, **keywords)
    def portable_path(image, scene_data):
        _, value = original(image, scene_data)
        value = value.replace('\\', '/')
        relative_path(value)
        contained(Path(destination).parent, value)
        return value, value
    for item in bpy.context.selected_objects: item.select_set(False)
    obj.select_set(True); bpy.context.view_layer.objects.active = obj
    require(not obj.modifiers, 'FBX_MODIFIERS_NOT_ALLOWED')
    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.unit_settings.scale_length = 1.0
    # Interchange also expects a smoothing layer when importing explicit
    # corner normals. Export the existing edge flags without editing the mesh.
    smoothing = 'EDGE' if profile['id'] == 'fbx-unreal-static-v1' else 'OFF'
    try:
        module._gen_vid_path = portable_path
        module.save = save_in_source_frame
        outcome = bpy.ops.export_scene.fbx(filepath=str(destination), use_selection=True, object_types={'MESH'},
            global_scale=1.0, apply_unit_scale=True, apply_scale_options='FBX_SCALE_NONE',
            use_space_transform=True, bake_space_transform=True, use_mesh_modifiers=False,
            mesh_smooth_type=smoothing, use_tspace=True, use_triangles=False, bake_anim=False,
            add_leaf_bones=False, use_custom_props=False, path_mode='RELATIVE', embed_textures=False,
            **profile['exporter_axes'])
    finally:
        module._gen_vid_path = original
        module.save = original_save
    require(outcome == {'FINISHED'} and Path(destination).is_file(), 'FBX_EXPORT_FAILED')
    return {'status': 'passed', 'exporter_module_sha256': expected_exporter_sha,
            'mesh_smooth_type': smoothing,
            'relative_path_policy': 'invocation-local-relative-video-path/1', 'restored_after_export': module._gen_vid_path is original,
            'coordinate_policy': 'native-global-matrix-no-normal-reencode/1',
            'source_to_blender_row_major': [list(row) for row in source_matrix],
            'coordinate_wrapper_restored': module.save is original_save,
            'installed_files_modified': False, 'use_modifiers': False, 'use_triangles': False, 'device': 'cpu'}
