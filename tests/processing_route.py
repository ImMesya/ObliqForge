"""Run a typed Stage 2 route exclusively through the real application CLI/worker."""
import argparse, json, subprocess, time, uuid
from pathlib import Path

def write(path,data):path.write_text(json.dumps(data,indent=2),encoding="utf-8")
def main(a):
    a.output.mkdir(parents=True,exist_ok=False)
    route=json.loads(a.route.read_text(encoding="utf-8-sig"));report={"state":"running","route":route,"steps":[],"started_unix":time.time()}
    results={};last=route["source_artifact_id"]
    def cli(method,params):
        request=a.output/(str(uuid.uuid4())+".json");write(request,params)
        command=[str(a.cli),"--runtime",str(a.runtime),method,"--params-file",str(request),"--json"]
        done=subprocess.run(command,capture_output=True,encoding="utf-8",timeout=60)
        assert done.returncode==0,{"command":command,"stdout":done.stdout,"stderr":done.stderr}
        return json.loads(done.stdout)
    try:
        for step in route["steps"]:
            source=step.get("source",last)
            source=results.get(source,source)
            params={"project_id":route["project_id"],"source_artifact_id":source,"parameters":step["parameters"],"idempotency_key":"route-"+str(uuid.uuid4())}
            started=time.monotonic();accepted=cli(step["operation"],params)
            record={"name":step["name"],"operation":step["operation"],"request":params,"accepted":accepted};report["steps"].append(record);write(a.output/"report.json",report)
            print(json.dumps({"step":step["name"],"job_id":accepted["job_id"]}),flush=True)
            while time.monotonic()-started<14400:
                status=cli("job_status",{"project_id":route["project_id"],"job_id":accepted["job_id"]})
                if status["state"] not in {"queued","running","cancel_requested"}:break
                time.sleep(2)
            record.update(status=status,wall_seconds=time.monotonic()-started);write(a.output/"report.json",report)
            assert status["state"]=="succeeded",{"step":step["name"],"state":status["state"],"error":status.get("error")}
            artifact=cli("artifact_info",{"project_id":route["project_id"],"artifact_id":status["artifact_id"]})
            record["artifact"]=artifact;results[step["name"]]=last=status["artifact_id"]
            print(json.dumps({"step":step["name"],"artifact_id":last,"quality":artifact["manifest"].get("quality_status")}),flush=True)
            write(a.output/"report.json",report)
        report["state"]="passed"
    except Exception as error:
        report.update(state="failed",error=repr(error));raise
    finally:
        report["finished_unix"]=time.time();write(a.output/"report.json",report);print(a.output/"report.json",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("runtime","cli","route","output"):p.add_argument("--"+name,type=Path,required=True)
    main(p.parse_args())
