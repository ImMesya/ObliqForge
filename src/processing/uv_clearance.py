"""Versioned guarded packing with final, exhaustive inter-chart clearance checks."""
import hashlib, math, time
from pathlib import Path

import bpy
import numpy as np

from diagnostics import corner_data, island_labels, padding_measure, signature, uv_metrics
from geometry import active, require, sha, uv_check

PROFILE = 'smart66-clearance-v1'
POLICY = 'smart66-guarded-concave-then-native-box/1'
TOLERANCE = .05


def boundary_data(obj, resolution):
    """Use existing geometric/corner-UV chart IDs and historical boundary rules."""
    _, tri, loops, _, _, uv, _ = corner_data(obj)
    labels, _ = island_labels(obj)
    unique, ids = np.unique(uv, axis=0, return_inverse=True)
    corners = ids[loops]
    pairs = np.stack((corners, corners[:, [1, 2, 0]]), axis=2).reshape(-1, 2)
    pairs.sort(axis=1)
    keys = np.column_stack((pairs, np.repeat(labels, 3)))
    _, first, counts = np.unique(keys, axis=0, return_index=True, return_counts=True)
    selected = first[counts == 1]
    return unique[pairs[selected]].astype(np.float64)*resolution, keys[selected, 2], selected//3, selected%3, labels


def segment_distances(a, b, c, d):
    """Same exact 2-D endpoint/projection/intersection math as padding_measure."""
    def point_segment(p, start, end):
        direction = end-start
        t = np.clip(((p-start)*direction).sum(axis=1)/np.maximum((direction*direction).sum(axis=1), 1e-30), 0, 1)
        return np.linalg.norm(p-start-t[:, None]*direction, axis=1)
    cross = lambda p, q: p[:, 0]*q[:, 1]-p[:, 1]*q[:, 0]
    distance = np.minimum.reduce((point_segment(a,c,d), point_segment(b,c,d), point_segment(c,a,b), point_segment(d,a,b)))
    ab = b-a; cd = d-c; denominator = cross(ab,cd); safe = np.abs(denominator)>1e-20
    u = np.divide(cross(c-a,cd), denominator, out=np.full(len(c),-1.), where=safe)
    v = np.divide(cross(c-a,ab), denominator, out=np.full(len(c),-1.), where=safe)
    distance[safe&(u>=0)&(u<=1)&(v>=0)&(v<=1)] = 0
    return distance


def full_clearance(obj, resolution, required, guard=0):
    """Find the global inter-chart minimum; broad phase never samples boundaries."""
    segments, groups, faces, edges, labels = boundary_data(obj, resolution)
    count = len(segments); charts = len(np.unique(labels))
    require(count>0, 'UV_CLEARANCE_NO_BOUNDARIES')
    _, _, _, _, _, uv, _ = corner_data(obj)
    border = float(min(uv.min(),1-uv.max())*resolution)
    result = dict(boundary_segments=count, charts=charts, required_gap_pixels=float(2*required),
        floating_tolerance_pixels=TOLERANCE, atlas_border_pixels=border, scope='all_boundary_segments',
        all_boundary_segments_checked=True, nearest_pairs=[], observed_minimum_gap_pixels=None,
        minimum_scope='global inter-chart segment minimum, not a sampled minimum')
    if charts<2:
        result.update(status='passed' if border+.01>=required else 'failed', inter_chart_gap_applicable=False,
            broad_phase=dict(strategy='no distinct charts', candidate_pairs=0, all_possible_pairs=0))
        return result
    lower=segments.min(axis=1); upper=segments.max(axis=1)
    order=np.lexsort((np.arange(count),lower[:,1],lower[:,0])); sorted_x=lower[order,0]
    radius=max(float(2*(required+guard)+1),1.)
    atlas_diameter=float(np.linalg.norm(upper.max(axis=0)-lower.min(axis=0)))
    witnesses=[]; minimum=None; tested=0; passes=[]
    # Expansion only discovers a finite global bound; it never repacks UV.
    for search in range(24):
        round_pairs=0; local_min=None; local_rows=[]
        for position,i in enumerate(order):
            end=int(np.searchsorted(sorted_x,upper[i,0]+radius,side='right'))
            other=order[position+1:end]
            other=other[groups[other]!=groups[i]]
            if not len(other):continue
            gap=np.maximum(np.maximum(lower[other]-upper[i],lower[i]-upper[other]),0)
            other=other[np.einsum('ij,ij->i',gap,gap)<=radius*radius]
            for start in range(0,len(other),2048):
                neighbors=other[start:start+2048]
                a=np.broadcast_to(segments[i,0],(len(neighbors),2));b=np.broadcast_to(segments[i,1],(len(neighbors),2))
                values=segment_distances(a,b,segments[neighbors,0],segments[neighbors,1])
                round_pairs+=len(neighbors)
                for j in np.argsort(values,kind='stable')[:8]:
                    local_rows.append((float(values[j]),int(i),int(neighbors[j])))
                local_rows=sorted(local_rows)[:16]
                value=float(values.min());local_min=value if local_min is None else min(local_min,value)
        tested+=round_pairs
        passes.append(dict(radius_pixels=radius,candidate_pairs=round_pairs,minimum_candidate_distance_pixels=local_min))
        if local_min is not None and local_min<=radius:
            minimum=local_min;witnesses=local_rows;break
        radius=max(radius*2,local_min or 0)
        radius=min(radius,max(atlas_diameter,1.)+1.)
    require(minimum is not None,'UV_CLEARANCE_GLOBAL_BOUND_FAILED')
    for distance,i,j in witnesses[:8]:
        result['nearest_pairs'].append(dict(distance_pixels=distance,
            first=dict(boundary_segment=i,chart=int(groups[i]),face=int(faces[i]),edge_in_face=int(edges[i]),pixels=segments[i].tolist()),
            second=dict(boundary_segment=j,chart=int(groups[j]),face=int(faces[j]),edge_in_face=int(edges[j]),pixels=segments[j].tolist())))
    group_sizes=np.bincount(groups)
    possible=(count*count-int(np.sum(group_sizes.astype(np.int64)**2)))//2
    result.update(observed_minimum_gap_pixels=minimum,inter_chart_gap_applicable=True,
        status='passed' if minimum>=2*required-TOLERANCE and border+.01>=required else 'failed',
        broad_phase=dict(strategy='stable X sweep plus conservative AABB distance lower bound; expanding search bound until candidate minimum is inside bound',
            candidate_pairs=tested, final_pass_candidate_pairs=passes[-1]['candidate_pairs'], all_possible_pairs=possible,
            search_passes=passes,pairs_are_not_all_n_squared=True,
            proof='Every omitted inter-chart pair has AABB distance greater than the final radius; segment distance is at least that bound, while the measured global candidate minimum is no greater than the radius.'))
    return result


def chart_snapshot(obj):
    _,_,loops,_,_,uv,_=corner_data(obj);labels,_=island_labels(obj)
    return dict(uv=uv.copy(),loops=loops.copy(),labels=labels.copy())


def restore_charts(obj, snapshot):
    obj.data.uv_layers.active.data.foreach_set('uv',snapshot['uv'].ravel());obj.data.update()


def chart_invariants(obj, snapshot, resolution):
    _,_,loops,_,_,uv,_=corner_data(obj);labels,_=island_labels(obj)
    require(np.array_equal(labels,snapshot['labels']) and np.array_equal(loops,snapshot['loops']),'UV_PACK_CHANGED_CHART_CONNECTIVITY')
    scales=[];residual=0.;max_extent=0.
    for group in np.unique(labels):
        ids=loops[labels==group].ravel();source=snapshot['uv'][ids].astype(float);target=uv[ids].astype(float)
        x=source-source.mean(axis=0);y=target-target.mean(axis=0);den=float((x*x).sum())
        require(den>1e-30,'UV_PACK_INVALID_CHART_SHAPE')
        a=float((x*y).sum()/den);b=float((x[:,0]*y[:,1]-x[:,1]*y[:,0]).sum()/den)
        predicted=np.column_stack((a*x[:,0]-b*x[:,1],b*x[:,0]+a*x[:,1]))
        residual=max(residual,float(np.linalg.norm(predicted-y,axis=1).max())*resolution)
        scale=math.hypot(a,b);require(scale>0 and math.isfinite(scale),'UV_PACK_NONPOSITIVE_SCALE');scales.append(scale)
        max_extent=max(max_extent,float(np.linalg.norm(x,axis=1).max()))
    # Float32 native UV storage bounds the numerical invariance comparison.
    tolerance=32*np.finfo(np.float32).eps*resolution
    scale_range=(max(scales)-min(scales))*max_extent*resolution
    require(residual<=tolerance,'UV_PACK_CHANGED_CHART_SHAPE_OR_MIRRORED')
    require(scale_range<=tolerance,'UV_PACK_NONUNIFORM_CHART_SCALE')
    return dict(chart_connectivity_preserved=True,positive_uniform_scale=True,mirroring=False,
        scale_min=min(scales),scale_max=max(scales),maximum_similarity_residual_pixels=residual,
        scale_range_effect_pixels=scale_range,float32_tolerance_pixels=float(tolerance),
        chart_ids_sha256=hashlib.sha256(labels.tobytes()).hexdigest())


def native_pack(obj, resolution, required, guard, strategy):
    active(obj);bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
    try:
        bpy.ops.uv.select_all(action='SELECT')
        args=dict(rotate=strategy=='guarded_native_concave',scale=True,merge_overlap=False,margin_method='FRACTION',
            margin=(required+guard)/resolution,pin=False,shape_method='CONCAVE' if strategy=='guarded_native_concave' else 'AABB',udim_source='CLOSEST_UDIM')
        if args['rotate']:args['rotate_method']='ANY'
        bpy.ops.uv.pack_islands(**args)
    finally:bpy.ops.object.mode_set(mode='OBJECT')
    return args


def check_final(obj,resolution,required,guard,criteria):
    validation=uv_check(obj,resolution,required,criteria)
    historical=padding_measure(obj,resolution,required)
    complete=full_clearance(obj,resolution,required,guard)
    return validation,historical,complete


def apply_clearance(obj,resolution,required,criteria,shading_policy,guard=1,dilation=None):
    require(shading_policy=='preserve','UV_CLEARANCE_REQUIRES_PRESERVED_SHADING')
    require(isinstance(required,int) and required>=2,'UV_CLEARANCE_REQUIRED_PADDING')
    require(isinstance(guard,int) and 0<=guard<=16,'UV_CLEARANCE_GUARD')
    dilation=required if dilation is None else dilation
    require(isinstance(dilation,int) and 0<=dilation<=required,'UV_CLEARANCE_DILATION')
    require(all(len(p.vertices)==3 for p in obj.data.polygons),'UV_CLEARANCE_REQUIRES_TRIANGLES')
    before=signature(obj,False);started=time.monotonic();active(obj)
    if obj.data.uv_layers.active is None:obj.data.uv_layers.new(name='ObliqForgeUV')
    obj.data.uv_layers.active.data.foreach_set('pin_uv',np.zeros(len(obj.data.loops),bool))
    obj.data.edges.foreach_set('use_seam',np.zeros(len(obj.data.edges),bool))
    bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
    try:
        bpy.ops.uv.smart_project(angle_limit=math.radians(66),margin_method='FRACTION',island_margin=0,
            area_weight=0.,correct_aspect=True,scale_to_bounds=False)
        bpy.ops.uv.select_all(action='SELECT');bpy.ops.uv.average_islands_scale(scale_uv=False,shear=False)
    finally:bpy.ops.object.mode_set(mode='OBJECT')
    snapshot=chart_snapshot(obj);attempts=[];fallback=None
    try:
        for strategy in ('guarded_native_concave','guarded_native_box'):
            restore_charts(obj,snapshot)
            arguments=native_pack(obj,resolution,required,guard,strategy)
            invariants=chart_invariants(obj,snapshot,resolution)
            attempt=dict(strategy=strategy,native_arguments=arguments,chart_invariants=invariants,status='running')
            attempts.append(attempt)
            try:validation,historical,complete=check_final(obj,resolution,required,guard,criteria)
            except ValueError as error:
                attempt.update(status='failed',error=str(error),validation=getattr(error,'uv_report',{}))
                # UV overlap/area/bounds failures are not rescued by chart packing.
                if str(error)!='UV_BORDER_PADDING':raise
                fallback='guarded native CONCAVE did not satisfy measured atlas border'
                if strategy=='guarded_native_concave':continue
                raise
            accepted=historical['status']=='passed' and complete['status']=='passed'
            attempt.update(validation=validation,historical_padding=historical,full_clearance=complete,status='passed' if accepted else 'failed')
            if accepted:break
            fallback='guarded native CONCAVE did not satisfy measured inter-chart clearance'
        require(accepted,'UV_ISLAND_PADDING')
        after=signature(obj,False)
        for key in ('positions','triangulation','corner_normals','geometry','material_assignment'):
            require(before[key]==after[key],'UV_CHANGED_'+key.upper())
        diagnostics=uv_metrics(obj,resolution)
        clearance={**complete,'policy':POLICY,'required_padding_px':required,'bake_dilation_px':dilation,
            'packing_guard_px':guard,'requested_margin_pixels':required+guard,'normalized_native_margin':(required+guard)/resolution,
            'applied_strategy':strategy,'fallback_reason':fallback,'attempts':attempts,
            'chart_invariants':invariants,'normalization_after_packing':False}
        return {**validation,'bake_dilation_pixels':dilation,'profile':PROFILE,'shading_policy':'preserve','profile_settings':dict(chart_method='SmartProject',angle_degrees=66,
            area_weight=0.,packing_policy=POLICY),'diagnostics':diagnostics,'islands':diagnostics['islands'],
            'attributes_before':before,'attributes_after':after,'invariant_checks':dict(positions=True,triangulation=True,materials=True,corner_normals=True),
            'padding_check':historical,'clearance':clearance,'wall_seconds':time.monotonic()-started}
    except ValueError as error:
        error.uv_profile_diagnostics=dict(profile=PROFILE,required_padding_px=required,bake_dilation_px=dilation,
            packing_guard_px=guard,attempts=attempts,attributes_before=before,attributes_after=signature(obj,False),
            diagnostics=uv_metrics(obj,resolution),wall_seconds=time.monotonic()-started)
        if attempts and attempts[-1].get('validation'):error.uv_report=attempts[-1]['validation']
        raise


def verify_serialized(obj,out,uv_result,criteria):
    """Check exactly the saved state that the following bake/export will load."""
    expected=signature(obj,False);settings=uv_result['clearance'];path=Path(out)/'state.blend'
    with bpy.data.libraries.load(str(path),link=False) as (available,selected):
        require('asset' in available.objects,'UV_SERIALIZED_OBJECT_MISSING');selected.objects=['asset']
    reloaded=selected.objects[0]
    try:
        actual=signature(reloaded,False)
        require(actual==expected,'UV_SERIALIZATION_CHANGED_ATTRIBUTES')
        validation,historical,complete=check_final(reloaded,uv_result['resolution'],settings['required_padding_px'],settings['packing_guard_px'],criteria)
        require(historical['status']=='passed' and complete['status']=='passed','UV_SERIALIZED_CLEARANCE_FAILED')
        uv_result['serialization']=dict(status='passed',uv_sha256_before=expected['uv'],uv_sha256_after=actual['uv'],
            attributes_preserved=True,state_blend_sha256=sha(path),full_clearance=complete,
            scope='Exact saved BLEND reloaded via native library; final float32 UV, positions, triangles, normals and material assignments verified; no post-pack normalize')
    finally:bpy.data.objects.remove(reloaded,do_unlink=True)
    return uv_result['serialization']
