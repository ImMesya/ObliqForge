"""Switch only a verified, idle project-owned worker; preserve both runtimes."""
import argparse, asyncio, importlib.util, json, sqlite3, subprocess, time
from pathlib import Path
from runtime_recovery import HeldProcess, save
from websockets.asyncio.client import connect

async def rpc(runtime, method, params=None):
    discovery=json.loads((runtime/"discovery.json").read_text(encoding="utf-8-sig"))
    token=Path(discovery["token_file"]).read_text(encoding="utf-8-sig").strip()
    async with connect(discovery["url"],additional_headers={"Authorization":"Bearer "+token}) as ws:
        await ws.send(json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":{"api_version":1,**(params or {})}}))
        reply=json.loads(await asyncio.wait_for(ws.recv(),30))
    assert "result" in reply,reply
    return reply["result"]

async def main(a):
    a.output.mkdir(parents=True,exist_ok=False)
    report={"state":"running","from_runtime":str(a.old_runtime),"to_config":str(a.config)}
    held=None
    try:
        discovery=json.loads((a.old_runtime/"discovery.json").read_text(encoding="utf-8-sig"))
        held=HeldProcess(discovery["pid"],executable=a.expected_executable)
        report["old_process"]=held.info
        projects=(await rpc(a.old_runtime,"list_projects"))["projects"]
        report["projects_checked"]=[]
        for project in projects:
            # Read-only local DB avoids the known timestamp pagination limitation.
            with sqlite3.connect((Path(project["path"])/"obliqforge.sqlite").as_uri()+"?mode=ro",uri=True) as db:
                rows=[json.loads(row[0]) for row in db.execute("select data from jobs")]
            active=[r["job_id"] for r in rows if r["state"] in {"queued","running","cancel_requested"}]
            report["projects_checked"].append({"project_id":project["project_id"],"jobs":len(rows),"active":active})
            assert not active,"Worker has active jobs; leave it running"
        assert (await rpc(a.old_runtime,"list_projects"))["projects"]==projects,"Project set changed"
        # Recheck every state immediately before stopping the held process.
        for project in projects:
            with sqlite3.connect((Path(project["path"])/"obliqforge.sqlite").as_uri()+"?mode=ro",uri=True) as db:
                assert all(json.loads(row[0])["state"] not in {"queued","running","cancel_requested"} for row in db.execute("select data from jobs"))
        held.kill()
        assert held.stopped()
        held.close();held=None
        with (a.output/"worker.stdout.log").open("wb") as out,(a.output/"worker.stderr.log").open("wb") as err:
            process=subprocess.Popen([str(a.worker),"--config",str(a.config)],cwd=a.worker.parent,stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
        report["new_pid"]=process.pid
        runtime=Path(json.loads(a.config.read_text(encoding="utf-8-sig"))["runtime_dir"])
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            try:
                caps=await rpc(runtime,"get_capabilities")
                new=json.loads((runtime/"discovery.json").read_text(encoding="utf-8-sig"))
                if new["pid"]==process.pid: break
            except Exception:
                pass
            await asyncio.sleep(.2)
        else: raise TimeoutError("New worker did not start")
        report.update(state="passed",capabilities=caps)
    except Exception as error:
        report.update(state="failed",error=repr(error))
        raise
    finally:
        if held: held.close()
        save(a.output/"report.json",report)
        print(a.output/"report.json")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("old-runtime","config","expected-executable","worker","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))

