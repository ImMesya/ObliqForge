"""Execute the Stage 3A route through CLI/worker with bounded resource samples."""
import argparse, ctypes, hashlib, json, os, shutil, subprocess, time, uuid
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

KERNEL=ctypes.WinDLL('kernel32',use_last_error=True)
PSAPI=ctypes.WinDLL('psapi',use_last_error=True)
KERNEL.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];KERNEL.OpenProcess.restype=wintypes.HANDLE
KERNEL.CloseHandle.argtypes=[wintypes.HANDLE]
class Memory(ctypes.Structure):
    _fields_=[('length',wintypes.DWORD),('load',wintypes.DWORD)]+[(n,ctypes.c_ulonglong) for n in ['total','available','page_total','page_available','virtual_total','virtual_available','extended_available']]
class Counters(ctypes.Structure):
    _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in ['peak_working_set','working_set','peak_paged_pool','paged_pool','peak_nonpaged_pool','nonpaged_pool','pagefile','peak_pagefile','private_bytes']]
PSAPI.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
KERNEL.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
def filetime(x):return (x.dwHighDateTime<<32)+x.dwLowDateTime
def available():
    m=Memory();m.length=ctypes.sizeof(m)
    if not KERNEL.GlobalMemoryStatusEx(ctypes.byref(m)):return None
    return m.available
def process_sample(pid):
    h=KERNEL.OpenProcess(0x1000|0x10,False,pid)
    if not h:return None
    try:
        m=Counters();m.cb=ctypes.sizeof(m)
        if not PSAPI.GetProcessMemoryInfo(h,ctypes.byref(m),m.cb):return None
        times=[wintypes.FILETIME() for _ in range(4)]
        if not KERNEL.GetProcessTimes(h,*[ctypes.byref(x) for x in times]):return None
        return dict(pid=pid,creation_filetime=str(filetime(times[0])),working_set_bytes=m.working_set,
                    private_bytes=m.private_bytes,peak_working_set_bytes=m.peak_working_set,
                    cpu_seconds=(filetime(times[2])+filetime(times[3]))/1e7)
    finally:KERNEL.CloseHandle(h)
def gpu_sample():
    exe=shutil.which('nvidia-smi')
    if not exe:return {'state':'not_measured','reason':'nvidia-smi unavailable'}
    try:
        p=subprocess.run([exe,'--query-gpu=index,name,memory.used,memory.total','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
        return {'scope':'device-wide MiB including other applications; not per-job allocation','csv':p.stdout.strip(),'exit_code':p.returncode}
    except Exception as error:return {'state':'not_measured','reason':str(error)}
def write(path,data):
    temporary=path.with_name(path.name+'.tmp-'+str(uuid.uuid4()))
    with temporary.open('w',encoding='utf-8') as stream:
        stream.write(json.dumps(data,indent=2,allow_nan=False));stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,path)
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def main(a):
    a.output=a.output.resolve();a.output.mkdir(parents=True,exist_ok=False)
    route=json.loads(a.route.read_text(encoding='utf-8-sig'))
    report=dict(schema_version=1,state='running',started_utc=datetime.now(timezone.utc).isoformat(),
                route=route,steps=[],resource_method='1s CLI-owned process samples: Windows GlobalMemoryStatusEx/GetProcessMemoryInfo/GetProcessTimes; device-wide nvidia-smi every 5s; peaks are observed, not continuous maxima',
                per_process_vram='not_measured: WDDM attribution not collected',cli_sha256=sha(a.cli))
    def call(method,params):
        request=a.output/(str(uuid.uuid4())+'.json');write(request,params)
        p=subprocess.run([str(a.cli),'--runtime',str(a.runtime),method,'--params-file',str(request),'--json'],capture_output=True,encoding='utf-8',timeout=60,creationflags=subprocess.CREATE_NO_WINDOW)
        assert p.returncode==0,dict(method=method,stdout=p.stdout,stderr=p.stderr)
        return json.loads(p.stdout)
    refs={};last=route['source_artifact_id']
    try:
        for step in route['steps']:
            source=refs.get(step.get('source',last),step.get('source',last))
            params=dict(project_id=route['project_id'],source_artifact_id=source,parameters=step['parameters'],idempotency_key='stage3a-'+str(uuid.uuid4()))
            method=step['operation']
            if step.get('retry_job_id'):
                method='retry_job'
                params=dict(project_id=route['project_id'],job_id=step['retry_job_id'],resume=True,
                            idempotency_key='stage3a-recovery-'+str(uuid.uuid4()))
            accepted=call(method,params);started=time.monotonic()
            record=dict(name=step['name'],operation=step['operation'],submission_method=method,request=params,accepted=accepted,resource_samples=[])
            report['steps'].append(record);write(a.output/'report.json',report)
            print(json.dumps({'started':step['name'],'job_id':accepted['job_id']}),flush=True)
            gpu_time=0;low_samples=0
            while time.monotonic()-started<a.timeout:
                status=call('job_status',dict(project_id=route['project_id'],job_id=accepted['job_id']))
                processes=[s for entry in status.get('processes',[]) if (s:=process_sample(int(entry.get('pid',0))))
                           and s['creation_filetime']==str(entry.get('creation_filetime',s['creation_filetime']))]
                free=available();sample=dict(elapsed_seconds=time.monotonic()-started,available_ram_bytes=free,processes=processes,
                                          tree_working_set_bytes=sum(p['working_set_bytes'] for p in processes),tree_private_bytes=sum(p['private_bytes'] for p in processes))
                if time.monotonic()-gpu_time>=5:sample['gpu']=gpu_sample();gpu_time=time.monotonic()
                record['resource_samples'].append(sample)
                low_samples=low_samples+1 if free is not None and free<2*1024**3 else 0
                if low_samples>=2 and status['state'] in ['running','queued']:
                    call('cancel_job',dict(project_id=route['project_id'],job_id=accepted['job_id']))
                    record['memory_guard']='Canceled own job after two samples below 2 GiB available RAM'
                if status['state'] not in ['queued','running','cancel_requested']:break
                time.sleep(1)
            else:
                call('cancel_job',dict(project_id=route['project_id'],job_id=accepted['job_id']))
                raise TimeoutError(step['name'])
            record.update(status=status,wall_seconds=time.monotonic()-started)
            write(a.output/'report.json',report)
            assert status['state']=='succeeded',dict(step=step['name'],state=status['state'],error=status.get('error'))
            artifact=call('artifact_info',dict(project_id=route['project_id'],artifact_id=status['artifact_id']))
            record['artifact']=artifact;refs[step['name']]=last=status['artifact_id']
            print(json.dumps({'completed':step['name'],'artifact_id':last,'quality':artifact['manifest'].get('quality_status')}),flush=True)
            write(a.output/'report.json',report)
        report['state']='passed'
    except Exception as error:
        report.update(state='failed',error=repr(error));raise
    finally:
        report['finished_utc']=datetime.now(timezone.utc).isoformat();write(a.output/'report.json',report);print(a.output/'report.json',flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['runtime','cli','route','output']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--timeout',type=int,default=2400);main(p.parse_args())
