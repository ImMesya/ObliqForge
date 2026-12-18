"""A bounded second collapse for high-curvature details on game assets."""
import hashlib
import numpy as np


def feature_samples(xyz, faces, seed):
    """Pick source corners with a spread of incident *geometric* normals.

    Area sampling alone can miss spokes, ribs and small fasteners. Give each
    incident face one vote regardless of its area or the mesh's shading flags.
    Rank and evaluation sets are disjoint, with a fixed split for both meshes.
    """
    vectors = np.zeros((len(xyz), 3), np.float64)
    for start in range(0, len(faces), 65536):
        block = faces[start:start + 65536]
        points = xyz[block].astype(np.float64)
        normal = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-30)
        for corner in block.T:
            np.add.at(vectors, corner, normal)
    degree = np.bincount(faces.ravel(), minlength=len(xyz))
    coherence = np.linalg.norm(vectors, axis=1) / np.maximum(degree, 1)
    # Five degrees of normal spread excludes flat triangulated patches.
    eligible = np.flatnonzero((degree >= 2) & (coherence < np.cos(np.deg2rad(5))))
    if not len(eligible):
        return eligible, eligible
    # Limit evaluations to the strongest quarter of the source, selecting all
    # tied corners on regular symmetric parts before deterministic subsampling.
    count = min(len(eligible), max(1, len(xyz) // 4))
    cutoff = np.partition(coherence[eligible], count - 1)[count - 1]
    eligible = eligible[coherence[eligible] <= cutoff]
    rng = np.random.default_rng(seed)
    rng.shuffle(eligible)
    # A mesh can duplicate positions at material/UV splits. Never train on
    # one copy and count its coincident twin as an independent improvement.
    eligible = eligible[:32768]
    first = np.unique(xyz[eligible], axis=0, return_index=True)[1]
    eligible = eligible[np.sort(first)]
    split = len(eligible) // 2
    return eligible[:min(split, 16384)], eligible[split:split + 8192]


def choose_anchors(points, distance, budget, diagonal):
    """Choose spatially distributed, poorly represented source positions."""
    # Restrict the locked set to about 2% of the output vertex count for a
    # closed triangle mesh. Locking whole creases can exhaust the budget.
    limit = min(256, budget // 100)
    ranked = np.argsort(-distance, kind="stable")
    ranked = ranked[distance[ranked] > np.finfo(np.float32).eps * 8]
    if not len(ranked) or not limit:
        return ranked[:0]
    cell_size = diagonal / (2 * np.sqrt(budget))
    cells = np.floor((points[ranked] - points.min(axis=0)) / cell_size).astype(np.int64)
    first = np.unique(cells, axis=0, return_index=True)[1]
    return ranked[np.sort(first)[:limit]]


def _distances(points, tree, diagonal):
    from mathutils import Vector
    return np.array([tree.find_nearest(Vector(p))[3] for p in points], dtype=np.float64) / diagonal


def _error(distance):
    return {"samples": len(distance), "p95": float(np.percentile(distance, 95)),
            "rms": float(np.sqrt(np.mean(distance ** 2))), "maximum": float(distance.max())}


def _global_p95(metrics):
    return max(metrics["surface_error"][side]["p95"] for side in ("high_to_low", "low_to_high"))


def improvement(original, trial, before, after):
    # Use the same units (fractions of the source diagonal) throughout.
    # A gain at the worst anchor must also hold away from all locked vertices.
    return (after["rms"] < before["rms"] and after["p95"] <= before["p95"]
            and after["maximum"] <= before["maximum"]
            and _global_p95(trial) + after["p95"] <= _global_p95(original) + before["p95"])


def refine(source, reduced, baseline, budget, criteria, collapse):
    """Both proposals start from the immutable prepared source. Keep the
    existing result unless independently sampled source details improve."""
    import bpy
    from geometry import active, arrays, bvh, components, copy_object, hash_geometry
    report = {"policy": "feature-anchors-v1", "selected": "baseline",
              "seed": criteria["sampling"]["seed"], "units": "fraction of prepared diagonal",
              "baseline_geometry_sha256": hash_geometry(reduced)}
    xyz, faces, _, _ = arrays(source)
    diagonal = baseline["before"]["diagonal"]
    train, holdout = feature_samples(xyz, faces, report["seed"])
    report.update(ranking_samples=len(train), holdout_samples=len(holdout))
    if min(len(train), len(holdout)) < 128:
        report["reason"] = "insufficient_bent_corners"
        return baseline, report
    tree = bvh(reduced)
    gaps = _distances(xyz[train], tree, diagonal)
    anchors = train[choose_anchors(xyz[train], gaps, budget, diagonal)]
    if not len(anchors):
        report["reason"] = "features_already_represented"
        return baseline, report
    report.update(anchors=anchors.tolist(),
                  holdout_sha256=hashlib.sha256(holdout.astype("<i4").tobytes()).hexdigest(),
                  baseline_detail=_error(_distances(xyz[holdout], tree, diagonal)),
                  baseline_surface=baseline["surface_error"])
    del tree
    candidate = copy_object(source, "game_detail_candidate")
    try:
        try:
            trial = collapse(candidate, anchors.tolist())
        except ValueError as error:
            if str(error) not in ("DECIMATE_DEGENERATE", "UNEXPECTED_FLAP_REMOVAL", "INVALID_FLAP_TOPOLOGY"):
                raise
            report["reason"] = str(error)
            return baseline, report
        report.update(candidate_geometry_sha256=hash_geometry(candidate),
                      candidate_surface=trial["surface_error"], candidate_triangles=trial["actual_triangles"])
        if trial["quality_status"] != "passed" or trial["actual_triangles"] > budget:
            report["reason"] = "candidate_failed_surface_topology_or_budget"
            return baseline, report
        if any(trial["after"][key] > baseline["after"][key] for key in
               ("boundary_edges", "nonmanifold_edges", "inconsistent_oriented_shared_edges")):
            report["reason"] = "candidate_edge_topology_regressed"
            return baseline, report
        # Verify the actual Blender weight convention, including all zero
        # weight anchors. Reject a modifier which moved any locked point.
        positions = set(map(tuple, arrays(candidate)[0]))
        report["retained_anchors"] = sum(tuple(p) in positions for p in xyz[anchors])
        if report["retained_anchors"] != len(anchors):
            report["reason"] = "missing_protected_positions"
            return baseline, report
        report["candidate_detail"] = _error(_distances(xyz[holdout], bvh(candidate), diagonal))
        if not improvement(baseline, trial, report["baseline_detail"], report["candidate_detail"]):
            report["reason"] = "insufficient_holdout_improvement"
            return baseline, report
        if len(components(candidate)[0]) != len(components(reduced)[0]):
            report["reason"] = "component_count_changed"
            return baseline, report
        reduced.data, candidate.data = candidate.data, reduced.data
        report.update(selected="feature_anchors", reason="lower_holdout_error")
        trial["algorithm"] = "Independent Blender COLLAPSE with protected source feature vertices"
        return trial, report
    finally:
        unused = candidate.data
        bpy.data.objects.remove(candidate, do_unlink=True)
        if not unused.users:
            bpy.data.meshes.remove(unused)
        active(reduced)
