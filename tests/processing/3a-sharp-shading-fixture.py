"""Sharp/smooth policy comparison on the measured remeshed bevel fixture."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,bmesh,numpy as np
from geometry import require,write,copy_object,active
from quad_geometry import load_quad_state,render_copy,native_signature
from quad_pipeline import unwrap_quad
from diagnostics import representation,quantiles
def dihedrals(obj):
    bm=bmesh.new();bm.from_mesh(obj.data);values=[np.degrees(e.calc_face_angle()) for e in bm.edges if e.is_manifold];bm.free();return quantiles(values)
def main(source,out):
    source=Path(source).resolve();out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True)
    # The early single-process core harness retained fake-user object names;
    # identify its two local fixture objects by topology, not production names.
    with bpy.data.libraries.load(str(source/'state.blend'),link=False) as (available,selected):selected.objects=list(available.objects)
    require(len(selected.objects)==2,'SHARP_FIXTURE_OBJECT_COUNT')
    native=next(obj for obj in selected.objects if any(len(face.vertices)==4 for face in obj.data.polygons))
    bpy.context.scene.collection.objects.link(native)
    criteria=json.loads((ROOT/'src/processing/criteria.json').read_text())
    render,_,_,uv=unwrap_quad(native,{'resolution':256,'padding_px':4,'uv_profile':'smart66-concave-v2','shading_policy':'preserve'},criteria)
    bpy.data.objects.remove(render,do_unlink=True);variants={}
    for label,flag in (('smooth',True),('flat',False)):
        obj=copy_object(native,label);active(obj)
        if obj.data.has_custom_normals:bpy.ops.mesh.customdata_custom_splitnormals_clear()
        obj.data.polygons.foreach_set('use_smooth',np.full(len(obj.data.polygons),flag,bool));obj.data.update()
        evaluated,_,triangulation=render_copy(obj)
        variants[label]={'native_signature':native_signature(obj),'geometric_dihedral_degrees':dihedrals(obj),'render':representation(evaluated),'triangulation':triangulation}
    require(variants['smooth']['native_signature']['topology']==variants['flat']['native_signature']['topology'],'SHADING_CHANGED_SHARP_GEOMETRY')
    require(variants['smooth']['geometric_dihedral_degrees']==variants['flat']['geometric_dihedral_degrees'],'SHADING_CHANGED_GEOMETRIC_ANGLES')
    require(variants['smooth']['render']['render_vertices']<variants['flat']['render']['render_vertices'],'SHADING_SPLITS_NOT_DISTINGUISHED')
    write(out/'report.json',{'status':'passed','source':str(source),'scope':'New normal policies on the same preserved-sharp remeshed geometry; shape deviation is separately reported in core fixture', 'uv':uv,'variants':variants})
    print(str(out/'report.json'))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.source,a.output)
