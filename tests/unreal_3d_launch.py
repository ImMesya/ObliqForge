"""Run only an owned, isolated installed-UE commandlet; no user project or global settings."""
import argparse, ctypes, hashlib, json, os, subprocess, time
from ctypes import wintypes
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def write(path,value):Path(path).write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding='utf-8')

class OwnedJob:
    class Limits(ctypes.Structure):
        _fields_=[('process_time',ctypes.c_int64),('job_time',ctypes.c_int64),('flags',wintypes.DWORD),('min_working_set',ctypes.c_size_t),('max_working_set',ctypes.c_size_t),('active_processes',wintypes.DWORD),('affinity',ctypes.c_size_t),('priority',wintypes.DWORD),('scheduling',wintypes.DWORD)]
    class IO(ctypes.Structure):
        _fields_=[(name,ctypes.c_uint64) for name in ('read_ops','write_ops','other_ops','read_bytes','write_bytes','other_bytes')]
    def __init__(self):
        class Extended(ctypes.Structure):
            _fields_=[('basic',OwnedJob.Limits),('io',OwnedJob.IO),('process_memory',ctypes.c_size_t),('job_memory',ctypes.c_size_t),('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]
        self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR];self.kernel.CreateJobObjectW.restype=wintypes.HANDLE
        self.kernel.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
        self.kernel.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE]
        self.kernel.TerminateJobObject.argtypes=[wintypes.HANDLE,wintypes.UINT]
        self.kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        self.handle=self.kernel.CreateJobObjectW(None,None)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())
        self.kernel.GetCurrentProcess.restype=wintypes.HANDLE
        self.kernel.GetProcessAffinityMask.argtypes=[wintypes.HANDLE,ctypes.POINTER(ctypes.c_size_t),ctypes.POINTER(ctypes.c_size_t)]
        process_mask=ctypes.c_size_t();system_mask=ctypes.c_size_t()
        if not self.kernel.GetProcessAffinityMask(self.kernel.GetCurrentProcess(),ctypes.byref(process_mask),ctypes.byref(system_mask)):raise ctypes.WinError(ctypes.get_last_error())
        cpus=[1<<i for i in range(8*ctypes.sizeof(ctypes.c_size_t)) if process_mask.value&(1<<i)]
        limits=Extended();limits.basic.flags=0x2000|0x10;limits.basic.affinity=sum(cpus[:2])
        if not self.kernel.SetInformationJobObject(self.handle,9,ctypes.byref(limits),ctypes.sizeof(limits)):raise ctypes.WinError(ctypes.get_last_error())
    def assign_and_resume(self,process):
        if not self.kernel.AssignProcessToJobObject(self.handle,wintypes.HANDLE(int(process._handle))):raise ctypes.WinError(ctypes.get_last_error())
        ntdll=ctypes.WinDLL('ntdll');ntdll.NtResumeProcess.argtypes=[wintypes.HANDLE];ntdll.NtResumeProcess.restype=ctypes.c_long
        if ntdll.NtResumeProcess(wintypes.HANDLE(int(process._handle)))!=0:raise RuntimeError('Cannot resume own suspended process')
    def terminate(self):
        if self.handle:self.kernel.TerminateJobObject(self.handle,99)
    def close(self):
        if self.handle:self.kernel.CloseHandle(self.handle);self.handle=None

def main(args):
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    engine=args.engine.resolve(strict=True);exe=engine/'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
    script=ROOT/'tests/unreal_3d_probe.py';project=output/'project';(project/'Config').mkdir(parents=True)
    write(project/'ObliqForge3D.uproject',{'FileVersion':3,'Category':'ObliqForge isolated acceptance','DisableEnginePluginsByDefault':True,'Plugins':[{'Name':'PythonScriptPlugin','Enabled':True},{'Name':'EditorScriptingUtilities','Enabled':True}]})
    (project/'Config/DefaultEngine.ini').write_text('[ShaderCompiler]\nbAllowCompilingThroughWorkers=False\nbAllowAsynchronousShaderCompiling=False\n[Analytics]\nbEnabled=False\n',encoding='utf-8')
    request={'mode':'probe','output':str(output/'result.json')}
    if args.request:request.update(json.loads(args.request.read_text(encoding='utf-8-sig')))
    request['output']=str(output/'result.json');write(output/'request.json',request)
    env=os.environ.copy();env['OBLIQFORGE_UE3D_REQUEST']=str(output/'request.json');env['UE-LocalDataCachePath']=str(output/'ddc');env['PYTHONDONTWRITEBYTECODE']='1'
    command=[str(exe),str(project/'ObliqForge3D.uproject'),'-run=pythonscript','-Script='+str(script),'-unattended','-nullrhi','-nosplash','-nosound','-NoLiveCoding','-NoCrashDialog','-nosourcecontrol','-UTF8Output','-stdout','-FullStdOutLogOutput','-UserDir='+str(output/'user'),'-abslog='+str(output/'engine.log'),'-DDC=(Local)','-LocalDataCachePath='+str(output/'ddc')]
    report={'state':'running','command':command,'engine_version':json.loads((engine/'Engine/Build/Build.version').read_text()),'executable_sha256':sha(exe),'script_sha256':sha(script),'project':str(project),'user_project_opened':False,'global_configuration_changed':False,'os_input_sent':False,'process_tree_policy':'own suspended process assigned to KILL_ON_JOB_CLOSE and two allowed logical CPUs before resume'}
    write(output/'launcher.json',report);process=None;owned=OwnedJob();started=time.monotonic()
    try:
        with (output/'stdout.log').open('wb') as stdout,(output/'stderr.log').open('wb') as stderr:
            process=subprocess.Popen(command,cwd=project,env=env,stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW|0x4)
            report['pid']=process.pid;write(output/'launcher.json',report);owned.assign_and_resume(process)
            process.wait(timeout=args.timeout)
        report['exit_code']=process.returncode
        result=json.loads((output/'result.json').read_text(encoding='utf-8-sig'))
        assert process.returncode==0 and result['state']=='passed',result.get('error',process.returncode)
        report.update(state='passed',result_sha256=sha(output/'result.json'))
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:
        if process is not None and process.poll() is None:
            owned.terminate();process.terminate();process.wait(timeout=15);report['owned_tree_terminated']=True
        owned.close();report['elapsed_seconds']=time.monotonic()-started;write(output/'launcher.json',report);print(output/'launcher.json',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--engine',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--request',type=Path);parser.add_argument('--timeout',type=int,default=300);main(parser.parse_args())
