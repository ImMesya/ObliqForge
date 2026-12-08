"""Cancel/retry and one software interruption of this test's own composite LOD job."""
import argparse,copy,hashlib,json,subprocess,time,uuid
from pathlib import Path
from lod_runtime import Run,ACTIVE
from runtime_recovery import HeldProcess
from processing_3a_route import write

def main(a):
    base=json.loads(a.fixture_report.read_text());run=Run(a.runtime,a.output)
    request=copy.deepcopy(base['lod_request']);project_id=request['project_id']
    request['idempotency_key']='3b-recovery-'+str(uuid.uuid4())
    request['parameters']['levels'][1].update(target_triangles=270,texture_resolution=512)
    project=Path(base['fixture_seed']['project_path'])
    def parent_report(job_id):return json.loads((project/'jobs'/job_id/'lod-report.json').read_text())
    def wait_bake(job_id):
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            status=run.call('job_status',dict(project_id=project_id,job_id=job_id))
            assert status['state'] in ACTIVE,status
            if status.get('stage')=='LOD2/bake_textures' and status.get('processes'):return status
            time.sleep(.1)
        raise TimeoutError('Own retry did not reach active LOD2 bake')
    held_worker=None;held_children=[]
    try:
        cancelled=run.step('lod_generate',request,cancel_at='LOD2/bake_textures')
        cancelled_id=cancelled['job_id'];checkpoint=parent_report(cancelled_id)
        assert checkpoint['completed_levels']==[0,1],checkpoint
        assert all(s['result'].get('cache_hit') for s in checkpoint['stages'] if s.get('lod_index')==1)
        run.report['cancelled_checkpoint']=checkpoint;run.save()
        retry=run.call('retry_job',dict(project_id=project_id,job_id=cancelled_id,resume=True,idempotency_key='3b-interrupt-'+str(uuid.uuid4())))
        status=wait_bake(retry['job_id']);run.report['before_software_interruption']=status;run.save()
        owned=json.loads((run.runtime/'worker-owned.json').read_text())
        assert hashlib.sha256(Path(owned['exe']).read_bytes()).hexdigest()==owned['sha256']
        held_worker=HeldProcess(owned['pid'],owned['creation_filetime'],owned['exe'])
        for process in status['processes']:
            held_children.append(HeldProcess(process['pid'],process['creation_filetime'],process['executable']))
        # Every active job must be this exact parent's internal child; no queued user work may be interrupted.
        passes=[]
        for _ in range(2):
            checked=[]
            for entry in run.call('list_projects',{})['projects']:
                params=dict(project_id=entry['project_id'],limit=10)
                while True:
                    page=run.call('list_jobs',params)
                    for job in page['jobs']:
                        if job['state'] in ACTIVE:
                            assert entry['project_id']==project_id and (job['job_id']==retry['job_id'] or job.get('parent_job_id')==retry['job_id']),job
                            checked.append(job['job_id'])
                    if not page['jobs'] or not page.get('next_cursor'):break
                    params['before']=page['next_cursor']
            passes.append(checked)
        run.report['exclusive_owned_job_checks']=passes;run.report['interrupted_worker']=owned;run.save()
        at_interruption=run.call('job_status',dict(project_id=project_id,job_id=retry['job_id']))
        assert at_interruption['state'] in ACTIVE and at_interruption.get('processes'), 'Own job completed before interruption; do not kill an idle worker'
        known={(p.info['pid'],p.info['creation_filetime']) for p in held_children}
        for process in at_interruption['processes']:
            if (process['pid'],process['creation_filetime']) not in known:
                held_children.append(HeldProcess(process['pid'],process['creation_filetime'],process['executable']))
        run.report['at_software_interruption']=at_interruption;run.save()
        held_worker.kill();assert held_worker.stopped(10000)
        for process in held_children:assert process.stopped(10000),'Owned Blender survived worker Job Object closure'
        run.report['owned_tree_stopped_after_worker_exit']=True;run.save()
        write(run.output/'worker-owner-before.json',owned)
        for process in held_children:process.close()
        held_children=[]
        held_worker.close();held_worker=None
        with (run.output/'restarted-worker.stdout.log').open('wb') as out,(run.output/'restarted-worker.stderr.log').open('wb') as err:
            restarted=subprocess.Popen([owned['exe'],'--config',str(run.runtime/'config.json')],stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
        identity=HeldProcess(restarted.pid,None,owned['exe'])
        try:write(run.runtime/'worker-owned.json',{**identity.info,'exe':owned['exe'],'sha256':owned['sha256'],'logs':str(run.output),'test_owner':'lod_recovery_3b'})
        finally:identity.close()
        deadline=time.monotonic()+600
        while time.monotonic()<deadline:
            try:
                recovered=run.call('job_status',dict(project_id=project_id,job_id=retry['job_id']))
                break
            except AssertionError:
                exit_code=restarted.poll()
                run.report['restart_exit_code']=exit_code;run.save()
                assert exit_code is None,'Own restarted worker exited: '+str(exit_code)
                time.sleep(1)
        else:raise TimeoutError('Restarted worker not ready')
        assert recovered['state']=='interrupted',recovered
        run.report['recovered_job']=recovered;run.save()
        final=run.step('retry_job',dict(project_id=project_id,job_id=retry['job_id'],resume=True,idempotency_key='3b-resume-'+str(uuid.uuid4())))
        final_job=run.report['steps'][-1]['accepted']['job_id'];report=parent_report(final_job)
        original_binding=cancelled['processing_binding']['script_sha256']
        assert report['binding']['script_sha256']==original_binding
        for stage in report['stages']:
            if stage.get('lod_index')==1 or (stage.get('lod_index')==2 and stage['stage'] in ('lod_optimize','unwrap_uv')):
                assert stage['result']['cache_hit'],stage
        run.report.update(state='passed',final_artifact_id=final['artifact_id'],resumed_report=report,
            scope='Real cancellation, verified completed stage reuse and one owned software worker interruption; no physical power loss or user process interruption')
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:
        for process in held_children:process.close()
        if held_worker:held_worker.close()
        run.save();print(run.output/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('runtime','output','fixture-report'):p.add_argument('--'+name,type=Path,required=True)
    main(p.parse_args())
