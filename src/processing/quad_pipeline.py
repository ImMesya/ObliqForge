"""Quad stages within the existing managed worker adapter; native/editable stays separate."""
import hashlib,json,math,shutil,sys,time
from pathlib import Path
import bpy,numpy as np
from geometry import active,arrays,require,sha,write,stats,uv_check,compare
from artifact_io import load,material_inventory,export_obj,final_material,render_previews,read_glb
from diagnostics import representation,signature,uv_metrics,padding_measure,glb_representation
from uv_profiles import PROFILES,uv_preview
from quad_geometry import *
from baking import bake_maps
from quality import build_quality

TANGENT_EXECUTION_POLICY='serial-native-mikk-v1'

def tangent_execution_policy(request,render):
    """The pinned parallel Mikk calculation has scheduler-dependent final bits."""
    require(request.get('native_task_threads')==1,'QUAD_TANGENT_EXECUTION_POLICY: request requires one native task thread')
    require(request.get('execution_policy',{}).get('quad_tangent_policy')==TANGENT_EXECUTION_POLICY,
        'QUAD_TANGENT_EXECUTION_POLICY: missing versioned serial policy')
    arguments=sys.argv[:sys.argv.index('--')] if '--' in sys.argv else sys.argv
    indices=[i for i,value in enumerate(arguments) if value=='--threads']
    require(len(indices)==1 and indices[0]+1<len(arguments) and arguments[indices[0]+1]=='1',
        'QUAD_TANGENT_EXECUTION_POLICY: actual Blender invocation must contain --threads 1')
    before=signature(render,True);render.data.free_tangents();after=signature(render,True)
    require(before==after,'QUAD_TANGENT_NONDETERMINISTIC: repeated native calculation differs')
    return {'quad_tangent_policy':TANGENT_EXECUTION_POLICY,'native_task_threads':1,
        'actual_process_threads_argument':1,'deterministic_recompute':'passed',
        'corner_tangents_sha256':after['corner_tangents'],
        'scope':'Invocation-local native task scheduler; Cycles device remains separately measured; exact hashes, no numerical tolerance'}

def binding(native,render,mapping,request,previous=None):
    previous=previous or {}
    high_id=request.get('high_artifact_id') or request.get('prepared_artifact_id') or previous.get('high_artifact_id')
    high_sha=request.get('high_manifest_sha256') or previous.get('high_manifest_sha256')
    digest=hashlib.sha256(mapping['triangle_vertices'].tobytes()+mapping['native_faces'].tobytes()+mapping['native_corners'].tobytes()).hexdigest()
    policy=request.get('execution_policy',{}).get('quad_tangent_policy') or previous.get('quad_tangent_policy')
    return {'version':'quad-bake-binding/2','quad_tangent_policy':policy,
            'native':native_signature(native),'render':signature(render,True),
            'triangulation_sha256':digest,'high_artifact_id':high_id,'high_manifest_sha256':high_sha}

def check_binding(native,render,mapping,previous,request=None):
    expected=previous.get('bake',{}).get('quad_binding');require(expected,'STALE_BAKED_ATTRIBUTES: missing quad binding')
    actual=binding(native,render,mapping,request or {},expected)
    require(actual==expected,'STALE_BAKED_ATTRIBUTES: native/render/triangulation/high binding')
    return {'status':'passed','version':'quad-bake-binding/2','checked':['native geometry/topology/shading/UV','render positions/triangles/normals/UV/tangents','native corner mapping','prepared high ID/SHA','versioned deterministic tangent execution policy']}

def verify_frozen_render(native,render,mapping,metadata):
    regenerated,new_mapping,contract=render_copy(native)
    try:
        require(contract['sha256']==metadata['sha256'],'STALE_BAKED_ATTRIBUTES: triangulation metadata')
        require(all(np.array_equal(mapping[key],new_mapping[key]) for key in new_mapping),'STALE_BAKED_ATTRIBUTES: native/render mapping')
        expected=signature(regenerated,False);actual=signature(render,False)
        for key in ('positions','triangulation','corner_normals','uv'):
            require(expected.get(key)==actual.get(key),'STALE_BAKED_ATTRIBUTES: frozen render '+key)
    finally:bpy.data.objects.remove(regenerated,do_unlink=True)

def unwrap_quad(native,params,criteria):
    profile=params.get('uv_profile','smart66-concave-v2');require(profile in PROFILES,'UNKNOWN_UV_PROFILE')
    # The inherited SmartProject profiles operate on native polygons. Geometry-angle
    # seam construction in 2.1 assumed triangles and cannot be silently reused here.
    require(PROFILES[profile]['chart_method']=='SmartProject','QUAD_UV_PROFILE_UNSUPPORTED')
    shading=params.get('shading_policy','preserve');require(shading in ('preserve','smooth'),'UNKNOWN_SHADING_POLICY')
    resolution=int(params.get('resolution',2048));padding=int(params.get('padding_px',16))
    require(resolution in (256,512,1024,2048,4096),'UNSUPPORTED_QUAD_RESOLUTION')
    before=native_signature(native);active(native)
    if shading=='smooth':
        if native.data.has_custom_normals:bpy.ops.mesh.customdata_custom_splitnormals_clear()
        native.data.polygons.foreach_set('use_smooth',np.ones(len(native.data.polygons),bool));native.data.update()
    for layer in list(native.data.uv_layers):native.data.uv_layers.remove(layer)
    native.data.uv_layers.new(name='ObliqForgeUV')
    policy=PROFILES[profile];start=time.monotonic()
    bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
    try:
        bpy.ops.uv.smart_project(angle_limit=math.radians(policy['angle_degrees']),margin_method='FRACTION',
            island_margin=padding/resolution if profile=='legacy-smart66-v1' else 0,
            area_weight=policy['area_weight'],correct_aspect=True,scale_to_bounds=False)
        if profile!='legacy-smart66-v1':
            bpy.ops.uv.select_all(action='SELECT');bpy.ops.uv.average_islands_scale(scale_uv=False,shear=False)
            bpy.ops.uv.pack_islands(rotate=True,rotate_method='ANY',scale=True,merge_overlap=False,margin_method='FRACTION',
                margin=padding/resolution,pin=False,shape_method='CONCAVE',udim_source='CLOSEST_UDIM')
    finally:bpy.ops.object.mode_set(mode='OBJECT')
    after=native_signature(native)
    for key in ('positions','face_sizes','face_indices'):require(before[key]==after[key],'QUAD_UV_CHANGED_TOPOLOGY')
    if shading=='preserve':require(before['corner_normals']==after['corner_normals'],'QUAD_UV_CHANGED_NORMALS')
    render,mapping,triangulation=render_copy(native)
    result=uv_check(render,resolution,padding,criteria);result.update(profile=profile,shading_policy=shading,
        profile_settings=policy,diagnostics=uv_metrics(render,resolution),padding_check=padding_measure(render,resolution,padding),
        native_attributes_before=before,native_attributes_after=after,wall_seconds=time.monotonic()-start,
        evaluation='Frozen explicit render derivative; native polygons preserved')
    require(result['padding_check']['status']=='passed','UV_ISLAND_PADDING');result['islands']=result['diagnostics']['islands']
    return render,mapping,triangulation,result

def export_quad_obj(native,out):
    out=Path(out);xyz,indices,sizes,starts=native_arrays(native);mesh=native.data
    require(mesh.uv_layers.active is not None,'QUAD_OBJ_UV_MISSING')
    uv=np.empty(len(mesh.loops)*2,np.float32);mesh.uv_layers.active.data.foreach_get('uv',uv)
    normals=np.empty(len(mesh.corner_normals)*3,np.float32);mesh.corner_normals.foreach_get('vector',normals)
    (out/'model_quad.mtl').write_text('newmtl Captured\nKd 1 1 1\nd 1\nmap_Kd color.png\n',encoding='ascii')
    with (out/'model_quad.obj').open('w',encoding='ascii',newline='\n',buffering=1024*1024) as stream:
        stream.write('# Native editable polygon connectivity; source numeric units unknown\nmtllib model_quad.mtl\nusemtl Captured\n')
        np.savetxt(stream,xyz,fmt='v %.9g %.9g %.9g');np.savetxt(stream,uv.reshape(-1,2),fmt='vt %.9g %.9g')
        np.savetxt(stream,normals.reshape(-1,3),fmt='vn %.9g %.9g %.9g')
        for start,size in zip(starts,sizes):
            stream.write('f '+' '.join(f'{indices[i]+1}/{i+1}/{i+1}' for i in range(int(start),int(start+size)))+'\n')
    return {'path':'model_quad.obj','mtl':'model_quad.mtl','native_faces':len(sizes),'quads':int((sizes==4).sum()),
            'contract':'Native polygon position connectivity and independent corner UV/normal indices; OBJ PBR interpretation varies by importer'}

def public_blend(native,render,mapping,out,metadata):
    """Write a new clean Scene dependency closure, never the working bpy Main."""
    scene=bpy.data.scenes.new('ObliqForgeAsset');quad=native.copy();quad.data=native.data.copy();quad.name='QuadMesh'
    runtime=render.copy();runtime.data=render.data.copy();runtime.name='RuntimeSurface'
    scene.collection.objects.link(quad);scene.collection.objects.link(runtime)
    quad.hide_render=True;quad.hide_viewport=True
    quad['editing_instructions']='Editable native polygons. Unhide to edit. Normal map is baked for RuntimeSurface; topology/UV/shading edits require new bake.'
    runtime['surface_contract']='Frozen triangulated derivative with copied native corner normals and UV; exact bake surface'
    scene['ObliqForge']=json.dumps(metadata,sort_keys=True)
    for obj in (quad,runtime):
        obj.animation_data_clear()
        for mat in obj.data.materials:
            if mat and mat.use_nodes:
                for node in mat.node_tree.nodes:
                    if node.type=='TEX_IMAGE' and node.image:
                        if node.image.packed_file is None:node.image.pack()
                        node.image.filepath='//'+Path(node.image.filepath).name
    for name,domain,values in (('native_face_id','FACE',mapping['native_faces']),('native_corner_id','CORNER',mapping['native_corners'].ravel())):
        attr=runtime.data.attributes.get(name) or runtime.data.attributes.new(name,'INT',domain);attr.data.foreach_set('value',values)
    # This is the final Blender operation in a private managed process. Save a
    # clean regular main file rather than a library/checkpoint or the working Main.
    bpy.context.window.scene=scene
    for other in list(bpy.data.scenes):
        if other!=scene:bpy.data.scenes.remove(other)
    for other in list(bpy.data.objects):
        if other not in (quad,runtime):bpy.data.objects.remove(other,do_unlink=True)
    for text in list(bpy.data.texts):bpy.data.texts.remove(text)
    for data in (bpy.data.meshes,bpy.data.materials,bpy.data.images,bpy.data.node_groups):
        for item in data:item.use_fake_user=False
    bpy.ops.outliner.orphans_purge(do_local_ids=True,do_linked_ids=False,do_recursive=True)
    for view_layer in scene.view_layers:view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(Path(out)/'asset.blend'),compress=True,copy=True,check_existing=False)
    return {'path':'asset.blend','editable_object':'QuadMesh','runtime_object':'RuntimeSurface',
        'scope':'Clean own scene, packed images, no high-poly; RuntimeSurface initially visible, QuadMesh unhide to edit',
        'normal_surface':'RuntimeSurface frozen before bake; changing native topology/UV/shading requires rebake'}

def export_quad_bundle(native,render,mapping,out,params,previous,export_runtime):
    fmt=params.get('format','all');require(fmt in ('glb','obj','both','blend','all'),'INVALID_EXPORT_FORMAT')
    check_binding(native,render,mapping,previous)
    scale=float(params.get('scale',1));require(math.isfinite(scale) and scale>0,'INVALID_EXPORT_SCALE')
    # Existing runtime exporter owns the explicit scale and version-specific GLB basis policy.
    runtime_params={**params,'format':'glb' if fmt in ('glb','both','all') else 'obj'}
    result=export_runtime(render,out,runtime_params)
    xyz,_,_,_=native_arrays(native);native.data.vertices.foreach_set('co',(xyz*scale).ravel());native.data.update()
    native.data.materials.clear();native.data.materials.append(render.data.materials[0])
    for face in native.data.polygons:face.material_index=0
    result['format']=fmt;result['editable_obj']=None;result['blend']=None
    if fmt in ('obj','both','all'):result['editable_obj']=export_quad_obj(native,out)
    if fmt in ('blend','all'):result['blend']={'path':'asset.blend','status':'pending clean final save'}
    result['render_obj']='model.obj';result['native_topology']='native polygons retained; runtime GLB is explicitly triangulated'
    path=Path(out)/'export-metadata.json';metadata=json.loads(path.read_text())
    metadata.update(format=fmt,editable_obj=result['editable_obj'],blend=result['blend'],
        triangulation='Explicit native face/corner mapping, '+TRIANGULATION_POLICY,
        triangulation_sha256=previous['triangulation']['sha256'],attribution=previous.get('attribution',{}),
        high_artifact_id=previous['bake']['quad_binding'].get('high_artifact_id'),
        high_manifest_sha256=previous['bake']['quad_binding'].get('high_manifest_sha256'))
    write(path,metadata)
    return result

def validate_quad_bundle(directory,out,previous,native,render,report):
    """Called only by the existing separate-process export validator."""
    directory=Path(directory);out=Path(out);expected=native_topology(native);native_before=native_signature(native)
    runtime_before=signature(render,True)
    if (directory/'model_quad.obj').is_file():
        portable=out/'quad-obj-portable';portable.mkdir()
        for name in ('model_quad.obj','model_quad.mtl','color.png','normal.png','ao.png'):shutil.copy2(directory/name,portable/name)
        old=set(bpy.data.objects);bpy.ops.wm.obj_import(filepath=str(portable/'model_quad.obj'),forward_axis='Y',up_axis='Z',use_split_objects=False,use_split_groups=False)
        objects=[o for o in bpy.data.objects if o not in old and o.type=='MESH'];require(len(objects)==1,'QUAD_OBJ_LAYOUT')
        imported=objects[0];actual=native_topology(imported)
        for key in ('geometry_vertices','faces','quads','triangles','ngons','boundary_edges','components'):
            require(actual[key]==expected[key],'QUAD_OBJ_TOPOLOGY_CHANGED: '+key)
        a=native_arrays(native);b=native_arrays(imported)
        require(np.array_equal(a[1],b[1]) and np.array_equal(a[2],b[2]),'QUAD_OBJ_CONNECTIVITY_CHANGED')
        require(np.max(np.abs(a[0]-b[0]))<=stats(render)['diagonal']*1e-6,'QUAD_OBJ_POSITIONS_CHANGED')
        for attribute,width,property_name in (('uv',2,'uv'),('normal',3,'vector')):
            origin=native.data.uv_layers.active.data if attribute=='uv' else native.data.corner_normals
            target=imported.data.uv_layers.active.data if attribute=='uv' else imported.data.corner_normals
            one=np.empty(len(origin)*width,np.float32);two=np.empty(len(target)*width,np.float32)
            origin.foreach_get(property_name,one);target.foreach_get(property_name,two)
            require(one.shape==two.shape and np.max(np.abs(one-two))<=2e-5,'QUAD_OBJ_CORNER_ATTRIBUTES_CHANGED: '+attribute)
        report['quad_obj']={'status':'passed','native_topology':actual,'materials':material_inventory(imported)}
    wire=native_wire(native,out);report['display']['native_wire']=wire
    report['native_topology']=expected
    if (directory/'asset.blend').is_file():
        portable=out/'blend-portable';portable.mkdir();path=portable/'asset.blend';shutil.copy2(directory/'asset.blend',path)
        # Same validator is already a new managed --disable-autoexec process; open
        # a relocated standalone BLEND after runtime/OBJ checks, without source files.
        bpy.ops.wm.open_mainfile(filepath=str(path),load_ui=False,use_scripts=False)
        require(len(bpy.data.texts)==0,'PUBLIC_BLEND_EMBEDDED_TEXT')
        objects=list(bpy.context.scene.objects);require({o.name for o in objects}=={'QuadMesh','RuntimeSurface'},'PUBLIC_BLEND_OBJECT_LAYOUT')
        require({o.name for o in bpy.data.objects}=={'QuadMesh','RuntimeSurface'} and len(bpy.data.meshes)==2,'PUBLIC_BLEND_EXTRA_GEOMETRY')
        require(len(bpy.data.libraries)==0,'PUBLIC_BLEND_EXTERNAL_LIBRARY')
        quad=bpy.data.objects['QuadMesh'];runtime=bpy.data.objects['RuntimeSurface']
        require(native_signature(quad)==native_before,'PUBLIC_BLEND_NATIVE_ATTRIBUTES_CHANGED')
        require(signature(runtime,True)==runtime_before,'PUBLIC_BLEND_RUNTIME_ATTRIBUTES_CHANGED')
        images=[im for im in bpy.data.images if im.source=='FILE']
        transient=[im for im in bpy.data.images if im.source=='VIEWER' and im.type in ('RENDER_RESULT','COMPOSITING')]
        require(len(images)==3 and len(bpy.data.images)==len(images)+len(transient) and
                all(im.packed_file is not None for im in images),'PUBLIC_BLEND_IMAGES_NOT_PACKED')
        require(all(not im.filepath or im.filepath.startswith('//') for im in images),'PUBLIC_BLEND_ABSOLUTE_IMAGE_PATH')
        require(not any(o.animation_data and o.animation_data.drivers for o in objects),'PUBLIC_BLEND_DRIVERS')
        info=json.loads(bpy.context.scene['ObliqForge']);require(info['kind']=='ObliqForgeEditableAsset','PUBLIC_BLEND_METADATA')
        expected_binding=previous['bake']['quad_binding']
        require(info['high_artifact_id']==expected_binding.get('high_artifact_id') and info['high_manifest_sha256']==expected_binding.get('high_manifest_sha256'),'PUBLIC_BLEND_HIGH_BINDING_CHANGED')
        with np.load(directory/'triangulation.npz',allow_pickle=False) as expected_mapping:
            for name,key in (('native_face_id','native_faces'),('native_corner_id','native_corners')):
                attr=runtime.data.attributes.get(name);require(attr is not None,'PUBLIC_BLEND_MAPPING_MISSING')
                actual_map=np.empty(len(attr.data),np.int32);attr.data.foreach_get('value',actual_map)
                require(np.array_equal(actual_map,expected_mapping[key].ravel()),'PUBLIC_BLEND_MAPPING_CHANGED')
        report['blend']={'status':'passed','opened_path':str(path),'objects':['QuadMesh','RuntimeSurface'],
            'packed_images':[{'name':im.name,'size':list(im.size),'color_space':im.colorspace_settings.name} for im in images],
            'transient_blender_viewers':[{'name':im.name,'type':im.type} for im in transient],
            'native_topology':native_topology(quad),'native_signature':native_signature(quad),'runtime_signature':signature(runtime,True),
            'scope':'Actual separate-process relocated BLEND opening with scripts disabled; no external DCC qualification'}
    report['checks'].append('native quad OBJ and clean portable BLEND checks for requested containers')

def process_quad(request,out,result,criteria,inherited,export_runtime):
    operation=request['operation'];params=request.get('params',{});source=Path(request['source_directory'])
    result['attribution']=request.get('source_attribution',inherited.get('attribution',{}))
    if operation=='remesh_quad':
        high=load(source,'prepared_high');result['source_materials']=material_inventory(high)
        native,render,mapping,triangulation,remesh_report=remesh(high,params,criteria)
        result.update(kind='quad_mesh',remesh=remesh_report,triangulation=triangulation)
        bpy.data.objects.remove(high,do_unlink=True)
    else:
        native,render,mapping=load_quad_state(source);result['remesh']=inherited.get('remesh',{})
        result['triangulation']=inherited['triangulation'];result['source_materials']=material_inventory(native)
        verify_frozen_render(native,render,mapping,result['triangulation'])
        if operation in ('bake_textures','export_asset'):
            result['execution_policy']=tangent_execution_policy(request,render)
        if operation=='analyze_mesh':
            require(not params.get('recipe'),'QUAD_ANALYSIS_RECIPE_UNSUPPORTED')
            result.update(kind='mesh_analysis',analysis=native_topology(native))
        elif operation=='unwrap_uv':
            bpy.data.objects.remove(render,do_unlink=True)
            render,mapping,triangulation,uv=unwrap_quad(native,params,criteria)
            result.update(kind='uv_mesh',triangulation=triangulation,uv=uv);result['uv']['preview']=uv_preview(render,out)
        elif operation=='bake_textures':
            high=load(request['high_directory'],'prepared_high');result['high_materials']=material_inventory(high)
            result['uv']={**inherited.get('uv',{}),**uv_check(render,int(params.get('resolution',2048)),int(params.get('padding_px',16)),criteria)}
            result['bake']=bake_maps(high,render,out,params,criteria,request.get('reuse_directory'),
                binding_identity=binding(native,render,mapping,request))
            native.data.materials.clear();native.data.materials.append(render.data.materials[0])
            for face in native.data.polygons:face.material_index=0
            result['bake']['quad_binding']=binding(native,render,mapping,request)
            result['kind']='baked_mesh';bpy.data.objects.remove(high,do_unlink=True)
        elif operation=='export_asset':
            result['bake_contract_validation']=check_binding(native,render,mapping,inherited,request)
            for name in ('color','normal','ao','mask'):shutil.copy2(source/(name+'.png'),Path(out)/(name+'.png'))
            result['export']=export_quad_bundle(native,render,mapping,out,params,inherited,export_runtime)
            result.update(kind='asset_export',bake=inherited['bake'],uv=inherited.get('uv',{}))
        else:raise ValueError('UNSUPPORTED_QUAD_OPERATION')
    if result.get('uv',{}).get('preview') and not (Path(out)/result['uv']['preview']).exists():
        target=Path(out)/result['uv']['preview'];target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source/result['uv']['preview'],target)
    result['native_topology']=native_topology(native)
    if render.data.uv_layers.active and operation not in ('remesh_quad','analyze_mesh'):
        result['representations']={'native':result['native_topology'],'render':representation(render)}
        result['native_topology']['render_vertices']=result['representations']['render']['render_vertices']
    if (Path(out)/'asset.glb').is_file():
        document,binary=read_glb(Path(out)/'asset.glb');result['representations']['direct_glb']=glb_representation(document,binary)
        result['native_topology']['render_vertices']=result['representations']['direct_glb']['render_vertices']
    result['statistics']=stats(render);result['geometry_sha256']=signature(render,False)['geometry']
    result['uv_sha256']=signature(render,False).get('uv')
    result['display']=export_obj(render,out,tangents=result['kind'] in ('baked_mesh','asset_export'))
    result['display']['native_wire']=native_wire(native,out)
    if result['kind'] in ('baked_mesh','asset_export'):
        result['display']['material']={'color':'color.png','normal':'normal.png','ao':'ao.png','roughness':params.get('roughness',.8),
            'metallic':params.get('metallic',0),'normal_convention':'OpenGL','color_interpretation':'captured_appearance'}
    save_quad_state(native,render,mapping,out)
    previews=render_previews(native,out,('wireframe',));old=Path(out)/'previews/wireframe.png';old.rename(Path(out)/'previews/native_quad_wire.png')
    previews[0].update(path='previews/native_quad_wire.png',mode='native_quad_wire')
    previews+=render_previews(render,out,('solid','captured','neutral_normal','neutral_no_normal','final') if result['kind'] in ('baked_mesh','asset_export') else ('solid',))
    if result.get('uv',{}).get('preview'):previews.append({'path':result['uv']['preview'],'mode':'uv','width':1024,'height':1024})
    result['validation']={'status':'passed','previews':previews,'scope':'Native topology and frozen render checks; exported containers require separate process'}
    result['quality']=build_quality(operation,result,inherited,request.get('source_artifact_id'))
    result['quality_status']=result['quality']['aggregate_status']
    if result.get('export',{}).get('blend'):
        (Path(out)/'EDITING.txt').write_text(
            'ObliqForge editable asset\n\nQuadMesh contains the native polygon topology and is initially hidden. '
            'Unhide QuadMesh in the Blender Outliner to edit it; hide RuntimeSurface when editing.\n'
            'RuntimeSurface is the frozen triangulated surface used for the normal bake and GLB. '
            'Changes to native topology, coordinates, UV or shading require a new derivative and bake.\n'
            'Packed textures make asset.blend portable without prepared high-poly. '
            'Source physical scale and up direction remain unmeasured. Captured color contains photographic lighting.\n'
            'OBJ/MTL color is portable; other importers may need normal and AO maps assigned manually.\n',encoding='utf-8')
        result['export']['blend']=public_blend(native,render,mapping,out,{'schema_version':1,'kind':'ObliqForgeEditableAsset',
            'high_artifact_id':result['bake']['quad_binding'].get('high_artifact_id'),
            'high_manifest_sha256':result['bake']['quad_binding'].get('high_manifest_sha256'),
            'triangulation_policy':TRIANGULATION_POLICY,'physical_scale_known':False,'scale':params.get('scale',1),
            'attribution':result.get('attribution',{})})
        metadata_path=Path(out)/'export-metadata.json';metadata=json.loads(metadata_path.read_text())
        metadata['blend']=result['export']['blend'];write(metadata_path,metadata)
    return result
