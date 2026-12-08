"""Policy-only changes invalidate the final LOD bake binding without a bake."""
import argparse,copy,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
from artifact_io import clear,load
from geometry import require,write
from lod_pipeline import lod_bake_binding,check_lod_binding
from quad_pipeline import tangent_execution_policy


def main(directory,output):
    clear();previous=json.loads((directory/'result.json').read_text());obj=load(directory)
    metadata=previous['lod_metadata'];request=dict(high_artifact_id=metadata['prepared_artifact_id'],high_manifest_sha256=metadata['prepared_manifest_sha256'],
        native_task_threads=1,execution_policy={'quad_tangent_policy':'serial-native-mikk-v1'})
    tangent_execution_policy(request,obj)
    previous['bake']={'lod_binding':lod_bake_binding(obj,metadata,request,previous['uv'])}
    positive=check_lod_binding(obj,previous,request);cases=[]
    for field,value in [('packing_guard_px',7),('required_padding_px',11),('bake_dilation_px',0),('policy','different-policy'),('applied_strategy','different-strategy')]:
        changed=copy.deepcopy(previous);changed['uv']['clearance'][field]=value
        try:check_lod_binding(obj,changed,request)
        except ValueError as error:
            require(str(error).startswith('STALE_LOD_BAKE_BINDING'),'WRONG_POLICY_BINDING_ERROR')
            cases.append(dict(field=field,state='rejected',error=str(error)))
        else:raise AssertionError('Changed policy accepted: '+field)
    write(output,dict(state='passed',positive=positive,cases=cases,
        scope='Exact binding comparison on real newUV/native serial tangents, with UV coordinates unchanged; no actual bake or external cache reuse claimed'))
    print(output,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--directory',required=True,type=Path);p.add_argument('--output',required=True,type=Path)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.directory,a.output)
