"""Versioned native Blender UV workflows, with explicit shape and normal invariants."""
import math,time
from pathlib import Path
import bpy,numpy as np
from geometry import active,arrays,require,uv_check
from diagnostics import adjacency,signature,uv_metrics,padding_measure

PROFILES={
    "scan-split-overlap-v1":{"chart_method":"SmartProject","angle_degrees":32,"area_weight":0.0,"packing":"split overlapping interiors; native bounding boxes with 1 px internal guard"},
    "scan-smart32-v1":{"chart_method":"SmartProject","angle_degrees":32,"area_weight":0.0,"packing":"native SmartProject FRACTION"},
    "smart66-clearance-v1":{"chart_method":"SmartProject","angle_degrees":66,"area_weight":0.0,"packing":"guarded CONCAVE with one guarded native BOX fallback"},
    "legacy-smart66-v1":{"chart_method":"SmartProject","angle_degrees":66,"area_weight":0.0,"packing":"native SmartProject FRACTION"},
    "smart89-concave-v2":{"chart_method":"SmartProject","angle_degrees":89,"area_weight":1.0,"packing":"CONCAVE, ANY rotation, isotropic area normalization"},
    "smart66-concave-v2":{"chart_method":"SmartProject","angle_degrees":66,"area_weight":0.0,"packing":"CONCAVE, ANY rotation, isotropic area normalization"},
    "angle-seams-v2":{"chart_method":"ANGLE_BASED","seam_angle_degrees":60,"fill_holes":False,"packing":"CONCAVE, ANY rotation, isotropic area normalization"},
}

def separate_overlapping_faces(obj):
    """Split only UV connections that keep overlapping triangle interiors in one island."""
    _,_,loops,_=arrays(obj)
    layer=obj.data.uv_layers.active.data
    coords=np.empty((len(layer),2),np.float32)
    layer.foreach_get("uv",coords.ravel())
    uv=coords[loops].astype(float)
    order=np.argsort(uv[:,:,0].min(axis=1),kind="stable")
    triangles=uv[order]
    low,high=triangles.min(axis=1),triangles.max(axis=1)
    edges=np.roll(triangles,-1,axis=1)-triangles
    def cross(a,b):
        return a[...,0]*b[...,1]-a[...,1]*b[...,0]
    winding=np.sign(cross(edges[:,0],-edges[:,2]))
    colors=np.zeros(len(order),int)
    conflicts={}
    for i,triangle in enumerate(triangles):
        stop=np.searchsorted(low[:,0],high[i,0],side="left")
        others=np.arange(i+1,stop)
        others=others[(low[others,1]<high[i,1])&(high[others,1]>low[i,1])]
        # Strict interior intersection on all six edge normals. Shared UV edges are legal.
        for corner in range(3):
            if not others.size:break
            distances=cross(edges[i,corner],triangles[others]-triangle[corner])*winding[i]
            others=others[np.max(distances,axis=1)>1e-14]
            distances=cross(edges[others,corner,None],triangle-triangles[others,corner,None])*winding[others,None]
            others=others[np.max(distances,axis=1)>1e-14]
        for j in others:
            conflicts.setdefault(int(j),[]).append(i)
    for j in sorted(conflicts):
        used=set(colors[conflicts[j]])
        color=0
        while color in used:color+=1
        colors[j]=color
    shifted=colors>0
    # A uniform UV translation preserves each face's shape and splits shared loops
    # between color classes. Blender packs the resulting islands back into tile 1001.
    for color in np.unique(colors[shifted]):
        face_loops=loops[order[colors==color]].ravel()
        coords[face_loops,0]+=color/32
    layer.foreach_set("uv",coords.ravel())
    return {"positive_area_intersections":sum(map(len,conflicts.values())),"translated_faces":int(shifted.sum())}

def angle_seams(obj,angle):
    graph=adjacency(obj);xyz,tri,loops,_=arrays(obj)
    normals=np.cross(xyz[tri[:,1]]-xyz[tri[:,0]],xyz[tri[:,2]]-xyz[tri[:,0]])
    normals/=np.linalg.norm(normals,axis=1)[:,None]
    dots=np.einsum("ij,ij->i",normals[graph["face_a"]],normals[graph["face_b"]])
    edges=np.empty(len(obj.data.edges)*2,np.int32);obj.data.edges.foreach_get("vertices",edges);edges=np.sort(edges.reshape(-1,2),axis=1)
    width=np.int64(len(xyz));keys=edges[:,0].astype(np.int64)*width+edges[:,1];order=np.argsort(keys)
    pair=graph["vertex_pairs"];pairkeys=pair[:,0].astype(np.int64)*width+pair[:,1]
    positions=order[np.searchsorted(keys[order],pairkeys)]
    seam=np.ones(len(edges),bool);seam[positions]=dots<=math.cos(math.radians(angle))
    obj.data.edges.foreach_set("use_seam",seam)
    return {"marked_edges":int(seam.sum()),"angle_degrees":angle,"scope":"physical index boundaries/nonmanifold edges and geometric dihedral; inherited atlas/material seams ignored"}

def apply_profile(obj,resolution,padding,criteria,profile="legacy-smart66-v1",shading_policy="preserve",*,packing_guard_px=None,bake_dilation_px=None):
    if profile=="smart66-clearance-v1":
        from uv_clearance import apply_clearance
        return apply_clearance(obj,resolution,padding,criteria,shading_policy,
            1 if packing_guard_px is None else packing_guard_px,bake_dilation_px)
    require(packing_guard_px is None and bake_dilation_px is None,"UV_CLEARANCE_FIELDS_REQUIRE_NEW_PROFILE")
    require(profile in PROFILES,"UNKNOWN_UV_PROFILE");require(shading_policy in ("preserve","smooth"),"UNKNOWN_SHADING_POLICY")
    before=signature(obj,False);active(obj);started=time.monotonic();policy=PROFILES[profile].copy()
    if shading_policy=="smooth":
        if obj.data.has_custom_normals:bpy.ops.mesh.customdata_custom_splitnormals_clear()
        obj.data.polygons.foreach_set("use_smooth",np.ones(len(obj.data.polygons),bool));obj.data.update()
    if obj.data.uv_layers.active is None:obj.data.uv_layers.new(name="ObliqForgeUV")
    split_overlap=profile=="scan-split-overlap-v1"
    native_pack=profile in ("legacy-smart66-v1","scan-smart32-v1")
    if not native_pack:
        obj.data.uv_layers.active.data.foreach_set("pin_uv",np.zeros(len(obj.data.loops),bool))
        obj.data.edges.foreach_set("use_seam",np.zeros(len(obj.data.edges),bool))
    if profile=="angle-seams-v2":policy["seams"]=angle_seams(obj,policy["seam_angle_degrees"])
    bpy.ops.object.mode_set(mode="EDIT");bpy.ops.mesh.select_all(action="SELECT")
    try:
        if policy["chart_method"]=="SmartProject":
            bpy.ops.uv.smart_project(angle_limit=math.radians(policy["angle_degrees"]),margin_method="FRACTION",
                island_margin=padding/resolution if native_pack else 0,
                area_weight=policy["area_weight"],correct_aspect=True,scale_to_bounds=False)
        else:
            bpy.ops.uv.unwrap(method="ANGLE_BASED",fill_holes=False,correct_aspect=True,use_subsurf_data=False,
                              margin_method="FRACTION",margin=0)
        if not native_pack:
            if split_overlap:
                bpy.ops.object.mode_set(mode="OBJECT")
                policy["overlap_repair"]=separate_overlapping_faces(obj)
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.select_all(action="SELECT")
            bpy.ops.uv.average_islands_scale(scale_uv=False,shear=False)
            bpy.ops.uv.pack_islands(rotate=not split_overlap,rotate_method="ANY",scale=True,merge_overlap=False,
                margin_method="FRACTION",margin=(padding+int(split_overlap))/resolution,pin=False,
                shape_method="AABB" if split_overlap else "CONCAVE",udim_source="CLOSEST_UDIM")
    finally:bpy.ops.object.mode_set(mode="OBJECT")
    after=signature(obj,False)
    for key in ("positions","triangulation","material_assignment"):require(before[key]==after[key],"UV_CHANGED_"+key.upper())
    if shading_policy=="preserve":require(before["corner_normals"]==after["corner_normals"],"UV_CHANGED_CORNER_NORMALS")
    details=uv_metrics(obj,resolution)
    try:result=uv_check(obj,resolution,padding,criteria)
    except ValueError as error:
        error.uv_profile_diagnostics={"profile":profile,"shading_policy":shading_policy,"profile_settings":policy,
            "diagnostics":details,"attributes_before":before,"attributes_after":after,"wall_seconds":time.monotonic()-started}
        raise
    result.update(profile=profile,shading_policy=shading_policy,profile_settings=policy,diagnostics=details,
        islands=details["islands"],attributes_before=before,attributes_after=after,
        invariant_checks={"positions":True,"triangulation":True,"materials":True,"corner_normals":before["corner_normals"]==after["corner_normals"]},
        wall_seconds=time.monotonic()-started)
    if not native_pack:
        result["padding_check"]=padding_measure(obj,resolution,padding)
        require(result["padding_check"]["status"]=="passed","UV_ISLAND_PADDING")
    return result

def uv_preview(obj,out,size=1024):
    """Bounded native-image wire chart preview; no texture data is sent externally."""
    _,_,loops,_=arrays(obj);uv=np.empty(len(obj.data.loops)*2,np.float32);obj.data.uv_layers.active.data.foreach_get("uv",uv)
    triangles=uv.reshape(-1,2)[loops];edges=np.stack((triangles,triangles[:,[1,2,0]]),axis=2).reshape(-1,2,2)
    canvas=np.ones((size,size,4),np.float32);canvas[...,:3]=.92
    for start in range(0,len(edges),2048):
        block=edges[start:start+2048]*(size-1);steps=np.ceil(np.max(np.abs(block[:,1]-block[:,0]),axis=1)).astype(int)+1
        for offset in range(int(steps.max())):
            valid=offset<steps
            if not valid.any():continue
            fraction=offset/np.maximum(steps[valid]-1,1)
            pixels=np.rint(block[valid,0]+(block[valid,1]-block[valid,0])*fraction[:,None]).astype(int);pixels=np.clip(pixels,0,size-1)
            canvas[pixels[:,1],pixels[:,0],:3]=(.025,.12,.24)
    out=Path(out);folder=out/"previews";folder.mkdir(parents=True,exist_ok=True)
    image=bpy.data.images.new("UV_profile_preview",width=size,height=size,alpha=False);image.colorspace_settings.name="Non-Color"
    image.pixels.foreach_set(canvas.ravel());image.filepath_raw=str(folder/"uv.png");image.file_format="PNG";image.save();bpy.data.images.remove(image)
    return "previews/uv.png"
