"""Small CPU QuadriFlow/native topology fixtures, no scan or GPU jobs."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,bmesh,numpy as np
from geometry import require,write,sha,copy_object
from artifact_io import clear,save_state,color_material
from quad_geometry import remesh,preflight,native_signature,save_quad_state,render_copy

def main(out):
    out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True)
    criteria=json.loads((ROOT/'src/processing/criteria.json').read_text());report={'status':'running','fixtures':{}}
    for kind in ('closed_asymmetric','open_surface','sharp_two_materials'):
        clear()
        if kind=='open_surface':
            mesh=bpy.data.meshes.new(kind);obj=bpy.data.objects.new(kind,mesh);bpy.context.collection.objects.link(obj)
            bm=bmesh.new();bmesh.ops.create_grid(bm,x_segments=16,y_segments=16,size=1)
            for v in bm.verts:v.co.z=.1*v.co.x*v.co.x+.07*v.co.y
            bm.to_mesh(mesh);bm.free();bpy.context.view_layer.objects.active=obj;obj.select_set(True)
        elif kind=='sharp_two_materials':
            bpy.ops.mesh.primitive_cube_add();obj=bpy.context.object
            bevel=obj.modifiers.new('fixture_geometry_bevel','BEVEL');bevel.width=.2;bevel.segments=5
            bpy.ops.object.modifier_apply(modifier=bevel.name)
        else:
            bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4,radius=1);obj=bpy.context.object
            for v in obj.data.vertices:v.co.x*=1+.18*v.co.z;v.co.z*=1.3
        obj.data.materials.append(color_material('red',(.7,.04,.02)));obj.data.materials.append(color_material('blue',(.02,.05,.7)))
        for p in obj.data.polygons:p.material_index=int(p.center.x>0)
        source_dir=out/('source_'+kind);source_dir.mkdir();save_state(obj,source_dir)
        write(source_dir/'result.json',{'kind':'prepared_mesh','state':'completed','physical_scale_known':False})
        require(preflight(obj)['structurally_valid'],'FIXTURE_PREFLIGHT_FAILED')
        params={'target_faces':180,'seed':17,'preserve_boundary':True,'preserve_sharp':kind=='sharp_two_materials','symmetry':False,'shading_policy':'smooth'}
        native,render,mapping,triangulation,result=remesh(obj,params,criteria)
        require(result['after']['quads']>0 and result['after']['quad_face_fraction']>=.95,'FIXTURE_NOT_QUAD_DOMINANT')
        require(result['source_signature_before']==result['source_signature_after'],'SOURCE_CHANGED')
        if kind=='open_surface':require(result['after']['boundary_edges']>0,'OPEN_SURFACE_CLOSED')
        copy,again,newcontract=render_copy(native)
        require(triangulation['sha256']==newcontract['sha256'],'NONDETERMINISTIC_RENDER_TRIANGULATION')
        require(all(np.array_equal(mapping[k],again[k]) for k in mapping),'RENDER_MAPPING_CHANGED')
        folder=out/kind;folder.mkdir();save_quad_state(native,render,mapping,folder)
        report['fixtures'][kind]={'remesh':result,'triangulation':triangulation}
        write(out/'report.json',report)
    clear();mesh=bpy.data.meshes.new('bow_tie');mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0),(-1,0,0),(0,-1,0)],[],[(0,1,2),(0,3,4)])
    obj=bpy.data.objects.new('bow_tie',mesh);bpy.context.collection.objects.link(obj)
    try:preflight(obj)
    except ValueError as error:
        require(str(error)=='REMESH_INPUT_TOPOLOGY_INVALID','WRONG_INVALID_TOPOLOGY_ERROR');report['invalid']={'status':'passed','diagnostics':error.preflight}
    else:raise AssertionError('Bow-tie vertex accepted')
    report['status']='passed';report['criteria_sha256']=sha(ROOT/'src/processing/criteria.json');write(out/'report.json',report)
    print(str(out/'report.json'))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.output)
