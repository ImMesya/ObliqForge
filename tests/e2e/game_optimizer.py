"""Exercise a running, isolated test worker with real embedded FBX or GLB input.

Use a fresh project under a test write root and a source under a test read root.
Projects, artifacts and logs are retained. No worker is started or stopped.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import uuid


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_redistribution(manifest, profile, required=False):
    geometry = manifest["quality"]["geometry"]
    allocation = geometry.get("redistribution", {})
    if required:
        assert allocation.get("selected"), allocation.get("reason", "no allocation")
    if not allocation:
        return
    assert profile == "game"
    if not allocation["selected"]:
        assert allocation["reason"]
        return
    assert allocation["splits"] == allocation["collapses"] > 0
    assert 0 <= allocation["rim_splits"] <= allocation["splits"]
    assert allocation["candidate_sha256"] != allocation["baseline_sha256"]
    assert allocation["candidate_surface"] == geometry["surface_error"]
    assert allocation["candidate_surface"]["passed"]
    for side in ("high_to_low", "low_to_high"):
        assert allocation["candidate_surface"][side]["p95"] <= allocation["baseline_surface"][side]["p95"]
    before, after = allocation["before"], allocation["after"]
    assert before["samples"] == after["samples"] >= 128
    assert after["rms"] < before["rms"] and after["p95"] <= before["p95"]


def check(args):
    def call(method, params, *, wait=False, reject=False):
        command = [
            str(args.cli),
            "--runtime",
            str(args.runtime),
            method,
            "--json",
            "--timeout",
            "120000",
            "--params",
            json.dumps(params),
        ]
        if wait:
            command.append("--wait")
        process = subprocess.run(
            command, capture_output=True, encoding="utf-8", timeout=3600
        )
        if process.returncode != (1 if reject else 0):
            raise RuntimeError(f"{method}: {process.stderr} {process.stdout[:1000]}")
        return json.loads(process.stdout)

    project = args.project.resolve()
    if project.exists():
        raise FileExistsError("Pass a new test project directory")
    source = args.source.resolve(strict=True)
    original = digest(source)
    caps = call("get_capabilities", {})
    assert caps["optimizer_history"]
    pid = call(
        "create_project",
        {
            "path": str(project),
            "name": project.name,
            "idempotency_key": uuid.uuid4().hex,
        },
    )["project_id"]
    intake = dict(project_id=pid, path=str(source), idempotency_key=uuid.uuid4().hex)
    accepted = call("import_mesh", intake)
    assert call("import_mesh", intake)["job_id"] == accepted["job_id"]
    master = call(
        "job_status", dict(project_id=pid, job_id=accepted["job_id"]), wait=True
    )
    assert master["state"] == "succeeded"
    source_id = master["artifact_id"]
    imported = call("artifact_info", dict(project_id=pid, artifact_id=source_id))
    assert imported["manifest"]["imported_mesh"]["sha256"] == original
    params = dict(
        project_id=pid,
        source_artifact_id=source_id,
        mesh_profile=args.profile,
        bake_device=args.device,
        idempotency_key=uuid.uuid4().hex,
    )
    if args.limit:
        params["triangle_limit"] = args.limit
    if args.size:
        params["texture_size"] = args.size
    for bad in (
        {"triangle_limit": 499},
        {"texture_size": 3072},
        {"bake_device": "auto"},
    ):
        assert "error" in call("optimize_game_asset", {**params, **bad}, reject=True)
    job = call("optimize_game_asset", params, wait=True)
    result = job["result"]
    assert result["actual_triangles"] <= (args.limit or result["source_triangles"])
    assert result["texture_size"] == (
        args.size or {"game": 1024, "balanced": 2048, "quality": 4096}[args.profile]
    )
    assert result["master_artifact_id"] == source_id
    assert (
        result["bake_device_effective"]
        in {
            "gpu_preferred": ("CUDA", "HIP", "CPU"),
            "cpu_only": ("CPU",),
            "gpu_required": ("CUDA", "HIP"),
            "cuda_required": ("CUDA",),
            "hip_required": ("HIP",),
        }[args.device]
    )
    if args.expect_guard:
        assert result["tangent_guard_used"]
    artifacts = call(
        "list_artifacts", dict(project_id=pid, limit=1, include_imports=True)
    )
    assert artifacts["older_imports"][0]["artifact_id"] == source_id
    assert len(artifacts["artifacts"]) == 1
    identity = dict(project_id=pid, artifact_id=result["artifact_id"])
    asset = call("artifact_info", identity)
    manifest = asset["manifest"]
    assert manifest["lineage"]["master_artifact_id"] == source_id
    assert manifest["quality_status"] == result["quality_status"]
    check_redistribution(manifest, args.profile, args.expect_redistribution)
    assert manifest["processing"]["uv"]["tangent_validation"]["invalid_corners"] == 0
    assert manifest["processing"]["statistics"]["triangles"] == result["actual_triangles"]
    assert manifest["processing"]["representations"]["direct_glb"]["triangles"] == result["actual_triangles"]
    assert manifest["display"]["basis"]["corners"] == 3 * result["actual_triangles"]
    assert manifest["display"]["basis"]["invalid_serialized_corners"] == 0
    if "tangent_repair" in manifest["processing"]["uv"]:
        repair = manifest["processing"]["uv"]["tangent_repair"]
        assert repair["invalid_corners_before"] > 0 and repair["invalid_corners_after"] == 0
        assert result["local_flat_faces"] == len(repair["flat_faces"])
    maps = manifest["processing"]["bake"]["maps"]
    for entry in maps.values():
        assert entry["device"]["effective"] == result["bake_device_effective"]
        assert entry["key_data"]["device"] == result["bake_device_effective"]
    transfer = maps["color"]["supplement"]
    assert transfer == maps["ao"]["supplement"]
    orm = maps["ao"]["orm"]
    assert orm["channels"] == {"r": "occlusion", "g": "roughness", "b": "metallic"}
    assert orm["color_space"] == "Non-Color" and orm["material_inputs"]
    assert manifest["display"]["material"]["orm"] == "roundtrip/orm.png"
    assert transfer["original_mask_preserved"]
    assert 0 <= transfer["filled_centers"] <= transfer["missed_centers"]
    assert "supplement" not in maps["mask"] and "supplement" not in maps["normal"]
    if args.expect_sparse:
        assert transfer["filled_centers"] > 0
    assert (
        manifest["processing"]["roundtrip_validation"]["validation"]["status"]
        == "passed"
    )
    assert 0 < result["uv_coverage_fraction"] <= 1
    assert 0 <= result["subtexel_surface_fraction"] <= 1
    folder = Path(asset["directory"])
    files = manifest["files"]
    assert {
        "model.obj",
        "asset.glb",
        "color.png",
        "normal.png",
        "ao.png",
        "orm.png",
    } <= files.keys()
    assert files["orm.png"] == orm["sha256"]
    for name, expected in files.items():
        assert digest(folder / name) == expected, name
    for name in ("color.png", "normal.png", "ao.png", "orm.png"):
        assert files[name] == files["roundtrip/" + name]
    verify = call(
        "verify_artifact", dict(**identity, idempotency_key=uuid.uuid4().hex), wait=True
    )
    assert verify["result"]["integrity"]["effective_usability"]
    repeated = call(
        "optimize_game_asset", dict(params, idempotency_key=uuid.uuid4().hex), wait=True
    )
    assert repeated["job_id"] != job["job_id"]
    assert repeated["result"]["artifact_id"] == result["artifact_id"]
    assert digest(source) == original
    print(
        json.dumps(
            {
                "project": str(project),
                "folder": str(folder),
                "result": result,
                "files_checked": len(files),
                "cache_hit": True,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("cli", "runtime", "project", "source"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument(
        "--profile", choices=["quality", "balanced", "game"], default="game"
    )
    parser.add_argument("--size", type=int, choices=[1024, 2048, 4096])
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--device",
        choices=["cpu_only", "gpu_preferred", "gpu_required", "cuda_required", "hip_required"],
        default="gpu_preferred",
    )
    parser.add_argument("--expect-guard", action="store_true")
    parser.add_argument("--expect-sparse", action="store_true")
    parser.add_argument("--expect-redistribution", action="store_true")
    check(parser.parse_args())
