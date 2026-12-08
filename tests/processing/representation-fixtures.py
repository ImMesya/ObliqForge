"""Editable/render split, explicit seams, padding and stale attribute fixtures."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
import bpy,numpy as np
from geometry import *
from artifact_io import *
from diagnostics import *
from uv_profiles import apply_profile
from engine import check_bake_signature

def main(out,baked):
    out=Path(out);require(not out.exists(),"NEW_OUTPUT_REQUIRED");out.mkdir(parents=True)
    criteria=json.loads((ROOT/"src/processing/criteria.json").read_text());checks={}
    for name,smooth in (("hard_cube",False),("smooth_sphere",True)):
        clear()
        if smooth:bpy.ops.mesh.primitive_uv_sphere_add(segments=16,ring_count=8,radius=1)
        else:bpy.ops.mesh.primitive_cube_add(size=2)
        obj=bpy.context.object;triangulate(obj)
        for p in obj.data.polygons:p.use_smooth=smooth
        mat=color_material(name,(.3,.6,.1));obj.data.materials.append(mat)
        before=signature(obj,False);profile=apply_profile(obj,256,4,criteria,"smart66-concave-v2","preserve")
        after=signature(obj,False);require(all(before[k]==after[k] for k in ("positions","triangulation","corner_normals")),"PROFILE_CHANGED_FIXED_ATTRIBUTES")
        native=representation(obj,256);folder=out/name;folder.mkdir();export_obj(obj,folder,True)
        active(obj);export_gltf_preserving_basis(filepath=str(folder/"asset.glb"),export_format="GLB",use_selection=True,export_texcoords=True,export_normals=True,export_tangents=True,export_yup=True,export_animations=False)
        doc,binary=read_glb(folder/"asset.glb");direct=glb_representation(doc,binary)
        require(direct["primitives"][0]["identical_full_attribute_duplicates"]==0,"DUPLICATED_IDENTICAL_RENDER_ATTRIBUTES")
        require(direct["render_vertices"]>=native["geometry_vertices"],"INVALID_RENDER_VERTEX_COUNT")
        if not smooth:require(native["geometry_vertices"]==8 and direct["render_vertices"]==24,"HARD_EDGE_SPLITS_LOST")
        else:require(direct["render_vertices"]<native["corners"],"SMOOTH_MESH_UNNECESSARILY_EXPLODED")
        clear();bpy.ops.wm.obj_import(filepath=str(folder/"model.obj"),forward_axis="Y",up_axis="Z",use_split_objects=False,use_split_groups=False)
        imported=bpy.context.object;require(len(imported.data.vertices)==native["geometry_vertices"],"EDITABLE_OBJ_SPLIT_GEOMETRY")
        checks[name]={"status":"passed","native":native,"glb":direct,"uv":profile,"editable_reimport_vertices":len(imported.data.vertices)}
    clear();original=load(baked);saved=json.loads((Path(baked)/"result.json").read_text());check_bake_signature(original,saved)
    for mode in ("uv","normals","positions","triangulation"):
        target=copy_object(original,"mutated_"+mode)
        if mode=="uv":
            target.data.uv_layers.active.data[0].uv.x+=.01
        elif mode=="normals":
            target.data.polygons[0].use_smooth=not target.data.polygons[0].use_smooth;target.data.update()
        elif mode=="positions":
            target.data.vertices[0].co.x+=.01;target.data.update()
        else:
            bm=bmesh.new();bm.from_mesh(target.data);bm.faces.ensure_lookup_table();bm.faces[0].normal_flip();bm.to_mesh(target.data);bm.free();target.data.update()
        try:check_bake_signature(target,saved)
        except ValueError as error:
            require("STALE_BAKED_ATTRIBUTES" in str(error),"WRONG_STALE_MAP_ERROR");checks["stale_"+mode]={"status":"passed","rejection":str(error)}
        else:raise AssertionError("Stale map accepted: "+mode)
    write(out/"report.json",{"status":"passed","checks":checks,"criteria_sha256":sha(ROOT/"src/processing/criteria.json")});print(str(out/"report.json"))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",required=True);p.add_argument("--baked",required=True);a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.output,a.baked)
