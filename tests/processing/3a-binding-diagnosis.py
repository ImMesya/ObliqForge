"""Read-only binding comparison of a saved baked native/render checkpoint."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from geometry import require,write,sha
from quad_geometry import load_quad_state
from diagnostics import corner_data
from quad_pipeline import binding,verify_frozen_render

def differences(a,b,path=''):
    result=[]
    if isinstance(a,dict) and isinstance(b,dict):
        for key in sorted(set(a)|set(b)):result+=differences(a.get(key),b.get(key),path+'.'+key if path else key)
    elif a!=b:result.append({'field':path,'expected':a,'actual':b})
    return result

def main(request_path,output):
    request=json.loads(Path(request_path).read_text());source=Path(request['source_directory']);out=Path(output).resolve()
    require(not out.exists(),'NEW_OUTPUT_REQUIRED');out.mkdir(parents=True)
    previous=json.loads((source/'result.json').read_text());expected=previous['bake']['quad_binding'];before=sha(source/'state.blend')
    native,render,mapping=load_quad_state(source)
    first=binding(native,render,mapping,request,expected)
    verify_frozen_render(native,render,mapping,previous['triangulation'])
    second=binding(native,render,mapping,request,expected)
    _,_,loops,_,_,_,tangent=corner_data(render,True)
    actual_tangent=tangent[loops].reshape(-1,4)
    saved=np.fromfile(source/'viewer-tangents.bin',dtype='<f4').reshape(-1,4)
    require(saved.shape==actual_tangent.shape,'SIDECAR_LAYOUT_CHANGED')
    changed=np.any(saved!=actual_tangent,axis=1);delta=np.abs(saved-actual_tangent)
    one=saved[:,:3].astype(float);two=actual_tangent[:,:3].astype(float)
    cosine=np.einsum('ij,ij->i',one,two)/(np.linalg.norm(one,axis=1)*np.linalg.norm(two,axis=1))
    angular=np.degrees(np.arccos(np.clip(cosine,-1,1)))
    import hashlib
    tangent_report={'saved_sidecar_sha256':sha(source/'viewer-tangents.bin'),
        'computed_sha256':hashlib.sha256(actual_tangent.tobytes()).hexdigest(),
        'changed_numeric_corners':int(changed.sum()),'total_corners':len(saved),
        'changed_handedness':int(np.count_nonzero(saved[:,3]!=actual_tangent[:,3])),
        'maximum_component_delta':float(delta.max()),'maximum_direction_degrees':float(angular.max()),
        'worst_examples':[{'corner':int(i),'saved':saved[i].tolist(),'computed':actual_tangent[i].tolist()} for i in np.argsort(delta.max(1))[-12:]]}
    render.data.free_tangents();recomputed=binding(native,render,mapping,request,expected)
    repeated=[]
    for index in range(8):
        if index==4:
            bpy.context.scene.render.threads_mode='FIXED';bpy.context.scene.render.threads=6
        if index in (3,6):render.data.free_tangents()
        repeated.append(binding(native,render,mapping,request,expected)['render'])
    report={'source':str(source),'expected':expected,'actual_before_verify':first,'actual_after_verify':second,
        'differences_before_verify':differences(expected,first),'differences_after_verify':differences(expected,second),
        'tangent_comparison':tangent_report,'after_free_tangents':recomputed,
        'repeated_render_signatures':repeated,
        'repeat_policy':'Indexes 4 onward set scene render threads=6 as bake_maps does; process --threads governs native task scheduler',
        'state_sha256_before':before,'state_sha256_after':sha(source/'state.blend'),'status':'measured'}
    require(report['state_sha256_before']==report['state_sha256_after'],'SOURCE_CHANGED')
    write(out/'report.json',report);print(json.dumps(report['differences_after_verify'],indent=2),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--request',required=True);p.add_argument('--output',required=True)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.request,a.output)
