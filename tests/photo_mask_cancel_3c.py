"""Cancel one owned mask-save operation; no worker crash or unrelated job control."""
import argparse,asyncio,json,time,uuid
from pathlib import Path
from websockets.asyncio.client import connect
from photo_mask_api_3c import save,sha

async def main(a):
    for key in ('runtime','setup','output'):setattr(a,key,getattr(a,key).resolve())
    a.output.mkdir(parents=True,exist_ok=False)
    setup=json.loads(a.setup.read_text(encoding='utf-8'));project=setup['project_id'];project_path=Path(setup['project_path'])
    report={'state':'running','scope':'One own mask-save interruption; no crash campaign','project_id':project}
    discovery=json.loads((a.runtime/'discovery.json').read_text());token=Path(discovery['token_file']).read_text().strip()
    async def rpc(method,params):
        async with connect(discovery['url'],additional_headers={'Authorization':'Bearer '+token},max_size=2**20) as ws:
            await ws.send(json.dumps({'jsonrpc':'2.0','id':str(uuid.uuid4()),'method':method,'params':{'api_version':1,**params}}))
            value=json.loads(await asyncio.wait_for(ws.recv(),60))
        assert 'result' in value,value
        return value['result']
    try:
        source=Path(setup['fixture'])/'runtime-bindings-v1/mask-import.json'
        accepted=await rpc('import_mask_set',{'project_id':project,'manifest_path':str(source),'manifest_sha256':sha(source),'idempotency_key':str(uuid.uuid4())})
        job_id=accepted['job_id'];report['job_id']=job_id
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            status=await rpc('job_status',{'project_id':project,'job_id':job_id})
            if status['state']=='running':break
            assert status['state']=='queued',status
            await asyncio.sleep(.01)
        else:raise TimeoutError('Own save did not start')
        report['observed_running']=status
        response=await rpc('cancel_job',{'project_id':project,'job_id':job_id});assert response['state']=='cancel_requested',response
        while time.monotonic()<deadline:
            status=await rpc('job_status',{'project_id':project,'job_id':job_id})
            if status['state'] not in ('queued','running','cancel_requested'):break
            await asyncio.sleep(.05)
        assert status['state']=='cancelled',status
        artifacts=await rpc('list_artifacts',{'project_id':project,'limit':100})
        assert not any(e.get('job_id')==job_id and e['state']=='ready' for e in artifacts['artifacts'])
        preserved=await rpc('mask_set_info',{'project_id':project,**setup['mask_set'],'limit':1})
        assert preserved['manifest_sha256']==setup['mask_set']['manifest_sha256']
        report.update(state='passed',final=status,no_partial_ready_version=True,original_set_usable=True)
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:save(a.output/'report.json',report)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('runtime','setup','output'):parser.add_argument('--'+key,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
