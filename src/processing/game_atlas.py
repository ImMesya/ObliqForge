"""Bounded atlas search on a frozen, triangulated game mesh."""
import time

import numpy as np

from diagnostics import adjacency, island_labels, signature, uv_metrics
from geometry import arrays, require, uv_check


def split_conflicts(obj, labels, coords):
    """Isolate the smaller face of each positive-area intersection within a chart."""
    # Sweep along the first axis inside each chart, then test the six separating
    # axes. Touching edges and shared vertices have no positive intersection.
    low, high = coords.min(axis=1), coords.max(axis=1)
    order = np.lexsort((low[:, 0], labels))
    groups = labels[order]
    stops = np.searchsorted(groups, groups, side='right')
    edges = np.roll(coords, -1, axis=1) - coords

    def cross(a, b):
        return a[..., 0]*b[..., 1] - a[..., 1]*b[..., 0]

    det = cross(edges[:, 0], -edges[:, 2])
    winding = np.sign(det)
    small = np.zeros(len(labels), bool)
    pairs = 0
    for start in range(0, len(labels), 512):
        left, right = [], []
        for i in range(start, min(start + 512, len(labels))):
            face = order[i]
            subset = order[i+1:stops[i]]
            if not len(subset):
                continue
            subset = subset[:np.searchsorted(low[subset, 0], high[face, 0])]
            subset = subset[(low[subset, 1] < high[face, 1]) & (high[subset, 1] > low[face, 1])]
            if len(subset):
                pairs += len(subset)
                require(pairs <= 2000000, 'UV_CHART_LIMIT')
                left.append(np.full(len(subset), face))
                right.append(subset)
        if not left:
            continue
        a, b = np.concatenate(left), np.concatenate(right)
        for _ in range(2):
            for corner in range(3):
                if not len(a):
                    break
                d = cross(edges[a, corner, None], coords[b] - coords[a, corner, None])
                keep = (d * winding[a, None]).max(axis=1) > 1e-10 * np.abs(det[a])
                a, b = a[keep], b[keep]
            a, b = b, a
        small[np.where(np.abs(det[a]) < np.abs(det[b]), a, b)] = True
    if not small.any():
        return labels
    graph = adjacency(obj)
    a, b = graph['face_a'], graph['face_b']
    connect = (labels[a] == labels[b]) & ~small[a] & ~small[b]
    return connected_charts(len(labels), a[connect], b[connect])


def connected_charts(count, start, end):
    parent = list(range(count))

    def find(v):
        while v != parent[v]:
            parent[v] = parent[parent[v]]
            v = parent[v]
        return v

    for a, b in zip(start, end):
        parent[find(a)] = find(b)
    return np.unique([find(i) for i in range(count)], return_inverse=True)[1]


def chart_labels(obj, triangles, xyz):
    """Cluster neighbouring faces onto six local projections, avoiding grazing angles."""
    points = xyz[triangles].astype(float)
    cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    area = np.linalg.norm(cross, axis=1)
    normals = cross / area[:, None]
    scores = np.column_stack((normals, -normals))
    choice = scores.argmax(axis=1)
    graph = adjacency(obj)
    start = np.r_[graph['face_a'], graph['face_b']]
    end = np.r_[graph['face_b'], graph['face_a']]
    edge = xyz[graph['vertex_pairs']]
    length = np.linalg.norm(edge[:, 0] - edge[:, 1], axis=1)
    affinity = np.maximum(0, np.sum(normals[start] * normals[end], axis=1))
    influence = affinity * np.tile(length, 2)
    influence /= np.maximum(np.bincount(start, influence, minlength=len(area))[start], 1e-30)
    for _ in range(4):
        votes = np.zeros_like(scores)
        np.add.at(votes, (start, choice[end]), influence)
        choice = np.where(scores >= .51, scores + .36 * votes, -1).argmax(axis=1)
    # Only a shared physical edge can connect two triangles.
    a, b = graph['face_a'], graph['face_b']
    connect = choice[a] == choice[b]
    labels = connected_charts(len(triangles), a[connect], b[connect])
    # Align each island to its own area-weighted normal if every face still
    # projects in the same direction with bounded distortion.
    directions = np.column_stack([np.bincount(labels, cross[:, i]) for i in range(3)])
    directions /= np.maximum(np.linalg.norm(directions, axis=1, keepdims=True), 1e-30)
    dots = np.sum(normals * directions[labels], axis=1)
    minimum = np.ones(len(directions))
    np.minimum.at(minimum, labels, dots)
    axes = np.vstack((np.eye(3), -np.eye(3)))
    direction = np.where(minimum[labels, None] >= .51, directions[labels], axes[choice])
    u = np.cross(direction, np.eye(3)[np.abs(direction).argmin(axis=1)])
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    basis = np.stack((u, np.cross(direction, u)), axis=2)
    return labels, (points - xyz.mean(axis=0)) @ basis


def bounds(coords, labels, count):
    lo = np.full((count, 2), np.inf)
    hi = -lo
    np.minimum.at(lo, labels, coords)
    np.maximum.at(hi, labels, coords)
    return lo, hi - lo


def pack_rectangles(sizes, resolution, padding):
    """First-fit decreasing height shelves with exact per-side pixel allowance."""
    border = padding + .125
    order = np.argsort(-sizes[:, 1], kind='stable')
    lower, upper = 0., resolution / max(sizes.max(), 1e-30)
    best = None
    for _ in range(15):
        scale = (lower + upper) * .5
        extents = sizes * scale + 2 * border
        shelves = []
        height = 0.
        origins = np.empty_like(sizes)
        for i in order:
            width, tall = extents[i]
            if width > resolution:
                break
            for shelf in shelves:
                if shelf[0] + width <= resolution:
                    break
            else:
                if height + tall > resolution:
                    break
                shelf = [0., height]
                shelves.append(shelf)
                height += tall
            origins[i] = shelf
            shelf[0] += width
        else:
            best = scale, origins + border
            lower = scale
            continue
        upper = scale
    require(best is not None, 'UV_ISLAND_PADDING')
    return best


def fill_gaps(sizes, resolution, padding, lower):
    """Try to place long edges across several shelf heights in fragmented atlases."""
    margin = padding + .125
    # Upper bound includes the padding area for every individual rectangle.
    long = sizes.max(axis=1)
    short = sizes.min(axis=1)
    area = float(long @ short)
    linear = float((long + short).sum()) * (2 * margin)
    room = resolution**2 - len(sizes) * (2 * margin)**2
    if room <= 0 or area <= 0:
        return None
    upper = 2 * room / (linear + np.sqrt(linear**2 + 4 * area * room))
    ordered = [(int(i), float(long[i]), float(short[i])) for i in np.argsort(-long, kind='stable')]
    best = None
    for _ in range(7):
        if upper < lower * 1.003:
            break
        scale = float((lower + upper) * .5)
        free = [(0., 0., resolution, resolution)]
        origin = np.empty_like(sizes)
        turn = np.zeros(len(sizes), bool)
        for index, wide, thin in ordered:
            w, h = wide * scale + 2 * margin, thin * scale + 2 * margin
            fit = None
            for j, (_, _, x, y) in enumerate(free):
                if x >= w and y >= h:
                    rotated = False
                elif y >= w and x >= h:
                    rotated = True
                else:
                    continue
                if fit is None or x*y < fit[0]:
                    fit = x*y, j, rotated
            if fit is None:
                break
            _, j, rotated = fit
            x, y, width, height = free.pop(j)
            if rotated:
                w, h = h, w
            turn[index] = rotated != (sizes[index, 0] < sizes[index, 1])
            origin[index] = x + margin, y + margin
            dx, dy = width - w, height - h
            # Leave the larger of the two possible strips uncut.
            full_right = dx * height > dy * width
            if dx > 2 * margin:
                free.append((x+w, y, dx, height if full_right else h))
            if dy > 2 * margin:
                free.append((x, y+h, w if full_right else width, dy))
        else:
            best = scale, origin, turn
            lower = scale
            continue
        upper = scale
    return best


def repack(coords, labels, xyz, tri, resolution, padding):
    count = int(labels.max()) + 1
    require(count <= 10000, 'UV_CHART_LIMIT')
    points = xyz[tri].astype(float)
    areas = np.linalg.norm(np.cross(points[:, 1]-points[:, 0], points[:, 2]-points[:, 0]), axis=1)
    a, b = coords[:, 1]-coords[:, 0], coords[:, 2]-coords[:, 0]
    uv_areas = np.abs(a[:, 0]*b[:, 1]-a[:, 1]*b[:, 0])
    require(np.all(uv_areas > 0), 'UV_ZERO_AREA')
    density = np.sqrt(np.bincount(labels, areas) / np.bincount(labels, uv_areas))
    flat = np.repeat(labels, 3)
    uv = coords.reshape(-1, 2) * density[flat, None]
    # Minimise each island's padded box. Keep rotation orientation positive.
    best = np.full(count, np.inf)
    local = np.empty_like(uv)
    sizes = np.empty((count, 2))
    for angle in np.arange(12) * np.pi / 24:
        c, s = np.cos(angle), np.sin(angle)
        rotated = uv @ np.array([[c, s], [-s, c]])
        lo, dims = bounds(rotated, flat, count)
        score = np.prod(dims, axis=1)
        use = score < best
        best[use] = score[use]
        sizes[use] = dims[use]
        mask = use[flat]
        local[mask] = rotated[mask] - lo[flat[mask]]
    # Long, thin islands can waste nearly an entire shelf if the largest
    # island is upright. Compare both orientations with the same clearance.
    options = []
    for turn in (sizes[:, 0] > sizes[:, 1], sizes[:, 0] < sizes[:, 1]):
        dims = sizes.copy()
        dims[turn] = dims[turn, ::-1]
        try:
            scale, origin = pack_rectangles(dims, resolution, padding)
            options.append((scale, origin, turn))
        except ValueError as error:
            if str(error) != 'UV_ISLAND_PADDING':
                raise
    require(options, 'UV_ISLAND_PADDING')
    scale, origin, turn = max(options, key=lambda entry: entry[0])
    if count <= 6000:
        packed = fill_gaps(sizes, resolution, padding, scale)
        if packed is not None:
            scale, origin, turn = packed
    local[turn[flat]] = np.column_stack((local[:, 1], sizes[flat, 0]-local[:, 0]))[turn[flat]]
    return ((local * scale + origin[flat]) / resolution).astype(np.float32)


def select_layout(obj, resolution, padding, criteria, baseline):
    """Keep the original layout available if the search has no better valid result."""
    mesh = obj.data
    xyz, tri, loops, _ = arrays(obj)
    if len(tri) > 50000 or len(tri) != len(mesh.polygons):
        return baseline
    started = time.monotonic()
    layer = mesh.uv_layers.active.data
    saved = np.empty((len(mesh.loops), 2), np.float32)
    layer.foreach_get('uv', saved.ravel())
    selected, result = saved, baseline
    records = []

    def score(check, detail):
        density = detail['texel_density_area_weighted_quantiles']
        stretch = detail['conformal_stretch_area_weighted_quantiles']['95']
        return (check['raster_coverage_fraction'] ** .5 * density['5'] / max(density['50'], 1e-15)
                / max(1., stretch) ** .25)

    best = score(baseline, baseline['diagnostics'])
    for name in ('smart66-repacked', 'local-projections'):
        record = {'method': name}
        records.append(record)
        try:
            layer.foreach_set('uv', saved.ravel())
            if name == 'smart66-repacked':
                labels, _ = island_labels(obj)
                coords = saved[loops].astype(float)
            else:
                labels, coords = chart_labels(obj, tri, xyz)
            record['initial_charts'] = int(labels.max()) + 1
            labels = split_conflicts(obj, labels, coords)
            candidate = np.empty_like(saved)
            candidate[loops.ravel()] = repack(coords, labels, xyz, tri, resolution, padding)
            layer.foreach_set('uv', candidate.ravel())
            check = uv_check(obj, resolution, padding, criteria)
            details = uv_metrics(obj, resolution)
            rank = score(check, details)
            record.update(coverage=check['raster_coverage_fraction'], score=rank,
                          overlap=check['raster_overlap_pixels'],
                          islands=details['islands'], subtexel=details['triangles_below_one_texel'])
            if (check['raster_coverage_fraction'] <= result['raster_coverage_fraction']
                    or check['raster_overlap_pixels'] > baseline['raster_overlap_pixels']
                    or rank <= best or details['islands'] != int(labels.max()) + 1):
                continue
            after = signature(obj, False)
            for key in ('positions', 'corner_normals', 'triangulation', 'material_assignment'):
                require(after[key] == baseline['attributes_after'][key], 'UV_CHANGED_'+key.upper())
            selected, best = candidate, rank
            result = {**baseline, **check, 'profile': 'game-atlas-v1', 'diagnostics': details,
                      'islands': details['islands'], 'attributes_after': after,
                      'profile_settings': {'chart_method': name, 'packing': 'rotated shelf and free rectangle search',
                                           'packing_guard_px': .125},
                      'island_padding_method': 'Non-overlapping axis-aligned boxes with fixed margin per side'}
        except ValueError as exc:
            if not str(exc).startswith(('UV_ZERO_AREA', 'UV_OVERLAP', 'UV_CHART_LIMIT',
                                        'UV_ISLAND_PADDING', 'UV_BORDER_PADDING', 'UV_OUT_OF_BOUNDS')):
                raise
            record['rejected'] = str(exc)
        finally:
            layer.foreach_set('uv', selected.ravel())
    result['atlas_search'] = {'legacy_coverage': baseline['raster_coverage_fraction'],
                              'candidates': records, 'score': best}
    result['wall_seconds'] += time.monotonic()-started
    return result
