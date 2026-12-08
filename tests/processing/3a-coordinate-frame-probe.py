"""Local pinned operator evidence: valid closed mesh with one nonzero micro-edge."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,bmesh,numpy as np
from artifact_io import clear
from geometry import active,require,write,copy_object
from quad_geometry import preflight,native_arrays,native_signature,remesh
def main(out):
    out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True);clear()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2,radius=1);source=bpy.context.object
    coordinates=[tuple(v.co) for v in source.data.vertices];a_id,b_id=source.data.edges[0].vertices
    a=np.array(coordinates[a_id]);b=np.array(coordinates[b_id]);new_id=len(coordinates)
    coordinates.append(tuple(a+(b-a)*(5e-5/max(abs(x) for x in b-a))));faces=[]
    for polygon in source.data.polygons:
        ids=list(polygon.vertices)
        for index in range(3):
            u,v,w=ids[index],ids[(index+1)%3],ids[(index+2)%3]
            if {u,v}=={a_id,b_id}:faces.extend([(u,new_id,w),(new_id,v,w)]);break
        else:faces.append(tuple(ids))
    source.data.clear_geometry();source.data.from_pydata(coordinates,[],faces);source.data.update()
    before=preflight(source);signature_before=native_signature(source);xyz,_,_,_=native_arrays(source)
    edges=np.empty(len(source.data.edges)*2,np.int32);source.data.edges.foreach_get('vertices',edges);edges=edges.reshape(-1,2)
    minimum=float(np.abs(xyz[edges[:,1]]-xyz[edges[:,0]]).max(1).min());factor=float(2**max(0,int(np.ceil(np.log2(4e-4/minimum)))))
    report={'preflight':before,'minimum_edge_linf':minimum,'factor':factor,'source_signature':signature_before,'runs':[]}
    for scale in (1,factor):
        obj=copy_object(source,'probe');active(obj);obj.data.vertices.foreach_set('co',(xyz*np.float32(scale)).ravel());obj.data.update()
        require(np.array_equal((xyz*np.float32(scale))/np.float32(scale),xyz),'NONEXACT_SCALE_INVERSE')
        outcome=bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=80,seed=17,use_mesh_symmetry=False,
            use_preserve_boundary=True,use_preserve_sharp=False,preserve_attributes=False,smooth_normals=True)
        item={'scale':scale,'operator_return':sorted(outcome),'vertices':len(obj.data.vertices),'quads':sum(len(p.vertices)==4 for p in obj.data.polygons)}
        if scale==1:require(outcome=={'CANCELLED'},'EXPECTED_PINNED_MICRO_EDGE_REFUSAL')
        else:
            require(outcome=={'FINISHED'} and item['quads']>0,'NORMALIZED_OPERATOR_FAILED')
            coords,_,_,_=native_arrays(obj);obj.data.vertices.foreach_set('co',(coords/np.float32(scale)).ravel());obj.data.update()
            item['output_in_source_frame']=preflight(obj)
        report['runs'].append(item);bpy.data.objects.remove(obj,do_unlink=True)
    require(signature_before==native_signature(source),'SOURCE_MUTATED')
    criteria=json.loads((ROOT/'src/processing/criteria.json').read_text())
    native,render,mapping,triangulation,production=remesh(source,{'target_faces':80,'seed':17,'preserve_boundary':True,
        'preserve_sharp':False,'symmetry':False,'shading_policy':'smooth'},criteria)
    require(production['solver_coordinate_policy']['source_to_solver_uniform_scale']==factor,'PRODUCTION_COORDINATE_POLICY_CHANGED')
    require(production['source_signature_before']==production['source_signature_after'],'PRODUCTION_SOURCE_MUTATED')
    report['production_adapter']=production
    report['status']='passed';write(out/'report.json',report);print(str(out/'report.json'))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.output)
