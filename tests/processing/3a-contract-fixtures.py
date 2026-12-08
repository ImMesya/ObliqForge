"""Quad binding negatives, independent shading, all material regions and CANCELLED evidence."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,bmesh,numpy as np
from geometry import active,require,write,copy_object,sha
from quad_geometry import load_quad_state,render_copy,native_signature
from quad_pipeline import check_binding,verify_frozen_render,unwrap_quad
from diagnostics import representation
from artifact_io import clear

def main(baked,out):
    baked=Path(baked).resolve();out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True)
    previous=json.loads((baked/'result.json').read_text());report={'status':'running','checks':{}}
    native,render,mapping=load_quad_state(baked)
    check_binding(native,render,mapping,previous);verify_frozen_render(native,render,mapping,previous['triangulation'])
    corners=mapping['native_corners'];faces=mapping['native_faces']
    require(np.all(corners[:,0]==corners.min(1)),'NONCANONICAL_CYCLIC_CORNER_START')
    require(np.array_equal(np.lexsort((corners[:,2],corners[:,1],corners[:,0],faces)),np.arange(len(faces))),'NONCANONICAL_FACE_ORDER')
    report['checks']['canonical_mapping']={'status':'passed','policy':previous['triangulation']['policy'],'triangles':len(faces),
        'scope':'Recomputed across saved checkpoint load; canonical cyclic starts and native-face/corner ordering'}
    for mode in ('native_positions','native_uv','native_shading','render_triangles','render_uv','mapping','high_binding'):
        n=copy_object(native,'mutated_native');r=copy_object(render,'mutated_render');m={k:v.copy() for k,v in mapping.items()};request={}
        if mode=='native_positions':n.data.vertices[0].co.x+=.01;n.data.update()
        elif mode=='native_uv':n.data.uv_layers.active.data[0].uv.x+=.01
        elif mode=='native_shading':n.data.polygons[0].use_smooth=not n.data.polygons[0].use_smooth;n.data.update()
        elif mode=='render_triangles':
            bm=bmesh.new();bm.from_mesh(r.data);bm.faces.ensure_lookup_table();bm.faces[0].normal_flip();bm.to_mesh(r.data);bm.free();r.data.update()
        elif mode=='render_uv':r.data.uv_layers.active.data[0].uv.x+=.01
        elif mode=='mapping':m['native_corners'][0,0]=m['native_corners'][0,1]
        else:request={'high_manifest_sha256':'different_verified_high_manifest'}
        try:check_binding(n,r,m,previous,request)
        except ValueError as error:
            require(str(error).startswith('STALE_BAKED_ATTRIBUTES'),'WRONG_STALE_REJECTION');report['checks'][mode]={'status':'passed','rejection':str(error)}
        else:raise AssertionError('Stale attributes accepted: '+mode)
        bpy.data.objects.remove(n,do_unlink=True);bpy.data.objects.remove(r,do_unlink=True)
    color=bpy.data.images.load(str(baked/'color.png'));pixels=np.asarray(color.pixels[:],dtype=np.float32).reshape(-1,4)
    red=int(np.count_nonzero((pixels[:,0]>.2)&(pixels[:,0]>pixels[:,2]*2)));blue=int(np.count_nonzero((pixels[:,2]>.2)&(pixels[:,2]>pixels[:,0]*2)))
    require(red>100 and blue>100,'TWO_SOURCE_MATERIALS_NOT_TRANSFERRED');report['checks']['two_materials']={'status':'passed','red_texels':red,'blue_texels':blue}
    smooth=copy_object(native,'smooth');flat=copy_object(native,'flat')
    for obj,flag in ((smooth,True),(flat,False)):
        active(obj)
        if obj.data.has_custom_normals:bpy.ops.mesh.customdata_custom_splitnormals_clear()
        obj.data.polygons.foreach_set('use_smooth',np.full(len(obj.data.polygons),flag,bool));obj.data.update()
    sr,_,_=render_copy(smooth);fr,_,_=render_copy(flat);ss=representation(sr);fs=representation(fr)
    require(native_signature(smooth)['topology']==native_signature(flat)['topology'],'SHADING_CHANGED_COORDINATES')
    require(ss['render_vertices']<fs['render_vertices'],'SHADING_RENDER_SPLITS_NOT_MEASURED')
    report['checks']['shading']={'status':'passed','smooth_render_vertices':ss['render_vertices'],'flat_render_vertices':fs['render_vertices'],
        'scope':'Same native topology and UV; only face normals policy changes; independent from remesh geometry'}
    clear();mesh=bpy.data.meshes.new('empty_operator_test');obj=bpy.data.objects.new('empty_operator_test',mesh);bpy.context.collection.objects.link(obj);active(obj)
    try:outcome=bpy.ops.object.quadriflow_remesh(mode='FACES',target_faces=16,seed=17,use_mesh_symmetry=False)
    except RuntimeError as error:report['checks']['native_invalid_operator']={'native_error':str(error),'unchanged_empty':len(obj.data.vertices)==0}
    else:
        require(outcome=={'CANCELLED'},'EXPECTED_NATIVE_CANCELLED');report['checks']['native_invalid_operator']={'operator_return':sorted(outcome),'unchanged_empty':len(obj.data.vertices)==0}
    report['status']='passed';report['criteria_sha256']=sha(ROOT/'src/processing/criteria.json');write(out/'report.json',report);print(str(out/'report.json'))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--baked',required=True);p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.baked,a.output)
