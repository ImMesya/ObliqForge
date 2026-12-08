"""Actual local-worker API checks. No simulated backend qualifies reconstruction."""
from __future__ import annotations
import argparse, asyncio, json, shutil, sqlite3, subprocess, time, uuid
from pathlib import Path
from websockets.asyncio.client import connect

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

async def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    discovery=json.loads((args.runtime/"discovery.json").read_text(encoding="utf-8"))
    token=Path(discovery["token_file"]).read_text().strip()
    report={"state":"running","cases":[],"scope":"real worker API, independent test project"}
    write(args.output/"report.json",report)
    async def rpc(method, params=None, *, expected_error=None):
        async with connect(discovery["url"],additional_headers={"Authorization":"Bearer "+token},max_size=2*1024*1024) as ws:
            await ws.send(json.dumps({"jsonrpc":"2.0","id":str(uuid.uuid4()),"method":method,"params":{"api_version":1,**(params or {})}}))
            response=json.loads(await asyncio.wait_for(ws.recv(),30))
        if expected_error is not None:
            assert "error" in response,response
            if expected_error != "any": assert response["error"]["code"]==expected_error,response
            return response
        assert "result" in response,response
        return response["result"]
    def passed(name, **details):
        report["cases"].append({"name":name,"state":"passed",**details})
        write(args.output/"report.json",report)
    async def terminal(project,job):
        deadline=time.monotonic()+900
        while time.monotonic()<deadline:
            value=await rpc("job_status",{"project_id":project,"job_id":job})
            if value["state"] not in {"queued","running","cancel_requested"}: return value
            await asyncio.sleep(1)
        raise TimeoutError("Job remained active")
    try:
        await rpc("get_capabilities")
        await rpc("does_not_exist",expected_error=-32601)
        await rpc("get_capabilities",{"api_version":2},expected_error=-32001)
        await rpc("get_capabilities",{"extra":True},expected_error=-32602)
        passed("capabilities_version_unknown_method")
        for label,headers,origin in [
            ("wrong_token",{"Authorization":"Bearer "+("0"*64)},None),
            ("browser_origin",{"Authorization":"Bearer "+token},"https://untrusted.invalid")]:
            rejected=False
            try:
                async with connect(discovery["url"],additional_headers=headers,origin=origin) as ws:
                    await ws.send(json.dumps({"jsonrpc":"2.0","id":1,"method":"get_capabilities","params":{"api_version":1}}))
                    await asyncio.wait_for(ws.recv(),3)
            except Exception: rejected=True
            assert rejected,label
            passed(label)
        async with connect(discovery["url"],additional_headers={"Authorization":"Bearer "+token}) as ws:
            await ws.send("{")
            assert json.loads(await ws.recv())["error"]["code"]==-32700
        passed("malformed_json")
        root=args.projects/("API Пробы "+str(uuid.uuid4()))
        key=str(uuid.uuid4())
        request={"path":str(root),"name":"API Пробы","idempotency_key":key}
        results=await asyncio.gather(rpc("create_project",request),rpc("create_project",request))
        assert results[0]["project_id"]==results[1]["project_id"]
        project=results[0]["project_id"]
        report["project_id"]=project;report["project_path"]=str(root)
        await rpc("create_project",{**request,"name":"different"},expected_error=-32009)
        assert (await rpc("open_project",{"path":str(root)}))["project_id"]==project
        passed("two_clients_create_idempotency_open")
        await rpc("create_project",{"path":str(args.projects)+"/../outside-api-test","name":"bad","idempotency_key":str(uuid.uuid4())},expected_error="any")
        await rpc("import_photos",{"project_id":project,"paths":[str(args.projects.parent/"outside.png")],"idempotency_key":str(uuid.uuid4())},expected_error="any")
        passed("traversal_and_roots")
        fixture=args.fixtures/("Исходные фото "+str(uuid.uuid4()))
        for name in ("А","Б","Дубликат"): (fixture/name).mkdir(parents=True)
        originals=sorted(args.photos.glob("*.png"))
        assert len(originals)>=2
        for folder,source in [("А",originals[0]),("Б",originals[1]),("Дубликат",originals[0])]:
            shutil.copyfile(source,fixture/folder/"одинаковое имя.png")
        junction=fixture/"junction"
        command="New-Item -ItemType Junction -Path '"+str(junction).replace("'","''")+"' -Value '"+str(args.projects).replace("'","''")+"' | Out-Null"
        subprocess.run(["pwsh","-NoProfile","-Command",command],check=True,capture_output=True)
        await rpc("import_photos",{"project_id":project,"paths":[str(junction)],"idempotency_key":str(uuid.uuid4())},expected_error="any")
        passed("junction_rejected")
        imported=await rpc("import_photos",{"project_id":project,"paths":[str(fixture/name) for name in ("А","Б","Дубликат")],"idempotency_key":str(uuid.uuid4())})
        queued=await rpc("reconstruct",{"project_id":project,"profile":"cpu","fixture":"custom","idempotency_key":str(uuid.uuid4())})
        cancelled=await rpc("cancel_job",{"project_id":project,"job_id":queued["job_id"]})
        assert cancelled["state"]=="cancelled",cancelled
        passed("queued_cancel")
        result=await terminal(project,imported["job_id"])
        assert result["state"]=="succeeded",result
        assert result["result"]["imported"]==2 and result["result"]["duplicates"]==1,result
        connection=sqlite3.connect((root/"obliqforge.sqlite").as_uri()+"?mode=ro",uri=True)
        photos=[json.loads(row[0]) for row in connection.execute("select data from photos")]
        connection.close()
        assert len(photos)==2 and sum(len(p["sources"]) for p in photos)==3
        passed("unicode_import_same_names_and_exact_duplicates",job_id=imported["job_id"])
        broken=fixture/"broken.png";broken.write_bytes(b"not a PNG")
        invalid=await rpc("import_photos",{"project_id":project,"paths":[str(broken)],"idempotency_key":str(uuid.uuid4())})
        result=await terminal(project,invalid["job_id"])
        assert result["state"]=="failed" and "decod" in result.get("error","").lower(),result
        passed("invalid_image_diagnostic",job_id=invalid["job_id"])
        await rpc("job_events",{"project_id":project,"limit":101},expected_error=-32602)
        await rpc("job_logs",{"project_id":project,"job_id":invalid["job_id"],"offset":-1},expected_error=-32602)
        events=await rpc("job_events",{"project_id":project,"after":0,"limit":2})
        page=await rpc("job_events",{"project_id":project,"after":events["next_cursor"],"limit":2})
        assert events["events"] and page["events"]
        assert page["events"][0]["sequence"]>events["events"][-1]["sequence"]
        passed("event_pagination_and_limits")
        duplicate=subprocess.run([str(args.worker),"--config",str(args.runtime/"config.json")],capture_output=True,timeout=15)
        assert duplicate.returncode!=0
        await rpc("get_capabilities")
        passed("second_worker_rejected",exit_code=duplicate.returncode)
        report["state"]="passed"
    except Exception as error:
        report["state"]="failed";report["error"]=repr(error)
        raise
    finally:
        write(args.output/"report.json",report)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("runtime","projects","fixtures","photos","worker","output"): parser.add_argument("--"+name,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))

