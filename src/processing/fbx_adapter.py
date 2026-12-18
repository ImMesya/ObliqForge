"""Export-only adapter for verified frozen assets; never dispatches reconstruction."""
import hashlib
import importlib
import json
import shutil
import sys
import uuid
from pathlib import Path

import addon_utils
import bpy
import numpy as np

from fbx_profiles import require, digest, resolve, CRITERIA_PATH, PROFILE_PATH
from fbx_io import surface, transformed, statistics, export_native, raw_fbx, compare_attributes, contained, imported_world_surface
from fbx_textures import invert_green, sample_normals, normal_pixel_contract, png_pixels, opaque_color_copy
from fbx_viewer import preserve_basis, measure_native_basis, export_float_viewer, POLICY as VIEWER_BASIS_POLICY

BUILD_REGISTRY = Path(__file__).with_name('blender-builds.json')
ORM_CHANNELS = {'r':'occlusion','g':'roughness','b':'metallic'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def inventory(directory):
    return {path.relative_to(directory).as_posix(): digest(path) for path in sorted(Path(directory).rglob('*')) if path.is_file()}


def activate(binding=None):
    arguments = sys.argv[:sys.argv.index('--')] if '--' in sys.argv else sys.argv
    require(arguments.count('--threads') == 1 and arguments[arguments.index('--threads')+1] == '1', 'FBX_SERIAL_NATIVE_MIKK_REQUIRED')
    binary = Path(bpy.app.binary_path).resolve()
    binary_sha256 = digest(binary)
    version = '.'.join(str(part) for part in bpy.app.version)
    build_hash = bpy.app.build_hash.decode()
    registry = read(BUILD_REGISTRY)
    if binding is None:
        build = registry.get(binary_sha256)
        require(build and build['version'] == version and build['build_hash'] == build_hash, 'FBX_BLENDER_BUILD_UNVERIFIED')
        modules = {name:{**spec, 'path':binary.parent/spec['path']} for name,spec in build['fbx_modules'].items()}
    else:
        require(binding['sha256'] == binary_sha256, 'FBX_PINNED_BLENDER_CHANGED')
        modules = binding['modules']
        require(modules.keys() == next(iter(registry.values()))['fbx_modules'].keys(), 'FBX_PINNED_MODULE_LIST_CHANGED')
    for name, module in modules.items():
        path = Path(module['path']).resolve()
        require(path.is_relative_to(binary.parent) and digest(path) == module['sha256'], 'FBX_INSTALLED_MODULE_CHANGED: '+name)
    addon_utils.enable('io_scene_fbx', default_set=False, persistent=False)
    for name, module in modules.items():
        require(Path(importlib.import_module(name).__file__).resolve() == Path(module['path']).resolve(),
                'FBX_MODULE_PATH_CHANGED: '+name)
    require(bpy.ops.export_scene.fbx.get_rna_type() and bpy.ops.import_scene.fbx.get_rna_type(), 'FBX_CAPABILITY_UNAVAILABLE')
    return {'policy': 'serial-native-mikk-v1', 'native_task_threads': 1, 'device': 'cpu',
            'exporter': 'export_scene.fbx', 'importer': 'import_scene.fbx',
            'module_sha256': {name: module['sha256'] for name, module in modules.items()},
            'blender': bpy.app.version_string, 'build_hash': build_hash, 'binary_sha256': binary_sha256}


def load_source(request):
    directory = Path(request['source_directory'])
    require(digest(directory/'manifest.json') == request['source_manifest_sha256'], 'FBX_SOURCE_MANIFEST_CHANGED')
    manifest = read(directory/'manifest.json'); previous = read(directory/'result.json')
    require(manifest.get('kind') == previous.get('kind') == 'asset_export', 'FBX_SOURCE_EXPORT_REQUIRED')
    require(manifest.get('artifact_id') == request['source_artifact_id'], 'FBX_SOURCE_ID_CHANGED')
    for name, expected in manifest['files'].items():
        require(digest(contained(directory, name)) == expected, 'FBX_SOURCE_FILE_CHANGED: '+name)
    wanted = ['asset', 'render_asset'] if previous.get('native_topology') else ['asset']
    with bpy.data.libraries.load(str(directory/'state.blend'), link=False) as (available, selected):
        require(all(name in available.objects for name in wanted), 'FBX_SOURCE_STATE_LAYOUT')
        selected.objects = wanted
    for obj in selected.objects:
        bpy.context.scene.collection.objects.link(obj)
        require(obj.type == 'MESH' and not obj.modifiers and np.array_equal(np.asarray(obj.matrix_world), np.eye(4)), 'FBX_SOURCE_TRANSFORM_OR_MODIFIER')
    render = selected.objects[-1]
    # The qualified hash helpers inspect loop triangles; they never modify topology.
    from diagnostics import signature
    actual = signature(render, True); render.data.free_tangents()
    require(signature(render, True) == actual, 'FBX_NONDETERMINISTIC_TANGENTS')
    bake = previous.get('bake', {})
    binding = {'source_artifact_id': request['source_artifact_id'], 'source_manifest_sha256': request['source_manifest_sha256'],
               'state_sha256': digest(directory/'state.blend'), 'render_signature': actual,
               'geometry_operations': [], 'prepared_high_loaded': False}
    if previous.get('native_topology'):
        from quad_geometry import native_signature, native_arrays
        expected = bake.get('quad_binding'); require(expected, 'FBX_QUAD_BAKE_BINDING_MISSING')
        native = selected.objects[0]
        require(native_signature(native) == expected['native'] and actual == expected['render'], 'STALE_FBX_QUAD_ATTRIBUTES')
        with np.load(directory/'triangulation.npz', allow_pickle=False) as data:
            mapping = {key:data[key] for key in data.files}
        mapping_sha = hashlib.sha256(mapping['triangle_vertices'].tobytes()+mapping['native_faces'].tobytes()+mapping['native_corners'].tobytes()).hexdigest()
        require(mapping_sha == expected['triangulation_sha256'] == previous['triangulation']['sha256'], 'STALE_FBX_QUAD_MAPPING')
        indices = native_arrays(native)[1]
        require(np.array_equal(indices[mapping['native_corners']],mapping['triangle_vertices']) and
                np.array_equal(surface(render)['triangles'],mapping['triangle_vertices']), 'STALE_FBX_QUAD_CORNER_MAPPING')
        binding.update(native_signature=expected['native'], triangulation_sha256=mapping_sha,
                       high_artifact_id=expected.get('high_artifact_id'), high_manifest_sha256=expected.get('high_manifest_sha256'))
    elif previous.get('lod_metadata'):
        expected = bake.get('lod_binding'); require(expected and actual == expected.get('render'), 'STALE_FBX_LOD_ATTRIBUTES')
        metadata = previous['lod_metadata']
        for key, source_key in (('lod0_artifact_id','lod0_artifact_id'),('lod0_manifest_sha256','lod0_manifest_sha256'),
                                ('high_artifact_id','prepared_artifact_id'),('high_manifest_sha256','prepared_manifest_sha256')):
            require(expected[key] == metadata[source_key], 'STALE_FBX_LOD_LINEAGE')
        binding['lod_binding'] = expected
    else:
        expected = bake.get('target_signature'); require(expected, 'FBX_FROZEN_BAKE_BASIS_REQUIRED')
        for key in ('positions','triangulation','corner_normals','uv','corner_tangents','material_assignment'):
            if key in expected: require(actual[key] == expected[key], 'STALE_FBX_ATTRIBUTES: '+key)
    if previous.get('native_topology') or previous.get('lod_metadata'):
        require(expected.get('quad_tangent_policy') == 'serial-native-mikk-v1', 'FBX_SOURCE_TANGENT_POLICY')
    surface(render)
    return render, previous, manifest, binding


def material_descriptors(previous, obj):
    display = previous.get('display', {})
    descriptors = display.get('materials')
    if descriptors is None:
        require(len(obj.material_slots) == 1 and display.get('material'), 'FBX_MATERIAL_DESCRIPTOR_MISSING')
        descriptors = [display['material']]
    require(len(descriptors) == len(obj.material_slots), 'FBX_MATERIAL_SLOT_COUNT')
    return descriptors


def make_materials(obj, portable, materials, viewer=False):
    face_materials=np.empty(len(obj.data.polygons),np.int32)
    obj.data.polygons.foreach_get('material_index',face_materials)
    obj.data.materials.clear()
    for item in materials:
        material = bpy.data.materials.new(item['name']); material.use_nodes = True
        shader = next(node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
        shader.inputs['Roughness'].default_value=item['roughness'];shader.inputs['Metallic'].default_value=item['metallic']
        shader.inputs['Alpha'].default_value=1.0
        for kind in ('color','normal'):
            image = bpy.data.images.load(str(contained(portable,item['maps'][kind]['path'])),check_existing=False)
            image.colorspace_settings.name='sRGB' if kind=='color' else 'Non-Color'
            image.alpha_mode='NONE'
            node=material.node_tree.nodes.new('ShaderNodeTexImage');node.image=image
            if kind=='color':material.node_tree.links.new(node.outputs['Color'],shader.inputs['Base Color'])
            else:
                normal=material.node_tree.nodes.new('ShaderNodeNormalMap');normal.space='TANGENT'
                material.node_tree.links.new(node.outputs['Color'],normal.inputs['Color']);material.node_tree.links.new(normal.outputs['Normal'],shader.inputs['Normal'])
        obj.data.materials.append(material)
    obj.data.polygons.foreach_set('material_index',face_materials)


def export_fbx(request, out):
    execution=activate(request.get('blender_binding'));profile,transform=resolve(request['params']);criteria=read(CRITERIA_PATH)
    obj,previous,manifest,binding=load_source(request);source=surface(obj)
    opaque_source=[]
    for index,slot in enumerate(obj.material_slots):
        material=slot.material
        require(material and material.use_nodes,'FBX_SOURCE_MATERIAL_NOT_OPAQUE')
        output=[node for node in material.node_tree.nodes if node.type=='OUTPUT_MATERIAL' and node.is_active_output]
        require(len(output)==1 and len(output[0].inputs['Surface'].links)==1,'FBX_SOURCE_MATERIAL_NOT_OPAQUE')
        shader=output[0].inputs['Surface'].links[0].from_node
        require(shader.type=='BSDF_PRINCIPLED' and not shader.inputs['Alpha'].is_linked and shader.inputs['Alpha'].default_value==1,
                'FBX_SOURCE_MATERIAL_NOT_OPAQUE')
        opaque_source.append({'slot_index':index,'name':material.name,'shader':'Principled BSDF','alpha':1,'alpha_linked':False,
            'source_state_sha256':binding['state_sha256'],'scope':'Verified source state material explicitly ignores texture alpha'})
    binding['source_opacity']=opaque_source
    portable=out/'portable';(portable/'textures').mkdir(parents=True)
    materials=[]
    for index,descriptor in enumerate(material_descriptors(previous,obj)):
        require(descriptor.get('normal_convention','OpenGL')=='OpenGL','FBX_CANONICAL_NORMAL_CONVENTION')
        item={'slot_index':index,'name':f'OF_Material_{index:03d}','maps':{},'roughness':float(descriptor.get('roughness',.8)),
              'metallic':float(descriptor.get('metallic',0)),'opacity':1.0,'color_interpretation':'captured_appearance',
              'normal_convention':profile['normal_convention'],'source_normal_convention':'OpenGL',
              'automatic_fbx_bindings':['color','normal'],'requires_material_setup':['ao','roughness','metallic'],
              'unreal_normal_import_flip_green':False}
        require(0<=item['roughness']<=1 and 0<=item['metallic']<=1,'FBX_MATERIAL_CONSTANT_RANGE')
        kinds=('color','normal','ao','orm') if descriptor.get('orm') else ('color','normal','ao')
        for kind in kinds:
            original=contained(Path(request['source_directory']),descriptor[kind]);relative=f'textures/material_{index:03d}_{kind}{original.suffix.lower()}'
            target=portable/relative;before=digest(original)
            if kind=='color':conversion,color_contract=opaque_color_copy(original,target)
            else:
                conversion=invert_green(original,target) if kind=='normal' and profile['normal_convention']=='DirectX' else None
                if conversion is None:shutil.copyfile(original,target)
            require(digest(original)==before,'FBX_SOURCE_TEXTURE_CHANGED')
            item['maps'][kind]={'path':relative,'sha256':digest(target),'source_sha256':before,
                'color_space':'sRGB' if kind=='color' else 'linear data','byte_reused':conversion is None,'conversion':conversion}
            if kind=='color':item['maps'][kind]['canonical_rgb_pixels']=color_contract
            if kind=='orm':
                receipt=previous['bake']['maps']['ao']['orm']
                require(receipt['sha256']==before and receipt['channels']==ORM_CHANNELS,'FBX_ORM_SOURCE_CHANGED')
                item['maps'][kind].update(channels=ORM_CHANNELS,srgb=False,unreal_compression='Masks')
                item['scalar_policy']='roughness and metallic are fallbacks only. Use ORM channels directly.'
            if kind=='normal':
                canonical_contract=normal_pixel_contract(original,'OpenGL')
                require(normal_pixel_contract(target,profile['normal_convention'])==canonical_contract,'FBX_NORMAL_CONVERSION_PIXELS')
                item['maps'][kind]['canonical_pixels']=canonical_contract
                grid=(np.arange(32)+.5)/32;u,v=np.meshgrid(grid,grid);uv=np.column_stack((u.ravel(),v.ravel()))
                canonical=sample_normals(original,uv,'OpenGL');exported=sample_normals(target,uv,profile['normal_convention'])
                error=np.degrees(np.arccos(np.clip(np.sum(canonical*exported,axis=1),-1,1)))
                maximum=float(error.max());require(maximum<=criteria['decoded_world_normal_angle_degrees_max'],'FBX_NORMAL_CONVENTION_CONVERSION')
                item['maps'][kind]['canonical_direction_validation']={'samples':len(uv),'maximum_degrees':maximum,
                    'scope':'Same-UV decoded source and exported convention, before basis transform; X/Y components retained'}
        materials.append(item)
    make_materials(obj,portable,materials)
    source['material_names']=np.array([item['name'] for item in materials])
    meter_matrix=np.eye(4);meter_matrix[:3,:3]=np.asarray(transform['source_to_blender_rotation'])*transform['meters_per_source_unit']*transform['uniform_scale']
    source_meters=transformed(source,meter_matrix)
    direct_expected=transformed(source,np.asarray(transform['source_to_output_row_major']))
    policy=export_native(obj,portable/'asset.fbx',profile,execution['module_sha256']['io_scene_fbx.export_fbx_bin'],meter_matrix.tolist())
    unchanged=surface(obj)
    require(all(np.array_equal(source[key],unchanged[key]) for key in source),'FBX_EXPORT_CHANGED_SOURCE_COPY_ATTRIBUTES')
    direct,raw=raw_fbx(portable/'asset.fbx')
    if policy['mesh_smooth_type']=='EDGE':
        require(raw['edge_smoothing'] is not None,'FBX_MISSING_EDGE_SMOOTHING')
        policy['edge_smoothing']=raw['edge_smoothing']
    attributes,_=compare_attributes(direct_expected,direct,criteria)
    require(raw['settings'].get('UnitScaleFactor')==1.0,'FBX_UNIT_METADATA_CHANGED')
    np.savez_compressed(out/'export-contract.npz',**source_meters)
    transform['source_to_viewer_row_major']=meter_matrix.tolist()
    source_quality=next((value for value in (previous.get('quality'),manifest.get('quality'),
                        previous.get('source_quality'),manifest.get('source_quality')) if isinstance(value,dict)),{})
    metadata={'schema_version':1,'kind':'obliqforge_fbx_asset','profile':profile,'profile_sha256':digest(PROFILE_PATH),
              'parameters':request['params'],
              'unit_transform':transform,'source_binding':binding,'source_quality':source_quality,
              'quality_status':previous.get('quality_status','unverified'),'statistics':statistics(source_meters),
              'fbx_statistics':statistics(direct),'criteria_sha256':digest(CRITERIA_PATH),'exporter':policy,
              'raw_attribute_validation':attributes,'source_attribution':previous.get('attribution',manifest.get('attribution',{})),
              'unreal_import':'unverified','maps_rebaked':False,'geometry_modified':False,
              'scope':'Only declared positive uniform scale and basis transformation applied to a new runtime copy; editable native remains untouched.'}
    write(portable/'export.json',metadata);write(portable/'materials.json',{'schema_version':1,'materials':materials})
    (portable/'README.md').write_text('ObliqForge static FBX\n\nKeep asset.fbx together with textures/ and materials.json.\n'
        'The file declares centimeters. Use importer scale1; do not multiply by100 again.\n'
        'Original physical scale and up direction are unverified. See export.json for the declared convention.\n'
        'Color is captured appearance. AO and roughness/metallic require material setup.\n'
        'An explicitly opaque source may contain unused coverage alpha. Export discards only nonopaque coverage alpha\n'
        'into a new RGB PNG, preserving every integer RGB pixel and color metadata; no compositing or repainting.\n'
        'Native Blender import may quantize custom normals. Native basis tolerance is reported separately;\n'
        'the viewer preserves serialized FBX normal/tangent floats on independently imported, verified corners.\n'
        f"Normal convention: {profile['normal_convention']}. Do not also invert green in the target importer.\n"
        'For fbx-unreal-static-v1, the separately calibrated Unreal5.8 legacy importer settings are:\n'
        'convert_scene=False (keep RH FBX XYZ; Unreal reflects Y for its LH frame), convert_scene_unit=True,\n'
        'import_uniform_scale=1, import normals and tangents; invert_normal_maps=False and texture.flip_green=False.\n'
        'Disable generated lightmap UVs, generated LODs, Nanite and collision.\n'
        'For materials with an ORM texture, import as Masks with sRGB off. Connect R to Ambient Occlusion,\n'
        'G to Roughness and B to Metallic. Use the scalar values in materials.json only without ORM.\n'
        'These settings were calibrated on a12-triangle two-material fixture in Unreal5.8.3.\n'
        'That calibration does not qualify native Unreal corner-basis preservation or full material appearance for this asset.\n'
        'Unreal importer qualification is separate. This package contains no automatically executed scripts.\n',encoding='utf-8')
    return {'state':'completed','kind':'fbx_asset','portable_directory':'portable','statistics':statistics(source_meters),
            'profile':profile,'unit_transform':transform,'source_binding':binding,'source_quality':source_quality,
            'quality_status':metadata['quality_status'],'execution_policy':execution,'export':metadata,
            'validation':{'status':'pending','scope':'Separate relocated FBX import required'}}


def clean_scene():
    for obj in list(bpy.data.objects):bpy.data.objects.remove(obj,do_unlink=True)
    for material in list(bpy.data.materials):bpy.data.materials.remove(material,do_unlink=True)
    for image in list(bpy.data.images):bpy.data.images.remove(image,do_unlink=True)


def imported_material_bindings(obj, materials, portable):
    """Audit actual imported shader links, not just the set of loaded images."""
    require(len(obj.material_slots)==len(materials), 'FBX_IMPORTED_MATERIAL_SLOT_COUNT')
    reports=[]
    def source_node(socket, node_type, output_name):
        require(len(socket.links)==1, 'FBX_IMPORTED_MATERIAL_GRAPH_UNSUPPORTED')
        link=socket.links[0]
        require(link.from_node.type==node_type and link.from_socket.name==output_name,
                'FBX_IMPORTED_MATERIAL_GRAPH_UNSUPPORTED')
        return link.from_node
    for slot,item in zip(obj.material_slots,materials):
        material=slot.material
        require(material and material.name==item['name'] and material.use_nodes,
                'FBX_IMPORTED_MATERIAL_SLOT_CHANGED')
        outputs=[node for node in material.node_tree.nodes if node.type=='OUTPUT_MATERIAL' and node.is_active_output]
        require(len(outputs)==1, 'FBX_IMPORTED_MATERIAL_GRAPH_UNSUPPORTED')
        shader=source_node(outputs[0].inputs['Surface'],'BSDF_PRINCIPLED','BSDF')
        color=source_node(shader.inputs['Base Color'],'TEX_IMAGE','Color')
        normal=source_node(shader.inputs['Normal'],'NORMAL_MAP','Normal')
        require(normal.space=='TANGENT' and not normal.inputs['Strength'].is_linked and
                normal.inputs['Strength'].default_value==1, 'FBX_IMPORTED_NORMAL_SPACE_OR_STRENGTH')
        normal_texture=source_node(normal.inputs['Color'],'TEX_IMAGE','Color')
        resolved={}
        for kind,node in (('color',color),('normal',normal_texture)):
            require(node.image is not None, 'FBX_IMPORTED_MATERIAL_TEXTURE_MISSING')
            actual=Path(bpy.path.abspath(node.image.filepath)).resolve()
            expected=contained(portable,item['maps'][kind]['path']).resolve()
            require(actual==expected, 'FBX_IMPORTED_MATERIAL_TEXTURE_MISMATCH')
            resolved[kind]=actual.relative_to(portable.resolve()).as_posix()
        # The pinned importer may link diffuse-image alpha automatically for
        # RGBA. Permit that exact opaque path, never RGB-derived transparency.
        alpha=shader.inputs['Alpha']
        alpha_image=None
        if alpha.is_linked:
            alpha_texture=source_node(alpha,'TEX_IMAGE','Alpha')
            alpha_image=alpha_texture.image
            require(alpha_image is not None, 'FBX_IMPORTED_OPACITY_BINDING_CHANGED')
            alpha_path=Path(bpy.path.abspath(alpha_image.filepath)).resolve()
            require(alpha_path==contained(portable,item['maps']['color']['path']).resolve() and
                    digest(alpha_path)==item['maps']['color']['sha256'], 'FBX_IMPORTED_OPACITY_BINDING_CHANGED')
            alpha_policy='verified same color-file alpha; image datablock may differ by color space'
        else:
            require(alpha.default_value==1, 'FBX_IMPORTED_OPACITY_CHANGED')
            alpha_policy='constant one'
        require(item.get('opacity')==1, 'FBX_IMPORTED_OPACITY_CHANGED')
        pixels,_,depth=png_pixels(contained(portable,item['maps']['color']['path']))
        height,width=pixels.shape[:2]
        require(tuple(color.image.size)==(width,height), 'FBX_IMPORTED_COLOR_DIMENSIONS_CHANGED')
        if pixels.shape[2]==4:
            require(np.all(pixels[:,:,3]==2**depth-1), 'FBX_COLOR_ALPHA_NOT_OPAQUE')
        values=np.empty(width*height*4,np.float32);color.image.pixels.foreach_get(values)
        values=values.reshape(height,width,4)
        require(np.isfinite(values).all() and np.all(values[:,:,3]==1), 'FBX_IMPORTED_OPACITY_CHANGED')
        # PNG rows are top-down; Blender image pixels are bottom-up. Zero is
        # invariant under sRGB decoding, so this checks every true-black pixel.
        expected_black=np.all(pixels[:,:,:3]==0,axis=2)[::-1]
        imported_black=np.all(values[:,:,:3]==0,axis=2)
        require(np.array_equal(imported_black,expected_black), 'FBX_IMPORTED_TRUE_BLACK_CHANGED')
        del values
        if alpha_image is not None:
            require(tuple(alpha_image.size)==(width,height), 'FBX_IMPORTED_OPACITY_DIMENSIONS_CHANGED')
            alpha_values=np.empty(width*height*4,np.float32);alpha_image.pixels.foreach_get(alpha_values)
            alpha_values=alpha_values.reshape(height,width,4)[:,:,3]
            require(np.isfinite(alpha_values).all() and np.all(alpha_values==1), 'FBX_IMPORTED_OPACITY_CHANGED')
            del alpha_values
        reports.append({'slot_index':item['slot_index'],'name':material.name,'status':'passed',
            'resolved_texture_paths':resolved,'normal_space':'TANGENT','normal_strength':1,
            'opacity':1,'opacity_binding':alpha_policy,'color_pixels_checked':width*height,
            'alpha_pixels_checked':width*height if alpha_image is not None else 0,
            'alpha_datablock_distinct':alpha_image is not None and alpha_image!=color.image,
            'true_black_pixels':int(np.count_nonzero(expected_black)),
            'true_black_check':'All decoded color pixels; exact zero RGB after PNG row inversion; opaque alpha independent of RGB'})
    return reports


def import_portable(portable, criteria, expected=None, create_viewer=True):
    clean_scene();metadata=read(portable/'export.json');materials=read(portable/'materials.json')['materials']
    require(metadata['criteria_sha256']==digest(CRITERIA_PATH),'FBX_CRITERIA_CHANGED')
    profile,declared=resolve({'format':'fbx','export_profile':metadata['profile']['id'],
        'source_axes':metadata['unit_transform']['source_axes'],'uniform_scale':metadata['unit_transform']['uniform_scale'],
        'units':{'mode':'source_units_unknown','acknowledge':True} if metadata['unit_transform']['units_mode']=='source_units_unknown'
        else {'mode':'user_declared_units','meters_per_source_unit':metadata['unit_transform']['meters_per_source_unit']}})
    require(metadata['profile']==profile and metadata['profile_sha256']==digest(PROFILE_PATH),'FBX_PROFILE_METADATA_CHANGED')
    require(all(metadata['unit_transform'].get(key)==value for key,value in declared.items()),'FBX_TRANSFORM_METADATA_CHANGED')
    for item in materials:
        for descriptor in item['maps'].values():require(digest(contained(portable,descriptor['path']))==descriptor['sha256'],'FBX_TEXTURE_CHANGED')
        if 'orm' in item['maps']:
            orm=item['maps']['orm']
            require(orm.get('channels')==ORM_CHANNELS and orm.get('srgb') is False
                    and orm['sha256']==orm['source_sha256'] and orm['byte_reused'],'FBX_ORM_CONTRACT_CHANGED')
        require(item['normal_convention']==profile['normal_convention'],'FBX_MATERIAL_NORMAL_CONVENTION')
        require(normal_pixel_contract(contained(portable,item['maps']['normal']['path']),item['normal_convention'])==
                item['maps']['normal']['canonical_pixels'],'FBX_NORMAL_CANONICAL_PIXELS_CHANGED')
    raw,raw_report=raw_fbx(portable/'asset.fbx');require(raw_report['settings']['UnitScaleFactor']==1,'FBX_UNIT_METADATA_CHANGED')
    exporter=metadata.get('exporter',{})
    if exporter.get('mesh_smooth_type')=='EDGE':
        require(raw_report['edge_smoothing'] is not None and raw_report['edge_smoothing']==exporter.get('edge_smoothing'),
                'FBX_EDGE_SMOOTHING_CHANGED')
    rotation=np.asarray(profile['blender_to_output_rotation']);inverse=np.eye(4);inverse[:3,:3]=rotation.T*.01
    raw_reference=transformed(raw,inverse)
    if expected is not None:direct_check,_=compare_attributes(expected,raw_reference,criteria)
    else:direct_check={'status':'passed','scope':'Raw FBX is the immutable extracted-file reference; original source comparison retained in export.json'}
    outcome=bpy.ops.import_scene.fbx(filepath=str(portable/'asset.fbx'),use_image_search=False,use_custom_normals=True,
        use_anim=False,use_subsurf=False,use_custom_props=False,global_scale=1.0)
    meshes=[obj for obj in bpy.context.scene.objects if obj.type=='MESH']
    require(outcome=={'FINISHED'} and len(meshes)==1,'FBX_REIMPORT_LAYOUT')
    obj=meshes[0];native_imported=imported_world_surface(obj)
    checked,mapping=compare_attributes(raw_reference,native_imported,criteria,check_basis=False)
    native_basis=measure_native_basis(raw_reference,native_imported,mapping,criteria)
    native_pass=native_basis['status']=='passed'
    imported=preserve_basis(raw_reference,native_imported,mapping)
    preserved,_=compare_attributes(raw_reference,imported,criteria)
    preserved.update(policy=VIEWER_BASIS_POLICY,
        scope='Serialized FBX normal/tangent floats mapped bijectively to separately imported positions, topology, UV and material; no custom-normal reset',
        mapping_sha256=hashlib.sha256(mapping.tobytes()).hexdigest())
    limitations=[] if native_pass else [{'code':'NATIVE_BLENDER_FBX_INVALID_BASIS' if native_basis['status']=='failed_invalid_basis' else 'NATIVE_BLENDER_FBX_BASIS_QUANTIZATION','stage':'validate_fbx',
        'severity':'quality_limited','native_status':native_basis['status'],'invalid_basis_corners':native_basis['invalid_basis_corners'],
        'invalid_fields':native_basis['fields'],'native_handedness':native_basis['handedness'],
        'maximum_errors':native_basis['maximum_errors'],'normal_threshold_l2':criteria['corner_normal_l2_max'],
        'tangent_threshold_l2':criteria['corner_tangent_l2_max'],
        'scope':'Blender native imported basis fails unchanged tolerance; portable viewer uses separately verified serialized FBX basis'}]
    quality_status=metadata['quality_status'] if native_pass else 'quality_limited'
    paths=[]
    for image in bpy.data.images:
        if image.type!='IMAGE':continue
        path=Path(bpy.path.abspath(image.filepath)).resolve()
        require(path.is_relative_to(portable.resolve()) and path.is_file(),'FBX_IMPORT_EXTERNAL_TEXTURE')
        paths.append(path.relative_to(portable).as_posix())
    require(all(item['maps'][kind]['path'] in paths for item in materials for kind in ('color','normal')), 'FBX_AUTOMATIC_TEXTURE_BINDING_MISSING')
    slot_bindings=imported_material_bindings(obj,materials,portable)
    # Check decoded world directions at fixed barycentric locations in every
    # triangle, using corresponding raw/imported UV/TBN and actual PNG pixels.
    normal_errors=[]
    weights=np.array([.2,.3,.5])
    for slot,item in enumerate(materials):
        faces=np.where(imported['materials']==slot)[0]
        if not len(faces):continue
        uv=np.sum(imported['uv'][faces]*weights[None,:,None],axis=1)
        local=sample_normals(contained(portable,item['maps']['normal']['path']),uv,item['normal_convention'])
        values=[]
        for data,which,corner_order in ((imported,faces,None),(raw_reference,mapping[faces,0],mapping[faces,1])):
            basis=[]
            for key in ('tangents','bitangents','normals'):
                corners=data[key][which]
                if corner_order is not None:corners=np.take_along_axis(corners,((np.arange(3)[None,:]+corner_order[:,None])%3)[:,:,None],axis=1)
                basis.append(np.sum(corners*weights[None,:,None],axis=1))
            vector=sum(basis[index]*local[:,index,None] for index in range(3));vector/=np.linalg.norm(vector,axis=1,keepdims=True);values.append(vector)
        angles=np.degrees(np.arccos(np.clip(np.sum(values[0]*values[1],axis=1),-1,1)));normal_errors.extend(angles.tolist())
    maximum=max(normal_errors,default=0.0);require(maximum<=criteria['decoded_world_normal_angle_degrees_max'],'FBX_DECODED_NORMAL_DIRECTION_CHANGED')
    result={'status':'passed','scope':'Independent imported geometry/material mapping and preserved serialized FBX basis; native Blender basis has its own status',
            'statistics':statistics(imported),'raw_attributes':direct_check,'imported_geometry':checked,
            'native_blender_basis':native_basis,'preserved_fbx_basis':preserved,'limitations':limitations,'quality_status':quality_status,
            'decoded_world_normal':{'samples':len(normal_errors),'maximum_degrees':maximum,'threshold_degrees':criteria['decoded_world_normal_angle_degrees_max'],
                'scope':'Serialized FBX basis versus float-preserved basis on independently imported corners; native Blender quantization is separately reported'},
            'raw_fbx':raw_report,'material_bindings':{'automatic':['color','normal'],'explicit_sidecar_setup':['ao','roughness','metallic'],
                'resolved_texture_paths':sorted(set(paths)),'slots':slot_bindings,'use_image_search':False},'unreal_import':'unverified',
            'tangent_policy':'Raw serialized FBX basis preserved on verified imported corners; actual legacy Blender recomputation measured separately'}
    if create_viewer:
        metadata.update(quality_status=quality_status,export_limitations=limitations,
            native_blender_basis=native_basis,preserved_fbx_basis=preserved,viewer_basis_policy=VIEWER_BASIS_POLICY)
        write(portable/'export.json',metadata)
        viewer=portable/'viewer';viewer.mkdir(exist_ok=False);viewer_materials=[]
        for index,item in enumerate(materials):
            entry={'slot_index':index,'name':item['name'],'maps':{},'roughness':item['roughness'],'metallic':item['metallic']}
            for kind,descriptor in item['maps'].items():
                destination=viewer/f'material_{index:03d}_{kind}{Path(descriptor["path"]).suffix}'
                source=contained(portable,descriptor['path'])
                conversion=invert_green(source,destination) if kind=='normal' and item['normal_convention']=='DirectX' else None
                if conversion is None:shutil.copyfile(source,destination)
                entry['maps'][kind]={'path':destination.relative_to(portable).as_posix(),'sha256':digest(destination),'conversion':conversion}
            viewer_materials.append(entry)
        display,serialization=export_float_viewer(imported,viewer,viewer_materials,criteria)
        result['viewer_serialization']=serialization
        display={key:('viewer/'+value if key in ('obj','tangents') else value) for key,value in display.items()}
        display['materials']=[{'name':f'material_{index:03d}',**{kind:entry['maps'][kind]['path'] for kind in ('color','normal','ao')},
            **({'orm':entry['maps']['orm']['path']} if 'orm' in entry['maps'] else {}),
            'roughness':entry['roughness'],'metallic':entry['metallic'],'normal_convention':'OpenGL','color_interpretation':'captured_appearance'}
            for index,entry in enumerate(viewer_materials)]
        if len(display['materials'])==1:display['material']={key:value for key,value in display['materials'][0].items() if key!='name'}
        display['source_frame']='Declared source basis normalized to Blender Z-up/Y-forward, meters by explicit convention'
        display['provenance']='Separate-process FBX geometry import; verified raw FBX corner basis preservation; maps derive only from package textures'
        result['display']=display;result['viewer_normal_conversions']=[entry['maps']['normal'] for entry in viewer_materials]
        files=inventory(portable)
        descriptor={'schema_version':1,'kind':'fbx_asset',
                    'descriptor_id':str(uuid.uuid5(uuid.NAMESPACE_URL,'obliqforge-fbx-viewer:'+digest(portable/'asset.fbx'))),
                    'identity_scope':'portable_viewer_descriptor_not_project_artifact',
                    'source_artifact_id':metadata['source_binding']['source_artifact_id'],
                    'source_manifest_sha256':metadata['source_binding']['source_manifest_sha256'],
                    'display':display,'files':files,'validation':{'status':'passed'},'quality_status':metadata['quality_status'],
                    'source_quality':metadata['source_quality'],'physical_scale_known':False,
                    'parameters':metadata.get('parameters',{}),'profile':metadata['profile'],'unit_transform':metadata['unit_transform']}
        write(portable/'viewer-manifest.json',descriptor)
    return result


def validate_fbx(request, out):
    execution=activate(request.get('blender_binding'));source=Path(request['source_directory']);exported=read(source/'result.json')
    for name,expected in exported['files'].items():require(digest(contained(source,name))==expected,'FBX_EXPORT_OUTPUT_CHANGED')
    portable=out/'Независимый импорт'/'portable';shutil.copytree(source/'portable',portable)
    with np.load(source/'export-contract.npz',allow_pickle=False) as loaded:expected={key:loaded[key] for key in loaded.files}
    validation=import_portable(portable,read(CRITERIA_PATH),expected)
    write(portable/'validation.json',validation)
    return {'state':'completed','kind':'fbx_validation','portable_directory':portable.relative_to(out).as_posix(),
            'validation':validation,'execution_policy':execution,'statistics':validation['statistics']}
