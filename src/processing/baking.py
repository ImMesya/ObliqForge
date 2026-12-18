"""Real Cycles selected-to-active color, tangent normal, AO and independent hit mask."""
import hashlib, json, shutil, time
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from geometry import active,arrays,bvh,hash_geometry,hash_uv,require,sample,sha,stats,write
from artifact_io import final_material,source_color_input
from cycles_devices import select_device
from diagnostics import signature

def choose_device(policy,allow_fallback):
    prefs=bpy.context.preferences.addons["cycles"].preferences
    return select_device(prefs,bpy.context.scene.cycles,policy,allow_fallback)

def set_source_mode(high,mode,ao_distance,samples):
    saved=list(high.data.materials);copies=[]
    assignments=np.empty(len(high.data.polygons),np.int32)
    high.data.polygons.foreach_get("material_index",assignments)
    for mat in saved:
        duplicate=mat.copy();duplicate.use_nodes=True;tree=duplicate.node_tree
        output=next((n for n in tree.nodes if n.type=="OUTPUT_MATERIAL"),None) or tree.nodes.new("ShaderNodeOutputMaterial")
        if mode!="normal":
            source_color=source_color_input(duplicate) if mode=="color" else None
            emission=tree.nodes.new("ShaderNodeEmission");emission.inputs["Strength"].default_value=1
            if mode=="color":
                if source_color is not None and source_color.is_linked:
                    tree.links.new(source_color.links[0].from_socket,emission.inputs["Color"])
                elif source_color is not None:emission.inputs["Color"].default_value=source_color.default_value
                else:emission.inputs["Color"].default_value=mat.diffuse_color
            elif mode in ("ao","orm"):
                ao=tree.nodes.new("ShaderNodeAmbientOcclusion");ao.inputs["Distance"].default_value=ao_distance;ao.samples=samples
                ao.inside=False;ao.only_local=False
                if mode=="orm":
                    from game_pbr import connect_projection
                    connect_projection(duplicate,ao.outputs["AO"],emission.inputs["Color"])
                else:tree.links.new(ao.outputs["AO"],emission.inputs["Color"])
            else:emission.inputs["Color"].default_value=(1,1,1,1)
            tree.links.new(emission.outputs[0],output.inputs["Surface"])
        copies.append(duplicate)
    high.data.materials.clear()
    for mat in copies:high.data.materials.append(mat)
    high.data.polygons.foreach_set("material_index",assignments)
    return (saved,assignments),copies

def restore_materials(obj,saved,copies):
    saved,assignments=saved
    obj.data.materials.clear()
    for mat in saved:obj.data.materials.append(mat)
    obj.data.polygons.foreach_set("material_index",assignments)
    for mat in copies:bpy.data.materials.remove(mat)

def image_values(image):
    values=np.empty(image.size[0]*image.size[1]*4,np.float32);image.pixels.foreach_get(values)
    return values.reshape(image.size[1],image.size[0],4)

def image_info(path,kind,resolution):
    image=bpy.data.images.load(str(path),check_existing=False)
    image.colorspace_settings.name="sRGB" if kind=="color" else "Non-Color"
    require(tuple(image.size)==(resolution,resolution),"MAP_SIZE_MISMATCH")
    values=image_values(image)
    require(np.isfinite(values).all(),"MAP_NONFINITE")
    result={"path":Path(path).name,"sha256":sha(path),"width":resolution,"height":resolution,
            "color_space":"sRGB" if kind=="color" else "Non-Color","channel_min":values[...,:3].min(axis=(0,1)).tolist(),
            "channel_max":values[...,:3].max(axis=(0,1)).tolist(),"channel_std":values[...,:3].std(axis=(0,1)).tolist()}
    bpy.data.images.remove(image)
    return result

def projection(high,low,parameters,criteria):
    count=criteria["projection_samples"];points,faces,weights=sample(low,count,criteria["sampling"]["seed"])
    m=low.data;xyz,tri,loops,_=arrays(low)
    normals=np.empty(len(m.corner_normals)*3,np.float32);m.corner_normals.foreach_get("vector",normals);normals=normals.reshape(-1,3)
    n=np.einsum("ij,ijk->ik",weights,normals[loops[faces]]);n/=np.maximum(np.linalg.norm(n,axis=1)[:,None],1e-20)
    diagonal=stats(high)["diagonal"]
    cage=parameters.get("cage_extrusion_ratio",.005)*diagonal;ray=parameters.get("ray_distance_ratio",.01)*diagonal
    require(cage>=0 and ray>0,"INVALID_CAGE")
    tree=bvh(high);hits=[]
    for point,normal in zip(points,n):
        hit=tree.ray_cast(Vector(point+normal*cage),Vector(-normal),ray)
        hits.append(hit[0] is not None)
    fraction=float(np.mean(hits))
    require(fraction>=criteria["projection_hit_fraction_min"],f"BAKE_PROJECTION_MISS: hit_fraction={fraction:.6f}")
    uv=np.empty(len(m.loops)*2,np.float32);m.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
    coords=np.einsum("ij,ijk->ik",weights,uv[loops[faces]])
    return {"samples":count,"seed":criteria["sampling"]["seed"],"hit_fraction":fraction,"cage_source_units":cage,
            "ray_source_units":ray,"source_diagonal":diagonal,"method":"bounded geometric rays: origin is target plus normal*cage, maximum distance is ray; black source color is unrelated"},coords

def _source_normal_image(material,uv_name):
    """Recognize the direct, unmodified Blender FBX tangent-normal path only."""
    if not material or not material.use_nodes or not material.node_tree:return None
    def upstream(socket,kind,output):
        if not socket or len(socket.links)!=1:return None
        link=socket.links[0]
        if link.from_socket.name!=output or link.from_node.type!=kind or link.from_node.mute:return None
        return link.from_node
    out=material.node_tree.get_output_node('CYCLES')
    if not out:return None
    shader=upstream(out.inputs.get('Surface'),'BSDF_PRINCIPLED','BSDF')
    if not shader:return None
    node=upstream(shader.inputs.get('Normal'),'NORMAL_MAP','Normal')
    if not node or node.space!='TANGENT' or node.uv_map not in ('',uv_name):return None
    strength=node.inputs['Strength']
    if strength.is_linked or strength.default_value!=1:return None
    tex=upstream(node.inputs.get('Color'),'TEX_IMAGE','Color')
    if not tex or tex.inputs['Vector'].is_linked or not tex.image:return None
    if (tex.interpolation,tex.extension,tex.projection)!=('Linear','REPEAT','FLAT'):return None
    if tex.image.colorspace_settings.name!='Non-Color' or tex.image.source!='FILE':return None
    return tex.image

def _source_shading(high):
    # A selected-to-active NORMAL bake includes the source shader. Validate
    # its authored detail independently, without reading the baked target.
    mesh=high.data
    layer=mesh.uv_layers.active
    if not layer or not layer.active_render or len(mesh.materials)!=1:return None
    image=_source_normal_image(mesh.materials[0],layer.name)
    if image is None:return None
    mesh.calc_tangents(uvmap=layer.name)
    count=len(mesh.loops)
    uv=np.empty(count*2,np.float32);layer.data.foreach_get("uv",uv)
    tangent=np.empty(count*3,np.float32);mesh.loops.foreach_get("tangent",tangent)
    signs=np.empty(count,np.float32);mesh.loops.foreach_get("bitangent_sign",signs)
    return uv.reshape(-1,2),tangent.reshape(-1,3),signs,image_values(image)

def _shaded_normals(shading,indices,weights,n):
    uv,tangent,sign,pixels=shading
    coord=np.einsum('ij,ijk->ik',weights,uv[indices])
    h,w=pixels.shape[:2]
    xy=coord*[w,h]-.5
    base=np.floor(xy).astype(np.int64)
    a,b=(xy-base).T[:,:,None]
    x,y=base.T
    rgb=((1-b)*((1-a)*pixels[y%h,x%w,:3]+a*pixels[y%h,(x+1)%w,:3])+
         b*((1-a)*pixels[(y+1)%h,x%w,:3]+a*pixels[(y+1)%h,(x+1)%w,:3]))
    t=np.einsum('ij,ijk->ik',weights,tangent[indices])
    t-=n*np.sum(t*n,axis=1,keepdims=True)
    t/=np.maximum(np.linalg.norm(t,axis=1,keepdims=True),1e-20)
    x,y,z=(2*rgb-1).T[:,:,None]
    direction=t*x+np.cross(n,t)*sign[indices[:,0],None]*y+n*z
    return direction/np.maximum(np.linalg.norm(direction,axis=1,keepdims=True),1e-20)

def _normal_reference(high,parameters=None):
    # Read-only for the three samplers of a single baked map. Do not retain
    # objects, meshes or ray trees across stages or Blender jobs.
    xyz,tri,loops,_=arrays(high)
    normals=np.empty(len(high.data.corner_normals)*3,np.float32)
    high.data.corner_normals.foreach_get("vector",normals)
    diagonal=float(np.linalg.norm(xyz.max(axis=0)-xyz.min(axis=0)))
    shading=_source_shading(high) if (parameters or {}).get('game_sparse_transfer') else None
    return xyz,tri,loops,normals.reshape(-1,3),bvh(high),diagonal,shading

def _normal_metrics(reference,low,path,parameters,criteria,texel_centers,linear_filter=False):
    points,faces,weights=sample(low,criteria["projection_samples"],criteria["sampling"]["seed"])
    m=low.data;xyz,tri,loops,_=arrays(low);m.calc_tangents(uvmap=m.uv_layers.active.name)
    uv=np.empty(len(m.loops)*2,np.float32);m.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
    image=bpy.data.images.load(str(path),check_existing=False);image.colorspace_settings.name="Non-Color";pixels=image_values(image)
    excluded=0
    if texel_centers:
        # A texel was baked at its center. Comparing it with a different arbitrary
        # point can compare unrelated flat high-poly facets and falsely report a
        # tangent-basis failure. Recover the exact surface point represented by it.
        coords=np.einsum("ij,ijk->ik",weights,uv[loops[faces]])
        center=(np.floor(coords*np.array(image.size))+.5)/np.array(image.size)
        uv_tree=BVHTree.FromPolygons(np.column_stack((uv,np.zeros(len(uv)))).tolist(),loops.tolist(),all_triangles=True)
        mapped=np.array([uv_tree.ray_cast(Vector((u,v,1)),Vector((0,0,-1)),2)[2] for u,v in center],object)
        valid=np.array([f is not None for f in mapped]);excluded=int(np.count_nonzero(~valid))
        faces=np.asarray(mapped[valid],np.int32);center=center[valid]
        selected_uv=uv[loops[faces]].astype(np.float64)
        ab=selected_uv[:,1]-selected_uv[:,0];ac=selected_uv[:,2]-selected_uv[:,0];aq=center-selected_uv[:,0]
        determinant=ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]
        v=(aq[:,0]*ac[:,1]-aq[:,1]*ac[:,0])/determinant;w=(ab[:,0]*aq[:,1]-ab[:,1]*aq[:,0])/determinant
        weights=np.column_stack((1-v-w,v,w));points=np.einsum("ij,ijk->ik",weights,xyz[tri[faces]])
    norms=np.empty(len(m.corner_normals)*3,np.float32);m.corner_normals.foreach_get("vector",norms);norms=norms.reshape(-1,3)
    tans=np.empty(len(m.loops)*3,np.float32);m.loops.foreach_get("tangent",tans);tans=tans.reshape(-1,3)
    signs=np.empty(len(m.loops),np.float32);m.loops.foreach_get("bitangent_sign",signs)
    coords=np.einsum("ij,ijk->ik",weights,uv[loops[faces]])
    n=np.einsum("ij,ijk->ik",weights,norms[loops[faces]]);n/=np.linalg.norm(n,axis=1)[:,None]
    t=np.einsum("ij,ijk->ik",weights,tans[loops[faces]]);t-=n*(t*n).sum(axis=1)[:,None];t/=np.maximum(np.linalg.norm(t,axis=1)[:,None],1e-20)
    sign=signs[loops[faces,0]];bitangent=np.cross(n,t)*sign[:,None]
    ix=np.clip((coords[:,0]*image.size[0]).astype(int),0,image.size[0]-1);iy=np.clip((coords[:,1]*image.size[1]).astype(int),0,image.size[1]-1)
    if linear_filter:
        sample_xy=coords*np.array(image.size)-.5;base=np.floor(sample_xy).astype(int);fraction=sample_xy-base
        x0=np.clip(base[:,0],0,image.size[0]-1);x1=np.clip(base[:,0]+1,0,image.size[0]-1)
        y0=np.clip(base[:,1],0,image.size[1]-1);y1=np.clip(base[:,1]+1,0,image.size[1]-1)
        tx=fraction[:,0,None];ty=fraction[:,1,None]
        encoded=(pixels[y0,x0,:3]*(1-tx)+pixels[y0,x1,:3]*tx)*(1-ty)+(pixels[y1,x0,:3]*(1-tx)+pixels[y1,x1,:3]*tx)*ty
        tangent_normals=encoded*2-1
    else:tangent_normals=pixels[iy,ix,:3]*2-1
    world=t*tangent_normals[:,0,None]+bitangent*tangent_normals[:,1,None]+n*tangent_normals[:,2,None]
    world/=np.maximum(np.linalg.norm(world,axis=1)[:,None],1e-20)
    highxyz,hightri,highloops,hn,tree,diagonal,shading=reference
    cage=parameters.get("cage_extrusion_ratio",.005)*diagonal;ray=parameters.get("ray_distance_ratio",.01)*diagonal
    angles=[];hits=[]
    for i,(point,normal) in enumerate(zip(points,n)):
        location,_,face,_=tree.ray_cast(Vector(point+normal*cage),Vector(-normal),ray)
        if location is None:continue
        a,b,c=highxyz[hightri[face]];v0=b-a;v1=c-a;v2=np.array(location)-a
        d00=np.dot(v0,v0);d01=np.dot(v0,v1);d11=np.dot(v1,v1);d20=np.dot(v2,v0);d21=np.dot(v2,v1)
        den=d00*d11-d01*d01
        if abs(den)<1e-20:continue
        v=(d11*d20-d01*d21)/den;w=(d00*d21-d01*d20)/den
        expected=np.array((1-v-w,v,w))@hn[highloops[face]];expected/=max(np.linalg.norm(expected),1e-20)
        angles.append(float(np.degrees(np.arccos(np.clip(np.dot(world[i],expected),-1,1)))))
        if shading is not None:hits.append((i,face,(1-v-w,v,w),expected))
    bpy.data.images.remove(image);require(angles,"NORMAL_NO_VALID_SAMPLES")
    geometric_p95=float(np.percentile(angles,95))
    if shading is not None:
        samples,facets,bary,geometric=zip(*hits)
        shaded=_shaded_normals(shading,highloops[list(facets)],np.asarray(bary),np.asarray(geometric))
        angles=np.degrees(np.arccos(np.clip(np.sum(world[list(samples)]*shaded,axis=1),-1,1))).tolist()
    result={"samples":len(angles),"median_degrees":float(np.median(angles)),"p95_degrees":float(np.percentile(angles,95)),
            "maximum_degrees":max(angles),"normal_convention":"OpenGL +X +Y +Z; MikkTSpace",
            "requested_samples":criteria["projection_samples"],"dilation_only_texel_centers":excluded,
            "method":"continuous surface samples with bilinear non-color filtering then decode/TBN/normalize; supplemental base-level sampling" if linear_filter else "fixed area-weighted surface samples snapped to actual covered texel centers via inverse UV" if texel_centers else "continuous surface samples versus nearest texel; includes finite-resolution aliasing"}
    if shading is not None:
        result.update(reference="source_tangent_normal_linear_repeat_v1",geometric_reference_p95_degrees=geometric_p95)
    return result

def normal_check(high,low,path,parameters,criteria,*,reference=None):
    if reference is None:reference=_normal_reference(high,parameters)
    continuous=_normal_metrics(reference,low,path,parameters,criteria,False)
    aligned=_normal_metrics(reference,low,path,parameters,criteria,True)
    require(aligned["p95_degrees"]<=criteria["normal_sample_p95_degrees_max"],"NORMAL_DIRECTION_MISMATCH: "+str(aligned))
    aligned["continuous_surface_aliasing"]=continuous
    aligned["aliasing_quality_limited"]=continuous["p95_degrees"]>criteria["normal_sample_p95_degrees_max"]
    return aligned

def bake_cache_identities(high,low,parameters,effective_device,binding_identity=None,binding_kind='quad_binding',*,samples=None,seed=None):
    """The exact production checkpoint identities, callable without performing a bake."""
    resolution=int(parameters.get("resolution",2048));padding=int(parameters.get("padding_px",8))
    keys_base={"algorithm":"cycles-transfer-v1","blender":bpy.app.version_string,"geometry":hash_geometry(low),"uv":hash_uv(low),
               "high_geometry":hash_geometry(high),"resolution":resolution,"padding":padding,
               "cage":parameters.get("cage_extrusion_ratio",.005),"ray":parameters.get("ray_distance_ratio",.01),
               "device":effective_device,"scripts":{p.name:sha(p) for p in Path(__file__).parent.glob("*.py")}}
    require(binding_kind in ('quad_binding','lod_binding'),'INVALID_BAKE_BINDING_KIND')
    if binding_identity is not None:keys_base[binding_kind]=binding_identity
    for label,obj in (("high",high),("low",low)):
        corner_normals=np.empty(len(obj.data.corner_normals)*3,np.float32)
        obj.data.corner_normals.foreach_get("vector",corner_normals)
        keys_base[label+"_normals"]=hashlib.sha256(corner_normals.tobytes()).hexdigest()
    keys_base["high_material_assignment"]=hashlib.sha256(arrays(high)[3].tobytes()).hexdigest()
    # All source material texture contents participate in color identity.
    textures=[];colors=[]
    for mat in high.data.materials:
        color=list(mat.diffuse_color)
        if mat.use_nodes:
            bsdf=next((n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED"),None)
            if bsdf:color=list(bsdf.inputs["Base Color"].default_value)
            for node in mat.node_tree.nodes:
                if node.type=="TEX_IMAGE" and node.image:
                    pixels=np.empty(len(node.image.pixels),np.float32);node.image.pixels.foreach_get(pixels)
                    textures.append(hashlib.sha256(pixels.tobytes()).hexdigest())
        colors.append(color)
    result={}
    for kind in ("mask","color","normal","ao"):
        key_data={**keys_base,"map":kind}
        if kind in ("color","ao") and parameters.get("game_sparse_transfer"):
            key_data["supplement"]="same-face-cycles-v1"
        if kind=="color":key_data.update(textures=textures,material_colors=colors,high_uv=hash_uv(high))
        if kind=="normal" and parameters.get("game_sparse_transfer"):
            key_data.update(source_textures=textures,high_uv=hash_uv(high))
        if kind=="ao":key_data.update(ao_distance=parameters.get("ao_distance_ratio",.05),
            samples=int(parameters.get('samples',32)) if samples is None else samples,seed=int(parameters.get('seed',17)) if seed is None else seed)
        if kind=="ao" and parameters.get("game_sparse_transfer"):
            from game_pbr import material_sources
            key_data.update(projection="linear-orm-v1",material_inputs=material_sources(high),
                            source_textures=textures,high_uv=hash_uv(high))
        result[kind]={"key":hashlib.sha256(json.dumps(key_data,sort_keys=True).encode()).hexdigest(),"key_data":key_data}
    return result


def bake_maps(high,low,out,parameters,criteria,reuse=None,binding_identity=None,binding_kind='quad_binding'):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    source_signature=signature(high,False)
    scene=bpy.context.scene;scene.render.engine="CYCLES";scene.cycles.use_denoising=False
    scene.cycles.samples=int(parameters.get("samples",32));scene.cycles.seed=int(parameters.get("seed",17))
    scene.render.threads_mode="FIXED";scene.render.threads=6
    scene.world.use_nodes=True;scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value=0
    for obj in scene.objects:
        if obj.type=="LIGHT":obj.hide_render=True
        elif obj.type=="MESH":obj.hide_render=obj not in {high,low}
    device=choose_device(parameters.get("device_policy","gpu_required"),parameters.get("allow_cpu_fallback",False))
    projection_report,coords=projection(high,low,parameters,criteria)
    resolution=int(parameters.get("resolution",2048));padding=int(parameters.get("padding_px",8))
    require(resolution in (256,512,1024,2048,4096,8192),"UNSUPPORTED_RESOLUTION")
    require(0<=padding<=128 and padding<resolution//4,"INVALID_PADDING")
    desired=set(parameters.get("maps",["color","normal","ao"]))
    require(desired and desired<={"color","normal","ao"},"INVALID_BAKE_MAP_SELECTION")
    identities=bake_cache_identities(high,low,parameters,device['effective'],binding_identity,binding_kind,
        samples=scene.cycles.samples,seed=scene.cycles.seed)
    map_results={};checkpoint=out/"map-checkpoints";checkpoint.mkdir(exist_ok=True)
    reused=[];rejected=[]
    supplement=None
    game_pbr=bool(parameters.get("game_sparse_transfer"))
    for kind in ("mask","color","normal","ao"):
        key_data=identities[kind]['key_data'];key=identities[kind]['key']
        previous=Path(reuse)/"map-checkpoints"/(kind+".json") if reuse else None
        # An arbitrary upstream material graph is not uniquely identified by
        # image hashes. Only the whole immutable game job may reuse an ORM.
        if previous and game_pbr and kind=="ao":
            rejected.append({"map":kind,"reason":"project source PBR inputs again"})
            previous=None
        if previous and previous.is_file():
            try:
                old=json.loads(previous.read_text());oldmap=Path(reuse)/(kind+".png")
                require(old["key"]==key,"cache key mismatch");require(sha(oldmap)==old["map"]["sha256"],"cache hash mismatch")
                shutil.copy2(oldmap,out/(kind+".png"));map_results[kind]={**old,"reused":True};reused.append(kind)
                write(checkpoint/(kind+".json"),map_results[kind]);continue
            except Exception as error:rejected.append({"map":kind,"reason":str(error)})
        require(kind=="mask" or kind in desired,"OMITTED_MAP_REQUIRES_VALID_CACHE: "+kind)
        started=time.monotonic()
        shader_mode="orm" if game_pbr and kind=="ao" else kind
        saved,copies=set_source_mode(high,shader_mode,parameters.get("ao_distance_ratio",.05)*projection_report["source_diagonal"],scene.cycles.samples)
        material=bpy.data.materials.new("Bake_target_"+kind);material.use_nodes=True;low.data.materials.clear();low.data.materials.append(material)
        for face in low.data.polygons:face.material_index=0
        image=bpy.data.images.new("Bake_"+kind,width=resolution,height=resolution,alpha=True,float_buffer=False)
        image.generated_color=(0,0,0,1);image.colorspace_settings.name="sRGB" if kind=="color" else "Non-Color"
        node=material.node_tree.nodes.new("ShaderNodeTexImage");node.image=image;material.node_tree.nodes.active=node;node.select=True
        active(low);high.select_set(True)
        try:
            bpy.ops.object.bake(type="NORMAL" if kind=="normal" else "EMIT",use_selected_to_active=True,
                               max_ray_distance=projection_report["ray_source_units"],cage_extrusion=projection_report["cage_source_units"],
                               normal_space="TANGENT",normal_r="POS_X",normal_g="POS_Y",normal_b="POS_Z",
                               margin=padding,margin_type="EXTEND",use_clear=True,use_cage=False)
            extra={}
            if parameters.get("game_sparse_transfer") and kind in ("color","ao"):
                from game_transfer import SparseTransfer
                if supplement is None:
                    supplement=SparseTransfer(low,out/"mask.png",resolution,padding)
                    if supplement.has_samples:
                        original,white=set_source_mode(high,"mask",0,1)
                        try:supplement.project(low,node,projection_report,True)
                        finally:restore_materials(high,original,white)
                if supplement.has_samples:
                    supplement.project(low,node,projection_report,False)
                extra["supplement"]=supplement.report
            if shader_mode=="orm":
                from game_pbr import CHANNELS,save_projection
                save_projection(image,out,image_values(image))
                extra["orm"]={**image_info(out/"orm.png","orm",resolution),"channels":CHANNELS,
                              "material_inputs":key_data["material_inputs"]}
            image.filepath_raw=str(out/(kind+".png"));image.file_format="PNG";image.save()
            info=image_info(out/(kind+".png"),kind,resolution)
            map_results[kind]={**extra,"key":key,"key_data":key_data,"map":info,"reused":False,"device":device,
                               "wall_seconds":time.monotonic()-started,"bake_type":"NORMAL" if kind=="normal" else "EMIT",
                               "shader":"source texture color emission" if kind=="color" else "linear ORM emission" if shader_mode=="orm" else "bounded source AO emission" if kind=="ao" else kind}
            write(checkpoint/(kind+".json"),map_results[kind])
            record={"map":kind,"device":device["effective"],"devices":device["devices"],"sha256":info["sha256"]}
            if "orm" in extra:record["orm_sha256"]=extra["orm"]["sha256"]
            print("OBLIQFORGE_BAKE_COMPLETE",json.dumps(record),flush=True)
        finally:
            restore_materials(high,saved,copies)
            low.data.materials.clear();bpy.data.materials.remove(material);bpy.data.images.remove(image)
    mask=bpy.data.images.load(str(out/"mask.png"),check_existing=False);mask.colorspace_settings.name="Non-Color";pixels=image_values(mask)
    x=np.clip((coords[:,0]*resolution).astype(int),0,resolution-1);y=np.clip((coords[:,1]*resolution).astype(int),0,resolution-1)
    mask_hit=float(np.mean(pixels[y,x,0]>.5));bpy.data.images.remove(mask)
    require(mask_hit>=criteria["projection_hit_fraction_min"],f"BAKE_MASK_MISS: fraction={mask_hit}")
    reference=_normal_reference(high,parameters)
    normal=normal_check(high,low,out/"normal.png",parameters,criteria,reference=reference)
    filtered=_normal_metrics(reference,low,out/"normal.png",parameters,criteria,False,True)
    del reference
    final_material(low,out,parameters.get("roughness",.8),parameters.get("metallic",0))
    source_after=signature(high,False);require(source_signature==source_after,"BAKE_CHANGED_SOURCE_ATTRIBUTES")
    target_signature=signature(low,True)
    return {"device":device,"maps":map_results,"projection":projection_report,"mask_hit_fraction":mask_hit,
            "mask_scope":"white emission from all high materials; distinct from black color; sampled at target area-weighted UVs",
            "normal_validation":normal,"reused_maps":reused,"cache_rejections":rejected,
            "target_signature":target_signature,"source_signature_before":source_signature,"source_signature_after":source_after,
            "sampling_validation":{"version":"normal-sampling/1","bilinear_base_level":filtered,"legacy_metrics_unchanged":True,
                "normal_encoding":"linear non-color RGB; decode 2*sample-1; MikkTSpace TBN; normalize world vector",
                "expected_export_sampler":{"magFilter":9729,"minFilter":9987},"mipmap_fidelity":"not_measured; supplemental test covers base-level bilinear filtering"},
            "color_interpretation":"captured_appearance; existing photographic illumination retained; no AO multiplication",
            "ao_distance_source_units":parameters.get("ao_distance_ratio",.05)*projection_report["source_diagonal"],
            "ai_denoising":False,"peak_ram":"not_measured","peak_vram":"not_measured"}

