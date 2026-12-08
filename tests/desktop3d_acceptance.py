"""Owned hidden production UI export or portable FBX LOD display; no OS input."""
import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
from processing_3a_route import available, process_sample, write

def sha(path):
    with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()

def main(args):
    assert 1 <= args.timeout <= 600
    exe=args.exe.resolve(strict=True);assert sha(exe)==args.expected_exe_sha.lower()
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    if args.lods:
        assert not args.allow_cache_reuse,"Cache reuse option belongs only to production export controls"
        assert not any((args.runtime,args.project,args.source))
        manifest=args.lods.resolve(strict=True);metadata=json.loads(manifest.read_text(encoding="utf-8-sig"))
        assert metadata["kind"]=="obliqforge_fbx_lod_set" and metadata["strategy"]=="export_existing_levels"
        command=[str(exe),"--lods",str(manifest),"--lod-acceptance-output",str(output/"capture")]
        mode="portable-fbx-lod"
    else:
        assert all((args.runtime,args.project,args.source))
        command=[str(exe),"--runtime",str(args.runtime.resolve(strict=True)),"--project",str(args.project.resolve(strict=True)),
            "--artifact",args.source,"--acceptance-output",str(output/"capture"),"--acceptance-material-smoke","--acceptance-fbx-profile","fbx-static-interchange-v1"]
        mode="production-profile-plan-export"
        if args.allow_cache_reuse:command.append("--acceptance-fbx-cache-reuse")
    command += ["--capture-timeout",str(args.timeout)]
    report={"schema_version":1,"state":"running","mode":mode,"argv":command,"executable_sha256":sha(exe),"launcher_sha256":sha(Path(__file__)),"allow_cache_reuse":args.allow_cache_reuse,
        "os_input_sent":False,"resource_samples":[],"resource_scope":"Original owned GUI process only; worker and user processes never signalled","per_process_vram":"not measured"}
    process=None;started=time.monotonic();write(output/"report.json",report)
    try:
        startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=subprocess.SW_HIDE
        with (output/"stdout.log").open("wb") as stdout,(output/"stderr.log").open("wb") as stderr:
            process=subprocess.Popen(command,stdout=stdout,stderr=stderr,startupinfo=startup,creationflags=subprocess.CREATE_NO_WINDOW)
            report["pid"]=process.pid;print(json.dumps({"pid":process.pid,"output":str(output),"mode":mode}),flush=True)
            identity=None;low=0
            while process.poll() is None:
                if time.monotonic()-started>args.timeout+30:raise TimeoutError("Owned desktop deadline exceeded")
                sample=process_sample(process.pid)
                if sample:
                    if identity is None:identity=sample["creation_filetime"]
                    assert identity==sample["creation_filetime"]
                    sample.update(elapsed_seconds=time.monotonic()-started,available_ram_bytes=available());report["resource_samples"].append(sample)
                    free=sample["available_ram_bytes"];low=low+1 if free is not None and free<2*1024**3 else 0
                    if low>=2:raise RuntimeError("Available RAM below2GiB twice")
                write(output/"report.json",report)
                try:process.wait(timeout=1)
                except subprocess.TimeoutExpired:pass
            report["exit_code"]=process.returncode
        path=output/"capture/report.json";capture=json.loads(path.read_text(encoding="utf-8-sig"))
        report["capture_receipt"]={"path":str(path),"sha256":sha(path)}
        assert process.returncode==0 and capture["state"]=="passed",capture.get("error")
        assert capture["executable_sha256"]==sha(exe)==args.expected_exe_sha.lower()
        assert not capture["os_windows_shown"]
        if args.lods:
            assert not capture["os_input_sent"] and not capture["job_evidence"]
            expected=[x["actual_triangles"] for x in metadata["levels"]]
            actual=[x["level"]["actual_triangles"] for x in capture["manual_switches"]]
            assert expected==actual and capture["resident_after_release"]==0
            assert capture["initial_lod_evidence"]["bundle_kind"]=="obliqforge_fbx_lod_set"
            assert all(x["camera_equal"] and x["captured_color_binding_verified"] for x in capture["manual_switches"])
            report.update(actual_triangles=actual,backend_jobs_submitted=0,resident_after_release=0)
        else:
            stage=capture["stage_3d_fbx"];assert stage["state"]=="passed" and stage["plan_invalidation_verified"] and stage["plan_survived_queue_and_artifact_refresh"]
            assert stage["job"]["status"]["state"]=="succeeded" and stage["job"]["status"]["type"]=="export_asset"
            cache_hit=stage["job"]["status"]["result"].get("cache_hit",False)
            assert args.allow_cache_reuse or not cache_hit,"UI export requires unused declared fixture parameters"
            assert stage["source_hashes_before"]==stage["source_hashes_after"]
            assert stage["output_hashes_before"]==stage["output_hashes_after"]
            assert stage["output_kind"]=="fbx_asset"
            report.update(backend_jobs_submitted=1,backend_export_executed=not cache_hit,cache_hit=cache_hit,job_id=stage["job"]["status"]["job_id"],artifact_id=stage["output_artifact_id"])
        stderr=(output/"stderr.log").read_text(encoding="utf-8",errors="replace")
        for error in ("ReferenceError:","TypeError:","SyntaxError:","Cannot assign [undefined]","Binding loop detected"):
            assert error not in stderr,error
        report.update(state="passed",capture_elapsed_ms=capture["elapsed_ms"])
    except Exception as error:report.update(state="failed",error=repr(error));raise
    finally:
        if process is not None and process.poll() is None:
            process.terminate();process.wait(timeout=15);report["owned_gui_terminated"]=True
        samples=report["resource_samples"]
        report["resource_summary"]={"samples":len(samples),"maximum_sampled_working_set_bytes":max((s["working_set_bytes"] for s in samples),default=None),
            "maximum_sampled_private_bytes":max((s["private_bytes"] for s in samples),default=None),"kernel_peak_working_set_bytes":max((s["peak_working_set_bytes"] for s in samples),default=None),
            "maximum_observed_cpu_seconds":max((s["cpu_seconds"] for s in samples),default=None)}
        report["elapsed_seconds"]=time.monotonic()-started;report["owned_gui_exited"]=process is not None and process.poll() is not None
        write(output/"report.json",report);print(output/"report.json",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("exe","output"):parser.add_argument("--"+name,type=Path,required=True)
    for name in ("runtime","project","lods"):parser.add_argument("--"+name,type=Path)
    parser.add_argument("--source");parser.add_argument("--expected-exe-sha",required=True);parser.add_argument("--timeout",type=int,default=360)
    parser.add_argument("--allow-cache-reuse",action="store_true",help="Explicit final-binary UI regression; earlier cache-miss receipt remains separate backend evidence")
    main(parser.parse_args())
