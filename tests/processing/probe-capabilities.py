"""Read-only pinned Blender RNA evidence; not a bake qualification."""
import argparse,hashlib,json,sys
from pathlib import Path
import bpy

def properties(operator,names):
    rna=operator.get_rna_type();result={}
    for name in names:
        p=rna.properties[name]
        record={"type":p.type,"description":p.description}
        if hasattr(p,"default"):record["default"]=p.default
        if p.type=="ENUM":record["choices"]=[{"id":x.identifier,"description":x.description} for x in p.enum_items]
        result[name]=record
    return result

def main(out):
    target=Path(out);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():raise ValueError("NEW_REPORT_REQUIRED")
    digest=hashlib.file_digest(Path(bpy.app.binary_path).open("rb"),"sha256").hexdigest()
    report={"blender_version":bpy.app.version_string,"binary":bpy.app.binary_path,"binary_sha256":digest,
            "build_hash":bpy.app.build_hash.decode(),"scope":"Actual local RNA only, not runtime device qualification",
            "smart_project":properties(bpy.ops.uv.smart_project,["angle_limit","margin_method","island_margin","area_weight","scale_to_bounds"]),
            "pack_islands":properties(bpy.ops.uv.pack_islands,["margin_method","margin","shape_method","rotate_method"]),
            "bake":properties(bpy.ops.object.bake,["type","use_selected_to_active","max_ray_distance","cage_extrusion","normal_space","normal_r","normal_g","normal_b","margin","margin_type"]),
            "gltf_export":properties(bpy.ops.export_scene.gltf,["export_format","export_normals","export_tangents","export_yup","export_extras","export_image_format","export_loglevel"])}
    target.write_text(json.dumps(report,indent=2),encoding="utf-8");print(str(target))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",required=True);a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.output)
