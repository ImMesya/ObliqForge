"""One bounded 8K analytic-fixture bake through the worker, with memory headroom monitoring."""
import argparse, ctypes, json, shutil, time
from pathlib import Path
from processing_runtime import Run, hashes, ACTIVE

class Memory(ctypes.Structure):
    _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)]+[(n,ctypes.c_uint64) for n in ("total","available","page_total","page_available","virtual_total","virtual_available","extended")]
def available():
    m=Memory();m.length=ctypes.sizeof(m);assert ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m));return m.available

def main(a):
    run=Run(a);run.report["scope"]="Separate bounded 8192x8192 GPU bake on analytic fixture; no Buddha/other-device 8K qualification"
    run.report["not_run"]=["8K Buddha","other devices","manual OS input"]
    source=run.source(a.source_artifact_id);before=hashes(source);assert "fixture" in source["manifest"]
    free=available();disk=shutil.disk_usage(a.output).free
    run.report["preflight"]={"available_ram_bytes":free,"free_disk_bytes":disk,"image_planning_bytes":8192**2*128,
        "minimum_initial_ram_bytes":12*1024**3,"minimum_live_free_ram_bytes":2*1024**3,"wall_limit_seconds":a.timeout}
    if free<12*1024**3 or disk<10*1024**3:
        run.report.update(state="unverified",reason="Bounded-test headroom preflight did not pass");run.save();return
    uv=run.source(a.uv_artifact_id);assert uv["manifest"]["lineage"]["prepared_artifact_id"]==a.source_artifact_id
    params={"resolution":8192,"padding_px":16,"maps":["color","normal","ao"],"device_policy":"gpu_required","allow_cpu_fallback":False,
        "ray_distance_ratio":.01,"cage_extrusion_ratio":.005,"ao_distance_ratio":.05,"samples":8,"seed":17}
    try:
        accepted=run.cli("bake_textures",run.parameters(a.uv_artifact_id,params));record={"accepted":accepted,"parameters":params};run.report["jobs"].append(record)
        started=time.monotonic();minimum=free;cancel_reason=None
        while True:
            status=run.cli("job_status",{"project_id":a.project_id,"job_id":accepted["job_id"]});record["status"]=status
            minimum=min(minimum,available());run.report["minimum_sampled_available_ram_bytes"]=minimum;run.save()
            if status["state"] not in ACTIVE:break
            if time.monotonic()-started>a.timeout or minimum<2*1024**3:
                cancel_reason="wall bound" if time.monotonic()-started>a.timeout else "memory headroom bound"
                run.cli("cancel_job",{"project_id":a.project_id,"job_id":accepted["job_id"]});break
            time.sleep(2)
        if cancel_reason:
            deadline=time.monotonic()+60
            while status["state"] in ACTIVE and time.monotonic()<deadline:
                status=run.cli("job_status",{"project_id":a.project_id,"job_id":accepted["job_id"]});time.sleep(.5)
            record["status"]=status;assert status["state"] not in ACTIVE
            run.report.update(state="unverified",reason=cancel_reason)
        else:
            assert status["state"]=="succeeded",status.get("error")
            artifact=run.source(status["artifact_id"]);record["artifact"]=artifact;hashes(artifact)
            bake=artifact["manifest"]["processing"]["bake"]
            assert bake["device"]["effective"]=="CUDA" and all(v["map"]["width"]==8192 and v["map"]["height"]==8192 and not v["reused"] for v in bake["maps"].values())
            log=Path(status["reports"][0]["report"]["stages"][0]["log"]).read_text(errors="replace")
            assert "(CUDA)" in log and log.count("OBLIQFORGE_BAKE_COMPLETE")==4
            run.report["state"]="passed";run.passed("real-8192-four-maps",artifact_id=status["artifact_id"],device=bake["device"])
        run.report["wall_seconds"]=time.monotonic()-started
    except Exception as error:
        run.report.update(state="failed",error=repr(error));raise
    finally:
        run.report["source_unchanged"]=hashes(source)==before;run.save();print(a.output/"report.json",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("runtime","cli","output"):p.add_argument("--"+name,type=Path,required=True)
    for name in ("project-id","source-artifact-id","uv-artifact-id"):p.add_argument("--"+name,required=True)
    p.add_argument("--timeout",type=int,default=600);main(p.parse_args())
