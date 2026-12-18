"""Stage-scoped quality evidence; replacing maps never erases unrelated geometry limits."""
import copy
import json
from pathlib import Path

CRITERIA=json.loads((Path(__file__).with_name('criteria.json')).read_text(encoding='utf-8'))
DIMENSIONS=('geometry','uv_validity','uv_efficiency','normal_transfer','normal_fidelity','export_structure')
LANES={'geometry':'geometry','uv_validity':'uv','uv_efficiency':'uv','normal_transfer':'normal','normal_fidelity':'normal','export_structure':'export'}

def reason(code,stage,metric,value,threshold,source,scope,severity='quality_limited'):
    return dict(code=code,stage=stage,metric=metric,value=value,threshold=threshold,
                source_artifact_id=source,scope=scope,severity=severity)

def infer(data,source):
    if isinstance(data.get('quality'),dict):return copy.deepcopy(data['quality'])
    q={key:{'status':'not_evaluated'} for key in DIMENSIONS};q['limitations']=[]
    optimization=data.get('optimization',{})
    error=optimization.get('surface_error')
    if error:
        limited=not error.get('passed',False) or optimization.get('quality_status')=='quality_limited'
        q['geometry']={'status':'quality_limited' if limited else 'passed','surface_error':copy.deepcopy(error),
                       'scope':'Derivative versus explicitly prepared source; not physical reconstruction accuracy'}
        if 'redistribution' in optimization:
            q['geometry']['redistribution']=copy.deepcopy(optimization['redistribution'])
        detail=optimization.get('detail_preservation')
        if detail:
            # Carry the two measurements through UV, baking and export. The
            # full vertex list stays on the optimization receipt.
            fields=('policy','selected','reason','units','holdout_samples','holdout_sha256',
                    'baseline_detail','candidate_detail','retained_anchors')
            q['geometry']['detail_preservation']={key:copy.deepcopy(detail[key]) for key in fields if key in detail}
        if limited:
            q['limitations'].append(reason('GEOMETRY_PROCESSING_LIMIT','geometry','surface_error_or_budget',error,
                {'p95_diagonal':CRITERIA['surface_p95_diagonal_max'],'sampled_max_diagonal':CRITERIA['surface_sampled_max_diagonal_max'],
                 'budget_relative':CRITERIA['triangle_budget_relative_tolerance']},source,'Fixed derivative criteria and explicit optimization warnings'))
    remesh=data.get('remesh',{})
    if remesh.get('surface_error'):
        error=remesh['surface_error'];goals=remesh.get('guidance_checks',{})
        limited=not error.get('passed',False) or not all(goals.values())
        q['geometry']={'status':'quality_limited' if limited else 'passed','surface_error':copy.deepcopy(error),
            'quad_guidance_checks':goals,'scope':'Frozen quad render derivative versus unchanged prepared source; not physical accuracy or animation readiness'}
        if not error.get('passed',False):
            q['limitations'].append(reason('QUAD_SURFACE_ERROR','geometry','surface_error',error,
                {'p95_diagonal':CRITERIA['surface_p95_diagonal_max'],'sampled_max_diagonal':CRITERIA['surface_sampled_max_diagonal_max']},
                source,'Same sampled geometry criteria as triangular derivatives'))
        if not all(goals.values()):q['limitations'].append(reason('QUAD_PRODUCT_GUIDANCE','geometry','guidance_checks',goals,
            remesh.get('product_guidance'),source,'Quad fraction and approximate face target are separate from structural validity'))
    uv=data.get('uv',{})
    if uv:
        q['uv_validity']={'status':uv.get('status','not_evaluated'),'metric':'raster_overlap_fraction',
                          'value':uv.get('raster_overlap_fraction'),'threshold':CRITERIA['uv_overlap_sample_fraction_max'],
                          'scope':'Legacy-compatible 1024-square raster plus finite/area/bounds checks; not exact intersection proof'}
        q['uv_efficiency']={'status':'measured','metric':'raster_coverage_fraction','value':uv.get('raster_coverage_fraction'),
                           'engineering_goal':0.5,'scope':'Engineering objective, not a new acceptance threshold; dilation excluded'}
    normal=data.get('bake',{}).get('normal_validation',{})
    threshold=CRITERIA['normal_sample_p95_degrees_max']
    for name,metric,code,scope in [
        ('normal_transfer',normal,'NORMAL_TRANSFER_DIRECTION','Actual covered texel centers, inverse UV and matched high-poly ray hit'),
        ('normal_fidelity',normal.get('continuous_surface_aliasing',{}),'NORMAL_DETAIL_ALIASING','Continuous source samples versus nearest texel; finite-resolution loss, not a geometry defect')]:
        if 'p95_degrees' not in metric:continue
        value=metric['p95_degrees'];limited=value>threshold
        q[name]={'status':'quality_limited' if limited else 'passed','metric':'p95_degrees','value':value,
                 'threshold':threshold,'samples':metric.get('samples'),'scope':scope}
        if limited:q['limitations'].append(reason(code,'normal','p95_degrees',value,threshold,source,scope))
    validation=data.get('roundtrip_validation',{}).get('validation',{})
    if validation.get('status')=='passed':q['export_structure']={'status':'passed','scope':'Separate-process reimport and portable inventory checks'}
    return q

def build_quality(operation,result,parent_result,source_artifact_id):
    """Keep old dimensions only while their stage inputs remain relevant."""
    inherited=infer(parent_result or {},source_artifact_id)
    for key in DIMENSIONS:inherited.setdefault(key,{'status':'not_evaluated'})
    inherited.setdefault('limitations',[])
    replaced={
        'prepare_mesh':set(DIMENSIONS),'optimize_mesh':set(DIMENSIONS),'lod_optimize':set(DIMENSIONS),'remesh_quad':set(DIMENSIONS),
        'unwrap_uv':set(DIMENSIONS)-{'geometry'},
        'bake_textures':{'normal_transfer','normal_fidelity','export_structure'},
        'export_asset':{'export_structure'},'analyze_mesh':set(),
    }.get(operation,set())
    lanes={LANES[key] for key in replaced}
    inherited['limitations']=[x for x in inherited['limitations'] if x.get('stage') not in lanes and x.get('code')!='PHYSICAL_SCALE_UNKNOWN']
    for key in replaced:inherited[key]={'status':'not_evaluated'}
    current=infer({k:v for k,v in result.items() if k!='quality'},source_artifact_id)
    # Some downstream results retain old UV/bake metadata for provenance. Only
    # evidence actually recomputed at this stage can replace the corresponding lane.
    updated={
        'prepare_mesh':{'geometry'},'optimize_mesh':{'geometry'},'lod_optimize':{'geometry'},'remesh_quad':{'geometry'},
        'unwrap_uv':{'uv_validity','uv_efficiency'},
        'bake_textures':{'normal_transfer','normal_fidelity'},
        'export_asset':{'export_structure'},'analyze_mesh':set(),
    }.get(operation,set())
    for key in updated:
        if current[key]['status']!='not_evaluated':inherited[key]=current[key]
    update_lanes={LANES[key] for key in updated}
    inherited['limitations'] += [x for x in current['limitations'] if x['stage'] in update_lanes]
    if operation=='prepare_mesh' and result.get('warnings'):
        inherited['geometry']={'status':'quality_limited','scope':'Explicit cleanup topology warnings, not reconstruction accuracy'}
        inherited['limitations'].append(reason('CLEANUP_TOPOLOGY_WARNING','geometry','warnings',result['warnings'],None,
            source_artifact_id,'Intentional clipping is distinct from additional invalid geometry'))
    if operation=='export_asset' and inherited['export_structure']['status']=='not_evaluated':
        inherited['export_structure']={'status':'pending','scope':'Publication requires separate-process reimport validation'}
    inherited['limitations'].append(reason('PHYSICAL_SCALE_UNKNOWN','scale','physical_scale_known',False,None,
        source_artifact_id,'Source units and physical up are not measured; explicit export transform does not calibrate the scan','information'))
    inherited['schema_version']=1
    inherited['execution_scope']='Quality dimensions are independent from job success and ready publication'
    inherited['aggregate_status']='quality_limited' if any(inherited[key]['status']=='quality_limited' for key in DIMENSIONS) else 'passed'
    return inherited
