"""Portable LOD-set validation, shared-camera diagnostics and exact ZIP inventory."""
import hashlib,json,math,shutil,struct,time,zipfile
from pathlib import Path,PurePosixPath
import bpy,numpy as np
from mathutils import Vector
from geometry import active,arrays,require,sha,stats,write
from artifact_io import read_glb,clear
from diagnostics import glb_representation

def relative_file(root,name):
    require(isinstance(name,str) and name and '\\' not in name and ':' not in name,'LOD_BUNDLE_PATH')
    parts=PurePosixPath(name)
    require(not parts.is_absolute() and '..' not in parts.parts and parts.as_posix()==name,'LOD_BUNDLE_PATH')
    target=(Path(root)/name).resolve();require(target.is_relative_to(Path(root).resolve()) and target.is_file(),'LOD_BUNDLE_DEPENDENCY_MISSING: '+name)
    return target

def bundle_inventory(source,manifest):
    require(manifest.get('schema_version')==1 and manifest.get('kind')=='obliqforge_lod_set','LOD_BUNDLE_SCHEMA')
    require(manifest.get('strategy')=='independent_rebake','LOD_BUNDLE_STRATEGY')
    levels=manifest.get('levels',[]);indices=[x.get('index') for x in levels]
    require(indices==list(range(len(levels))) and 2<=len(levels)<=4,'LOD_BUNDLE_LEVEL_ORDER')
    checked={}
    for level in levels:
        files=level.get('files',[]);require(files,'LOD_BUNDLE_EMPTY_INVENTORY')
        local={}
        for entry in files:
            name=entry['path'];require(name not in local,'LOD_BUNDLE_DUPLICATE_FILE')
            path=relative_file(source,name);actual=sha(path)
            require(actual==entry['sha256'] and path.stat().st_size==entry['bytes'],'LOD_BUNDLE_HASH_MISMATCH: '+name)
            local[name]=actual;checked[name]=actual
        for name in (level['paths']['glb'],level['paths']['obj'],level['display']['obj'],level['display']['tangents']):
            require(name in local,'LOD_BUNDLE_UNREGISTERED_DEPENDENCY: '+name)
        for kind in ('color','normal','ao'):
            require(level['display']['material'][kind] in local,'LOD_BUNDLE_UNREGISTERED_MAP')
        viewer=relative_file(source,level['viewer_manifest'])
        require(sha(viewer)==level['viewer_manifest_sha256'],'LOD_VIEWER_MANIFEST_CHANGED')
        view=json.loads(viewer.read_text());require(view.get('schema_version')==1 and view.get('kind')=='asset_export','LOD_VIEWER_MANIFEST_SCHEMA')
        require(view.get('artifact_id')==level['artifact_id'],'LOD_VIEWER_IDENTITY')
    frame=manifest['common_frame'];require(frame['export_transform']['scale']==1 and frame['export_transform']['gltf_y_up'] is True,
        'LOD_BUNDLE_TRANSFORM_UNSUPPORTED')
    require(not frame.get('physical_scale_known'),'LOD_BUNDLE_UNMEASURED_PHYSICAL_SCALE')
    return checked

def import_level(path):
    old=set(bpy.data.objects);bpy.ops.import_scene.gltf(filepath=str(path),import_pack_images=True)
    objects=[o for o in bpy.data.objects if o not in old and o.type=='MESH'];require(objects,'LOD_GLB_IMPORT_EMPTY')
    active(objects[0])
    for obj in objects:obj.select_set(True)
    if len(objects)>1:bpy.ops.object.join()
    obj=bpy.context.view_layer.objects.active;bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
    return obj

def verify_obj_dependencies(source,name,registered):
    path=relative_file(source,name);base=PurePosixPath(name).parent;materials=[]
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        words=line.split()
        if words and words[0]=='mtllib':
            require(len(words)==2,'LOD_OBJ_MTL_REFERENCE');relative=(base/words[1]).as_posix()
            require(relative in registered,'LOD_OBJ_MTL_UNREGISTERED: '+relative);relative_file(source,relative);materials.append(relative)
    require(materials,'LOD_OBJ_MTL_MISSING')
    for material in materials:
        for line in relative_file(source,material).read_text(encoding='utf-8-sig').splitlines():
            words=line.split()
            if words and (words[0].lower().startswith('map_') or words[0].lower() in ('bump','norm','disp')):
                require(len(words)==2,'LOD_MTL_OPTIONS_UNSUPPORTED')
                relative=(PurePosixPath(material).parent/words[1]).as_posix()
                require(relative in registered,'LOD_OBJ_TEXTURE_UNREGISTERED: '+relative);relative_file(source,relative)

def shared_previews(objects,manifest,out):
    """All levels use one LOD0 box, three fixed views and two explicit pixel sizes."""
    scene=bpy.context.scene;frame=manifest['common_frame'];lo=np.array(frame['bounds_min']);hi=np.array(frame['bounds_max'])
    center=(lo+hi)/2;diagonal=float(np.linalg.norm(hi-lo));require(diagonal>0,'LOD_COMMON_BOUNDS')
    corners=np.array([[x,y,z] for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])])
    scene.render.resolution_x=512;scene.render.resolution_y=512;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGBA';scene.render.film_transparent=True
    scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=8;scene.cycles.seed=72841;scene.cycles.use_denoising=False
    scene.view_settings.view_transform='Standard';scene.view_settings.exposure=0;scene.view_settings.gamma=1
    scene.world.use_nodes=True;scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.15,.15,.15,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.35
    camera_data=bpy.data.cameras.new('LOD_shared_camera');camera=bpy.data.objects.new('LOD_shared_camera',camera_data);scene.collection.objects.link(camera);scene.camera=camera
    camera_data.type='ORTHO';camera_data.clip_start=max(diagonal*.0001,1e-6);camera_data.clip_end=diagonal*20
    light_data=bpy.data.lights.new('LOD_shared_area','AREA');light=bpy.data.objects.new('LOD_shared_area',light_data);scene.collection.objects.link(light)
    light.location=Vector(center)+Vector((1,-2,3))*diagonal;light.rotation_euler=(Vector(center)-light.location).to_track_quat('-Z','Y').to_euler();light_data.energy=100*diagonal*diagonal;light_data.size=diagonal
    directions=[('front',(1,-1,.65)),('back',(-1,1,.5)),('side',(-1,-1,.35))];reports=[];previews=[]
    for view,direction in directions:
        camera.location=Vector(center)+Vector(direction).normalized()*diagonal*3
        camera.rotation_euler=(Vector(center)-camera.location).to_track_quat('-Z','Y').to_euler();bpy.context.view_layer.update()
        vertical=np.array(camera.rotation_euler.to_matrix()@Vector((0,1,0)));height=float(np.ptp(corners@vertical))
        for target_pixels in (128,64):
            camera_data.ortho_scale=height*512/target_pixels
            settings={'view':view,'source_bbox_height_pixels':target_pixels,'viewport':[512,512],
                'camera_matrix_world':[list(row) for row in camera.matrix_world],'ortho_scale':camera_data.ortho_scale,
                'clip_start':camera_data.clip_start,'clip_end':camera_data.clip_end,'exposure':0,'samples':8,'seed':72841,
                'scope':'Fixed source bounds, camera/light/viewport per comparison; no per-level fit, equality gate or mipmap qualification'}
            for mode in ('silhouette','neutral_normal','captured'):
                reference=None
                for index,obj in enumerate(objects):
                    for other in scene.objects:
                        if other.type=='MESH':other.hide_render=other!=obj
                    saved=list(obj.data.materials);temporary=[]
                    for slot,original in enumerate(saved):
                        material=original.copy();temporary.append(material);obj.data.materials[slot]=material
                        tree=material.node_tree;bsdf=next(n for n in tree.nodes if n.type=='BSDF_PRINCIPLED')
                        output=next(n for n in tree.nodes if n.type=='OUTPUT_MATERIAL')
                        if mode=='neutral_normal':
                            for link in list(bsdf.inputs['Base Color'].links):tree.links.remove(link)
                            bsdf.inputs['Base Color'].default_value=(.45,.45,.45,1)
                        else:
                            emission=tree.nodes.new('ShaderNodeEmission');emission.inputs['Color'].default_value=(1,1,1,1)
                            if mode=='captured':
                                if bsdf.inputs['Base Color'].is_linked:tree.links.new(bsdf.inputs['Base Color'].links[0].from_socket,emission.inputs['Color'])
                                else:emission.inputs['Color'].default_value=bsdf.inputs['Base Color'].default_value
                            tree.links.new(emission.outputs[0],output.inputs['Surface'])
                    relative=f'previews/{view}-{target_pixels}px-{mode}-LOD{index}.png';target=Path(out)/relative;target.parent.mkdir(parents=True,exist_ok=True)
                    scene.render.filepath=str(target);bpy.ops.render.render(write_still=True)
                    image=bpy.data.images.load(str(target),check_existing=False);pixels=np.empty(len(image.pixels),np.float32);image.pixels.foreach_get(pixels);pixels=pixels.reshape(512,512,4);bpy.data.images.remove(image)
                    for slot,material in enumerate(saved):obj.data.materials[slot]=material
                    for material in temporary:bpy.data.materials.remove(material)
                    previews.append({'path':relative,'mode':mode,'level':index,'view':view,'target_object_height_pixels':target_pixels,'width':512,'height':512})
                    mask=pixels[:,:,3]>.5;y,x=np.nonzero(mask)
                    measured={'mask_pixels':int(mask.sum()),'object_height_pixels':int(y.max()-y.min()+1) if len(y) else 0,'object_width_pixels':int(x.max()-x.min()+1) if len(x) else 0}
                    require(mask.any(),'LOD_PREVIEW_EMPTY')
                    if reference is None:reference=pixels.copy()
                    delta=np.abs(pixels[:,:,:3]-reference[:,:,:3]);refmask=reference[:,:,3]>.5;union=np.count_nonzero(mask|refmask)
                    reports.append({**settings,'mode':mode,'level':index,'measured':measured,
                        'silhouette_iou':float(np.count_nonzero(mask&refmask)/union),'silhouette_changed_pixels':int(np.count_nonzero(mask!=refmask)),
                        'rgb_mae':float(delta.mean()),'rgb_rms':float(np.sqrt(np.mean(delta**2))),'rgb_max':float(delta.max()),
                        'difference_space':'Blender-decoded linear float RGB; full512-square image, not byte equality'})
    return reports,previews

def validate_bundle(source,out):
    manifest=json.loads(relative_file(source,'lods.json').read_text(encoding='utf-8-sig'));checked=bundle_inventory(source,manifest)
    objects=[];levels=[]
    for level in manifest['levels']:
        registered={entry['path'] for entry in level['files']}
        verify_obj_dependencies(source,level['paths']['obj'],registered)
        verify_obj_dependencies(source,level['display']['obj'],registered)
        path=relative_file(source,level['paths']['glb']);document,binary=read_glb(path);rep=glb_representation(document,binary)
        require(rep['triangles']==level['actual_triangles'],'LOD_GLB_TRIANGLE_COUNT')
        require(rep['render_vertices']==level['render_vertices'],'LOD_GLB_VERTEX_COUNT')
        require(all(p.get('mode',4)==4 for m in document['meshes'] for p in m['primitives']),'LOD_GLB_NOT_TRIANGLES')
        materials=document.get('materials',[]);require(materials,'LOD_GLB_MATERIAL_MISSING');maps=[]
        for material in materials:
            require(material.get('alphaMode','OPAQUE')=='OPAQUE','LOD_GLB_ALPHA_POLICY')
            bindings={'color':material['pbrMetallicRoughness']['baseColorTexture'],'normal':material['normalTexture'],'ao':material['occlusionTexture']}
            for kind,texture in bindings.items():
                im=document['images'][document['textures'][texture['index']]['source']];view=document['bufferViews'][im['bufferView']]
                start=view.get('byteOffset',0);data=binary[start:start+view['byteLength']]
                require(hashlib.sha256(data).hexdigest()==sha(relative_file(source,level['display']['material'][kind])),'LOD_EMBEDDED_MAP_MISMATCH')
                require(data[:8]==b'\x89PNG\r\n\x1a\n','LOD_MAP_FORMAT')
                dimensions=struct.unpack_from('>II',data,16);require(dimensions==(level['texture_resolution'],)*2,'LOD_MAP_RESOLUTION')
                maps.append({'kind':kind,'sha256':hashlib.sha256(data).hexdigest(),'resolution':list(dimensions)})
        obj=import_level(path);objects.append(obj);info=stats(obj);require(info['triangles']==level['actual_triangles'],'LOD_REIMPORT_TRIANGLE_COUNT')
        # Independent portable OBJ import; never infer editable connectivity by welding GLB splits.
        old=set(bpy.data.objects);bpy.ops.wm.obj_import(filepath=str(relative_file(source,level['paths']['obj'])),forward_axis='Y',up_axis='Z',use_split_objects=False,use_split_groups=False)
        imported=[o for o in bpy.data.objects if o not in old and o.type=='MESH'];require(len(imported)==1,'LOD_OBJ_LAYOUT');obj_info=stats(imported[0])
        require(obj_info['triangles']==level['actual_triangles'],'LOD_OBJ_TRIANGLE_COUNT')
        bounds_error=max(abs(np.array(info[key])-np.array(obj_info[key])).max() for key in ('bounds_min','bounds_max'))
        require(bounds_error<=max(info['diagonal'],1e-12)*1e-6,'LOD_OBJ_GLB_FRAME_MISMATCH')
        bpy.data.objects.remove(imported[0],do_unlink=True)
        levels.append({'index':level['index'],'status':'passed','geometry':info,'obj_geometry':obj_info,'embedded_maps':maps,'direct_glb':rep,'bounds_error_source_units':float(bounds_error)})
    first=levels[0]['geometry'];frame=manifest['common_frame'];diag=first['diagonal']
    error=max(np.max(np.abs(np.array(first[key])-np.array(frame[key]))) for key in ('bounds_min','bounds_max'))
    require(error<=diag*1e-6,'LOD_COMMON_FRAME_MISMATCH')
    comparisons,previews=shared_previews(objects,manifest,out)
    # Import/preview generation may not change the portable inputs.
    for name,digest in checked.items():require(sha(relative_file(source,name))==digest,'LOD_BUNDLE_INPUT_CHANGED')
    return {'status':'passed','levels':levels,'comparisons':comparisons,'previews':previews,
        'scope':'One independent process opening portable GLB/OBJ files using relative references only; no source project, private BLEND or external engine required',
        'common_frame':frame,'source_quality':manifest['source'].get('source_quality'),
        'physical_power_loss':'unverified','screen_space_quality_gate':'none; descriptive only, original fidelity criteria unchanged'}

def package_bundle(source,out):
    source=Path(source);manifest=json.loads(relative_file(source,'lods.json').read_text());bundle_inventory(source,manifest)
    checksum_manifest=json.loads(relative_file(source,'SHA256SUMS.json').read_text())
    require(checksum_manifest.get('schema_version')==1,'LOD_PACKAGE_INVENTORY_SCHEMA')
    sums=checksum_manifest.get('files')
    # Root assembly registers every original/generated member, excluding this
    # self-referential checksum file; its hash is anchored by the full ZIP receipt.
    require(isinstance(sums,dict) and sums,'LOD_PACKAGE_INVENTORY')
    files={p.relative_to(source).as_posix():p for p in source.rglob('*') if p.is_file()}
    require(set(files)==set(sums)|{'SHA256SUMS.json'},'LOD_PACKAGE_EXACT_INVENTORY')
    for name,digest in sums.items():require(sha(relative_file(source,name))==digest,'LOD_PACKAGE_SHA_MISMATCH: '+name)
    require(all(not name.endswith(('.blend','.py','.sqlite','.log')) for name in files),'LOD_PACKAGE_PRIVATE_FILE')
    archive=Path(out)/'bundle.zip';inventory={name:sha(path) for name,path in sorted(files.items())}
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=5) as bundle:
        for name,path in sorted(files.items()):bundle.write(path,name)
    with zipfile.ZipFile(archive) as bundle:
        require(bundle.testzip() is None,'LOD_ZIP_CRC')
        require(len(bundle.namelist())==len(inventory) and set(bundle.namelist())==set(inventory),'LOD_ZIP_EXACT_INVENTORY')
        for name,digest in inventory.items():require(hashlib.sha256(bundle.read(name)).hexdigest()==digest,'LOD_ZIP_ENTRY_SHA')
    for name,digest in inventory.items():require(sha(files[name])==digest,'LOD_PACKAGE_INPUT_CHANGED')
    return {'status':'passed','archive':'bundle.zip','sha256':sha(archive),'bytes':archive.stat().st_size,
        'entries':inventory,'entries_count':len(inventory),'crc':'passed','exact_inventory':'passed',
        'physical_power_loss':'unverified','scope':'All portable source/generated members checked; worker applies publication flush boundaries'}

def process_bundle(request,out,result,criteria):
    if request['operation']=='validate_lod_bundle':result.update(kind='lod_bundle_validation',validation=validate_bundle(request['source_directory'],out))
    else:result.update(kind='lod_package',package=package_bundle(request['source_directory'],out),validation={'status':'passed','previews':[]})
    return result
