"""Collect completed local desktop evidence without rerunning GPU or worker work."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def reference(path):
    return {"path": path.resolve().as_posix(), "sha256": sha256(path)}


def main():
    parser = argparse.ArgumentParser()
    for name in ("reload", "integrity", "fresh", "fixture", "failed-integrity", "parsers", "binary", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--evidence", type=Path, action="append", default=[])
    args = parser.parse_args()
    assert not args.output.exists(), "Preserve every previous receipt"
    reload = read(args.reload)
    integrity = read(args.integrity)
    fresh = read(args.fresh)
    fixture = read(args.fixture)
    failed = read(args.failed_integrity)
    parsers = read(args.parsers)
    binary_sha = sha256(args.binary)
    assert all(r["executable_sha256"] == binary_sha for r in (reload, integrity, fresh))
    assert reload["artifact_id"] == "573b605b-1f01-4399-b1a0-d70afd6b50aa"
    assert 1 <= len(reload["cycles"]) <= 3
    assert len(reload["generations"]) == len(reload["cycles"]) + 1
    assert not reload["error"] and reload["state"] in ("passed", "unresolved")
    assert integrity["state"] == fresh["state"] == parsers["state"] == "passed"
    assert failed["state"] == "failed"
    assert integrity["good_hashes_before"] == integrity["good_hashes_after"]
    assert fresh["artifact_hashes_before"] == fresh["artifact_hashes_after"]
    assert fresh["stage_2"]["artifact_hashes_before"] == fresh["stage_2"]["artifact_hashes_after"]

    generations = reload["generations"]
    files_equal = all(g["file_sha256"] == generations[0]["file_sha256"] for g in generations)
    manifests_equal = all(g["manifest_sha256"] == generations[0]["manifest_sha256"] for g in generations)
    assert files_equal and manifests_equal
    assert all(g["integrity"]["state"] == "passed" for g in generations)
    summaries = []
    for cycle in reload["cycles"]:
        assert len(cycle["modes"]) == 7
        modes = []
        for mode in cycle["modes"]:
            assert mode["resources_equal"] and mode["renderer_state_equal"]
            assert sum(mode["max_channel_histogram_0_to_255"]) == mode["pixels"]
            assert sum(mode["changed_pixel_grid_16x16"]) == mode["changed_pixels"]
            assert (mode["state"] == "passed") == (mode["changed_pixels"] == 0)
            modes.append({key: mode[key] for key in (
                "mode", "state", "pixels", "changed_pixels", "maximum_channel_difference",
                "mean_absolute_channel_difference", "rms_channel_difference",
                "difference_bounds_xyxy", "resources_equal", "renderer_state_equal")})
        summaries.append({"reload_cycle": cycle["reload_cycle"], "comparison": "Immediately preceding settled generation", "modes": modes})

    frame_count = 0
    transients = []
    for generation in generations:
        for mode in generation["modes"]:
            frames = mode["frames"]
            frame_count += len(frames)
            assert mode["stable_consecutive_frames"] >= 3
            assert len({f["viewport_rgba_sha256"] for f in frames[-3:]}) == 1
            assert all(f["ready"] and f["gpu_complete"] for f in frames[-3:])
            assert all(f["resource_sync"]["all_spatial_nodes_synchronized"] for f in frames[-3:])
            for delta in mode["transitions_to_settled"]:
                if delta["changed_pixels"]:
                    transients.append({"generation": generation["generation"], "cycle": generation["cycle"], "mode": mode["mode"],
                                       **{key: delta[key] for key in ("frame_index", "ready", "changed_pixels", "maximum_channel_difference")}})

    parser_binaries = {}
    for name, expected in parsers["binaries_sha256"].items():
        if name != "obliqforge.exe":
            path = args.binary.parent / name
            assert sha256(path) == expected
            parser_binaries[name] = reference(path)
    evidence = set(args.evidence + [args.reload, args.integrity, args.fresh, args.fixture, args.failed_integrity, args.parsers])
    for path in (args.reload, args.integrity, args.fresh, args.fixture, args.failed_integrity):
        evidence.update(p for p in path.parent.rglob("*") if p.is_file())
        evidence.update(p for p in path.parent.parent.glob(path.parent.name + ".*") if p.is_file())
    for item in parsers["cases"]:
        path = Path(item["path"])
        assert sha256(path) == item["sha256"]
        evidence.add(path)
    args.output.mkdir(parents=True)
    inventory = args.output / "evidence-inventory.json"
    inventory.write_text(json.dumps({"files": [reference(p) for p in sorted(evidence)]}, indent=2) + "\n", encoding="utf-8")

    report = {
        "schema_version": 1, "state": "completed_with_limitations", "created_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Local programmatic desktop, no OS windows/input; no extra rendering or worker work in this aggregator",
        "binary": reference(args.binary), "parser_binaries_unchanged_since_execution": parser_binaries,
        "receipts": {name: reference(getattr(args, name)) for name in ("reload", "integrity", "fresh", "fixture", "failed_integrity", "parsers")},
        "evidence_inventory": reference(inventory),
        "reload": {
            "state": reload["state"], "strict_equality": reload["strict_equality"], "cause": reload["cause"],
            "artifact_id": reload["artifact_id"], "actual_cycles": len(reload["cycles"]), "maximum_cycles": 3,
            "actual_generations": len(generations), "elapsed_ms": reload["elapsed_ms"], "renderer": reload["renderer"],
            "viewport": generations[0]["modes"][0]["renderer_state"]["viewport"],
            "file_count_per_generation": len(generations[0]["file_sha256"]), "file_hashes_equal": files_equal,
            "manifest_hashes_equal": manifests_equal, "manifest_sha256": generations[0]["manifest_sha256"],
            "resource_bytes_and_renderer_state_equal": True, "stale_callback_count": len(reload["stale_callbacks"]),
            "observed_frame_count": frame_count, "stable_exact_frames_required": 3,
            "transient_frames": transients, "modes_by_cycle": summaries,
            "interpretation": "Buddha residual includes captured-unlit as well as lit and native-wire modes. Triangle-wire exactness does not qualify other modes. No root cause or production renderer correction is established.",
        },
        "integrity_ui": {
            "state": integrity["state"], "elapsed_ms": integrity["elapsed_ms"], "good_artifact_id": integrity["good_artifact_id"],
            "good_files_unchanged": True, "good_verify_job_id": integrity["good_verify_job"]["job_id"],
            "cases": [{"artifact_id": c["artifact_id"], "state": c["state"], "previous_model_cleared": c["previous_model_cleared"],
                       "publication_state_preserved": c["publication_state_preserved"], "open_error": c["open_error"],
                       "verify_job_id": c["verify_job"]["job_id"], "verify_job_state": c["verify_job"]["state"],
                       "integrity_state": c["verify_job"]["result"]["integrity"]["state"],
                       "effective_usability": c["verify_job"]["result"]["integrity"]["effective_usability"]} for c in integrity["cases"]],
        },
        "fresh_export_basic_view": {
            "state": fresh["state"], "artifact_id": fresh["stage_2"]["variant_artifact_id"], "elapsed_ms": fresh["elapsed_ms"],
            "checks": fresh["programmatic_checks"] + fresh["stage_2"]["checks"], "artifact_files_unchanged": True,
            "scope_correction": "Existing material-smoke driver used on fresh Buddha export. Its hardcoded small-analytic-fixture scope label is inaccurate for this invocation. Project/load-race qualification skipped; no fourth controlled 573 cycle.",
        },
        "analytic_harness_smoke": {"state": fixture["state"], "strict_equality": fixture["strict_equality"], "actual_cycles": len(fixture["cycles"]),
                                   "scope": "Separate tiny legacy triangle export, native wire absent. Captured-unlit exact here does not qualify Buddha."},
        "failed_initial_harness": {"state": failed["state"], "error": failed["error"], "elapsed_ms": failed["elapsed_ms"],
                                   "cause": "Test QObject ancestry did not include dynamic ListView visual delegates; fixed only test traversal to QQuickItem childItems, before any Buddha cycle", "binary_sha256": failed["executable_sha256"]},
        "parser_regressions": [{key: item[key] for key in ("state", "case_count", "path", "sha256")} for item in parsers["cases"]],
        "limitations": ["Strict reload equality failed; bounded cause unresolved, no tolerance or region mask added",
                        "Historical 3A 586/max30 and 2.1 129/max1 failures preserved separately; different comparison region",
                        "Actual frontend bytes and observed synchronization inspected; backend shader uniforms and internal GPU buffers not directly read",
                        "Manual OS interaction and other GPU/Windows configurations unverified"],
    }
    output = args.output / "report.json"
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"state": report["state"], "report": reference(output), "evidence_files": len(evidence)}))


if __name__ == "__main__":
    main()
