"""Redistribute a fixed triangle count on already simplified game meshes.

Only the transient low mesh is modified. Pay for every interior edge split
with a link-safe collapse, then run the original bidirectional surface test.
"""

import numpy as np


def length(x):
    return np.linalg.norm(x, axis=-1)


def dot(a, b):
    return (a * b).sum(axis=-1)


def unit(x):
    return x / np.maximum(length(x)[..., None], 1e-30)


def normals(p):
    return np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])


def interior(t):
    edges = np.column_stack((t.ravel(), np.roll(t, -1, axis=1).ravel()))
    key = (edges.min(1).astype(np.int64) << 32) | edges.max(1)
    order = np.argsort(key, kind="stable")
    start = np.r_[0, np.flatnonzero(np.diff(key[order])) + 1, len(key)]
    pairs = start[:-1][np.diff(start) == 2]
    h, k = order[pairs], order[pairs + 1]
    ok = (edges[h] == edges[k, ::-1]).all(1)
    return edges[h[ok]], np.column_stack((h[ok], k[ok]))


def rims(v, t, edges, halves, n, cosine):
    """Walk short, clockwise creases bounding a locally smooth sheet.

    Following the supporting face normal rejects the longitudinal edges
    running down the inside of a bore. An outer boss has opposite winding.
    """
    steep = np.flatnonzero(abs(cosine) < 0.56)
    starts = {}
    for e in steep:
        for i in range(2):
            a, b = edges[e, :: 1 if i == 0 else -1]
            starts.setdefault(a, []).append((b, e, n[halves[e, i] // 3]))
    seen = set()
    for first, choices in starts.items():
        for b, e, axis in choices:
            if first > b:
                continue
            ring, indices = [first], [e]
            while b > first and len(ring) < 9 and b not in ring:
                ring.append(b)
                matches = [(c, j) for c, j, m in starts[b] if c != ring[-2] and m @ axis > 0.88]
                if len(matches) != 1:
                    break
                b, j = matches[0]
                indices.append(j)
            if b != first or len(ring) < 3 or e in seen:
                continue
            p = v[ring]
            center = p.mean(0)
            q = p - center
            cross = np.cross(q, np.roll(q, -1, axis=0))
            normal = -unit(cross.sum(0))
            r = length(q).mean()
            if (
                normal @ axis < 0.89
                or np.max(abs(q @ normal)) > 0.14 * r
                or length(q).min() < 0.48 * r
                or length(q).max() > 1.47 * r
                or np.max(cross @ normal) >= 0
            ):
                continue
            seen.update(indices)
            yield indices, ring, center, normal, r


def bore(tree, center, normal, radius):
    """Fit a circle to wall hits just inside the lip, in source space."""
    from mathutils import Vector

    x = unit(np.cross(normal, np.eye(3)[np.argmin(abs(normal))]))
    y = np.cross(normal, x)
    basis = np.array([x, y])
    angle = np.arange(20) * (np.pi / 10)
    directions = np.column_stack((np.cos(angle), np.sin(angle)))
    origin = Vector(center - normal * (0.32 * radius))
    points = []
    for d in directions @ basis:
        pos, face, _, dist = tree.ray_cast(origin, Vector(d), 1.8 * radius)
        if pos is None or face.dot(Vector(d)) > -0.55 or dist < 0.32 * radius:
            return None
        points.append(dist / radius)
    u = directions * np.array(points)[:, None]
    a = np.column_stack((2 * u, np.ones(len(u))))
    fit = np.linalg.lstsq(a, dot(u, u), rcond=None)[0]
    radii = length(u - fit[:2])
    mean = radii.mean()
    # Reject rectangular vents, irregular notches, blind ends and mixed hits.
    if (
        not 0.63 < mean < 1.23
        or length(fit[:2]) > 0.36
        or radii.std() > 0.076 * mean
        or np.ptp(radii) > 0.28 * mean
    ):
        return None
    return center + radius * (fit[:2] @ basis), radius * mean


def priorities(v, t, edges, halves, n, tree, scale):
    side = n[halves // 3]
    cosine = dot(side[:, 0], side[:, 1])
    a, b = v[edges].transpose(1, 0, 2)
    span = length(b - a)
    mid = (a + b) * 0.5
    # Thin prongs often have very long, under-sampled creases. Probe the
    # midpoint against the real surface rather than splitting by length alone.
    from mathutils import Vector

    target = np.array([tuple(tree.find_nearest(Vector(p))[0]) for p in mid])
    delta = target - mid
    offset = length(delta)
    reach = np.minimum(span * 0.23, scale * 0.45)
    target = mid + delta * np.minimum(1.0, reach / np.maximum(offset, 1e-30))[:, None]
    crease = np.sqrt(np.maximum(0.0, 1.0 - cosine))
    score = np.minimum(offset, reach) * (1.0 + crease) * np.clip(np.sqrt(span / scale), 0.55, 4.0)
    score += np.maximum(0.0, span - 2 * scale) * 0.033 * crease
    curved = np.zeros(len(edges), bool)
    count = 0
    for ids, ring, center, normal, radius in rims(v, t, edges, halves, n, cosine):
        fit = bore(tree, center, normal, radius)
        if fit is None:
            continue
        center, radius = fit
        count += 1
        # Keep the measured axial variation on curved panels. The average
        # sagitta of a half chord is about chord² / (48 * radius).
        for e in ids:
            r = mid[e] - center
            planar = r - normal * (r @ normal)
            expected = radius + span[e] ** 2 / (48 * radius)
            step = expected - length(planar)
            if step < 0.035 * radius or step > 0.42 * span[e]:
                continue
            curved[e] = True
            target[e] = mid[e] + unit(planar) * step
            score[e] = max(score[e], step * 8.0)
    return score, target, curved, count


def admissible(before, after):
    size = length(after)
    return (dot(before, after) > 0.72 * length(before) * size) & (size > 0.075 * length(before))


def exchange(v, t, uv, locked, tree, limit):
    """Batch disjoint donor stars and receiver faces on one material."""
    edges, halves = interior(t)
    if not len(edges):
        return v, t, uv, locked, {}
    raw = normals(v[t])
    n = unit(raw)
    scale = np.sqrt(length(raw).sum() / len(t))
    score, target, curved, count = priorities(v, t, edges, halves, n, tree, scale)
    # Test both child faces before reserving any edge.
    good = np.ones(len(edges), bool)
    for h in halves.T:
        f = h // 3
        a, b, c = v[t[f[:, None], (h[:, None] + np.arange(3)) % 3]].transpose(1, 0, 2)
        for x, y in ((a, target), (target, b)):
            child = np.cross(y - x, c - x)
            good &= admissible(raw[f], child)
            good &= (
                length(child) > 0.004 * np.maximum.reduce((length(y - x), length(c - x), length(c - y))) ** 2
            )
    candidates = np.flatnonzero(good & (score > 0.02 * scale))
    receivers = []
    occupied = np.zeros(len(t), bool)
    for e in candidates[np.argsort(-score[candidates], kind="stable")]:
        i, j = halves[e] // 3
        if occupied[i] or occupied[j]:
            continue
        receivers.append(e)
        occupied[i] = occupied[j] = True
        if len(receivers) >= limit:
            break
    if not receivers:
        return v, t, uv, locked, {}
    # Directed endpoint quadric: how far would an endpoint travel through
    # its incident planes? Preserve boundaries and all non-manifold stars.
    donor = np.zeros((len(v), 3, 3))
    planes = n[:, :, None] * n[:, None, :]
    for col in t.T:
        np.add.at(donor, col, planes)
    movable = np.bincount(edges.ravel(), minlength=len(v)) == np.bincount(t.ravel(), minlength=len(v))
    movable[locked] = False
    movable[edges[curved]] = False
    movable[t[occupied].ravel()] = False
    a, b = np.vstack((edges, edges[:, ::-1])).T
    delta = v[b] - v[a]
    cost = np.sqrt(np.maximum(0.0, np.einsum("ij,ijk,ik->i", delta, donor[a], delta))) + 0.035 * length(delta)
    valid = np.flatnonzero(movable[a] & movable[b] & (cost < scale * 0.18) & (length(delta) < scale * 1.15))
    stars = [[] for _ in v]
    for i, face in enumerate(t):
        for x in face:
            stars[x].append(i)
    donors = []
    taken = ~movable
    for idx in valid[np.argsort(cost[valid], kind="stable")]:
        x, y = a[idx], b[idx]
        if taken[x] or taken[y]:
            continue
        if cost[idx] > score[receivers[len(donors)]] * 0.68:
            break
        star = stars[x]
        hood = set(t[star].ravel())
        hood.discard(x)
        other = set(t[stars[y]].ravel())
        other.discard(y)
        # A manifold interior edge has exactly two opposite vertices.
        # Tetrahedra also share the opposite edge and must be excluded.
        shared = hood & other
        if len(shared) != 2:
            continue
        if any(shared.issubset(t[i]) for i in star) and any(shared.issubset(t[i]) for i in stars[y]):
            continue
        keep = [i for i in star if y not in t[i]]
        if len(keep) != len(star) - 2:
            continue
        faces = t[keep].copy()
        faces[faces == x] = y
        p = v[faces]
        normal = normals(p)
        if not admissible(raw[keep], normal).all():
            continue
        if np.any(length(normal) < 0.009 * length(p - np.roll(p, 1, axis=1)).max(1) ** 2):
            continue
        # A short quadric can hide a long tangential contraction on a
        # nearly folded sheet. Bound the actual displacement of the removed
        # point to its replacement fan, including outside-triangle cases.
        from mathutils import Vector, geometry

        point = Vector(v[x])
        gap = min(
            (point - geometry.closest_point_on_tri(point, Vector(u), Vector(b1), Vector(c))).length
            for u, b1, c in p
        )
        if gap > min(0.042 * scale, 0.42 * score[receivers[len(donors)]]):
            continue
        donors.append((x, y))
        taken[list(hood | {x})] = True
        if len(donors) == len(receivers):
            break
    if not donors:
        return v, t, uv, locked, {}
    use = np.array(receivers[: len(donors)])
    # Reuse donor vertex IDs to preserve all locked vertex references.
    src, dst = np.array(donors).T
    remap = np.arange(len(v))
    remap[src] = dst
    faces = remap[t]
    keep = (faces != np.roll(faces, 1, axis=1)).all(1)
    xyz = v.copy()
    xyz[src] = target[use]
    uv = uv.copy()
    extra, coords = [], []
    for h in halves[use].T:
        i, j, k = h % 3, (h + 1) % 3, (h + 2) % 3
        f = h // 3
        extra.append(np.column_stack((src, faces[f, j], faces[f, k])))
        middle = (uv[f, i] + uv[f, j]) * 0.5
        coords.append(np.stack((middle, uv[f, j], uv[f, k]), axis=1))
        faces[f, j] = src
        uv[f, j] = middle
    result = np.concatenate([faces[keep]] + extra)
    result_uv = np.concatenate([uv[keep]] + coords)
    if len(result) != len(t):
        raise ValueError("ADAPTIVE_TRIANGLE_ACCOUNTING")
    return (
        xyz,
        result,
        result_uv,
        locked,
        dict(
            splits=len(use),
            collapses=len(src),
            round_rims=count,
            rim_splits=int(curved[use].sum()),
            median_benefit=float(np.median(score[use]) / scale),
        ),
    )


def fit_surface(v, t, locked, tree, steps=3, support=None):
    """Damped point-to-plane fitting at interior quadrature points.

    Use the adjacent source patch, never the far side of a thin wall.
    Reject face flips and guard short edges at each step.
    """
    from mathutils import Vector

    weights = np.array([[0.72, 0.14, 0.14], [0.14, 0.72, 0.14], [0.14, 0.14, 0.72], [1 / 3] * 3])
    initial = v.copy()
    limit = 0.041 * np.sqrt(length(normals(v[t])).mean())
    for _ in range(steps):
        p = v[t]
        ref = normals(p)
        shortest = np.full(len(v), np.inf)
        sides = length(p - np.roll(p, 1, axis=1))
        for j in range(3):
            np.minimum.at(shortest, t[:, j], np.minimum(sides[:, j], sides[:, (j + 1) % 3]))
        samples = (weights @ p).reshape(-1, 3)
        hits = np.array([(*q, *n) for q, n, _, _ in (tree.find_nearest(Vector(x)) for x in samples)])
        n = hits[:, 3:]
        gap = dot(hits[:, :3] - samples, n)
        align = dot(n, np.repeat(unit(ref), len(weights), axis=0))
        win = np.clip((align - 0.55) * 3.0, 0.0, 1.0)
        covariance = (n[:, :, None] * n[:, None, :] * win[:, None, None]).reshape(len(t), -1, 9)
        residual = (n * (gap * win)[:, None]).reshape(len(t), -1, 3)
        matrix = np.zeros((len(v), 9))
        rhs = np.zeros_like(v)
        for j in range(3):
            np.add.at(matrix, t[:, j], (weights[:, j] @ covariance))
            np.add.at(rhs, t[:, j], (weights[:, j] @ residual))
        if support is not None:
            # Reverse constraints protect high points missed between probes.
            from mathutils.bvhtree import BVHTree

            low = BVHTree.FromPolygons(v.tolist(), t.tolist(), all_triangles=True)
            hits = np.array([(*q, *n, i) for q, n, i, _ in (low.find_nearest(Vector(x)) for x in support)])
            ids = hits[:, 6].astype(int)
            a, b, c = p[ids].transpose(1, 0, 2)
            nearest = hits[:, :3]
            diff = support - nearest
            gap = length(diff)
            n = unit(diff)
            areas = np.stack(
                [
                    length(np.cross(b - nearest, c - nearest)),
                    length(np.cross(c - nearest, a - nearest)),
                    length(np.cross(a - nearest, b - nearest)),
                ],
                1,
            )
            bary = areas / np.maximum(areas.sum(1)[:, None], 1e-30)
            weight = np.minimum(1.0, gap / (0.025 * shortest[t[ids]].mean(1))) * 0.36
            planes = (n[:, :, None] * n[:, None, :]).reshape(-1, 9)
            for j in range(3):
                w = (bary[:, j] * weight)[:, None]
                np.add.at(matrix, t[ids, j], w * planes)
                np.add.at(rhs, t[ids, j], w * diff)
        matrix = matrix.reshape(-1, 3, 3)
        matrix += (0.05 + 0.02 * np.trace(matrix, axis1=1, axis2=2))[:, None, None] * np.eye(3)
        shift = np.linalg.solve(matrix, rhs[..., None])[..., 0]
        shift *= np.minimum(0.84, 0.1 * shortest / np.maximum(length(shift), 1e-30))[:, None]
        change = v + shift - initial
        shift = initial - v + change * np.minimum(1.0, limit / np.maximum(length(change), 1e-30))[:, None]
        shift[locked] = 0
        for j in range(6):
            bad = ~admissible(ref, normals((v + shift)[t]))
            if not bad.any():
                break
            shift[t[bad]] = 0
        else:
            break
        v = v + shift
    return v


def continuous_shading(mesh):
    """Distinguish an all-smooth surface from a model with explicit normal splits."""
    smooth = np.empty(len(mesh.polygons), bool)
    mesh.polygons.foreach_get("use_smooth", smooth)
    if not smooth.all():
        return False
    sharp = np.empty(len(mesh.edges), bool)
    mesh.edges.foreach_get("use_edge_sharp", sharp)
    return not sharp.any()


def assign_mesh(obj, v, t, uv, continuous):
    """Replace only the disposable target. Normals are baked after this point."""
    import bpy

    mesh = bpy.data.meshes.new("Adaptive game target")
    mesh.from_pydata(v.tolist(), [], t.tolist())
    mesh.update()
    mesh.materials.append(obj.data.materials[0])
    layer = mesh.uv_layers.new(name="ObliqForgeUV")
    layer.data.foreach_set("uv", uv.astype(np.float32).ravel())
    # The collapsed custom normals may have belonged to removed corners.
    # Keep planar regions smooth and split shading at mechanical creases.
    mesh.polygons.foreach_set("use_smooth", np.ones(len(t), bool))
    mesh.set_sharp_from_angle(angle=float(np.deg2rad(180 if continuous else 55)))
    mesh.update()
    old = obj.data
    obj.data = mesh
    if not old.users:
        bpy.data.meshes.remove(old)


def redistribute(source, reduced, result, criteria, protected):
    """One fixed-cost proposal with a reversible swap and independent validation."""
    import bpy
    from geometry import active, arrays, bvh, compare, components, copy_object, hash_geometry, stats
    from game_details import feature_samples, _distances, _error
    from game_slivers import tangent_risk

    report = dict(
        policy="adaptive-surface-v1",
        selected=False,
        baseline_sha256=hash_geometry(reduced),
        units="fraction of prepared diagonal",
    )
    result["redistribution"] = report
    if result["quality_status"] != "passed" or result["actual_triangles"] > result["requested_triangles"]:
        report["reason"] = "baseline_outside_limits"
        return
    v, t, loops, mat = arrays(reduced)
    if len(reduced.data.materials) != 1 or mat.any() or reduced.data.uv_layers.active is None:
        report["reason"] = "requires_single_material_with_uv"
        return
    uv = np.empty((len(reduced.data.loops), 2), np.float32)
    reduced.data.uv_layers.active.data.foreach_get("uv", uv.ravel())
    hv, ht, _, _ = arrays(source)
    train, holdout = feature_samples(hv, ht, criteria["sampling"]["seed"])
    if len(holdout) < 128:
        report["reason"] = "insufficient_detail_samples"
        return
    # Protect the source anchors and the entire star of any open/invalid edge.
    locked = np.zeros(len(v), bool)
    e, _ = interior(t)
    boundary = np.bincount(e.ravel(), minlength=len(v)) != np.bincount(t.ravel(), minlength=len(v))
    locked[t[boundary[t].any(1)]] = True
    detail = result.get("detail_preservation", {})
    ids = detail.get("anchors", []) if detail.get("selected") == "feature_anchors" else protected
    if ids:
        fixed = set(map(tuple, hv[ids]))
        locked |= np.array([tuple(x) in fixed for x in v])
    tree = bvh(source)
    v, t, uv, locked, transfer = exchange(
        v.astype(float), t, uv[loops], locked, tree, max(1, int(0.065 * len(v)))
    )
    if not transfer:
        report["reason"] = "no_safe_exchanges"
        return
    report.update(transfer)
    v = fit_surface(v, t, locked, tree, support=hv[train])
    del tree
    trial = copy_object(reduced, "adaptive_trial")
    try:
        continuous = continuous_shading(source.data)
        assign_mesh(trial, v, t, uv, continuous)
        a, b = result["after"], stats(trial)
        report["candidate_sha256"] = hash_geometry(trial)
        if any(
            b[k] != a[k]
            for k in (
                "triangles",
                "vertices",
                "boundary_edges",
                "nonmanifold_edges",
                "inconsistent_oriented_shared_edges",
                "unused_vertices",
                "degenerate_triangles",
            )
        ) or len(components(trial)[0]) != len(components(reduced)[0]):
            report["reason"] = "topology_or_budget_changed"
            return
        diag = result["before"]["diagonal"]
        before = _error(_distances(hv[holdout], bvh(reduced), diag))
        after = _error(_distances(hv[holdout], bvh(trial), diag))
        proof = compare(source, trial, criteria)
        baseline = result["surface_error"]
        report.update(before=before, after=after, baseline_surface=baseline, candidate_surface=proof)
        sides = ("high_to_low", "low_to_high")
        if (
            not proof["passed"]
            or any(proof[s]["p95"] > baseline[s]["p95"] for s in sides)
            or after["rms"] >= before["rms"]
            or after["p95"] > before["p95"]
        ):
            report["reason"] = "no_joint_improvement"
            return
        reduced.data, trial.data = trial.data, reduced.data
        report.update(
            selected=True,
            reason="lower_surface_and_feature_error",
            shading="continuous geometric normals"
            if continuous
            else "geometric normals, 55 degree crease threshold",
        )
        result.update(after=b, surface_error=proof, tangent_risk=tangent_risk(source, reduced))
        result["algorithm"] += " + adaptive edge redistribution and source fitting"
    finally:
        unused = trial.data
        bpy.data.objects.remove(trial, do_unlink=True)
        if not unused.users:
            bpy.data.meshes.remove(unused)
        active(reduced)
