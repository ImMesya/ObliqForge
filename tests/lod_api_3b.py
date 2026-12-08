"""Actual native typed error/schema/log checks; never queue a valid heavy job."""
import argparse,asyncio,copy,json,uuid
from pathlib import Path
from jsonschema import Draft202012Validator
from websockets.asyncio.client import connect
from lod_runtime import Run,ROOT

async def main(a):
    base=json.loads(a.fixture_report.read_text());run=Run(a.runtime,a.output)
    request=base['lod_request'];project=request['project_id'];checks=[]
    schema=json.loads((ROOT/'api/v1.schema.json').read_text())
    def validate(name,result):
        Draft202012Validator({'$ref':'#/$defs/'+name,'$defs':schema['$defs']}).validate(result)
    async def reject(name,method,params,code=-32602):
        discovery=json.loads((run.runtime/'discovery.json').read_text());token=Path(discovery['token_file']).read_text().strip()
        async with connect(discovery['url'],additional_headers={'Authorization':'Bearer '+token},max_size=2*1024*1024) as ws:
            await ws.send(json.dumps(dict(jsonrpc='2.0',id=str(uuid.uuid4()),method=method,params={'api_version':1,**params})))
            response=json.loads(await asyncio.wait_for(ws.recv(),30))
        assert response.get('error',{}).get('code')==code,response
        checks.append(dict(name=name,state='passed',error=response['error']));run.report['checks']=checks;run.save()
    try:
        validate('get_capabilities_result',run.call('get_capabilities',{}))
        original_jobs=run.call('list_jobs',dict(project_id=project,limit=100))['jobs']
        assert all('report_detail' in job for job in original_jobs)
        run.report['queue_page']=dict(jobs=len(original_jobs),metadata_bytes=len(json.dumps(original_jobs).encode()),
                                     report_details='Full phase reports remain available through job_status')
        for name,patch in [('empty_levels',{'levels':[]}),('cascade',{'strategy':'cascade'}),('unknown_parameter',{'shell':'x'}),
            ('foreign_material',{'export':{**request['parameters']['export'],'roughness':.5}}),
            ('nonunit_export',{'export':{**request['parameters']['export'],'scale':2}}),
            ('8K',{'levels':[dict(index=1,target_triangles=600,texture_resolution=8192)]}),
            ('bad_order',{'levels':[dict(index=2,target_triangles=600,texture_resolution=256)]}),
            ('nondecreasing',{'levels':[dict(index=1,target_triangles=1152,texture_resolution=256)]})]:
            params=copy.deepcopy(request);params['idempotency_key']=str(uuid.uuid4());params['parameters'].update(patch)
            await reject(name,'lod_generate',params)
        await reject('private_stage_not_public','lod_optimize',request,-32601)
        params=copy.deepcopy(request);params['source_artifact_id']=base['fixture_seed']['prepared_artifact_id'];params['idempotency_key']=str(uuid.uuid4())
        await reject('wrong_source_kind','lod_generate',params)
        current=run.call('list_jobs',dict(project_id=project,limit=100))['jobs']
        assert [j['job_id'] for j in current]==[j['job_id'] for j in original_jobs],'Rejected input queued work'
        step=base['steps'][-1];job=step['accepted']['job_id']
        status=run.call('job_status',dict(project_id=project,job_id=job));validate('job_status_result',status)
        artifact=run.call('artifact_info',dict(project_id=project,artifact_id=step['artifact_id']));validate('artifact_info_result',artifact)
        sdk=await run.sdk_call('artifact_info',dict(project_id=project,artifact_id=step['artifact_id']))
        assert sdk['artifact_id']==artifact['artifact_id'] and sdk['effective_usability']
        logs=run.call('job_logs',dict(project_id=project,job_id=job,limit=256));validate('job_logs_result',logs)
        assert any('/stage/' in entry['log_id'] for entry in logs['logs']),'Parent hides child-stage logs'
        checks.append(dict(name='actual_schema_parent_logs_sdk_ready_metadata',state='passed',log_count=len(logs['logs']),sdk_metadata_bytes=len(json.dumps(sdk).encode())))
        run.report.update(state='passed',checks=checks)
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.save();print(run.output/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('runtime','output','fixture-report'):p.add_argument('--'+name,type=Path,required=True)
    asyncio.run(main(p.parse_args()))
