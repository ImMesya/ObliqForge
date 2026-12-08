"""Actual LOD attribute/high/source negatives and measured small CPU/CUDA maps."""
import argparse,copy,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from artifact_io import clear,load
from geometry import require,write
from lod_pipeline import check_lod_binding
from quad_pipeline import tangent_execution_policy
from diagnostics import signature

def main(root):
    root=Path(root);cpu=json.loads((root/'lod1-cpu/result.json').read_text());gpu=json.loads((root/'lod1-cuda/result.json').read_text())
    criteria=json.loads((ROOT/'src/processing/criteria.json').read_text())
    request={'high_artifact_id':'fixture-high','high_manifest_sha256':'analytic-fixture-binding','native_task_threads':1,
             'execution_policy':{'quad_tangent_policy':'serial-native-mikk-v1'}}
    cases=[]
    for mutation in ('intact','position','uv','corner_normals','source_lod0','prepared_high','tangent_policy','triangle_indices'):
        clear();obj=load(root/'lod1-cuda');previous=copy.deepcopy(gpu);req=copy.deepcopy(request)
        if mutation=='position':obj.data.vertices[0].co.x+=.01;obj.data.update()
        elif mutation=='uv':obj.data.uv_layers.active.data[0].uv.x+=.01
        elif mutation=='corner_normals':
            values=np.empty(len(obj.data.corner_normals)*3,np.float32);obj.data.corner_normals.foreach_get('vector',values);values=values.reshape(-1,3)
            values[0]=[1,0,0];obj.data.normals_split_custom_set(values.tolist());obj.data.update()
        elif mutation=='source_lod0':previous['lod_metadata']['lod0_manifest_sha256']='changed'
        elif mutation=='prepared_high':req['high_manifest_sha256']='changed'
        elif mutation=='tangent_policy':req['execution_policy']['quad_tangent_policy']='parallel-unqualified'
        elif mutation=='triangle_indices':
            # Actual low topology mutation on a disposable in-memory copy.
            import bmesh
            bm=bmesh.new();bm.from_mesh(obj.data);bm.faces.ensure_lookup_table();bmesh.ops.reverse_faces(bm,faces=[bm.faces[0]]);bm.to_mesh(obj.data);bm.free();obj.data.update()
        caught=None
        try:check_lod_binding(obj,previous,req)
        except ValueError as error:caught=str(error)
        require((caught is None)==(mutation=='intact'),'LOD_NEGATIVE_DID_NOT_REJECT: '+mutation)
        cases.append({'case':mutation,'passed':True,'error':caught})
    comparisons=[]
    for kind in ('color','normal','ao'):
        values=[]
        for folder in ('lod1-cpu','lod1-cuda'):
            image=bpy.data.images.load(str(root/folder/(kind+'.png')),check_existing=False);image.colorspace_settings.name='sRGB' if kind=='color' else 'Non-Color'
            data=np.empty(len(image.pixels),np.float32);image.pixels.foreach_get(data);values.append(data.reshape(-1,4)[:,:3]);bpy.data.images.remove(image)
        delta=np.abs(values[0]-values[1]);threshold=criteria['cpu_gpu_'+kind+'_mean_abs_max']
        require(float(delta.mean())<=threshold,'LOD_CPU_CUDA_MAP_DIFFERENCE: '+kind)
        comparisons.append({'map':kind,'max':float(delta.max()),'mean':float(delta.mean()),'p95':float(np.percentile(delta,95)),
            'mean_absolute_threshold':threshold,'passed':True,
            'scope':'Decoded base-level map difference; CPU/CUDA fixed criteria are separately checked by completed native bake validations'})
    require(cpu['bake']['device']['effective']=='CPU' and gpu['bake']['device']['effective']=='CUDA','LOD_DEVICE_NOT_QUALIFIED')
    require(cpu['bake']['target_signature']==gpu['bake']['target_signature'],'LOD_CPU_CUDA_TARGET_CHANGED')
    for data in (cpu,gpu):
        require(data['bake']['source_signature_before']==data['bake']['source_signature_after'],'LOD_PREPARED_HIGH_CHANGED')
        require(len(data['high_materials'])==2,'LOD_MULTIATLAS_NOT_USED')
    write(root/'binding-and-device-checks.json',{'state':'passed','cases':cases,'maps':comparisons,
        'cpu_device':cpu['bake']['device'],'cuda_device':gpu['bake']['device'],'target_signature':gpu['bake']['target_signature'],
        'cpu_normal_validation':cpu['bake']['normal_validation'],'cuda_normal_validation':gpu['bake']['normal_validation'],
        'scope':'Actual low/source/high/UV/topology/normal policy negatives and CPU/CUDA control; no performance claim'})

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);main(a.root)
