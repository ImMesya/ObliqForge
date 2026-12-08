"""Numerical adapter fixtures; source/atlas pixels are never sent to a model."""
import argparse,json,sys
from pathlib import Path
import bpy,numpy as np
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
from geometry import *
from artifact_io import *
from baking import image_values,projection,normal_check
from engine import optimize

def pixels(path,kind):
    image=bpy.data.images.load(str(path),check_existing=False)
    image.colorspace_settings.name="sRGB" if kind=="color" else "Non-Color"
    values=image_values(image);bpy.data.images.remove(image);return values

def expected_failure(name,call,text,checks):
    try:call()
    except ValueError as error:
        require(text in str(error),name+": wrong error: "+str(error))
        checks[name]={"status":"passed","rejection":str(error)};return
    raise AssertionError(name+": invalid input accepted")

def main(base,output):
    base=Path(base);out=Path(output);require(not out.exists(),"NEW_OUTPUT_REQUIRED");out.mkdir(parents=True)
    criteria=json.loads((ROOT/"src/processing/criteria.json").read_text());checks={}
    clear();high=load(base/"control-v1-20261106","high");low=load(base/"control-uv-v1","low")
    parameters={"cage_extrusion_ratio":.005,"ray_distance_ratio":.01}
    small=copy_object(high,"already_below_budget");before_hash=hash_geometry(small)
    unchanged=optimize(small,10000,criteria)
    require(hash_geometry(small)==before_hash and unchanged["actual_triangles"]==4608,"BUDGET_UPSAMPLED_SOURCE")
    checks["source_below_budget"]={"status":"passed","requested_triangles":10000,"actual_triangles":4608,"unchanged_geometry":True}
    packing_mesh=bpy.data.meshes.new("packing_margin_fixture")
    packing_mesh.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0),(2,0,0),(3,0,0),(3,1,0),(2,1,0)],[],[(0,1,2),(0,2,3),(4,5,6),(4,6,7)])
    packing_mesh.update();packing=bpy.data.objects.new("packing_margin_fixture",packing_mesh);bpy.context.scene.collection.objects.link(packing)
    packing_report=unwrap(packing,256,4,criteria);_,_,packing_loops,_=arrays(packing)
    packing_uv=np.empty(len(packing.data.loops)*2,np.float32);packing.data.uv_layers.active.data.foreach_get("uv",packing_uv)
    packing_uv=packing_uv.reshape(-1,2);a=packing_uv[packing_loops[:2]].reshape(-1,2);b=packing_uv[packing_loops[2:]].reshape(-1,2)
    gap=float(np.maximum(a.min(axis=0)-b.max(axis=0),b.min(axis=0)-a.max(axis=0)).max()*256)
    require(gap>=8-.01,"PACKING_PAIR_PADDING")
    checks["native_fraction_padding"]={"status":"passed","requested_dilation_pixels":4,"measured_pair_gap_pixels":gap,"border_pixels":packing_report["border_margin_pixels"]}
    clipped=copy_object(high,"clipped");recipe={"planes":[{"normal":[0,1,0],"offset":.123,"keep":"positive"}]}
    details=apply_recipe(clipped,recipe);xyz,tri,loops,assignment=arrays(clipped)
    uv=np.empty(len(clipped.data.loops)*2,np.float32);clipped.data.uv_layers.active.data.foreach_get("uv",uv)
    error=float(np.max(np.abs(uv.reshape(-1,2)[loops]-(xyz[tri][...,:2]+1)*.5)))
    require(error<2e-6 and set(assignment)=={0,1},"CLIP_UV_OR_MATERIAL_CHANGED")
    cut=xyz[np.abs(xyz[:,1]-.123)<1e-6];require(len(cut)>20,"CLIP_NOT_EXACT")
    checks["exact_plane_uv_material"]={"status":"passed","new_plane_vertices":len(cut),"maximum_uv_error":error,"details":details}
    expected_failure("empty_crop",lambda:apply_recipe(copy_object(high,"empty"),{"planes":[{"normal":[1,0,0],"offset":20,"keep":"positive"}]}),"EMPTY_MESH",checks)
    expected_failure("unknown_component",lambda:apply_recipe(copy_object(high,"unknown"),{"keep_components":["component-9999"]}),"UNKNOWN_COMPONENT",checks)
    fragmented=copy_object(high,"component_fixture")
    bm=bmesh.new();bm.from_mesh(fragmented.data)
    vertices=[bm.verts.new(v) for v in ((5,0,0),(6,0,0),(5,1,0))];bm.faces.new(vertices)
    bm.to_mesh(fragmented.data);bm.free();fragmented.data.update()
    found,_=components(fragmented);require(len(found)==2,"COMPONENT_FIXTURE")
    component_result=apply_recipe(fragmented,{"remove_components":[found[1]["id"]]})
    require(component_result["after"]["triangles"]==stats(high)["triangles"],"COMPONENT_REMOVAL_CHANGED_SOURCE")
    checks["explicit_component_removal"]={"status":"passed","removed_component":found[1],"after":component_result["after"]}
    missing=copy_object(high,"missing_texture")
    missing.data.materials[0]=missing.data.materials[0].copy()
    tex=next(n for n in missing.data.materials[0].node_tree.nodes if n.type=="TEX_IMAGE")
    tex.image=tex.image.copy()
    if tex.image.packed_file:tex.image.unpack(method="REMOVE")
    tex.image.filepath=str(out/"intentionally-missing-source.png")
    expected_failure("missing_texture",lambda:material_inventory(missing),"TEXTURE_MISSING",checks)
    bad=copy_object(low,"overlapping_uv")
    u=np.tile(np.array([[.1,.1],[.8,.1],[.1,.8]],np.float32),(len(bad.data.polygons),1));bad.data.uv_layers.active.data.foreach_set("uv",u.ravel())
    expected_failure("uv_overlap",lambda:uv_check(bad,256,4,criteria),"UV_OVERLAP",checks)
    miss=copy_object(low,"bad_cage")
    for vertex in miss.data.vertices:vertex.co.z+=2
    miss.data.update()
    expected_failure("invalid_cage",lambda:projection(high,miss,parameters,criteria),"BAKE_PROJECTION_MISS",checks)
    for label in ("cpu-v3","gpu-v2"):
        directory=base/("control-bake-"+label)
        color=pixels(directory/"color.png","color")[...,:3];mask=pixels(directory/"mask.png","mask")[...,0]>.99
        black=int(np.count_nonzero(mask&(color.max(axis=2)<1e-5)))
        red=int(np.count_nonzero(mask&(color[...,0]>.65)&(color[...,1]<.2)))
        green=int(np.count_nonzero(mask&(color[...,1]>.45)&(color[...,0]<.1)))
        require(min(black,red,green)>100,"ALL_SOURCE_ATLASES_AND_BLACK_REQUIRED")
        checks[label+"_multiatlas_black"]={"status":"passed","valid_black_pixels":black,"red_atlas_pixels":red,"green_atlas_pixels":green}
    mask=pixels(base/"control-bake-cpu-v3/mask.png","mask")[...,0]>.99
    for kind in ("color","normal","ao"):
        cpu=pixels(base/("control-bake-cpu-v3/"+kind+".png"),kind)[...,:3]
        gpu=pixels(base/("control-bake-gpu-v2/"+kind+".png"),kind)[...,:3]
        difference=float(np.abs(cpu-gpu)[mask].mean());limit=criteria["cpu_gpu_"+kind+"_mean_abs_max"]
        require(difference<=limit,"CPU_GPU_MAP_DIFFERENCE_"+kind)
        checks["cpu_gpu_"+kind]={"status":"passed","mean_absolute_difference":difference,"frozen_limit":limit}
    coords,faces,weights=sample(low,8192,72841);_,_,loops,_=arrays(low)
    uv=np.empty(len(low.data.loops)*2,np.float32);low.data.uv_layers.active.data.foreach_get("uv",uv)
    sampled_uv=np.einsum("ij,ijk->ik",weights,uv.reshape(-1,2)[loops[faces]])
    ao=pixels(base/"control-bake-cpu-v3/ao.png","ao")[...,0]
    xy=np.clip((sampled_uv*256).astype(int),0,255);values=ao[xy[:,1],xy[:,0]]
    radius=np.linalg.norm(coords[:,:2]-[.35,.15],axis=1);cavity=values[radius<.13];rim=values[(radius>.4)&(radius<.65)]
    require(float(rim.mean()-cavity.mean())>.02,"AO_CAVITY_NOT_DARKER")
    checks["ao_cavity"]={"status":"passed","cavity_mean":float(cavity.mean()),"rim_mean":float(rim.mean()),"minimum_difference":.02}
    checks["normal_detail"]={"status":"passed",**normal_check(high,low,base/"control-bake-cpu-v3/normal.png",parameters,criteria)}
    invalid=pixels(base/"control-bake-cpu-v3/normal.png","normal");invalid[...,:3]=[.5,.5,0]
    image=bpy.data.images.new("wrong_direction",width=256,height=256,alpha=False);image.colorspace_settings.name="Non-Color";image.pixels.foreach_set(invalid.ravel());image.filepath_raw=str(out/"invalid-normal.png");image.file_format="PNG";image.save()
    expected_failure("normal_reversed",lambda:normal_check(high,low,out/"invalid-normal.png",parameters,criteria),"NORMAL_DIRECTION_MISMATCH",checks)
    source=load(base/"control-export-v2","export_source");original=hash_geometry(source)
    # A deliberate axis swap preserves counts and square XY bounds, but must fail surface checks.
    altered=copy_object(source,"axis_swap")
    for v in altered.data.vertices:v.co.x,v.co.y=v.co.y,v.co.x
    altered.data.update();comparison=compare(source,altered,criteria)
    require(any(comparison[k]["p95"]>criteria["roundtrip_surface_p95_diagonal_max"] for k in ("high_to_low","low_to_high")),"AXIS_SWAP_UNDETECTED")
    checks["axes_orientation"]={"status":"passed","deliberate_swap_detected":True,"comparison":comparison}
    result={"status":"passed","criteria_sha256":sha(ROOT/"src/processing/criteria.json"),"checks":checks}
    write(out/"assertions.json",result);print(json.dumps({"status":"passed","checks":len(checks),"report":str(out/"assertions.json")}))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--base",required=True);p.add_argument("--output",required=True)
    args=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(args.base,args.output)
