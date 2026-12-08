"""Read-only remesh suitability report for a preserved own prepared artifact."""
import argparse,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy
from geometry import require,sha,write
from quad_geometry import native_topology,native_signature
def main(source,out):
    source=Path(source).resolve();out=Path(out).resolve();require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True)
    path=source/'state.blend';before=sha(path);start=time.monotonic()
    with bpy.data.libraries.load(str(path),link=False) as (available,selected):
        require('asset' in available.objects,'STATE_OBJECT_MISSING');selected.objects=['asset']
    obj=selected.objects[0];bpy.context.scene.collection.objects.link(obj);first=native_signature(obj)
    topology=native_topology(obj);last=native_signature(obj)
    require(first==last and before==sha(path),'READ_ONLY_SOURCE_CHANGED')
    report={'status':'completed','source':str(source),'source_state_sha256':before,'signature_before':first,'signature_after':last,
        'preflight':topology,'wall_seconds':time.monotonic()-start,'device':'CPU metadata only; no solver/render'}
    write(out/'preflight.json',report);print(str(out/'preflight.json'))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--output',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.source,a.output)
