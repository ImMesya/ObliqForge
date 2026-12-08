"""Real worker GPU, cache invalidation and export-container checks on a labelled fixture."""
import argparse, json, time
from pathlib import Path
from processing_runtime import Run, hashes

def main(a):
    run=Run(a);run.report["not_run"]=["worker crash","manual OS input"]
    source=run.source(a.source_artifact_id)
    assert "fixture" in source["manifest"] and source["kind"]=="prepared_mesh"
    before=hashes(source);run.report["source_hashes_before"]=before
    def aid(record):return record["artifact"]["artifact_id"]
    def data(record):return record["artifact"]["manifest"]["processing"]
    bake_params={"resolution":2048,"padding_px":16,"maps":["color","normal","ao"],
        "device_policy":"gpu_required","allow_cpu_fallback":False,"ray_distance_ratio":.01,
        "cage_extrusion_ratio":.005,"ao_distance_ratio":.05,"samples":32,"seed":17}
    try:
        mesh=run.job("optimize", "optimize_mesh",a.source_artifact_id,{"triangle_budget":2000})
        uv=run.job("uv", "unwrap_uv",aid(mesh),{"resolution":2048,"padding_px":16})
        gpu=run.job("gpu-2048", "bake_textures",aid(uv),bake_params)
        bake=data(gpu)["bake"];assert bake["device"]["effective"]=="CUDA"
        assert all(not record["reused"] for record in bake["maps"].values())
        log=Path(gpu["status"]["reports"][0]["report"]["stages"][0]["log"]).read_text(errors="replace")
        assert "Path tracing on" in log and "(CUDA)" in log and log.count("OBLIQFORGE_BAKE_COMPLETE")>=4
        run.passed("actual-native-gpu-bake",device=bake["device"],native_log=gpu["status"]["reports"][0]["report"]["stages"][0]["log"])
        larger=run.job("resolution-only-4096", "bake_textures",aid(uv),{**bake_params,"resolution":4096})
        assert data(larger)["geometry_sha256"]==data(gpu)["geometry_sha256"]
        assert data(larger)["uv_sha256"]==data(gpu)["uv_sha256"]
        run.passed("map-resolution-reuses-geometry-and-uv",geometry_sha256=data(gpu)["geometry_sha256"],uv_sha256=data(gpu)["uv_sha256"])
        ao=run.job("ao-distance-only", "bake_textures",aid(larger),{**bake_params,"resolution":4096,"maps":["ao"],"ao_distance_ratio":.08})
        reused=set(data(ao)["bake"]["reused_maps"]);assert reused=={"mask","color","normal"},reused
        for kind in ("color","normal"):
            assert data(ao)["bake"]["maps"][kind]["map"]["sha256"]==data(larger)["bake"]["maps"][kind]["map"]["sha256"]
        run.passed("ao-only-keeps-color-and-normal",reused_maps=sorted(reused))
        export={"allow_unknown_scale":True,"scale":1,"roughness":.8,"metallic":0}
        glb=run.job("export-glb", "export_asset",aid(ao),{**export,"format":"glb"})
        obj=run.job("export-obj", "export_asset",aid(ao),{**export,"format":"obj"})
        assert data(glb)["geometry_sha256"]==data(obj)["geometry_sha256"]
        assert (Path(glb["artifact"]["directory"])/"asset.glb").is_file()
        assert not (Path(obj["artifact"]["directory"])/"asset.glb").exists()
        assert obj["artifact"]["manifest"]["display"]["obj"].startswith("roundtrip/")
        run.passed("container-only-no-photogrammetry-or-bake",glb=aid(glb),obj=aid(obj))
        changed=run.job("changed-cleanup", "prepare_mesh",a.source_artifact_id,{"recipe":{"planes":[{"normal":[1,0,0],"offset":-.2,"keep":"positive"}]}})
        mesh2=run.job("new-cleanup-dependent-mesh", "optimize_mesh",aid(changed),{"triangle_budget":2000})
        assert not mesh2["status"]["result"]["cache_hit"] and aid(mesh2)!=aid(mesh)
        assert mesh2["artifact"]["manifest"]["prepared_artifact_id"]==aid(changed)
        hashes(mesh["artifact"]);hashes(gpu["artifact"])
        run.passed("recipe-invalidates-new-branch-preserves-old",new_prepared=aid(changed),old_prepared=a.source_artifact_id)
        run.report["state"]="passed"
    except Exception as error:
        run.report.update(state="failed",error=repr(error));raise
    finally:
        run.report["source_unchanged"]=hashes(source)==before
        run.report["finished_unix"]=time.time();run.save();print(a.output/"report.json",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("runtime","cli","output"):p.add_argument("--"+name,type=Path,required=True)
    for name in ("project-id","source-artifact-id"):p.add_argument("--"+name,required=True)
    p.add_argument("--timeout",type=int,default=7200);main(p.parse_args())
