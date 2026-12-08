"""Fresh worker-bound LOD0 from seeded analytic controls, then public SDK LOD composition."""
import argparse,json,uuid
from pathlib import Path
from lod_runtime import Run

def main(a):
    seed=json.loads(a.seed.read_text());run=Run(a.runtime,a.output)
    run.report['fixture_seed']=seed;run.save()
    project=seed['project_id']
    run.call('open_project',{'path':seed['project_path']})
    last=seed['quad_artifact_id']
    try:
        for op,parameters in [
            ('unwrap_uv',dict(resolution=2048,padding_px=4,uv_profile='smart89-concave-v2',shading_policy='preserve')),
            ('bake_textures',dict(resolution=2048,padding_px=4,maps=['color','normal','ao'],device_policy='gpu_required',allow_cpu_fallback=False,
                ray_distance_ratio=.01,cage_extrusion_ratio=.005,ao_distance_ratio=.05,samples=16,seed=17)),
            ('export_asset',dict(format='all',allow_unknown_scale=True,scale=1,roughness=.8,metallic=0))]:
            artifact=run.step(op,dict(project_id=project,source_artifact_id=last,parameters=parameters,idempotency_key='3b-fixture-'+str(uuid.uuid4())))
            last=artifact['artifact_id']
        run.report['lod0_artifact_id']=last;run.save()
        params=dict(strategy='independent_rebake',levels=[dict(index=i,target_triangles=n,texture_resolution=256) for i,n in enumerate([600,300,150],1)],
            shading_policy='smooth',hard_boundary_policy='preserve_marked',uv=dict(uv_profile='smart89-concave-v2',padding_px=4),
            bake=dict(device_policy='gpu_required',allow_cpu_fallback=False,ray_distance_ratio=.01,cage_extrusion_ratio=.005,ao_distance_ratio=.05,samples=16,seed=17),
            export=dict(format='both',allow_unknown_scale=True,scale=1,roughness=.8,metallic=0),switching=dict(thresholds=[.5,.25,.1],hysteresis=.05))
        request=dict(project_id=project,source_artifact_id=last,parameters=params,idempotency_key='3b-fixture-lods-'+str(uuid.uuid4()))
        run.report['lod_request']=request;run.save()
        run.step('lod_generate',request,'sdk')
        run.report['state']='passed'
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.save();print(run.output/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('runtime','output','seed'):p.add_argument('--'+name,type=Path,required=True)
    main(p.parse_args())
