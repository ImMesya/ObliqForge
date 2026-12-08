"""Real Stage 2 CLI/worker qualification on an explicitly supplied analytic fixture.

No worker restart, direct Blender launch, source mutation or GPU use occurs here.
Cancellation/retry/corruption testing is separate and requires its own coordinated run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid


ACTIVE = {"queued", "running", "cancel_requested"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def hashes(artifact):
    directory = Path(artifact["directory"]).resolve(strict=True)
    result = {"manifest.json": sha(artifact["manifest_path"])}
    assert result["manifest.json"] == artifact["manifest_sha256"]
    for relative, expected in artifact["manifest"]["files"].items():
        path = (directory / relative).resolve(strict=True)
        assert path.is_relative_to(directory)
        result[relative] = sha(path)
        assert result[relative] == expected, relative
    return result


class Run:
    def __init__(self, args):
        self.args = args
        args.output.mkdir(parents=True, exist_ok=False)
        self.calls = 0
        self.report = {"schema_version": 1, "state": "running", "started_unix": time.time(),
                       "scope": "real application CLI/worker, supplied analytic fixture; not photogrammetry",
                       "project_id": args.project_id, "source_artifact_id": args.source_artifact_id,
                       "cli": str(args.cli.resolve()), "cli_sha256": sha(args.cli),
                       "runtime": str(args.runtime.resolve()), "cases": [], "jobs": [],
                       "not_run": ["GPU bake", "worker crash", "cancellation/retry", "corrupt-cache", "manual OS input"]}
        self.save()

    def save(self):
        write(self.args.output / "report.json", self.report)

    def cli(self, method, parameters, error=False):
        self.calls += 1
        stem = f"{self.calls:05d}-{method}"
        request = self.args.output / (stem + "-request.json")
        write(request, parameters)
        command = [str(self.args.cli.resolve()), "--runtime", str(self.args.runtime.resolve()),
                   method, "--params-file", str(request.resolve()), "--json"]
        done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=90,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        (self.args.output / (stem + ".stdout.json")).write_text(done.stdout, encoding="utf-8")
        (self.args.output / (stem + ".stderr.log")).write_text(done.stderr, encoding="utf-8")
        assert done.returncode == (1 if error else 0), {"command": command, "returncode": done.returncode, "stdout": done.stdout, "stderr": done.stderr}
        result = json.loads(done.stdout)
        if error:
            assert "error" in result, result
        return result

    def passed(self, name, **details):
        self.report["cases"].append({"name": name, "state": "passed", **details})
        self.save()
        print(json.dumps({"case": name, "state": "passed"}), flush=True)

    def source(self, artifact_id):
        return self.cli("artifact_info", {"project_id": self.args.project_id, "artifact_id": artifact_id})

    def parameters(self, source, values):
        return {"project_id": self.args.project_id, "source_artifact_id": source,
                "idempotency_key": "processing-runtime-" + str(uuid.uuid4()), "parameters": values}

    def job(self, name, operation, source, values, *, expected="succeeded", idempotency=False):
        request = self.parameters(source, values)
        accepted = self.cli(operation, request)
        record = {"name": name, "operation": operation, "request": request, "accepted": accepted}
        self.report["jobs"].append(record)
        self.save()
        print(json.dumps({"job": name, "job_id": accepted["job_id"]}), flush=True)
        if idempotency:
            repeated = self.cli(operation, request)
            assert accepted == repeated, (accepted, repeated)
            self.passed("durable_same_key_returns_same_job", job_id=accepted["job_id"])
        start = time.monotonic()
        while True:
            status = self.cli("job_status", {"project_id": self.args.project_id, "job_id": accepted["job_id"]})
            record["status"] = status
            record["wall_seconds"] = time.monotonic() - start
            self.save()
            if status["state"] not in ACTIVE:
                break
            if time.monotonic() - start > self.args.timeout:
                raise TimeoutError("Job remains owned by worker; no cancellation requested: " + accepted["job_id"])
            time.sleep(2)
        assert status["state"] == expected, {"name": name, "state": status["state"], "error": status.get("error")}
        if expected != "succeeded":
            assert not status.get("artifact_id"), "Failed job published an artifact reference"
            return record
        artifact = self.source(status["artifact_id"])
        record["artifact"] = artifact
        processing_reports = [r["report"] for r in status.get("reports", []) if r["phase"] == "processing"]
        assert processing_reports, "Missing persisted processing report"
        for report in processing_reports:
            assert report.get("state") == "completed"
            for stage in report.get("stages", []):
                assert stage.get("tool") == "blender", stage
                assert stage["stage"] in {operation, "validate_export"}, stage
        self.save()
        return record


def main(args):
    run = Run(args)
    source = None
    try:
        source = run.source(args.source_artifact_id)
        assert source["manifest"]["kind"] == "prepared_mesh"
        assert "fixture" in source["manifest"], "This harness requires a labelled analytic fixture"
        before = hashes(source)
        run.report["source_hashes_before"] = before
        run.report["source_triangles"] = source["manifest"]["processing"]["statistics"]["triangles"]
        run.save()

        invalid = [
            ("unknown-key", "optimize_mesh", {"triangle_budget": 2000, "script": "forbidden.py"}),
            ("zero-budget", "optimize_mesh", {"triangle_budget": 0}),
            ("boolean-budget", "optimize_mesh", {"triangle_budget": True}),
            ("unsupported-resolution", "unwrap_uv", {"resolution": 1024, "padding_px": 16}),
            ("zero-plane", "prepare_mesh", {"recipe": {"planes": [{"normal": [0, 0, 0], "offset": 0, "keep": "positive"}]}}),
            ("unknown-scale-not-accepted", "export_asset", {"format": "both", "allow_unknown_scale": False}),
            ("unknown-device", "bake_textures", {"device_policy": "silent_fallback"}),
            ("duplicate-map", "bake_textures", {"maps": ["color", "color"]}),
        ]
        for name, operation, values in invalid:
            rejected = run.cli(operation, run.parameters(args.source_artifact_id, values), error=True)
            assert rejected["error"]["code"] == -32602, rejected
            run.passed("native-parameter-" + name, error=rejected["error"])

        optimized = run.job("optimize-2000", "optimize_mesh", args.source_artifact_id, {"triangle_budget": 2000}, idempotency=True)
        optimized_id = optimized["status"]["artifact_id"]
        run.passed("independent-optimization-through-worker", actual_triangles=optimized["artifact"]["manifest"]["processing"]["statistics"]["triangles"])
        cached = run.job("exact-optimization-cache", "optimize_mesh", args.source_artifact_id, {"triangle_budget": 2000})
        assert cached["status"]["artifact_id"] == optimized_id
        assert cached["status"]["result"]["cache_hit"] is True
        assert all(not entry["report"].get("stages") for entry in cached["status"]["reports"] if entry["phase"] == "processing")
        events = run.cli("job_events", {"project_id": args.project_id, "job_id": cached["status"]["job_id"], "after": 0, "limit": 100})
        types = [event["type"] for event in events["events"]]
        assert "processing.cache_reused" in types and "job.succeeded" in types, types
        run.passed("exact-cache-no-engine-and-terminal-event", job_id=cached["status"]["job_id"], event_types=types)

        unchanged = run.job("no-upsample", "optimize_mesh", args.source_artifact_id, {"triangle_budget": 10000})
        optimization = unchanged["artifact"]["manifest"]["processing"]["optimization"]
        assert optimization["actual_triangles"] == run.report["source_triangles"] and optimization["attempts"] == []
        assert optimization["budget_reachable"] is False
        run.passed("larger-budget-no-subdivision", optimization=optimization)

        uv = run.job("unwrap-2048", "unwrap_uv", optimized_id, {"resolution": 2048, "padding_px": 16})
        uv_id = uv["status"]["artifact_id"]
        bake_parameters = {"resolution": 2048, "padding_px": 16, "maps": ["color", "normal", "ao"],
                           "device_policy": "cpu_only", "allow_cpu_fallback": False,
                           "ray_distance_ratio": .01, "cage_extrusion_ratio": .005,
                           "ao_distance_ratio": .05, "samples": 32, "seed": 17}
        omission = run.job("omission-without-compatible-cache", "bake_textures", uv_id,
                           {**bake_parameters, "maps": ["ao"]}, expected="failed")
        assert "OMITTED_MAP_REQUIRES_VALID_CACHE" in omission["status"].get("error", ""), omission["status"]
        run.passed("omitted-maps-fail-without-compatible-cache", job_id=omission["status"]["job_id"])
        baked = run.job("cpu-bake-all-maps", "bake_textures", uv_id, bake_parameters)
        bake = baked["artifact"]["manifest"]["processing"]["bake"]
        assert bake["device"]["effective"].lower() == "cpu", bake["device"]
        assert all(not record["reused"] for record in bake["maps"].values())
        assert set(bake["maps"]) == {"color", "normal", "ao", "mask"}
        run.passed("actual-cpu-bake", device=bake["device"], map_evidence=bake["maps"])
        exported = run.job("export-both-and-reimport", "export_asset", baked["status"]["artifact_id"],
                           {"format": "both", "allow_unknown_scale": True, "scale": 1, "roughness": .8, "metallic": 0})
        manifest = exported["artifact"]["manifest"]
        assert manifest["processing"]["roundtrip_validation"]["validation"]["status"] == "passed"
        assert manifest["display"]["obj"].startswith("roundtrip/")
        hashes(exported["artifact"])
        run.passed("portable-export-and-independent-reimport", artifact_id=exported["status"]["artifact_id"], directory=exported["artifact"]["directory"], display=manifest["display"])
        run.report["state"] = "passed"
    except Exception as error:
        run.report.update(state="failed", error=repr(error))
        raise
    finally:
        if source:
            try:
                after = hashes(source)
                run.report["source_hashes_after"] = after
                run.report["source_unchanged"] = after == run.report.get("source_hashes_before")
                if not run.report["source_unchanged"]:
                    run.report.update(state="failed", source_integrity_error="Source hashes changed")
            except Exception as integrity_error:
                run.report.update(state="failed", source_integrity_error=repr(integrity_error))
        run.report["finished_unix"] = time.time()
        run.save()
        print(run.args.output / "report.json", flush=True)


def resilience(args):
    """Opt-in destructive checks target only artifacts/jobs created by this run."""
    run = Run(args)
    run.report["mode"] = args.mode
    run.report["not_run"].remove("cancellation/retry" if args.mode == "cancel-retry" else "corrupt-cache")
    source = run.source(args.source_artifact_id)
    assert source["manifest"]["kind"] == "prepared_mesh" and "fixture" in source["manifest"]
    run.report["source_hashes_before"] = hashes(source)
    held = []
    try:
        if args.mode == "cancel-retry":
            from runtime_recovery import HeldProcess
            assert args.uv_artifact_id, "--uv-artifact-id is required"
            uv = run.source(args.uv_artifact_id)
            assert uv["manifest"]["kind"] == "uv_mesh"
            assert uv["manifest"]["lineage"]["prepared_artifact_id"] == args.source_artifact_id
            parameters = {"resolution": 2048, "padding_px": 16, "maps": ["color", "normal", "ao"],
                          "device_policy": "cpu_only", "allow_cpu_fallback": False,
                          "ray_distance_ratio": .012, "cage_extrusion_ratio": .006,
                          "ao_distance_ratio": .051, "samples": 32, "seed": 193}
            request = run.parameters(args.uv_artifact_id, parameters)
            accepted = run.cli("bake_textures", request)
            record = {"name": "owned-active-bake-cancellation", "request": request, "accepted": accepted}
            run.report["jobs"].append(record);run.save()
            project = Path(source["directory"]).parent.parent
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                status = run.cli("job_status", {"project_id": args.project_id, "job_id": accepted["job_id"]})
                assert status["state"] in ACTIVE, "Bake ended before the cancellation checkpoint"
                workspace = project / "jobs" / accepted["job_id"] / "workspace.json"
                if workspace.exists():
                    checkpoint = Path(read(workspace)["path"]) / "output/map-checkpoints/mask.json"
                    if checkpoint.exists() and status.get("processes"):
                        record["completed_mask_checkpoint"] = read(checkpoint)
                        held = [HeldProcess(p["pid"], p["creation_filetime"], p["executable"]) for p in status["processes"]]
                        record["owned_processes_before_cancel"] = [p.info for p in held]
                        break
                time.sleep(.5)
            else:
                raise TimeoutError("No completed mask while owned Blender remained active; job left running")
            record["cancel_response"] = run.cli("cancel_job", {"project_id": args.project_id, "job_id": accepted["job_id"]})
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                status = run.cli("job_status", {"project_id": args.project_id, "job_id": accepted["job_id"]})
                if status["state"] not in ACTIVE:
                    break
                time.sleep(.25)
            assert status["state"] == "cancelled" and not status.get("artifact_id"), status
            assert all(p.stopped(1000) for p in held), "Owned process survived worker cancellation"
            for process in held:
                process.close()
            held.clear()
            artifacts = run.cli("list_artifacts", {"project_id": args.project_id, "limit": 100})["artifacts"]
            assert not any(a["job_id"] == accepted["job_id"] and a["state"] == "ready" for a in artifacts)
            record["status"] = status
            run.passed("real-cpu-bake-owned-tree-cancelled", job_id=accepted["job_id"], no_ready_partial=True)
            retried = run.cli("retry_job", {"project_id": args.project_id, "job_id": accepted["job_id"],
                                            "resume": True, "idempotency_key": "fixture-retry-" + str(uuid.uuid4())})
            retry_record = {"name": "retry-completed-map-checkpoint", "accepted": retried}
            run.report["jobs"].append(retry_record);run.save()
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                status = run.cli("job_status", {"project_id": args.project_id, "job_id": retried["job_id"]})
                retry_record["status"] = status;run.save()
                if status["state"] not in ACTIVE:
                    break
                time.sleep(2)
            assert status["state"] == "succeeded", status
            artifact = run.source(status["artifact_id"]);retry_record["artifact"] = artifact
            reused = artifact["manifest"]["processing"]["bake"]["reused_maps"]
            assert "mask" in reused, reused
            run.passed("retry-reused-completed-map-not-inflight-texels", job_id=retried["job_id"], reused_maps=reused)
        else:
            assert args.mode == "cache-corruption"
            budget = 1300 + uuid.uuid4().int % 700
            created = run.job("dedicated-corruption-target", "optimize_mesh", args.source_artifact_id, {"triangle_budget": budget})
            assert not created["status"]["result"].get("cache_hit"), "Refusing to corrupt a pre-existing cached artifact"
            artifact = created["artifact"]
            assert artifact["manifest"]["job_id"] == created["accepted"]["job_id"], "Refusing artifact not created by this test"
            path = Path(artifact["obj_path"]).resolve(strict=True)
            directory = Path(artifact["directory"]).resolve(strict=True)
            assert path.is_relative_to(directory)
            backup = args.output / "original-dedicated-model.obj"
            backup.write_bytes(path.read_bytes())
            original_hash = sha(path)
            with path.open("ab") as stream:
                stream.write(b"\n# intentional isolated cache-integrity negative test\n")
            run.report["intentional_corruption"] = {"artifact_id": artifact["artifact_id"], "path": str(path),
                                                     "created_by_this_test_job": created["accepted"]["job_id"],
                                                     "original_backup": str(backup), "original_sha256": original_hash,
                                                     "corrupt_sha256": sha(path)}
            run.save()
            rejected = run.cli("artifact_info", {"project_id": args.project_id, "artifact_id": artifact["artifact_id"]}, error=True)
            replacement = run.job("reject-corrupt-cache-and-recompute", "optimize_mesh", args.source_artifact_id, {"triangle_budget": budget})
            assert replacement["status"]["artifact_id"] != artifact["artifact_id"]
            assert replacement["status"]["result"]["cache_hit"] is False
            events = run.cli("job_events", {"project_id": args.project_id, "job_id": replacement["status"]["job_id"], "after": 0, "limit": 100})
            assert any(e["type"] == "processing.cache_rejected" and e["payload"]["artifact_id"] == artifact["artifact_id"] for e in events["events"])
            run.passed("dedicated-corrupt-cache-rejected-and-recomputed", rejection=rejected["error"], replacement_artifact_id=replacement["status"]["artifact_id"])
        run.report["state"] = "passed"
    except Exception as error:
        run.report.update(state="failed", error=repr(error))
        raise
    finally:
        for process in held:
            process.close()
        try:
            run.report["source_hashes_after"] = hashes(source)
            run.report["source_unchanged"] = run.report["source_hashes_before"] == run.report["source_hashes_after"]
            if not run.report["source_unchanged"]:
                run.report.update(state="failed", source_integrity_error="Source hashes changed")
        except Exception as error:
            run.report.update(state="failed", source_integrity_error=repr(error))
        run.report["finished_unix"] = time.time();run.save()
        print(args.output / "report.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("runtime", "cli", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--source-artifact-id", required=True)
    parser.add_argument("--mode", choices=["route", "cancel-retry", "cache-corruption"], default="route")
    parser.add_argument("--uv-artifact-id")
    parser.add_argument("--timeout", type=int, default=7200)
    arguments = parser.parse_args()
    (main if arguments.mode == "route" else resilience)(arguments)
