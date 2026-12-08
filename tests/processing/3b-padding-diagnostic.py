"""Read-only saved-UV diagnostic; never unwraps, bakes or saves the input scene."""
import argparse, hashlib, json, sys, time
from pathlib import Path

import bpy
import numpy as np


def main(a):
    sys.path.insert(0, str(a.scripts.resolve()))
    from diagnostics import corner_data, island_labels, padding_measure, signature, uv_metrics
    from geometry import uv_check
    sha = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
    started = time.monotonic()
    assert not a.output.exists(); a.output.mkdir(parents=True)
    before_hash = sha(a.source / 'state.blend')
    with bpy.data.libraries.load(str(a.source / 'state.blend'), link=False) as (src, dst):
        assert 'asset' in src.objects; dst.objects = ['asset']
    obj = dst.objects[0]; bpy.context.scene.collection.objects.link(obj)
    assert all(len(p.vertices) == 3 for p in obj.data.polygons)
    before = signature(obj, False)
    criteria = json.loads((a.scripts / 'criteria.json').read_text())
    report = dict(state='running', source=str(a.source.resolve()), scripts=str(a.scripts.resolve()),
        state_blend_sha256=before_hash, criteria_sha256=sha(a.scripts / 'criteria.json'),
        script_sha256=sha(__file__), blender_version=bpy.app.version_string,
        scope='Saved failed UV only, no projection/repacking/bake; exact segment witness plus bounded distance diagnostic')
    report['padding'] = padding_measure(obj, a.resolution, a.padding)
    try:
        report['uv_validation'] = uv_check(obj, a.resolution, a.padding, criteria)
    except ValueError as error:
        report['uv_validation'] = dict(error=str(error), report=getattr(error, 'uv_report', {}))
    report['uv_metrics'] = uv_metrics(obj, a.resolution)
    xyz, tri, loops, material, normals, uv, _ = corner_data(obj)
    labels, graph = island_labels(obj)
    unique, ids = np.unique(uv, axis=0, return_inverse=True); corners = ids[loops]
    pairs = np.stack((corners, corners[:, [1, 2, 0]]), axis=2).reshape(-1, 2); pairs.sort(axis=1)
    keys = np.column_stack((pairs, np.repeat(labels, 3)))
    _, first, counts = np.unique(keys, axis=0, return_index=True, return_counts=True)
    selected = first[counts == 1]
    segments = unique[pairs[selected]].astype(np.float64) * a.resolution
    groups = keys[selected, 2]; face_ids = selected // 3; edge_ids = selected % 3
    geo_edges = np.stack((tri, tri[:, [1, 2, 0]]), axis=2).reshape(-1, 2)[selected]
    radius = float(a.padding * 2); cell = max(radius, 1)
    buckets = {}
    for i, segment in enumerate(segments):
        lower = np.floor(segment.min(axis=0) / cell).astype(int)
        upper = np.floor(segment.max(axis=0) / cell).astype(int)
        for x in range(lower[0], upper[0] + 1):
            for y in range(lower[1], upper[1] + 1):
                buckets.setdefault((x, y), []).append(i)
    if len(segments) <= 8192:
        sample = np.arange(len(segments))
    else:
        lengths = np.linalg.norm(segments[:, 1] - segments[:, 0], axis=1); order = np.argsort(-lengths)
        _, first_group = np.unique(groups[order], return_index=True)
        mandatory = order[np.sort(first_group)][:8192]
        rest = np.setdiff1d(np.arange(len(segments)), mandatory)
        sample = np.r_[mandatory, np.random.default_rng(72841).choice(rest, min(8192-len(mandatory), len(rest)), replace=False)]
    def point_segment(p, start, end):
        direction = end-start
        t = np.clip(((p-start)*direction).sum(axis=1) / np.maximum((direction*direction).sum(axis=1), 1e-30), 0, 1)
        return np.linalg.norm(p-start-t[:, None]*direction, axis=1)
    cross = lambda p, q: p[:, 0]*q[:, 1]-p[:, 1]*q[:, 0]
    witnesses = []; tested = 0; violations = set(); minimum = None
    for i in sample:
        lower = np.floor((segments[i].min(axis=0)-radius)/cell).astype(int)
        upper = np.floor((segments[i].max(axis=0)+radius)/cell).astype(int)
        neighbors = set()
        for x in range(lower[0], upper[0]+1):
            for y in range(lower[1], upper[1]+1): neighbors.update(buckets.get((x, y), ()))
        other = np.array(sorted(j for j in neighbors if groups[j] != groups[i]), np.int32)
        other = other[:max(0, 2000000-tested)]
        if len(other):
            start = np.broadcast_to(segments[i, 0], (len(other), 2)); end = np.broadcast_to(segments[i, 1], (len(other), 2))
            c = segments[other, 0]; d = segments[other, 1]
            distance = np.minimum.reduce((point_segment(start,c,d),point_segment(end,c,d),point_segment(c,start,end),point_segment(d,start,end)))
            ab = end-start; cd = d-c; denominator = cross(ab,cd); safe = np.abs(denominator)>1e-20
            u = np.divide(cross(c-start,cd),denominator,out=np.full(len(other),-1.),where=safe)
            v = np.divide(cross(c-start,ab),denominator,out=np.full(len(other),-1.),where=safe)
            distance[safe&(u>=0)&(u<=1)&(v>=0)&(v<=1)] = 0
            local = np.argsort(distance)[:20]
            witnesses.extend((float(distance[k]),int(i),int(other[k])) for k in local)
            witnesses = sorted(set(witnesses))[:40]
            minimum = float(distance.min()) if minimum is None else min(minimum,float(distance.min()))
            for k in np.flatnonzero(distance < radius-.05): violations.add(tuple(sorted((int(i),int(other[k])))))
        tested += len(other)
        if tested >= 2000000: break
    def describe(i):
        face = int(face_ids[i]); group = int(groups[i]); edge = geo_edges[i]
        return dict(boundary_index=i, face=face, edge_in_face=int(edge_ids[i]), chart=group,
            chart_triangles=int(np.count_nonzero(labels==group)), geometry_vertex_indices=edge.tolist(),
            geometry_segment=xyz[edge].tolist(), pixel_segment=segments[i].tolist(),
            face_geometry_indices=tri[face].tolist(), face_uv_pixels=(uv[loops[face]]*a.resolution).tolist())
    rows = []; seen = set()
    for distance,i,j in sorted(witnesses):
        pair = tuple(sorted((i,j)))
        if pair in seen: continue
        seen.add(pair)
        rows.append(dict(distance_pixels=distance,first=describe(i),second=describe(j),
            common_geometry_vertices=sorted(set(geo_edges[i])&set(geo_edges[j])),
            same_geometry_edge=set(geo_edges[i])==set(geo_edges[j]),
            minimum_endpoint_distance_pixels=float(np.linalg.norm(segments[i][:,None]-segments[j][None,:],axis=2).min())))
    report['boundary_witnesses'] = rows[:20]
    report['witness_search'] = dict(boundary_segments=len(segments), sampled=len(sample), pairs_tested=tested,
        pair_budget_reached=tested>=2000000, minimum_gap_pixels=minimum,
        unique_violating_pairs=len(violations), full_boundary_sample=len(sample)==len(segments))
    after = signature(obj, False)
    assert before == after and sha(a.source/'state.blend') == before_hash
    report.update(state='completed',attributes_before=before,attributes_after=after,input_unchanged=True,wall_seconds=time.monotonic()-started)
    def convert(value):
        if isinstance(value,np.generic): return value.item()
        raise TypeError(type(value).__name__)
    (a.output/'report.json').write_text(json.dumps(report,indent=2,default=convert),encoding='utf-8')
    print(json.dumps(dict(state='completed',report=str(a.output/'report.json'),padding=report['padding'])),flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    for name in ('source','scripts','output'): parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--resolution',type=int,default=1024);parser.add_argument('--padding',type=int,default=8)
    main(parser.parse_args(sys.argv[sys.argv.index('--')+1:]))
