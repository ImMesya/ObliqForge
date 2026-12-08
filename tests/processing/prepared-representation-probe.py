"""Read-only prepared-state diagnostics; writes metadata to a fresh directory."""
import argparse
import json
import sys
import time
from pathlib import Path

import bpy


def main(source, output, processing_root):
    source = Path(source).resolve()
    output = Path(output).resolve()
    processing_root = Path(processing_root).resolve()
    sys.path.insert(0, str(processing_root))
    from artifact_io import material_inventory
    from diagnostics import representation, signature
    from geometry import require, sha, stats, write

    require(not output.exists(), "NEW_REPORT_DIRECTORY_REQUIRED")
    require(output != source and source not in output.parents,
            "REPORT_MUST_BE_OUTSIDE_SOURCE")
    state = source / "state.blend"
    manifest_path = source / "manifest.json"
    require(state.is_file() and manifest_path.is_file(), "PREPARED_STATE_REQUIRED")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    require(manifest.get("kind") == "prepared_mesh", "PREPARED_ARTIFACT_REQUIRED")
    before_files = {p.name: sha(p) for p in (state, manifest_path)}
    output.mkdir(parents=True)
    started = time.monotonic()
    # Load a disposable in-memory copy directly: no normalization, transforms,
    # triangulation, unwrap, smoothing, material editing, rendering or saving.
    with bpy.data.libraries.load(str(state), link=False) as (available, selected):
        require("asset" in available.objects, "STATE_OBJECT_MISSING")
        selected.objects = ["asset"]
    obj = selected.objects[0]
    bpy.context.scene.collection.objects.link(obj)
    require(obj.type == "MESH", "PREPARED_MESH_REQUIRED")
    require(all(len(face.vertices) == 3 for face in obj.data.polygons),
            "PREPARED_ALREADY_TRIANGULATED_REQUIRED")
    before = signature(obj, with_tangents=False)
    measured = representation(obj, include_render=True)
    materials = material_inventory(obj)
    statistics = stats(obj)
    after = signature(obj, with_tangents=False)
    after_files = {p.name: sha(p) for p in (state, manifest_path)}
    require(before == after, "READ_ONLY_PROBE_CHANGED_ATTRIBUTES")
    require(before_files == after_files, "READ_ONLY_PROBE_CHANGED_SOURCE_FILES")
    report = {
        "status": "passed",
        "scope": "Prepared artifact metadata only; no rendering or file mutation",
        "source_artifact_id": manifest["artifact_id"],
        "source_directory": str(source),
        "blender_version": bpy.app.version_string,
        "processing_root": str(processing_root),
        "diagnostics_sha256": sha(processing_root / "diagnostics.py"),
        "source_files_sha256_before": before_files,
        "source_files_sha256_after": after_files,
        "signature_before": before,
        "signature_after": after,
        "representations": {"prepared_source": measured},
        "statistics": statistics,
        "materials": materials,
        "limitations": [
            "Render vertex count is an attribute-identity diagnostic, not a new export",
            "This report adds metadata externally and does not rewrite the historical manifest",
        ],
        "wall_seconds": time.monotonic() - started,
    }
    write(output / "prepared-representation.json", report)
    print(str(output / "prepared-representation.json"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--processing-root", required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    main(args.source, args.output, args.processing_root)
