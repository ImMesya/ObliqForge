"""Prepared, explicitly analytic two-material asymmetric surface for app tests."""
import argparse,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy
from geometry import require,triangulate,stats,write,sha,hash_geometry,hash_uv
from artifact_io import clear,color_material,save_state,export_obj,material_inventory
def main(out):
    out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True);clear()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64,ring_count=32,radius=1);obj=bpy.context.object
    for vertex in obj.data.vertices:
        vertex.co.x*=1+.18*vertex.co.z;vertex.co.z*=1.3
    obj.data.update();triangulate(obj)
    obj.data.materials.clear();obj.data.materials.append(color_material('analytic_red',(.65,.04,.02)))
    obj.data.materials.append(color_material('analytic_blue',(.02,.05,.65)))
    for polygon in obj.data.polygons:polygon.material_index=int(polygon.center.x>0);polygon.use_smooth=True
    obj.data.update();display=export_obj(obj,out);save_state(obj,out)
    result={'schema_version':1,'state':'completed','kind':'prepared_mesh','physical_scale_known':False,
        'fixture':'Analytic asymmetric smooth surface, two known constant atlases; not a photogrammetry scan',
        'statistics':stats(obj),'source_materials':material_inventory(obj),'display':display,'quality_status':'passed',
        'geometry_sha256':hash_geometry(obj),'uv_sha256':hash_uv(obj),'validation':{'status':'passed','previews':[]}}
    result['files']={p.name:sha(p) for p in out.iterdir() if p.is_file()};write(out/'result.json',result);print(str(out))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.output)
