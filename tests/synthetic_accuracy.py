"""Blender evaluator: recovered image cameras + visible surface, one frozen global Sim(3)."""
import importlib.util
import json
import struct
import sys
from pathlib import Path

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def qrotation(q):
    w, x, y, z = q
    assert abs(np.linalg.norm(q) - 1) < 1e-5
    return np.array([[1-2*y*y-2*z*z, 2*x*y-2*w*z, 2*x*z+2*w*y],
                     [2*x*y+2*w*z, 1-2*x*x-2*z*z, 2*y*z-2*w*x],
                     [2*x*z-2*w*y, 2*y*z+2*w*x, 1-2*x*x-2*y*y]])


def cameras(path):
    result = {}
    with path.open("rb") as stream:
        count, = struct.unpack("<Q", stream.read(8))
        assert 0 < count <= 32
        for _ in range(count):
            values = struct.unpack("<I7dI", stream.read(64))
            name = bytearray()
            while True:
                char = stream.read(1)
                assert char and len(name) < 4096
                if char == b"\0":
                    break
                name.extend(char)
            rotation = qrotation(np.array(values[1:5]))
            translation = np.array(values[5:8])
            result[name.decode("utf-8")] = {"rotation": rotation, "center": -rotation.T @ translation}
            observations, = struct.unpack("<Q", stream.read(8))
            stream.seek(observations * 24, 1)
    return result


def align(source, target):
    x, y = source - source.mean(axis=0), target - target.mean(axis=0)
    u, singular, vt = np.linalg.svd(y.T @ x / len(source))
    correction = np.ones(3)
    correction[-1] = 1 if np.linalg.det(u @ vt) > 0 else -1
    rotation = u @ np.diag(correction) @ vt
    scale = float(np.sum(singular * correction) / np.mean(np.sum(x * x, axis=1)))
    assert scale > 0
    translation = target.mean(axis=0) - scale * rotation @ source.mean(axis=0)
    return scale, rotation, translation


def main(fixture, case, master, report_path):
    assert not report_path.exists(), "Preserve earlier accuracy reports"
    fixture_api = module("synthetic_fixture", ROOT / "tests/synthetic_fixture.py")
    report = {"schema_version": 1, "state": "running", "fixture": str(fixture), "case": str(case),
              "master": str(master), "accuracy_scope": "Synthetic rendered photographs, recovered SfM cameras and visible GT surface; independent of known-camera format conversion"}
    try:
        criteria = json.loads((fixture / "criteria.json").read_text())
        manifest = json.loads((fixture / "fixture.json").read_text())
        assert criteria == fixture_api.CRITERIA, "Frozen criteria differ from the versioned experiment"
        assert manifest["state"] == "complete"
        for filename, key in [("criteria.json", "criteria_sha256"), ("cameras.json", "cameras_sha256"),
                              ("ground_truth.npz", "ground_truth_sha256"), ("texture.png", "texture_sha256")]:
            assert fixture_api.sha(fixture / filename) == manifest[key]
        for image in manifest["images"]:
            assert fixture_api.sha(fixture / "images" / image["name"]) == image["sha256"]
        report["criteria"] = criteria
        report["criteria_sha256"] = manifest["criteria_sha256"]
        known = {c["name"]: c for c in json.loads((fixture / "cameras.json").read_text())["cameras"]}
        shared = json.loads((case / "shared/report.json").read_text())
        assert shared["state"] == "completed" and shared["fixture"] == "custom"
        recovered = cameras(case / "shared/sparse" / shared["selected_component"] / "images.bin")
        assert set(recovered) <= set(known)
        names = sorted(recovered)
        source = np.array([recovered[name]["center"] for name in names])
        target = np.array([known[name]["center"] for name in names])
        truth = np.load(fixture / "ground_truth.npz")
        diagonal = float(truth["bbox_diagonal"])
        scale, rotation, translation = align(source, target)
        centers = scale * (source @ rotation.T) + translation
        errors = np.linalg.norm(centers - target, axis=1) / diagonal
        angles = []
        for name in names:
            estimated_rotation = recovered[name]["rotation"] @ rotation.T
            relative = np.array(known[name]["rotation_world_to_camera_cv"]) @ estimated_rotation.T
            angles.append(float(np.rad2deg(np.arccos(np.clip((np.trace(relative) - 1) / 2, -1, 1)))))
        report["alignment"] = {"scale": scale, "rotation": rotation.tolist(), "translation": translation.tolist(),
                               "used_camera_names": names, "removed_outliers": 0}
        report["cameras"] = {"registered": len(names), "total": len(known),
                             "center_rms_normalized": float(np.sqrt(np.mean(errors ** 2))),
                             "rotation_median_degrees": float(np.median(angles)),
                             "rotation_p95_degrees": float(np.percentile(angles, 95))}
        validator = module("check_master", ROOT / "tests/e2e/check_master.py")
        vertices, faces, *_ = validator.parse_obj(master)
        transformed = scale * (vertices @ rotation.T) + translation
        surface = BVHTree.FromPolygons(transformed.tolist(), faces.tolist(), all_triangles=True)
        distances = np.array([surface.find_nearest(Vector(point))[3] for point in truth["visible_samples"]]) / diagonal
        assert np.isfinite(distances).all()
        report["surface"] = {"visible_gt_samples": len(distances), "reconstructed_vertices": len(vertices),
                             "reconstructed_triangles": len(faces), "gt_bbox_diagonal": diagonal,
                             "median_normalized": float(np.median(distances)), "p95_normalized": float(np.percentile(distances, 95)),
                             "maximum_normalized": float(np.max(distances)), "one_sided": True}
        c, s = report["cameras"], report["surface"]
        gates = {"registration": c["registered"] >= criteria["minimum_registered_images"],
                 "camera_center_rms": c["center_rms_normalized"] <= criteria["camera_center_rms_max"],
                 "camera_rotation_median": c["rotation_median_degrees"] <= criteria["camera_rotation_median_degrees_max"],
                 "camera_rotation_p95": c["rotation_p95_degrees"] <= criteria["camera_rotation_p95_degrees_max"],
                 "visible_surface_median": s["median_normalized"] <= criteria["visible_gt_to_reconstructed_triangle_median_max"],
                 "visible_surface_p95": s["p95_normalized"] <= criteria["visible_gt_to_reconstructed_triangle_p95_max"]}
        report["gates"] = gates
        report["state"] = "passed" if all(gates.values()) else "failed"
        report["master_sha256"] = fixture_api.sha(master)
    except Exception as error:
        report["state"] = "failed"
        report["error"] = str(error)
        raise
    finally:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert report["state"] == "passed", "Frozen synthetic accuracy gate failed; see report"


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[sys.argv.index("--") + 1:]))
