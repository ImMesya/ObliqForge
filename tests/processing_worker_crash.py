"""Actual worker crash during its own Blender bake, with exclusive-job and identity checks."""
import argparse, json, sqlite3, subprocess, time
from pathlib import Path
from processing_runtime import Run, hashes, ACTIVE, read
from runtime_recovery import HeldProcess

def main(a):
    run=Run(a);source=run.source(a.source_artifact_id);assert "fixture" in source["manifest"]
    before=hashes(source);run.report["not_run"]=["physical power loss","manual OS input"]
    held=[];owner=None
    def status(job):return run.cli("job_status",{"project_id":a.project_id,"job_id":job})
    def all_other_jobs_idle(allowed=None):
        projects=run.cli("list_projects",{})["projects"]
        for project in projects:
            with sqlite3.connect((Path(project["path"])/"obliqforge.sqlite").as_uri()+"?mode=ro",uri=True) as db:
                active=[json.loads(r[0]) for r in db.execute("select data from jobs") if json.loads(r[0])["state"] in ACTIVE]
            assert all(j["job_id"]==allowed for j in active),"Other active jobs exist; worker must remain running"
        return projects
    try:
        all_other_jobs_idle()
        params={"resolution":2048,"padding_px":16,"maps":["color","normal","ao"],"device_policy":"gpu_required","allow_cpu_fallback":False,
            "ray_distance_ratio":.012,"cage_extrusion_ratio":.006,"ao_distance_ratio":.051,"samples":32,"seed":777}
        accepted=run.cli("bake_textures",run.parameters(a.uv_artifact_id,params));job=accepted["job_id"]
        record={"accepted":accepted,"parameters":params};run.report["jobs"].append(record);run.save()
        project=Path(source["directory"]).parent.parent;deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            current=status(job);assert current["state"] in ACTIVE,current
            workspace=project/"jobs"/job/"workspace.json"
            if workspace.exists():
                checkpoint=Path(read(workspace)["path"])/"output/map-checkpoints/mask.json"
                if checkpoint.exists() and current.get("processes"):
                    held=[HeldProcess(v["pid"],v["creation_filetime"],v["executable"]) for v in current["processes"]]
                    record["completed_mask"]=read(checkpoint);record["owned_processes"]=[v.info for v in held];break
            time.sleep(.1)
        else:raise TimeoutError("No completed map checkpoint during active processing")
        run.report["projects_checked_before_crash"]=all_other_jobs_idle(job)
        discovery=read(a.runtime/"discovery.json");owner=HeldProcess(discovery["pid"],executable=a.worker)
        run.report["worker_process"]=owner.info;run.save()
        owner.kill();assert owner.stopped();assert all(v.stopped() for v in held)
        owner.close();owner=None
        for v in held:v.close()
        held=[]
        with (a.output/"worker.stdout.log").open("wb") as out,(a.output/"worker.stderr.log").open("wb") as err:
            process=subprocess.Popen([str(a.worker),"--config",str(a.config)],stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
        run.report["new_worker_pid"]=process.pid;deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            if process.poll() is not None:raise RuntimeError("Worker restart failed; see preserved stderr")
            if (a.runtime/"discovery.json").exists() and read(a.runtime/"discovery.json")["pid"]==process.pid:break
            time.sleep(.2)
        else:raise TimeoutError("Worker restart did not publish discovery")
        recovered=status(job);record["status"]=recovered
        assert recovered["state"]=="interrupted" and not recovered.get("artifact_id"),recovered
        assert not any(v["job_id"]==job and v["state"]=="ready" for v in run.cli("list_artifacts",{"project_id":a.project_id,"limit":100})["artifacts"])
        run.passed("actual-worker-crash-killed-owned-blender-tree",job_id=job,recovered_state="interrupted")
        retry=run.cli("retry_job",{"project_id":a.project_id,"job_id":job,"resume":True,"idempotency_key":"crash-retry-"+job})
        record2={"accepted":retry};run.report["jobs"].append(record2);run.save();deadline=time.monotonic()+600
        while time.monotonic()<deadline:
            current=status(retry["job_id"]);record2["status"]=current;run.save()
            if current["state"] not in ACTIVE:break
            time.sleep(1)
        assert current["state"]=="succeeded",current
        artifact=run.source(current["artifact_id"]);record2["artifact"]=artifact
        assert "mask" in artifact["manifest"]["processing"]["bake"]["reused_maps"]
        run.passed("crashed-bake-retry-reuses-verified-completed-mask",artifact_id=artifact["artifact_id"])
        run.report["state"]="passed"
    except Exception as error:
        run.report.update(state="failed",error=repr(error));raise
    finally:
        if owner:owner.close()
        for v in held:v.close()
        run.report["source_unchanged"]=hashes(source)==before;run.save();print(a.output/"report.json",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("runtime","cli","worker","config","output"):p.add_argument("--"+name,type=Path,required=True)
    for name in ("project-id","source-artifact-id","uv-artifact-id"):p.add_argument("--"+name,required=True)
    p.add_argument("--timeout",type=int,default=600);main(p.parse_args())
