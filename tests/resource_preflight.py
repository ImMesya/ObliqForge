"""Verify actual insufficient-RAM rejection before Blender and low-resolution cache compatibility."""
import argparse, ctypes
from pathlib import Path
from processing_runtime import Run
from processing_8k import available

def main(a):
    run=Run(a);run.report["not_run"]=["8K qualification","manual OS input"]
    parameters={"resolution":8192,"padding_px":16,"maps":["color","normal","ao"],"device_policy":"gpu_required", "allow_cpu_fallback":False,
        "ray_distance_ratio":.01,"cage_extrusion_ratio":.005,"ao_distance_ratio":.05,"samples":8,"seed":17}
    try:
        free=available();run.report["available_ram_before_request"]=free
        assert free<22*1024**3,"This real low-memory test requires less than the declared 8K reserve; no allocation performed"
        rejected=run.job("8k-real-headroom-preflight", "bake_textures",a.uv_artifact_id,parameters,expected="failed")
        report=rejected["status"]["reports"][0]["report"]
        assert report["error_code"]=="RESOURCE_MEMORY" and not report["stages"]
        run.passed("8k-denied-before-backend-without-lowering-resolution",preflight=report["resource_preflight"])
        for size in (2048,4096):
            cached=run.job("existing-"+str(size)+"-cache", "bake_textures",a.uv_artifact_id,{**parameters,"resolution":size,"samples":32})
            assert cached["status"]["result"]["cache_hit"] is True
            assert not cached["status"]["reports"][0]["report"]["stages"]
            run.passed("qualified-"+str(size)+"-cache-remains-usable",artifact_id=cached["status"]["artifact_id"])
        run.report["state"]="passed"
    except Exception as error:
        run.report.update(state="failed",error=repr(error));raise
    finally:run.save();print(a.output/"report.json",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("runtime","cli","output"):p.add_argument("--"+name,type=Path,required=True)
    for name in ("project-id","source-artifact-id","uv-artifact-id"):p.add_argument("--"+name,required=True)
    p.add_argument("--timeout",type=int,default=120);main(p.parse_args())
