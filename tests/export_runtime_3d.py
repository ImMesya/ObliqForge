"""Actual CLI/official SDK export-only requests with durable incremental resource evidence."""
import argparse,asyncio,hashlib,json,os,subprocess,sys,time,uuid
from datetime import datetime,timezone
from pathlib import Path
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters,stdio_client
from processing_3a_route import available,process_sample,gpu_sample,write
ROOT=Path(__file__).resolve().parents[1]
ACTIVE={"queued","running","cancel_requested"}

class Run:
    def __init__(self,runtime,output):
        self.runtime=Path(runtime).resolve();self.output=Path(output).resolve();self.output.mkdir(parents=True,exist_ok=False)
        self.cli=ROOT/'out/build-3D/obliqforge-cli.exe'
        self.report=dict(state='running',scope='Actual common worker CLI/official SDK; resource samples appended and fsynced incrementally',
                         steps=[],started_utc=datetime.now(timezone.utc).isoformat(),
                         vram_scope='not measured; export/import runs on CPU',
                         cli_sha256=hashlib.sha256(self.cli.read_bytes()).hexdigest())
        self.save()
    def save(self):write(self.output/'report.json',self.report)
    def call(self,method,params):
        path=self.output/(str(uuid.uuid4())+'.json');write(path,params)
        done=subprocess.run([str(self.cli),'--runtime',str(self.runtime),method,'--params-file',str(path),'--json'],
            capture_output=True,encoding='utf-8',timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
        assert done.returncode==0,dict(method=method,stdout=done.stdout,stderr=done.stderr)
        return json.loads(done.stdout)
    async def sdk_call(self,method,params,inspect_tools=False):
        server=StdioServerParameters(command=sys.executable,args=['-I',str(ROOT/'src/mcp/bridge.py'),'--runtime',str(self.runtime)])
        async with stdio_client(server) as streams:
            async with ClientSession(*streams) as client:
                init=await client.initialize();assert init.server_info.version=='3D'
                if inspect_tools:
                    names=[x.name for x in (await client.list_tools()).tools]
                    assert 'export_asset' in names and 'plan_export' in names and 'list_export_profiles' in names
                    self.report['sdk_tools']=names
                value=await client.call_tool(method,params)
                assert not value.is_error,value
                assert all(c.type=='text' for c in value.content),'Geometry/image disclosure not allowed'
                return value.structured_content['result']
    def monitor(self,project_id,job_id,*,timeout=10800,cancel_at=None):
        started=time.monotonic();last_stage=None;last_gpu=0;cancelled=False;low_count=0;held_cancelled=[]
        with (self.output/'resources.ndjson').open('a',encoding='utf-8') as samples:
            while time.monotonic()-started<timeout:
                status=self.call('job_status',dict(project_id=project_id,job_id=job_id))
                processes=[s for v in status.get('processes',[]) if (s:=process_sample(int(v.get('pid',0)))) and
                           s['creation_filetime']==str(v.get('creation_filetime',s['creation_filetime']))]
                free=available();sample=dict(utc=datetime.now(timezone.utc).isoformat(),job_id=job_id,elapsed_seconds=time.monotonic()-started,
                    stage=status.get('stage'),available_ram_bytes=free,processes=processes,
                    tree_working_set_bytes=sum(p['working_set_bytes'] for p in processes),tree_private_bytes=sum(p['private_bytes'] for p in processes))
                sample['device']='cpu; FBX export/import is not CUDA baking'
                samples.write(json.dumps(sample)+'\n');samples.flush();os.fsync(samples.fileno())
                stage=status.get('stage')
                if stage!=last_stage:
                    print(json.dumps(dict(job_id=job_id,state=status['state'],stage=stage)),flush=True);last_stage=stage
                    write(self.output/'latest-status.json',status)
                if cancel_at and not cancelled and cancel_at in str(stage) and processes:
                    from runtime_recovery import HeldProcess
                    held_cancelled=[HeldProcess(p['pid'],p['creation_filetime']) for p in processes]
                    self.report['cancel_evidence']=dict(status=status,owned_processes=processes)
                    self.call('cancel_job',dict(project_id=project_id,job_id=job_id));cancelled=True;self.save()
                low_count=low_count+1 if free is not None and free<2*1024**3 else 0
                if low_count>=2 and status['state'] in ACTIVE:
                    self.call('cancel_job',dict(project_id=project_id,job_id=job_id))
                    self.report['memory_guard']='Cancelled own job after two samples below2GiB available';self.save()
                if status['state'] not in ACTIVE:
                    for held in held_cancelled:
                        try:assert held.stopped(10000),'Owned export process survived cancellation'
                        finally:held.close()
                    if held_cancelled:
                        assert status['state']=='cancelled' and not status.get('artifact_id') and not status.get('result',{}).get('artifact_id')
                        self.report['cancel_evidence']['held_process_handles_confirmed_stopped']=True
                        self.report['cancel_evidence']['partial_ready_published']=False;self.save()
                    return status
                time.sleep(1)
        self.call('cancel_job',dict(project_id=project_id,job_id=job_id))
        raise TimeoutError('Own job deadline; cancellation requested')
    def step(self,operation,params,transport='cli',cancel_at=None):
        started=time.monotonic()
        accepted=asyncio.run(self.sdk_call(operation,params,True)) if transport=='sdk' else self.call(operation,params)
        entry=dict(operation=operation,params=params,transport=transport,accepted=accepted)
        self.report['steps'].append(entry);self.save()
        if transport=='sdk':
            # First SDK context has exited; a new session repeats the same key.
            duplicate=asyncio.run(self.sdk_call(operation,params));assert duplicate==accepted
            entry['disconnect_reconnect_idempotency']=dict(passed=True,accepted=duplicate)
        status=self.monitor(params['project_id'],accepted['job_id'],cancel_at=cancel_at)
        entry.update(status=status,wall_seconds=time.monotonic()-started);self.save()
        if cancel_at:
            assert status['state']=='cancelled',status
            from runtime_recovery import HeldProcess
            for process in self.report['cancel_evidence']['owned_processes']:
                try:
                    held=HeldProcess(process['pid'],process['creation_filetime'])
                except (OSError,AssertionError):continue
                try:assert held.stopped(0),'Cancelled owned process still alive'
                finally:held.close()
            entry['owned_processes_stopped']=True;self.save();return status
        assert status['state']=='succeeded',{key:status.get(key) for key in ('job_id','state','stage','error_code','error')}
        artifact_id=status.get('artifact_id') or status['result']['artifact_id']
        artifact=self.call('artifact_info',dict(project_id=params['project_id'],artifact_id=artifact_id))
        write(self.output/(artifact_id+'-artifact.json'),artifact)
        entry['artifact_id']=artifact_id;entry['artifact_receipt']=artifact_id+'-artifact.json'
        if transport=='sdk':
            final=asyncio.run(self.sdk_call('job_status',dict(project_id=params['project_id'],job_id=accepted['job_id'])))
            assert final['state']=='succeeded';entry['sdk_terminal_reconnect']=True
        self.save();return artifact

def main(a):
    run=Run(a.runtime,a.output)
    try:
        request=json.loads(a.request.read_text(encoding='utf-8-sig'))
        if a.observe_job:
            status=run.monitor(request['params']['project_id'],a.observe_job)
            run.report['observed_status']=status;assert status['state']=='succeeded',status
        else:run.step(request['operation'],request['params'],a.transport,a.cancel_at)
        run.report['state']='passed'
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.report['finished_utc']=datetime.now(timezone.utc).isoformat();run.save();print(run.output/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('runtime','output','request'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--transport',choices=['cli','sdk'],default='cli');p.add_argument('--cancel-at');p.add_argument('--observe-job')
    main(p.parse_args())
