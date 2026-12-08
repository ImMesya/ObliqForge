"""Prepare one real demonstration project through CLI; never pass truth to the worker."""
import argparse,json,subprocess,uuid
from pathlib import Path
from photo_mask_api_3c import save,sha
ROOT=Path(__file__).resolve().parents[1]
def main(a):
    for key in ('runtime','fixture','output'):setattr(a,key,getattr(a,key).resolve())
    a.output.mkdir(parents=True,exist_ok=False)
    report={'state':'running','commands':[]}
    def cli(method,params,wait=False):
        path=a.output/(method+'-'+str(uuid.uuid4())+'.json');save(path,params)
        command=[str(ROOT/'out/build-3C/obliqforge-cli.exe'),'--runtime',str(a.runtime),method,'--params-file',str(path),'--json']
        if wait:command.append('--wait')
        result=subprocess.run(command,capture_output=True,encoding='utf-8',timeout=300,creationflags=subprocess.CREATE_NO_WINDOW)
        (path.with_suffix('.stdout.json')).write_text(result.stdout,encoding='utf-8');path.with_suffix('.stderr.log').write_text(result.stderr,encoding='utf-8')
        report['commands'].append(command);assert result.returncode==0,(result.stdout,result.stderr)
        value=json.loads(result.stdout)
        if wait:assert value['state']=='succeeded',value
        return value
    try:
        fixture=json.loads((a.fixture/'render-receipt.json').read_text(encoding='utf-8'));assert fixture['status']=='passed' and fixture['views']==24
        path=ROOT/'.local/projects-3C'/('Synthetic masked '+str(uuid.uuid4()))
        project=cli('create_project',{'path':str(path),'name':'Synthetic photo masks3C','idempotency_key':str(uuid.uuid4())})['project_id']
        report.update(project_id=project,project_path=str(path),fixture=str(a.fixture))
        imported=cli('import_photos',{'project_id':project,'paths':[str(a.fixture/'images')],'idempotency_key':str(uuid.uuid4())},True)
        mask_import=a.fixture/'runtime-bindings-v1/mask-import.json'
        mask=cli('import_mask_set',{'project_id':project,'manifest_path':str(mask_import),'manifest_sha256':sha(mask_import),'idempotency_key':str(uuid.uuid4())},True)
        reference={k:mask['result'][k] for k in ('artifact_id','manifest_sha256')}
        params={'project_id':project,'profile':'cuda-masks-v1','fixture':'custom','mask_set':reference}
        plan=cli('plan_pipeline',params);assert plan['photo_masks']['mask_set']==reference
        save(a.output/'reconstruct-request.json',{'operation':'reconstruct','params':{**params,'idempotency_key':str(uuid.uuid4())}})
        save(a.output/'control-request.json',{'project_id':project,'profile':'cuda-masks-v1','fixture':'custom','mask_mode':'unmasked','idempotency_key':str(uuid.uuid4())})
        report.update(state='passed',photo_import_job=imported['job_id'],mask_import_job=mask['job_id'],mask_set=reference,plan=plan)
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:save(a.output/'report.json',report);print(a.output/'report.json')
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('runtime','fixture','output'):parser.add_argument('--'+name,type=Path,required=True)
    main(parser.parse_args())
