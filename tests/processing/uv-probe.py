"""Bounded local UV packing diagnostics; metadata only."""
import argparse,json,sys,time,math
from pathlib import Path
import bpy,numpy as np
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
from geometry import *
from artifact_io import clear,load

def metrics(obj):
    xyz,tri,loops,_=arrays(obj);u=np.empty(len(obj.data.loops)*2,np.float32);obj.data.uv_layers.active.data.foreach_get("uv",u);u=u.reshape(-1,2)
    t=u[loops];a=np.abs(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]))*.5
    unique,inv=np.unique(u,axis=0,return_inverse=True);par=np.arange(len(unique))
    def find(i):
        while par[i]!=i:par[i]=par[par[i]];i=par[i]
        return i
    for aa,bb,cc in inv[loops]:
        aa=find(aa);bb=find(bb);cc=find(cc);par[bb]=aa;par[cc]=aa
    ids=np.array([find(i) for i in inv[loops[:,0]]]);islands=np.unique(ids)
    return {"triangles":len(tri),"uv_area":float(a.sum()),"zero_uv_triangles":int(np.count_nonzero(a<=5e-17)),
            "uv_area_percentiles":np.percentile(a,[0,1,5,50,95,99,100]).tolist(),"islands":len(islands),
            "island_triangle_percentiles":np.percentile(np.unique(ids,return_counts=True)[1],[0,25,50,75,100]).tolist(),"bounds":[u.min(axis=0).tolist(),u.max(axis=0).tolist()]}

def main(source,out,resolution,quick):
    out=Path(out);require(not out.exists(),"NEW_OUTPUT_REQUIRED");out.mkdir(parents=True);clear();original=load(source)
    records=[{"mode":"original","metrics":metrics(original)}]
    for angle,weight,repack in ([(66,0,False),(89,1,False)] if quick else [(66,0,False),(66,1,False),(80,1,False),(89,1,False),(66,1,True),(80,1,True)]):
        obj=copy_object(original,"probe");active(obj);start=time.monotonic()
        bpy.ops.object.mode_set(mode="EDIT");bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(angle),margin_method="FRACTION",island_margin=16/resolution,area_weight=weight,correct_aspect=True,scale_to_bounds=False)
        if repack:bpy.ops.uv.pack_islands(rotate=True,scale=True,margin_method="FRACTION",margin=16/resolution,shape_method="CONCAVE",rotate_method="ANY")
        bpy.ops.object.mode_set(mode="OBJECT")
        record={"angle":angle,"area_weight":weight,"repack":repack,"seconds":time.monotonic()-start,"metrics":metrics(obj)};records.append(record)
        write(out/"probe.json",records);print(json.dumps(record),flush=True)
        bpy.data.objects.remove(obj,do_unlink=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--source",required=True);p.add_argument("--output",required=True);p.add_argument("--resolution",type=int,default=2048);p.add_argument("--quick",action="store_true")
    a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.source,a.output,a.resolution,a.quick)
