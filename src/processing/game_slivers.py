"""Find a bounded set of source vertices near numerically thin collapse faces."""
import numpy as np

from geometry import arrays, require


def remove_collapsed_flaps(obj):
    """Remove only opposite triangle pairs attached to an intact edge by a loose tip."""
    import bmesh
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        tips = []
        for edge in bm.edges:
            if len(edge.link_faces) != 4:
                continue
            # Two opposite faces make a zero-volume flap. Its tip must not be
            # part of any other geometry. Preserve free-standing two-sided sheets.
            candidates = []
            for face in edge.link_faces:
                if len(face.verts) != 3:
                    continue
                tip = next(v for v in face.verts if v not in edge.verts)
                if len(tip.link_edges) != 2 or len(tip.link_faces) != 2:
                    continue
                if not all(e.is_contiguous for e in tip.link_edges):
                    continue
                candidates.append(tip)
            if len(candidates) != 2 or candidates[0] != candidates[1]:
                continue
            tip = candidates[0]
            other = [loop for loop in edge.link_loops if tip not in loop.face.verts]
            if len(other) == 2 and other[0].vert != other[1].vert:
                tips.append(tip)
        if tips:
            count = len(bm.faces)
            bmesh.ops.delete(bm, geom=tips, context="VERTS")
            require(len(bm.faces) == count - 2 * len(tips), "UNEXPECTED_FLAP_REMOVAL")
            bm.to_mesh(mesh)
            mesh.update()
        return len(tips)
    finally:
        bm.free()


def stabilize_game_tangents(obj, uv):
    """Isolate a few unstable smooth triangles before the independent reload and bake."""
    from diagnostics import corner_data, invalid_tangent_corners, signature
    mesh = obj.data
    _, faces, loops, _, normals, _, tangents = corner_data(obj, tangents=True)
    invalid = invalid_tangent_corners(normals, tangents)
    if not invalid.any():
        return
    affected = np.flatnonzero(invalid[loops].any(axis=1))
    # This is only for isolated failures on triangular game meshes. Leave
    # widespread errors and unsupported topology to the existing retry path.
    if len(mesh.polygons) != len(faces) or len(affected) > min(128, max(1, len(faces) // 200)):
        return
    polygons = [int(mesh.loop_triangles[int(i)].polygon_index) for i in affected]
    changed = [i for i in polygons if mesh.polygons[i].use_smooth]
    if not changed:
        return
    for index in changed:
        mesh.polygons[index].use_smooth = False
    mesh.update()
    _, _, _, _, updated, _, frame = corner_data(obj, tangents=True)
    # Local shading must never turn a bad frame into an unchecked approximation.
    # If it cannot resolve every corner, restore the original smooth flags.
    if invalid_tangent_corners(updated, frame).any():
        for index in changed:
            mesh.polygons[index].use_smooth = True
        mesh.update()
        require(signature(obj, False) == uv["attributes_after"], "GAME_SHADING_ROLLBACK_FAILED")
        return
    after = signature(obj, False)
    before = uv["attributes_after"]
    for key in ("positions", "triangulation", "material_assignment", "uv"):
        require(after[key] == before[key], "GAME_SHADING_CHANGED_" + key.upper())
    uv.update(shading_policy="local-flat-invalid-tangents-v1", attributes_after=after,
              tangent_repair={"invalid_corners_before": int(invalid.sum()), "invalid_corners_after": 0,
                              "flat_faces": changed, "prior_corner_normals": before["corner_normals"],
                              "changed_corner_normals": int(np.any(normals != updated, axis=1).sum())})
    uv["invariant_checks"]["corner_normals"] = after["corner_normals"] == uv["attributes_before"]["corner_normals"]


def tangent_risk(source, reduced):
    # For acute angles where 1 - cos(angle) is smaller than float32 precision,
    # native angle-weighted tangents can have zero weight. This is only a hint:
    # the worker requires an actual failed tangent check before retrying.
    xyz, faces, _, _ = arrays(reduced)
    threshold = float(np.sqrt(2 * np.finfo(np.float32).eps))
    candidates = []
    for start in range(0, len(faces), 65536):
        points = xyz[faces[start:start + 65536]].astype(np.float64)
        ab = points[:, 1] - points[:, 0]
        ac = points[:, 2] - points[:, 0]
        lengths = np.sort(np.stack([np.linalg.norm(edge, axis=1)
                                    for edge in (ab, ac, ac - ab)], axis=1), axis=1)
        twice_area = np.linalg.norm(np.cross(ab, ac), axis=1)
        # The smallest angle is between the two longest sides.
        sine = twice_area / (lengths[:, 1] * lengths[:, 2])
        candidates.extend((float(sine[i]), start + int(i)) for i in np.flatnonzero(sine < threshold))
        if len(candidates) > 16:
            return {"status": "too_many_for_local_retry", "sine_threshold": threshold}
    if not candidates:
        return {"status": "no_candidates", "sine_threshold": threshold}

    original = arrays(source)[0]
    indices = set()
    corners = np.unique(faces[[index for _, index in candidates]])
    k = min(4, len(original))
    for position in xyz[corners]:
        distances = np.sum((original - position)**2, axis=1)
        # Pick the first vertex IDs in a tie, including coincident UV seams.
        cutoff = np.partition(distances, k - 1)[k - 1]
        closer = np.flatnonzero(distances < cutoff)
        equal = np.flatnonzero(distances == cutoff)
        indices.update(map(int, closer))
        indices.update(map(int, equal[:k - len(closer)]))
    return {"status": "candidate", "sine_threshold": threshold,
            "minimum_sine": min(candidates)[0], "triangles": len(candidates),
            "source_vertices": sorted(indices)}
