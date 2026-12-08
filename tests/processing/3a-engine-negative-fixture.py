"""Production adapter rejects a controlled bow-tie prepared input with diagnostics."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy
from geometry import require,write
from artifact_io import clear,color_material,save_state
from engine import main as process
def main(out):
    out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True);clear()
    mesh=bpy.data.meshes.new('controlled_bow_tie');mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0),(-1,0,0),(0,-1,0)],[],[(0,1,2),(0,3,4)])
    obj=bpy.data.objects.new('asset',mesh);bpy.context.scene.collection.objects.link(obj);mesh.uv_layers.new(name='fixture_uv')
    material=bpy.data.materials.new('controlled_defect');material.use_nodes=True;mesh.materials.append(material)
    source=out/'input';source.mkdir();save_state(obj,source);write(source/'result.json',{'kind':'prepared_mesh','state':'completed','fixture':'controlled invalid bow-tie; not a scan'})
    request=out/'request.json';write(request,{'operation':'remesh_quad','source_directory':str(source),'output_directory':str(out/'attempt'),
        'params':{'target_faces':32,'seed':17,'preserve_boundary':True,'preserve_sharp':False,'symmetry':False,'shading_policy':'smooth'}})
    try:process(request)
    except ValueError as error:require(str(error)=='REMESH_INPUT_TOPOLOGY_INVALID','WRONG_ENGINE_ERROR')
    else:raise AssertionError('Invalid input became successful quad artifact')
    failed=json.loads((out/'attempt/result.json').read_text())
    require(failed['state']=='failed' and failed['error_code']=='REMESH_INPUT_TOPOLOGY_INVALID','ENGINE_TYPED_ERROR_MISSING')
    require(failed['remesh_preflight']['nonmanifold_vertices']==1,'ENGINE_PREFLIGHT_DIAGNOSTICS_LOST')
    require(not (out/'attempt/state.blend').exists(),'INVALID_READY_STATE_PRESENT')
    write(out/'report.json',{'status':'passed','error_code':failed['error_code'],'diagnostics':failed['remesh_preflight'],'no_ready_state':True})
    print(str(out/'report.json'))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.output)
