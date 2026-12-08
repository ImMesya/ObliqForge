"""Native polygon topology and explicit render derivatives for managed QuadriFlow."""
import hashlib,json,time
from pathlib import Path
import bpy,bmesh,numpy as np
from geometry import active,arrays,compare,components,require,sha,stats,write
from diagnostics import signature,quantiles

TRIANGULATION_POLICY='bmesh-fixed-earclip-canonical-corner-map/1'
QUAD_GUIDANCE={'minimum_quad_face_fraction':.95,'minimum_quad_area_fraction':.95,'target_face_relative_tolerance':.10}

def native_arrays(obj):
    mesh=obj.data
    xyz=np.empty(len(mesh.vertices)*3,np.float32);mesh.vertices.foreach_get('co',xyz)
    indices=np.empty(len(mesh.loops),np.int32);mesh.loops.foreach_get('vertex_index',indices)
    sizes=np.empty(len(mesh.polygons),np.int32);mesh.polygons.foreach_get('loop_total',sizes)
    starts=np.empty(len(mesh.polygons),np.int32);mesh.polygons.foreach_get('loop_start',starts)
    return xyz.reshape(-1,3),indices,sizes,starts

def native_signature(obj):
    xyz,indices,sizes,starts=native_arrays(obj);mesh=obj.data
    digest=lambda data:hashlib.sha256(np.ascontiguousarray(data).tobytes()).hexdigest()
    normals=np.empty(len(mesh.corner_normals)*3,np.float32);mesh.corner_normals.foreach_get('vector',normals)
    smooth=np.empty(len(mesh.polygons),bool);mesh.polygons.foreach_get('use_smooth',smooth)
    result={'positions':digest(xyz),'face_sizes':digest(sizes),'face_indices':digest(indices),
            'corner_normals':digest(normals),'smooth_faces':digest(smooth)}
    if mesh.uv_layers.active:
        uv=np.empty(len(mesh.loops)*2,np.float32);mesh.uv_layers.active.data.foreach_get('uv',uv);result['uv']=digest(uv)
    result['topology']=hashlib.sha256(xyz.tobytes()+sizes.tobytes()+indices.tobytes()).hexdigest()
    return result

def native_topology(obj,include_components=True):
    """BMesh native fan/manifold predicates; numeric polygon metrics, no repairs."""
    xyz,indices,sizes,starts=native_arrays(obj);require(len(xyz)>0 and len(sizes)>0,'REMESH_EMPTY_INPUT')
    require(np.isfinite(xyz).all(),'REMESH_NONFINITE_INPUT')
    require(indices.min()>=0 and indices.max()<len(xyz),'REMESH_INVALID_INDEX')
    bm=bmesh.new();bm.from_mesh(obj.data);bm.verts.ensure_lookup_table();bm.edges.ensure_lookup_table();bm.faces.ensure_lookup_table()
    invalid_vertices=[v.index for v in bm.verts if not v.is_manifold]
    bad_edges=[e.index for e in bm.edges if len(e.link_faces)>2 or not e.link_faces]
    oriented=[e.index for e in bm.edges if e.is_manifold and not e.is_contiguous]
    boundaries=[e for e in bm.edges if e.is_boundary]
    boundary_degree=np.zeros(len(xyz),np.int32)
    boundary_edges=np.array([[e.verts[0].index,e.verts[1].index] for e in boundaries],np.int32).reshape(-1,2)
    if len(boundary_edges):np.add.at(boundary_degree,boundary_edges.ravel(),1)
    boundary_vertices=np.flatnonzero(boundary_degree);branched=boundary_vertices[boundary_degree[boundary_vertices]!=2]
    adjacency={int(v):[] for v in boundary_vertices}
    for a,b in boundary_edges:adjacency[int(a)].append(int(b));adjacency[int(b)].append(int(a))
    unseen=set(adjacency);boundary_components=0;closed_boundary_loops=0
    while unseen:
        seed=unseen.pop();stack=[seed];group=[seed]
        while stack:
            for vertex in adjacency[stack.pop()]:
                if vertex in unseen:unseen.remove(vertex);stack.append(vertex);group.append(vertex)
        boundary_components+=1;closed_boundary_loops+=int(all(boundary_degree[v]==2 for v in group))
    areas=np.array([f.calc_area() for f in bm.faces],float)
    duplicate=0;invalid_faces=[]
    for size in np.unique(sizes):
        chosen=np.flatnonzero(sizes==size)
        corners=indices[starts[chosen,None]+np.arange(size)]
        ordered=np.sort(corners,axis=1)
        duplicate+=len(corners)-len(np.unique(ordered,axis=0))
        invalid_faces.extend(chosen[np.any(np.diff(ordered,axis=1)==0,axis=1)].tolist())
    diagonal=float(np.linalg.norm(xyz.max(0)-xyz.min(0)));require(diagonal>0,'REMESH_ZERO_EXTENT')
    degenerate=np.flatnonzero(areas<=diagonal**2*1e-12)
    edge_indices=np.empty(len(obj.data.edges)*2,np.int32);obj.data.edges.foreach_get('vertices',edge_indices);edge_indices=edge_indices.reshape(-1,2)
    lengths=np.linalg.norm(xyz[edge_indices[:,0]]-xyz[edge_indices[:,1]],axis=1)
    linf=np.abs(xyz[edge_indices[:,0]]-xyz[edge_indices[:,1]]).max(1)
    valence=np.bincount(edge_indices.ravel(),minlength=len(xyz));interior=valence[boundary_degree==0]
    angles=[];aspect=[];nonplanarity=[]
    for size in np.unique(sizes):
        chosen=np.flatnonzero(sizes==size);p=xyz[indices[starts[chosen,None]+np.arange(size)]].astype(float)
        first=np.roll(p,1,axis=1)-p;second=np.roll(p,-1,axis=1)-p
        l1=np.linalg.norm(first,axis=2);l2=np.linalg.norm(second,axis=2)
        angle=np.degrees(np.arccos(np.clip(np.einsum('ijk,ijk->ij',first,second)/np.maximum(l1*l2,1e-30),-1,1)))
        angles.extend(angle.ravel());aspect.extend((l2.max(1)/np.maximum(l2.min(1),1e-30)).tolist())
        if size==4:
            centered=p-p.mean(1)[:,None,:];_,_,vh=np.linalg.svd(centered,full_matrices=False)
            distance=np.abs(np.einsum('ijk,ik->ij',centered,vh[:,-1,:])).max(1)
            nonplanarity.extend((distance/np.maximum(l2.mean(1),1e-30)).tolist())
    quads=sizes==4;triangles=sizes==3
    result={'geometry_vertices':len(xyz),'faces':len(sizes),'corners':len(indices),'quads':int(quads.sum()),
        'triangles':int(triangles.sum()),'ngons':int((sizes>4).sum()),'render_triangles':int((sizes-2).sum()),'render_vertices':None,
        'quad_face_fraction':float(quads.mean()),'quad_area_fraction':float(areas[quads].sum()/max(areas.sum(),1e-30)),
        'invalid_faces':len(invalid_faces),'degenerate_faces':len(degenerate),'duplicate_faces':int(duplicate),
        'nonmanifold_vertices':len(invalid_vertices),'nonmanifold_edges':len(bad_edges),'inconsistent_oriented_shared_edges':len(oriented),
        'boundary_edges':len(boundaries),'boundary_vertices':len(boundary_vertices),'boundary_components':boundary_components,
        'zero_length_edges':int(np.count_nonzero(linf==0)),
        'quadriflow_source_coordinate_check':{'minimum_edge_linf':float(linf.min()),'native_absolute_epsilon':1e-4,
            'short_edges':int(np.count_nonzero(linf<=np.float32(1e-4))),
            'scope':'Pinned native operator has an absolute coordinate epsilon; nonzero short edges require an explicit solver-frame policy, not topology repair'},
        'closed_boundary_loops':closed_boundary_loops,'branched_boundary_vertices':len(branched),
        'defect_examples':{'nonmanifold_vertex_ids':invalid_vertices[:32],'nonmanifold_edge_ids':bad_edges[:32],
            'orientation_edge_ids':oriented[:32],'degenerate_face_ids':degenerate[:32].tolist(),'invalid_face_ids':invalid_faces[:32]},
        'interior_valence_histogram':{str(int(k)):int(v) for k,v in zip(*np.unique(interior,return_counts=True))},
        'interior_valence4_fraction':float((interior==4).mean()) if len(interior) else None,
        'edge_length_quantiles':quantiles(lengths),'face_edge_aspect_quantiles':quantiles(aspect),
        'corner_angle_degrees_quantiles':quantiles(angles),'quad_nonplanarity_quantiles':quantiles(nonplanarity),
        'quad_nonplanarity_definition':'maximum corner distance to least-squares plane / mean native quad edge length',
        'manifold_method':'BMesh native BMVert.is_manifold face-fan and edge incidence/orientation; boundaries allowed',
        'self_intersections':'not_measured; manifold predicates do not prove absence of self-intersections',
        'signature':native_signature(obj)}
    bm.free()
    if include_components:
        inventory,_=components(obj);result['components']=len(inventory);result['component_inventory']=inventory[:64]
        result['component_inventory_truncated']=len(inventory)>64
    result['structurally_valid']=not any(result[k] for k in ('invalid_faces','degenerate_faces','duplicate_faces','nonmanifold_vertices','nonmanifold_edges','inconsistent_oriented_shared_edges','branched_boundary_vertices','zero_length_edges'))
    return result

def preflight(obj):
    result=native_topology(obj)
    if not result['structurally_valid']:
        error=ValueError('REMESH_INPUT_TOPOLOGY_INVALID');error.preflight=result;raise error
    return result

def boundary_curve_error(source,target,samples=2048,seed=72841):
    def segments(obj):
        bm=bmesh.new();bm.from_mesh(obj.data)
        data=np.array([[tuple(e.verts[0].co),tuple(e.verts[1].co)] for e in bm.edges if e.is_boundary],float).reshape(-1,2,3)
        bm.free();return data
    original=segments(source);derivative=segments(target);diagonal=stats(source)['diagonal']
    result={'method':'2048 length-weighted samples per direction; exact nearest point-to-all-native-boundary-segments in bounded NumPy blocks',
        'seed':seed,'source_diagonal':diagonal,'source_boundary_segments':len(original),'target_boundary_segments':len(derivative),
        'scope':'Boundary curve diagnostic; resampling may change edge count; not a new acceptance gate'}
    if not len(original) or not len(derivative):
        result['status']='both_closed' if len(original)==len(derivative) else 'boundary_presence_changed';return result
    def measure(first,second):
        lengths=np.linalg.norm(first[:,1]-first[:,0],axis=1);rng=np.random.default_rng(seed)
        chosen=rng.choice(len(first),samples,p=lengths/lengths.sum());u=rng.random(samples)
        points=first[chosen,0]+(first[chosen,1]-first[chosen,0])*u[:,None];distances=[]
        direction=second[:,1]-second[:,0];den=np.maximum((direction*direction).sum(1),1e-30)
        # Bound both axes; all candidate segments still participate in each minimum.
        for start in range(0,samples,128):
            block=points[start:start+128];nearest=np.full(len(block),np.inf)
            for edge_start in range(0,len(second),4096):
                span=slice(edge_start,edge_start+4096);delta=block[:,None,:]-second[span,0]
                t=np.clip(np.einsum('ijk,jk->ij',delta,direction[span])/den[span],0,1)
                d=np.linalg.norm(delta-t[:,:,None]*direction[span],axis=2).min(1);nearest=np.minimum(nearest,d)
            distances.extend(nearest/diagonal)
        return {'samples':samples,'median':float(np.median(distances)),'p95':float(np.percentile(distances,95)),'maximum_sampled':float(np.max(distances))}
    result.update(status='measured',source_to_target=measure(original,derivative),target_to_source=measure(derivative,original))
    return result

def render_copy(native):
    """Pinned native triangulator plus persisted exact native-face/native-loop map."""
    bm=bmesh.new();bm.from_mesh(native.data);bm.faces.ensure_lookup_table();bm.verts.ensure_lookup_table()
    face_id=bm.faces.layers.int.new('native_face');corner_id=bm.loops.layers.int.new('native_corner')
    for face,polygon in zip(bm.faces,native.data.polygons):
        face[face_id]=polygon.index
        for loop,index in zip(face.loops,polygon.loop_indices):loop[corner_id]=index
    bmesh.ops.triangulate(bm,faces=list(bm.faces),quad_method='FIXED',ngon_method='EAR_CLIP')
    bm.faces.ensure_lookup_table();bm.verts.ensure_lookup_table()
    triangles=np.array([[loop.vert.index for loop in face.loops] for face in bm.faces],np.int32)
    face_map=np.array([face[face_id] for face in bm.faces],np.int32)
    corner_map=np.array([[loop[corner_id] for loop in face.loops] for face in bm.faces],np.int32);bm.free()
    # BMesh allocation/iteration order is not part of the surface contract.
    # Normalize cyclic starts without reversing winding, then order by native
    # face and native corner IDs. The chosen FIXED/EAR_CLIP diagonals are unchanged.
    rotation=(np.argmin(corner_map,axis=1)[:,None]+np.arange(3))%3
    corner_map=np.take_along_axis(corner_map,rotation,axis=1)
    triangles=np.take_along_axis(triangles,rotation,axis=1)
    order=np.lexsort((corner_map[:,2],corner_map[:,1],corner_map[:,0],face_map))
    triangles=triangles[order];face_map=face_map[order];corner_map=corner_map[order]
    xyz,indices,sizes,starts=native_arrays(native)
    require(np.array_equal(indices[corner_map],triangles),'TRIANGULATION_CORNER_MAP_INVALID')
    mesh=bpy.data.meshes.new('FrozenRenderMesh');mesh.from_pydata(xyz.tolist(),[],triangles.tolist());mesh.update()
    render=bpy.data.objects.new('render_asset',mesh);bpy.context.scene.collection.objects.link(render)
    for material in native.data.materials:mesh.materials.append(material)
    slots=np.empty(len(native.data.polygons),np.int32);native.data.polygons.foreach_get('material_index',slots)
    mesh.polygons.foreach_set('material_index',slots[face_map])
    mesh.polygons.foreach_set('use_smooth',np.ones(len(mesh.polygons),bool))
    normals=np.empty(len(native.data.corner_normals)*3,np.float32);native.data.corner_normals.foreach_get('vector',normals)
    mesh.normals_split_custom_set(normals.reshape(-1,3)[corner_map.ravel()].tolist())
    if native.data.uv_layers.active:
        uv=np.empty(len(native.data.loops)*2,np.float32);native.data.uv_layers.active.data.foreach_get('uv',uv)
        layer=mesh.uv_layers.new(name='ObliqForgeUV');layer.data.foreach_set('uv',uv.reshape(-1,2)[corner_map.ravel()].ravel())
    mesh.update()
    digest=hashlib.sha256(triangles.tobytes()+face_map.tobytes()+corner_map.tobytes()).hexdigest()
    return render,{'triangle_vertices':triangles,'native_faces':face_map,'native_corners':corner_map}, {
        'policy':TRIANGULATION_POLICY,'sha256':digest,'mapping':'triangulation.npz',
        'mapping_contract':'int32 triangle_vertices[N,3], native_faces[N], native_corners[N,3]; zero-based native loops',
        'ordering':'Cyclically start at smallest native corner ID; sort by native face ID and corner tuple; winding retained',
        'render_triangles':len(triangles),'normals':'Native corner normals copied explicitly to frozen render corners',
        'surface':'Only this explicit derivative is used for comparison, baking and runtime export'}

def save_quad_state(native,render,mapping,out):
    native.name='asset';render.name='render_asset'
    for obj in (native,render):
        for mat in obj.data.materials:
            if mat and mat.use_nodes:
                for node in mat.node_tree.nodes:
                    if node.type=='TEX_IMAGE' and node.image and node.image.packed_file is None:node.image.pack()
    bpy.data.libraries.write(str(Path(out)/'state.blend'),{native,render},path_remap='RELATIVE_ALL',fake_user=True,compress=True)
    np.savez_compressed(Path(out)/'triangulation.npz',**mapping)

def load_quad_state(directory):
    with bpy.data.libraries.load(str(Path(directory)/'state.blend'),link=False) as (available,selected):
        require('asset' in available.objects and 'render_asset' in available.objects,'QUAD_STATE_LAYOUT')
        selected.objects=['asset','render_asset']
    native,render=selected.objects
    for obj in (native,render):bpy.context.scene.collection.objects.link(obj)
    with np.load(Path(directory)/'triangulation.npz',allow_pickle=False) as data:mapping={key:data[key] for key in data.files}
    return native,render,mapping

def native_wire(native,out):
    xyz,_,_,_=native_arrays(native);edges=np.empty(len(native.data.edges)*2,np.int32);native.data.edges.foreach_get('vertices',edges)
    lines=xyz[edges.reshape(-1,2)].astype('<f4');require(np.all(np.linalg.norm(lines[:,1]-lines[:,0],axis=1)>0),'NATIVE_WIRE_ZERO_EDGE')
    lines.tofile(Path(out)/'native-edges.bin')
    return {'path':'native-edges.bin','format':'float32le xyzxyz per native undirected polygon edge',
            'edge_count':len(lines),'space':'display coordinates'}

def solver_coordinate_policy(obj):
    xyz,_,_,_=native_arrays(obj);edges=np.empty(len(obj.data.edges)*2,np.int32);obj.data.edges.foreach_get('vertices',edges);edges=edges.reshape(-1,2)
    span=np.abs(xyz[edges[:,0]]-xyz[edges[:,1]]).max(1);minimum=float(span.min())
    require(np.isfinite(minimum) and minimum>0,'QUADRIFLOW_ZERO_LENGTH_EDGE')
    epsilon=1e-4;exponent=max(0,int(np.ceil(np.log2((4*epsilon)/minimum))))
    require(exponent<=20,'QUADRIFLOW_COORDINATE_RANGE: power-of-two exponent exceeds 20')
    factor=np.float32(2**exponent);scaled=xyz*factor;inverse=scaled/factor
    require(np.isfinite(scaled).all(),'QUADRIFLOW_COORDINATE_RANGE: nonfinite scaled coordinates')
    require(inverse.tobytes()==xyz.tobytes(),'QUADRIFLOW_COORDINATE_ROUNDTRIP_CHANGED')
    return scaled,{'policy':'power2-absolute-epsilon-v1','native_absolute_epsilon':epsilon,'safety_multiple':4,
        'source_minimum_edge_linf':minimum,'source_short_edges':int(np.count_nonzero(span<=np.float32(epsilon))),
        'solver_minimum_edge_linf':minimum*float(factor),'power_two_exponent':exponent,'maximum_exponent':20,
        'source_to_solver_uniform_scale':float(factor),'solver_to_source_uniform_scale':1/float(factor),
        'source_coordinate_sha256':hashlib.sha256(xyz.tobytes()).hexdigest(),
        'solver_coordinate_sha256':hashlib.sha256(scaled.tobytes()).hexdigest(),
        'pre_solver_float32_inverse_bit_exact':True,
        'scope':'Temporary solver coordinate frame only; no translation, ICP, fitting, topology repair, source edit or physical/export scale change; output inverted before all criteria'}

def remesh(source,parameters,criteria):
    from artifact_io import color_material
    before=preflight(source);source_signature=native_signature(source)
    target=int(parameters['target_faces']);require(16<=target<=1000000,'INVALID_QUAD_TARGET')
    policy=parameters.get('shading_policy','smooth');require(policy in ('smooth','flat'),'INVALID_QUAD_SHADING_POLICY')
    obj=source.copy();obj.data=source.data.copy();bpy.context.scene.collection.objects.link(obj);active(obj)
    scaled,coordinate_policy=solver_coordinate_policy(obj)
    obj.data.vertices.foreach_set('co',scaled.ravel());obj.data.update()
    obj.data.use_mirror_x=bool(parameters.get('symmetry',False));obj.data.use_mirror_y=False;obj.data.use_mirror_z=False
    kwargs={'mode':'FACES','target_faces':target,'seed':int(parameters.get('seed',17)),
        'use_mesh_symmetry':bool(parameters.get('symmetry',False)),
        'use_preserve_boundary':bool(parameters.get('preserve_boundary',True)),
        'use_preserve_sharp':bool(parameters.get('preserve_sharp',False)),
        'preserve_attributes':False,'smooth_normals':policy=='smooth'}
    require(bpy.ops.object.quadriflow_remesh.poll(),'QUADRIFLOW_UNAVAILABLE');start=time.monotonic()
    print('OBLIQFORGE_QUADRIFLOW_BEGIN',json.dumps(kwargs,sort_keys=True),flush=True)
    try:outcome=bpy.ops.object.quadriflow_remesh(**kwargs)
    except RuntimeError as error:
        failure=ValueError('QUADRIFLOW_FAILED: '+str(error).strip());failure.preflight=before
        failure.solver_coordinate_policy=coordinate_policy;raise failure from error
    print('OBLIQFORGE_QUADRIFLOW_COMPLETE',','.join(sorted(outcome)),flush=True)
    if outcome!={'FINISHED'}:
        failure=ValueError('QUADRIFLOW_OPERATOR_REFUSED');failure.preflight=before
        failure.solver_coordinate_policy=coordinate_policy;failure.operator_return=sorted(outcome);raise failure
    coordinates,_,_,_=native_arrays(obj)
    obj.data.vertices.foreach_set('co',(coordinates*np.float32(coordinate_policy['solver_to_source_uniform_scale'])).ravel());obj.data.update()
    require(native_signature(obj)['topology']!=source_signature['topology'],'QUADRIFLOW_UNCHANGED_OUTPUT')
    require(any(len(p.vertices)==4 for p in obj.data.polygons),'QUADRIFLOW_NO_QUADS')
    if obj.data.has_custom_normals:bpy.ops.mesh.customdata_custom_splitnormals_clear()
    obj.data.polygons.foreach_set('use_smooth',np.full(len(obj.data.polygons),policy=='smooth',bool));obj.data.update()
    obj.data.materials.clear();obj.data.materials.append(color_material('Unbaked_quad_preview',(.5,.5,.5)))
    for polygon in obj.data.polygons:polygon.material_index=0
    if not obj.data.uv_layers.active:obj.data.uv_layers.new(name='Unbaked_placeholder')
    try:after=preflight(obj)
    except ValueError as error:
        failure=ValueError('REMESH_OUTPUT_TOPOLOGY_INVALID');failure.preflight=error.preflight;raise failure from error
    render,mapping,triangulation=render_copy(obj)
    require(stats(render)['degenerate_triangles']==0,'REMESH_OUTPUT_DEGENERATE_RENDER')
    deviation=compare(source,render,criteria)
    require(native_signature(source)==source_signature,'REMESH_CHANGED_HIGH_SOURCE')
    ratio=abs(after['faces']-target)/target
    guidance={'quad_faces':after['quad_face_fraction']>=.95,'quad_area':after['quad_area_fraction']>=.95,'target_faces':ratio<=.10}
    boundary_error=boundary_curve_error(source,obj)
    report={'backend':'Blender native QuadriFlow','device':'CPU native solver; no CUDA remesh claim',
        'blender_version':bpy.app.version_string,'operator':'bpy.ops.object.quadriflow_remesh','actual_parameters':kwargs,
        'solver_coordinate_policy':coordinate_policy,
        'shading_policy':policy,'shading_semantics':'New topology face shading; no source coordinate smoothing or inherited corner-normal claim',
        'symmetry_axes':['X'] if kwargs['use_mesh_symmetry'] else [],'operator_return':sorted(outcome),
        'target_faces':target,'actual_faces':after['faces'],'face_relative_error':ratio,'product_guidance':QUAD_GUIDANCE,
        'guidance_checks':guidance,'before':before,'after':after,'surface_error':deviation,'boundary_curve_error':boundary_error,
        'source_signature_before':source_signature,'source_signature_after':native_signature(source),
        'wall_seconds':time.monotonic()-start,'quality_status':'passed' if deviation['passed'] and all(guidance.values()) else 'quality_limited'}
    return obj,render,mapping,triangulation,report
