"""Independent triangular LOD derivatives of a verified frozen native surface."""
import copy,json
from pathlib import Path
import bpy,numpy as np
from geometry import active,arrays,compare,copy_object,hash_geometry,hash_uv,require,stats
from artifact_io import color_material,export_obj,load,material_inventory,render_previews,save_state
from diagnostics import signature,representation
from quad_geometry import load_quad_state,native_signature,native_topology,boundary_curve_error
from quad_pipeline import verify_frozen_render,check_binding,tangent_execution_policy
from quality import build_quality

LOD_VERSION='independent-native-surface-decimate/1'

def lod_bake_binding(obj,metadata,request,uv_result=None):
    high_id=request.get('high_artifact_id') or request.get('prepared_artifact_id')
    high_sha=request.get('high_manifest_sha256')
    require(high_id==metadata['prepared_artifact_id'] and high_sha==metadata['prepared_manifest_sha256'],
            'LOD_HIGH_BINDING_CHANGED')
    require(request.get('execution_policy',{}).get('quad_tangent_policy')=='serial-native-mikk-v1' and
            request.get('native_task_threads')==1,'LOD_TANGENT_EXECUTION_POLICY')
    result={'version':'lod-bake-binding/1','lod0_artifact_id':metadata['lod0_artifact_id'],
        'lod0_manifest_sha256':metadata['lod0_manifest_sha256'],'source_surface':metadata['source_surface'],
        'high_artifact_id':high_id,'high_manifest_sha256':high_sha,'render':signature(obj,True),
        'quad_tangent_policy':'serial-native-mikk-v1','algorithm':LOD_VERSION}
    if uv_result and uv_result.get('profile')=='smart66-clearance-v1':
        settings=uv_result['clearance']
        result['version']='lod-bake-binding/2'
        result['uv_policy']={key:settings[key] for key in ('policy','required_padding_px','bake_dilation_px','packing_guard_px','applied_strategy')}
        result['uv_policy'].update(profile=uv_result['profile'],resolution=uv_result['resolution'])
    return result

def check_lod_binding(obj,previous,request):
    expected=previous.get('bake',{}).get('lod_binding')
    require(expected is not None,'STALE_LOD_BAKE_BINDING: missing final LOD binding')
    require(lod_bake_binding(obj,previous['lod_metadata'],request,previous.get('uv'))==expected,
            'STALE_LOD_BAKE_BINDING: LOD0/high/final attributes changed')
    return {'status':'passed','version':expected['version'],
        'checked':['original LOD0 native/render mapping','prepared high ID/SHA','final triangle positions/indices/normals/UV/tangents','serial tangent policy']}

def sharp_segments(native):
    xyz,_,_,_=arrays(native)
    edges=np.array([tuple(e.vertices) for e in native.data.edges if e.use_edge_sharp],np.int32).reshape(-1,2)
    return edges,xyz[edges].copy()

def enforce_shading(obj,segments):
    """Smooth new faces while retaining explicitly marked native sharp segments."""
    active(obj)
    if obj.data.has_custom_normals:bpy.ops.mesh.customdata_custom_splitnormals_clear()
    obj.data.polygons.foreach_set('use_smooth',np.ones(len(obj.data.polygons),bool))
    obj.data.edges.foreach_set('use_edge_sharp',np.zeros(len(obj.data.edges),bool))
    xyz,_,_,_=arrays(obj)
    edge_lookup={tuple(sorted((xyz[e.vertices[0]].tobytes(),xyz[e.vertices[1]].tobytes()))):e for e in obj.data.edges}
    for segment in segments:
        key=tuple(sorted((segment[0].tobytes(),segment[1].tobytes())))
        require(key in edge_lookup,'LOD_MARKED_SHARP_CHANGED: protected segment lost or moved')
        edge_lookup[key].use_edge_sharp=True
    obj.data.update()
    return {'policy':'smooth-new-faces-lock-marked-sharp-endpoints/1','shading':'smooth',
        'protected_segments':len(segments),'protected_coordinates_exact':True,
        'scope':'Only explicitly marked native sharp edges are locked; no angle-based cleanup or high-poly smoothing'}

def optimize_level(request,out,result,criteria,optimizer):
    source=Path(request['source_directory']);previous=json.loads((source/'result.json').read_text(encoding='utf-8-sig'))
    params=request.get('params',{})
    require(previous.get('native_topology') and previous.get('bake',{}).get('quad_binding'),'LOD_NATIVE_SOURCE_REQUIRED')
    require(params.get('shading_policy','smooth')=='smooth','LOD_SHADING_POLICY')
    require(params.get('hard_boundary_policy','preserve_marked')=='preserve_marked','LOD_HARD_BOUNDARY_POLICY')
    # The qualified route uses identity export scale. Scaling individual levels
    # back to fit is forbidden; a different exported source frame is explicit failure.
    require(previous.get('export',{}).get('scale',1)==1,'LOD_SOURCE_TRANSFORM_UNSUPPORTED: identity source scale required')
    native,lod0,mapping=load_quad_state(source)
    verify_frozen_render(native,lod0,mapping,previous['triangulation'])
    result['execution_policy']=tangent_execution_policy(request,lod0)
    check_binding(native,lod0,mapping,previous,request)
    original_native=native_signature(native);original_render=signature(lod0,True)
    high_id=request.get('high_artifact_id') or request.get('prepared_artifact_id');high_sha=request.get('high_manifest_sha256')
    require(high_id and high_sha and request.get('high_directory'),'LOD_PREPARED_HIGH_REQUIRED')
    high=load(request['high_directory'],'prepared_high');high_before=signature(high,False)
    metadata={'schema_version':1,'strategy':'independent_rebake','algorithm':LOD_VERSION,
        'lod0_artifact_id':request['source_artifact_id'],'lod0_manifest_sha256':request['source_manifest_sha256'],
        'prepared_artifact_id':high_id,'prepared_manifest_sha256':high_sha,
        'source_surface':{'native_signature':original_native,'render_signature':original_render,
                          'triangulation_sha256':previous['triangulation']['sha256']},
        'source_quality':copy.deepcopy(previous.get('quality',{})),'source_quality_status':previous.get('quality_status'),
        'frame_policy':'inherited-source-identity; no fit/centering/ICP/per-level scale',
        'export_transform':{'scale':1,'gltf_y_up':True,'obj_coordinates':'source XYZ'},
        'geometry_source':'Verified native connectivity and persisted fixed render mapping; no GLB vertex welding'}
    result.update(kind='optimized_mesh',lod_metadata=metadata,attribution=previous.get('attribution',{}),
                  high_materials=material_inventory(high))
    marked,segments=sharp_segments(native);protected=set(map(int,marked.ravel()))
    low=copy_object(lod0,'lod_asset');before=native_topology(lod0)
    optimization=optimizer(low,int(params['triangle_budget']),criteria,protected_vertices=protected)
    source_comparison=optimization.get('surface_error') or compare(lod0,low,criteria)
    shading=enforce_shading(low,segments)
    topology=native_topology(low);high_comparison=compare(high,low,criteria)
    optimization.update(surface_error=high_comparison,comparison_lod0={**source_comparison,
        'reference_artifact_id':request['source_artifact_id'],'reference':'frozen LOD0 render surface',
        'normalization':'LOD0 bounding-box diagonal; additional diagnostic, not prepared-high fidelity'},
        reference_high={'artifact_id':high_id,'manifest_sha256':high_sha,'normalization':'Unchanged prepared-high bounding-box diagonal'},
        topology_before=before,topology_after=topology,shading=shading,
        hard_boundary_policy={'name':'preserve_marked','protected_vertices':len(protected),'protected_edges':len(segments),
            'implementation':'COLLAPSE vertex-group weights0 for protected endpoints,1 otherwise; verify exact coordinates/segments'},
        boundary_error=boundary_curve_error(lod0,low))
    result['optimization']=optimization
    require(topology['structurally_valid'],'LOD_STRUCTURAL_INVALID')
    require(topology['components']==before['components'],'LOD_COMPONENT_COUNT_CHANGED')
    require(topology['closed_boundary_loops']==before['closed_boundary_loops'] and
            topology['branched_boundary_vertices']==before['branched_boundary_vertices'],'LOD_BOUNDARY_TOPOLOGY_CHANGED')
    optimization['warnings']=[w for w in optimization.get('warnings',[]) if 'surface-error' not in w]
    if not high_comparison['passed']:optimization['warnings'].append('Prepared-high fixed surface-error criteria exceeded; quality_limited.')
    optimization['quality_status']='passed' if optimization['budget_reachable'] and high_comparison['passed'] and not optimization['warnings'] else 'quality_limited'
    require(native_signature(native)==original_native and signature(lod0,True)==original_render,'LOD_CHANGED_SOURCE_SURFACE')
    require(signature(high,False)==high_before,'LOD_CHANGED_PREPARED_HIGH')
    metadata['high_attributes_before']=high_before;metadata['high_attributes_after']=signature(high,False)
    # No old normal map is attached to the new surface, even for preview.
    low.data.materials.clear();low.data.materials.append(color_material('LOD_unbaked_preview',(.45,.45,.45)))
    for polygon in low.data.polygons:polygon.material_index=0
    for obj in (native,lod0,high):bpy.data.objects.remove(obj,do_unlink=True)
    result['statistics']=stats(low,True);result['geometry_sha256']=hash_geometry(low);result['uv_sha256']=hash_uv(low)
    result['representations']={'source':before,'optimized':representation(low)}
    result['display']=export_obj(low,out);save_state(low,out)
    result['validation']={'status':'passed','previews':render_previews(low,out,('solid','wireframe')),
        'scope':'New triangle structure and unchanged source bindings; inherited UV is preview-only and requires fresh unwrap/bake'}
    result['warnings']=optimization['warnings'];result['quality']=build_quality('lod_optimize',result,{},request['source_artifact_id'])
    result['quality_status']=result['quality']['aggregate_status']
    return result
