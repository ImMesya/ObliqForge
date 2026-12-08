"""Read-only baseline representation and chart inventory; metadata is saved locally."""
import argparse,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
import bpy
from geometry import write,require,sha
from artifact_io import clear,load,read_glb
from diagnostics import representation,uv_metrics,glb_representation,island_labels

def main(project,out):
    base=Path(project)/"artifacts";out=Path(out);require(not out.exists(),"NEW_REPORT_DIRECTORY_REQUIRED");out.mkdir(parents=True)
    variants={"50k":("f848217c-07ab-4c82-bd96-e78790b659ca","14493159-0c2a-4c4b-bc49-570d47d716ce"),"100k":("65ad511b-54e3-4b8b-b075-943c5d91f3fd","a6cab34f-e534-4924-a5f3-4bf1ef44d61b")}
    report={"source_frame":"identity, no alignment/weld/smoothing","variants":{}}
    for name,(geometry_id,export_id) in variants.items():
        result={};start=time.monotonic()
        export_result=json.loads((base/export_id/"result.json").read_text());bake_id=export_result["source_artifact_id"]
        bake_result=json.loads((base/bake_id/"result.json").read_text());uv_id=bake_result["source_artifact_id"]
        for stage,identifier in (("native_geometry",geometry_id),("after_uv",uv_id),("bake",bake_id),("pre_export",export_id)):
            clear();obj=load(base/identifier)
            item={"artifact_id":identifier,"result_sha256":sha(base/identifier/"result.json"),"representation":representation(obj),"uv":uv_metrics(obj,4096)}
            item["source_charts_with_material_boundaries"]=int(island_labels(obj,True)[0].max()+1)
            result[stage]=item;print(json.dumps({"variant":name,"stage":stage,"representation":item["representation"],"uv":item["uv"]}),flush=True)
            clear();bpy.ops.outliner.orphans_purge(do_local_ids=True,do_linked_ids=False,do_recursive=True)
        gltf,binary=read_glb(base/export_id/"asset.glb");result["direct_glb"]=glb_representation(gltf,binary)
        counts={"v":0,"vt":0,"vn":0,"f":0}
        with (base/export_id/"model.obj").open() as stream:
            for line in stream:
                key=line.split(" ",1)[0]
                if key in counts:counts[key]+=1
        result["editable_obj_counts"]=counts
        clear();bpy.ops.import_scene.gltf(filepath=str(base/export_id/"asset.glb"),import_pack_images=True)
        objs=[o for o in bpy.context.scene.objects if o.type=="MESH"];require(len(objs)==1,"PROBE_IMPORT_OBJECT_COUNT")
        result["glb_reimport"]=representation(objs[0]);result["seconds"]=time.monotonic()-start
        report["variants"][name]=result;write(out/"baseline-representations.json",report)
        clear();bpy.ops.outliner.orphans_purge(do_local_ids=True,do_linked_ids=False,do_recursive=True)
    print(str(out/"baseline-representations.json"))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--project",required=True);p.add_argument("--output",required=True)
    a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.project,a.output)
