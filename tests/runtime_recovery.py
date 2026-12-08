"""Real CLI/worker cancellation and crash/recovery with held Windows process handles."""
from __future__ import annotations
import argparse, asyncio, ctypes, json, shutil, subprocess, time, uuid
from ctypes import wintypes
from pathlib import Path
from websockets.asyncio.client import connect
kernel=ctypes.WinDLL("kernel32",use_last_error=True)
kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
kernel.TerminateProcess.argtypes=[wintypes.HANDLE,wintypes.UINT]
kernel.CloseHandle.argtypes=[wintypes.HANDLE]
class HeldProcess:
    def __init__(self,pid,creation=None,executable=None):
        self.handle=kernel.OpenProcess(0x00100000|0x1000|1,False,pid)
        if not self.handle: raise ctypes.WinError(ctypes.get_last_error())
        values=[wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(self.handle,*(ctypes.byref(v) for v in values)): raise ctypes.WinError(ctypes.get_last_error())
        actual=(values[0].dwHighDateTime<<32)|values[0].dwLowDateTime
        assert creation is None or actual==int(creation),"Process identity changed"
        name=ctypes.create_unicode_buffer(32768);length=wintypes.DWORD(32768)
        assert kernel.QueryFullProcessImageNameW(self.handle,0,name,ctypes.byref(length))
        if executable: assert Path(name.value).resolve()==Path(executable).resolve(),"Unexpected executable owner"
        self.info={"pid":pid,"creation_filetime":str(actual),"executable":name.value}
    def kill(self):
        assert kernel.TerminateProcess(self.handle,99),ctypes.WinError(ctypes.get_last_error())
    def stopped(self,timeout=10000):
        return kernel.WaitForSingleObject(self.handle,timeout)==0
    def close(self):
        if self.handle: kernel.CloseHandle(self.handle);self.handle=None

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")

async def main(args):
    args.output.mkdir(parents=True,exist_ok=False)
    report={"state":"running","scope":"real CLI, CPU reconstruction, Windows process-tree cancellation and worker crash","cases":[]}
    save(args.output/"report.json",report)
    def cli(method,params,wait=False):
        file=args.output/("request-"+str(uuid.uuid4())+".json");save(file,params)
        command=[str(args.cli),"--runtime",str(args.runtime),method,"--params-file",str(file),"--json"]
        if wait: command.append("--wait")
        run=subprocess.run(command,capture_output=True,encoding="utf-8",timeout=900)
        assert run.returncode==0,{"exit":run.returncode,"stdout":run.stdout,"stderr":run.stderr}
        return json.loads(run.stdout)
    async def rpc(method,params=None):
        discovery=json.loads((args.runtime/"discovery.json").read_text())
        token=Path(discovery["token_file"]).read_text().strip()
        async with connect(discovery["url"],additional_headers={"Authorization":"Bearer "+token},max_size=2*1024*1024) as ws:
            await ws.send(json.dumps({"jsonrpc":"2.0","id":str(uuid.uuid4()),"method":method,"params":{"api_version":1,**(params or {})}}))
            reply=json.loads(await asyncio.wait_for(ws.recv(),30))
        assert "result" in reply,reply
        return reply["result"]
    def passed(name,**details):
        report["cases"].append({"name":name,"state":"passed",**details});save(args.output/"report.json",report)
    async def wait_stage(project,job,stage):
        deadline=time.monotonic()+900
        while time.monotonic()<deadline:
            value=await rpc("job_status",{"project_id":project,"job_id":job})
            if value["state"] not in {"queued","running","cancel_requested"}: raise AssertionError(value)
            if value.get("stage")==stage and value.get("processes"):
                return value
            await asyncio.sleep(.25)
        raise TimeoutError(stage)
    async def terminal(project,job):
        deadline=time.monotonic()+900
        while time.monotonic()<deadline:
            value=await rpc("job_status",{"project_id":project,"job_id":job})
            if value["state"] not in {"queued","running","cancel_requested"}: return value
            await asyncio.sleep(.5)
        raise TimeoutError("terminal state")
    foreign=None;held=[];worker_handle=None
    try:
        root=args.projects/("CLI Recovery Будда "+str(uuid.uuid4()))
        project=cli("create_project",{"path":str(root),"name":"CLI recovery Buddha","idempotency_key":str(uuid.uuid4())})["project_id"]
        imported=await asyncio.to_thread(cli,"import_photos",{"project_id":project,"paths":[str(args.photos)],"idempotency_key":str(uuid.uuid4())},True)
        assert imported["state"]=="succeeded"
        passed("cli_project_import",project_id=project,path=str(root))
        report["project_id"]=project;report["project_path"]=str(root)
        request={"project_id":project,"profile":"cpu","fixture":"buddha","idempotency_key":str(uuid.uuid4())}
        accepted=cli("reconstruct",request);first=accepted["job_id"];report["first_job_id"]=first;report["request"]=request
        foreign_dir=args.output/"unrelated";foreign_dir.mkdir()
        foreign=subprocess.Popen([str(args.process_test),"--leaf",str(foreign_dir)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        queued=cli("reconstruct",{"project_id":project,"profile":"cuda","fixture":"buddha","idempotency_key":str(uuid.uuid4())})
        cancelled=cli("cancel_job",{"project_id":project,"job_id":queued["job_id"]})
        assert cancelled["state"]=="cancelled"
        passed("queued_cancellation",job_id=queued["job_id"])
        value=await wait_stage(project,first,"dense/densify")
        held=[HeldProcess(p["pid"],p["creation_filetime"],p["executable"]) for p in value["processes"]]
        cli("cancel_job",{"project_id":project,"job_id":first})
        final=await terminal(project,first)
        assert final["state"]=="cancelled",final
        assert all(p.stopped() for p in held),"Owned process survived cancellation"
        assert foreign.poll() is None,"Unrelated process was stopped"
        passed("active_real_backend_cancel",job_id=first,owned_processes=[p.info for p in held])
        for p in held:p.close()
        held=[]
        retry=cli("retry_job",{"project_id":project,"job_id":first,"resume":True,"idempotency_key":str(uuid.uuid4())})
        second=retry["job_id"];report["interrupted_job_id"]=second
        value=await wait_stage(project,second,"dense/texture")
        held=[HeldProcess(p["pid"],p["creation_filetime"],p["executable"]) for p in value["processes"]]
        discovery=json.loads((args.runtime/"discovery.json").read_text())
        worker_handle=HeldProcess(discovery["pid"],executable=args.worker)
        worker_handle.kill();assert worker_handle.stopped()
        assert all(p.stopped() for p in held),"Worker crash left a backend alive"
        assert foreign.poll() is None,"Worker crash stopped unrelated process"
        passed("real_worker_crash_tree_cleanup",job_id=second,owned_processes=[p.info for p in held],worker=worker_handle.info)
        for p in held:p.close()
        held=[]
        worker_handle.close();worker_handle=None
        checkpoints=sorted((root/"jobs"/second/"checkpoints").glob("dense-004-*"))
        assert checkpoints,"Expected verified mesh checkpoint before interrupted TextureMesh"
        checkpoint=checkpoints[-1]
        victim=checkpoint/"data"/"mesh.ply"
        shutil.copyfile(victim,args.output/"mesh-before-corruption.ply")
        with victim.open("r+b") as stream:
            first_byte=stream.read(1);stream.seek(0);stream.write(bytes([first_byte[0]^1]))
        passed("isolated_checkpoint_corruption_injected",checkpoint=str(checkpoint),file=str(victim))
        out=(args.output/"restarted-worker.stdout.log").open("wb")
        err=(args.output/"restarted-worker.stderr.log").open("wb")
        new_worker=subprocess.Popen([str(args.worker),"--config",str(args.runtime/"config.json")],
            cwd=str(args.worker.parent),stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
        report["restarted_worker_pid"]=new_worker.pid
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            try:
                if (await rpc("get_capabilities"))["api_version"]==1:break
            except Exception:await asyncio.sleep(.2)
        else:raise TimeoutError("Worker restart")
        restored=await rpc("job_status",{"project_id":project,"job_id":second})
        assert restored["state"]=="interrupted",restored
        same=cli("reconstruct",request)
        assert same["job_id"]==first,"Persisted idempotency key created a duplicate after restart"
        passed("interrupted_state_and_persisted_idempotency")
        resumed=cli("retry_job",{"project_id":project,"job_id":second,"resume":True,"idempotency_key":str(uuid.uuid4())})
        third=resumed["job_id"];report["resumed_job_id"]=third
        final=await terminal(project,third)
        assert final["state"]=="succeeded",final
        stages={phase["phase"]:phase["report"]["stages"] for phase in final["reports"]}
        assert all(stage.get("reused") for stage in stages["prepare"])
        dense={stage["stage"]:stage for stage in stages["dense"]}
        assert dense["densify"].get("reused") is True,dense
        assert dense["mesh"].get("reused") is not True and dense["texture"].get("reused") is not True
        events=[];cursor=0
        while True:
            page=await rpc("job_events",{"project_id":project,"job_id":third,"after":cursor,"limit":100})
            events.extend(page["events"])
            if not page["events"]:break
            cursor=page["next_cursor"]
        assert any(e["type"]=="checkpoint.rejected" for e in events)
        artifact=cli("artifact_info",{"project_id":project,"artifact_id":final["artifact_id"]})
        assert artifact["manifest"]["validation"]["status"]=="passed"
        assert artifact["manifest"]["reports"]["dense"]["effective_device"]=="cpu"
        report["artifact_info"]=artifact
        passed("resume_reuses_verified_dense_and_recomputes_corrupt_mesh",job_id=third,artifact_id=final["artifact_id"],events=events)
        assert foreign.poll() is None
        report["state"]="passed"
    except Exception as error:
        report["state"]="failed";report["error"]=repr(error)
        raise
    finally:
        for p in held:p.close()
        if worker_handle:worker_handle.close()
        if foreign and foreign.poll() is None:foreign.terminate();foreign.wait(timeout=10)
        save(args.output/"report.json",report)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("runtime","projects","photos","worker","cli","process-test","output"):parser.add_argument("--"+name,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))

