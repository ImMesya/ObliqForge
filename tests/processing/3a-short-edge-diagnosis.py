"""Read-only scan edge diagnosis and native absolute-epsilon analytical probes."""
import argparse,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,bmesh,numpy as np
from geometry import require,write,sha,active
from artifact_io import clear
from quad_geometry import native_arrays,native_signature
def main(source,out):
    source=Path(source).resolve();out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True)
    path=source/'state.blend';file_before=sha(path)
    with bpy.data.libraries.load(str(path),link=False) as (available,selected):selected.objects=['asset']
    obj=selected.objects[0];bpy.context.scene.collection.objects.link(obj);before=native_signature(obj)
    xyz,_,_,_=native_arrays(obj);edges=np.empty(len(obj.data.edges)*2,np.int32);obj.data.edges.foreach_get('vertices',edges);edges=edges.reshape(-1,2)
    delta=np.abs(xyz[edges[:,0]]-xyz[edges[:,1]]);linf=delta.max(1);length=np.linalg.norm(delta,axis=1)
    short=np.flatnonzero(linf<=np.float32(1e-4));minimum=float(linf.min())
    bm=bmesh.new();bm.from_mesh(obj.data);bm.edges.ensure_lookup_table()
    examples=[{'edge_id':int(i),'vertex_ids':edges[i].tolist(),'positions':xyz[edges[i]].tolist(),'linf':float(linf[i]),'length':float(length[i]),
        'boundary':bool(bm.edges[int(i)].is_boundary),'face_ids':[f.index for f in bm.edges[int(i)].link_faces]} for i in short[:64]]
    boundary_short=sum(bm.edges[int(i)].is_boundary for i in short);bm.free()
    exponent=max(0,int(np.ceil(np.log2(4e-4/minimum)))) if minimum>0 else None;factor=float(2**exponent) if exponent is not None else None
    report={'source':str(source),'source_unchanged':before==native_signature(obj) and file_before==sha(path),
        'edge_count':len(edges),'minimum_linf':minimum,'minimum_length':float(length.min()),'edges_linf_le_1e4':len(short),
        'short_boundary_edges':boundary_short,'exact_zero_edges':int(np.count_nonzero(length==0)),
        'short_edges':examples,'suggested_power_two_exponent':exponent,'suggested_factor':factor,
        'scaled_minimum_linf':minimum*factor if factor else None,
        'float32_scale_inverse_exact':bool(np.array_equal((xyz*np.float32(factor))/np.float32(factor),xyz)) if factor else False,
        'native_probes':[]}
    for width,scale in ((5e-5,1),(2e-4,1),(5e-5,8)):
        clear();mesh=bpy.data.meshes.new('epsilon_rectangle');mesh.from_pydata([(0,0,0),(width*scale,0,0),(width*scale,scale,0),(0,scale,0)],[],[(0,1,2,3)])
        obj=bpy.data.objects.new('epsilon_rectangle',mesh);bpy.context.scene.collection.objects.link(obj);active(obj)
        start=time.monotonic()
        try:outcome=bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=16,seed=17,use_mesh_symmetry=False,use_preserve_boundary=True,use_preserve_sharp=False)
        except RuntimeError as error:outcome={'native_exception':str(error)}
        report['native_probes'].append({'width_original':width,'scale':scale,'operator_return':sorted(outcome) if isinstance(outcome,set) else outcome,
            'vertices':len(obj.data.vertices),'faces':len(obj.data.polygons),'quads':sum(len(p.vertices)==4 for p in obj.data.polygons),'seconds':time.monotonic()-start})
        write(out/'report.json',report)
    print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.source,a.output)
