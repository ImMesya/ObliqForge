"""Real typed remesh, owned solver cancellation/retry and cache on an isolated fixture."""
import argparse,json,time
from pathlib import Path
from processing_runtime import Run,hashes,ACTIVE,read
from runtime_recovery import HeldProcess


def main(a):
    run=Run(a);run.report['scope']='Isolated Stage3A runtime/project; actual pinned QuadriFlow subprocess, never user process cancellation'
    run.report['not_run']=['photogrammetry','worker crash','manual OS input']
    source=run.source(a.source_artifact_id);assert source['kind']=='prepared_mesh' and source['manifest'].get('fixture')
    before=hashes(source);held=[];owned_job=None;project=Path(source['directory']).parent.parent
    params={'target_faces':a.target_faces,'seed':17,'preserve_boundary':True,'preserve_sharp':False,'symmetry':False,'shading_policy':'smooth'}
    def status(job):return run.cli('job_status',{'project_id':a.project_id,'job_id':job})
    try:
        for name,p in [('missing-target',{}),('fractional-target',{'target_faces':20.5}),('small-target',{'target_faces':1}),
                       ('wrong-boundary-type',{'target_faces':200,'preserve_boundary':'true'}),
                       ('unknown-shading',{'target_faces':200,'shading_policy':'preserve'}),
                       ('shell-payload',{'target_faces':200,'script':'arbitrary.py'})]:
            response=run.cli('remesh_quad',run.parameters(a.source_artifact_id,p),error=True)
            assert response['error']['code']==-32602,response
            run.passed('typed-'+name,code=response['error']['code'])
        accepted=run.cli('remesh_quad',run.parameters(a.source_artifact_id,params));job=accepted['job_id']
        owned_job=job
        record={'accepted':accepted,'parameters':params};run.report['jobs'].append(record);run.save()
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            current=status(job)
            workspace=project/'jobs'/job/'workspace.json'
            if workspace.exists():
                log=Path(read(workspace)['path'])/'remesh_quad.log'
                if log.exists() and 'OBLIQFORGE_QUADRIFLOW_BEGIN' in log.read_text(errors='replace') and current.get('processes'):
                    held=[HeldProcess(v['pid'],v['creation_filetime'],v['executable']) for v in current['processes']]
                    record['owned_processes']=[v.info for v in held];record['solver_begin_log']=str(log);break
            assert current['state'] in ACTIVE,('Solver completed before actual cancellation could be observed',current)
            time.sleep(.05)
        else:raise TimeoutError('Actual running QuadriFlow not observed')
        original=status(job);record['before_cancel']=original
        run.cli('cancel_job',{'project_id':a.project_id,'job_id':job})
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            current=status(job)
            if current['state'] not in ACTIVE:break
            time.sleep(.1)
        record['status']=current;run.save()
        assert current['state']=='cancelled' and not current.get('artifact_id')
        assert all(v.stopped() for v in held), 'Owned process survived cancellation'
        for v in held:v.close()
        held=[]
        artifacts=run.cli('list_artifacts',{'project_id':a.project_id,'limit':100})['artifacts']
        assert not any(v.get('job_id')==job and v['state']=='ready' for v in artifacts)
        run.passed('actual-solver-cancel-no-partial-ready',job_id=job)
        retry=run.cli('retry_job',{'project_id':a.project_id,'job_id':job,'resume':True,'idempotency_key':'remesh-retry-'+job})
        owned_job=retry['job_id']
        record2={'accepted':retry};run.report['jobs'].append(record2);run.save();deadline=time.monotonic()+a.timeout
        while time.monotonic()<deadline:
            current=status(retry['job_id'])
            if current['state'] not in ACTIVE:break
            time.sleep(1)
        record2['status']=current;assert current['state']=='succeeded',current
        assert current['params']==original['params']
        assert current['processing_binding']['script_sha256']==original['processing_binding']['script_sha256']
        record2['artifact']=run.source(current['artifact_id'])
        assert record2['artifact']['kind']=='quad_mesh'
        run.passed('retry-pinned-snapshot-new-solver',artifact_id=current['artifact_id'])
        cached=run.job('same-remesh-cache','remesh_quad',a.source_artifact_id,params,idempotency=True)
        assert cached['status']['result']['cache_hit'] and cached['status']['artifact_id']==current['artifact_id']
        assert all(not p['report']['stages'] for p in cached['status']['reports'] if p['phase']=='processing')
        run.passed('same-remesh-content-cache-no-engine',artifact_id=current['artifact_id'])
        run.report['state']='passed'
    except Exception as error:
        run.report.update(state='failed',error=repr(error))
        if owned_job:
            try:
                if status(owned_job)['state'] in ACTIVE:
                    run.cli('cancel_job',{'project_id':a.project_id,'job_id':owned_job})
            except Exception as cleanup_error:run.report['owned_job_cancel_error']=repr(cleanup_error)
        raise
    finally:
        for v in held:v.close()
        run.report['source_unchanged']=hashes(source)==before
        run.report['finished_unix']=time.time();run.save();print(a.output/'report.json',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ['runtime','cli','output']:p.add_argument('--'+name,type=Path,required=True)
    for name in ['project-id','source-artifact-id']:p.add_argument('--'+name,required=True)
    p.add_argument('--target-faces',type=int,default=25000)
    p.add_argument('--timeout',type=int,default=2400);main(p.parse_args())
