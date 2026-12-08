"""Trusted test-only commandlet, executed inside a new isolated UE project."""
import hashlib, json, math, os, traceback
from pathlib import Path
import unreal

request=json.loads(Path(os.environ['OBLIQFORGE_UE3D_REQUEST']).read_text(encoding='utf-8'))
report={'state':'running','mode':request['mode'],'engine_version':unreal.SystemLibrary.get_engine_version()}
def save():Path(request['output']).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
def describe(value):return {name:str(getattr(value,name))[:500] for name in dir(value) if not name.startswith('_')}
def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def vector(value):return [float(value.x),float(value.y),float(value.z)]
def import_assets():
    report.update(importer_path='legacy FbxFactory through AssetImportTask',assets=[],scope='Separate StaticMesh per file; no LOD-group assembly or pixel/render qualification')
    for index,item in enumerate(request['assets']):
        source=Path(item['fbx']).resolve(strict=True);assert sha(source)==item['sha256']
        metadata=json.loads((source.parent/'export.json').read_text(encoding='utf-8'))
        assert metadata['profile']['id']=='fbx-unreal-static-v1'
        materials=json.loads((source.parent/'materials.json').read_text(encoding='utf-8'))['materials']
        for material in materials:
            assert material['normal_convention']=='DirectX' and material['unreal_normal_import_flip_green'] is False
            for mapping in material['maps'].values():assert sha(source.parent/mapping['path'])==mapping['sha256']
        settings=unreal.FbxImportUI()
        for name,value in {'automated_import_should_detect_type':False,'import_mesh':True,'import_as_skeletal':False,'import_animations':False,'import_materials':True,'import_textures':True,'mesh_type_to_import':unreal.FBXImportType.FBXIT_STATIC_MESH,'original_import_type':unreal.FBXImportType.FBXIT_STATIC_MESH}.items():settings.set_editor_property(name,value)
        mesh_settings=settings.get_editor_property('static_mesh_import_data')
        values={'import_uniform_scale':1.0,'convert_scene':False,'convert_scene_unit':True,'force_front_x_axis':False,'normal_import_method':unreal.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS_AND_TANGENTS,'normal_generation_method':unreal.FBXNormalGenerationMethod.MIKK_T_SPACE,'import_mesh_lods':False,'generate_lightmap_u_vs':False,'build_nanite':False,'remove_degenerates':False,'auto_generate_collision':False,'combine_meshes':True,'transform_vertex_to_absolute':True,'bake_pivot_in_vertex':False,'reorder_material_to_fbx_order':True}
        for name,value in values.items():mesh_settings.set_editor_property(name,value)
        texture_settings=settings.get_editor_property('texture_import_data');texture_settings.set_editor_property('invert_normal_maps',False)
        task=unreal.AssetImportTask()
        for name,value in {'filename':str(source),'destination_path':f'/Game/ObliqForge3D/Level{index}','destination_name':f'Asset{index}','automated':True,'replace_existing':False,'save':True,'factory':unreal.FbxFactory(),'options':settings}.items():task.set_editor_property(name,value)
        row={'index':index,'source':str(source),'sha256':sha(source),'settings':{k:str(v) for k,v in values.items()},'normal_map_flip_green_requested':False,'expected':item['expected']};report['assets'].append(row);save()
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        paths=list(task.get_editor_property('imported_object_paths'));loaded=[unreal.load_asset(path) for path in paths]
        meshes=[asset for asset in loaded if isinstance(asset,unreal.StaticMesh)];assert len(meshes)==1,paths
        asset=meshes[0];bounds=asset.get_bounding_box();minimum=vector(bounds.min);maximum=vector(bounds.max)
        row.update(imported_paths=paths,mesh_path=asset.get_path_name(),triangles=asset.get_num_triangles(0),vertices=asset.get_num_vertices(0),lod_count=asset.get_num_lods(),sections=asset.get_num_sections(0),material_slots=len(asset.get_editor_property('static_materials')),bounds_min_cm=minimum,bounds_max_cm=maximum)
        imported_settings=asset.get_editor_property('asset_import_data')
        row['persisted_import_settings']={name:str(imported_settings.get_editor_property(name)) for name in values}
        assert imported_settings.get_editor_property('normal_import_method')==unreal.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS_AND_TANGENTS
        try:
            model=asset.get_editor_property('source_models')[0];build=model.get_editor_property('build_settings')
            row['build_settings']={name:str(build.get_editor_property(name)) for name in ('recompute_normals','recompute_tangents','use_mikk_t_space','generate_lightmap_u_vs','use_full_precision_u_vs')}
            assert not build.get_editor_property('recompute_normals') and not build.get_editor_property('recompute_tangents')
        except Exception as error:
            if isinstance(error,AssertionError):raise
            row['build_settings']={'status':'unverified','reason':str(error),'scope':'StaticMeshEditorSubsystem unavailable in commandlet; no GUI session started'}
        expected=item['expected'];diagonal=math.dist(expected['bounds_min_cm'],expected['bounds_max_cm']);tolerance=diagonal*1e-6
        error=max(abs(actual-want) for actuals,wants in ((minimum,expected['bounds_min_cm']),(maximum,expected['bounds_max_cm'])) for actual,want in zip(actuals,wants))
        row.update(maximum_bounds_error_cm=error,bounds_tolerance_cm=tolerance)
        assert error<=tolerance,(minimum,maximum,expected)
        assert row['triangles']==expected['triangles'] and row['lod_count']==1 and row['material_slots']==len(materials)
        row['materials']=[]
        for slot in range(row['material_slots']):
            material=asset.get_material(slot);record={'slot':slot,'name':material.get_name(),'textures':[],'connections':{},'blend_mode':str(material.get_editor_property('blend_mode'))};textures={}
            assert material.get_editor_property('blend_mode')==unreal.BlendMode.BLEND_OPAQUE
            for role,property_name in [('color','MP_BASE_COLOR'),('normal','MP_NORMAL'),('ao','MP_AMBIENT_OCCLUSION'),('roughness','MP_ROUGHNESS'),('metallic','MP_METALLIC')]:
                node=unreal.MaterialEditingLibrary.get_material_property_input_node(material,getattr(unreal.MaterialProperty,property_name))
                record['connections'][role]=node.get_class().get_name() if node else None
                if node and node.get_class().get_name()=='MaterialExpressionTextureSample':
                    texture=node.get_editor_property('texture');assert texture is not None
                    textures[texture.get_path_name()]=texture
                    imported_filename=texture.get_editor_property('asset_import_data').get_first_filename()
                    binding={'node':node.get_class().get_name(),'texture':texture.get_path_name(),'source_filename':imported_filename}
                    record['connections'][role]=binding
                    if role in ('color','normal'):
                        expected_map=materials[slot]['maps'][role]
                        imported_file=Path(imported_filename).resolve(strict=True)
                        expected_file=(source.parent/expected_map['path']).resolve(strict=True)
                        assert imported_file==expected_file,(role,imported_file,expected_file)
                        assert sha(imported_file)==expected_map['sha256']
                        binding.update(source_sha256=sha(imported_file),per_level_map_binding='passed')
                        assert texture.get_editor_property('srgb') is (role=='color')
                        if role=='normal':
                            assert texture.get_editor_property('compression_settings')==unreal.TextureCompressionSettings.TC_NORMALMAP
                            assert texture.get_editor_property('flip_green_channel') is False
            for required_role in ('color','normal'):
                assert isinstance(record['connections'][required_role],dict),record
            for texture in textures.values():
                entry={'name':texture.get_name(),'class':texture.get_class().get_name(),'srgb':texture.get_editor_property('srgb'),'compression_settings':str(texture.get_editor_property('compression_settings')),'flip_green_channel':texture.get_editor_property('flip_green_channel')}
                import_data=texture.get_editor_property('asset_import_data');entry['source_filename']=import_data.get_first_filename()
                record['textures'].append(entry)
                if 'TC_NORMALMAP' in entry['compression_settings']:assert entry['srgb'] is False and entry['flip_green_channel'] is False
            row['materials'].append(record)
        row.update(state='passed',normal_tangent_numeric_comparison='unverified: Python API exposes build policy; per-corner native arrays not compared',normal_convention='DirectX package pixels; importer and texture green flips disabled',rendering='unverified: headless NullRHI; no pixel comparison',material_scope='Actual automatic connections recorded; AO and scalar constants are not claimed imported')
        save();assert sha(source)==item['sha256']
    report['state']='passed'
try:
    if request['mode']=='import':import_assets()
    else:
        assert request['mode']=='probe','Unsupported test mode'
        types=['FbxFactory','FbxImportUI','FbxStaticMeshImportData','FBXNormalImportMethod','FBXNormalGenerationMethod','StaticMesh','StaticMeshEditorSubsystem','StaticMeshDescription','MaterialEditingLibrary','AssetImportTask','Texture2D']
        report['api']={name:describe(getattr(unreal,name)) if hasattr(unreal,name) else None for name in types}
        options=unreal.FbxImportUI();mesh=options.get_editor_property('static_mesh_import_data')
        report['defaults']={}
        for name in ('import_uniform_scale','convert_scene','force_front_x_axis','convert_scene_unit','normal_import_method','normal_generation_method','import_mesh_lo_ds','import_mesh_lods','generate_lightmap_u_vs','generate_lightmap_uvs','build_nanite','remove_degenerates','combine_meshes','auto_generate_collision','transform_vertex_to_absolute','bake_pivot_in_vertex','reorder_material_to_fbx_order'):
            try:report['defaults'][name]=str(mesh.get_editor_property(name))
            except Exception as error:report['defaults'][name]={'unavailable':str(error)}
        report['state']='passed'
except Exception as error:report.update(state='failed',error=repr(error),traceback=traceback.format_exc());raise
finally:save()
