"""Bounded mesh/UV/render representation diagnostics. Never welds geometric vertices."""
import hashlib
from pathlib import Path
import bpy,numpy as np
from geometry import arrays,hash_geometry,hash_uv,require

def quantiles(values,weights=None):
    values=np.asarray(values,float)
    if not len(values):return None
    if weights is None:return {str(p):float(v) for p,v in zip((0,1,5,50,95,99,100),np.percentile(values,(0,1,5,50,95,99,100)))}
    order=np.argsort(values);v=values[order];w=np.asarray(weights)[order];c=np.cumsum(w)
    return {str(p):float(np.interp(p/100*c[-1],c,v)) for p in (0,1,5,50,95,99,100)}

def corner_data(obj,tangents=False):
    mesh=obj.data;xyz,tri,loops,material=arrays(obj)
    normals=np.empty(len(mesh.corner_normals)*3,np.float32);mesh.corner_normals.foreach_get("vector",normals);normals=normals.reshape(-1,3)
    uv=None
    if mesh.uv_layers.active:
        uv=np.empty(len(mesh.loops)*2,np.float32);mesh.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
    tangent=None
    if tangents and uv is not None:
        mesh.calc_tangents(uvmap=mesh.uv_layers.active.name)
        t=np.empty(len(mesh.loops)*3,np.float32);mesh.loops.foreach_get("tangent",t)
        sign=np.empty(len(mesh.loops),np.float32);mesh.loops.foreach_get("bitangent_sign",sign)
        tangent=np.column_stack((t.reshape(-1,3),sign))
    return xyz,tri,loops,material,normals,uv,tangent

TANGENT_TOLERANCE = 1e-4  # Same frame tolerance as the independent GLB validator.


def invalid_tangent_corners(normals, tangents):
    directions, sign = tangents[:, :3], tangents[:, 3]
    errors = np.column_stack((abs(np.linalg.norm(normals, axis=1) - 1),
                              abs(np.linalg.norm(directions, axis=1) - 1),
                              abs((normals * directions).sum(axis=1)), abs(abs(sign) - 1)))
    return np.any((errors > TANGENT_TOLERANCE) | ~np.isfinite(errors), axis=1)


def signature(obj,with_tangents=True):
    xyz,tri,loops,material,normals,uv,tangent=corner_data(obj,with_tangents)
    digest=lambda a:hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()
    result={"positions":digest(xyz),"triangulation":digest(tri),"corner_normals":digest(normals[loops]),
            "geometry":hash_geometry(obj),"material_assignment":digest(material)}
    if uv is not None:result["uv"]=digest(uv[loops])
    if tangent is not None:result["corner_tangents"]=digest(tangent[loops])
    return result

def adjacency(obj):
    xyz,tri,loops,mat,normals,uv,_=corner_data(obj)
    count=len(tri);faces=np.repeat(np.arange(count),3)
    e=np.stack((tri,tri[:,[1,2,0]]),axis=2).reshape(-1,2)
    l=np.stack((loops,loops[:,[1,2,0]]),axis=2).reshape(-1,2)
    reverse=e[:,0]>e[:,1];e[reverse]=e[reverse,::-1];l[reverse]=l[reverse,::-1]
    order=np.lexsort((e[:,1],e[:,0]));sorted_e=e[order]
    starts=np.r_[0,np.flatnonzero(np.any(sorted_e[1:]!=sorted_e[:-1],axis=1))+1,len(order)]
    size=np.diff(starts);first=order[starts[:-1][size==2]];second=order[starts[:-1][size==2]+1]
    uv_equal=np.max(np.abs(uv[l[first]]-uv[l[second]]),axis=(1,2))<=1e-7 if uv is not None else np.zeros(len(first),bool)
    normal_equal=np.max(np.abs(normals[l[first]]-normals[l[second]]),axis=(1,2))<=1e-6
    return {"face_a":faces[first],"face_b":faces[second],"vertex_pairs":e[first],"uv_equal":uv_equal,
            "normal_equal":normal_equal,"same_material":mat[faces[first]]==mat[faces[second]],
            "boundary_edges":int(np.count_nonzero(size==1)),"nonmanifold_edges":int(np.count_nonzero(size>2))}

def island_labels(obj,respect_material=False):
    graph=adjacency(obj);count=len(obj.data.polygons);parent=np.arange(count,dtype=np.int32)
    def find(a):
        while parent[a]!=a:parent[a]=parent[parent[a]];a=int(parent[a])
        return a
    join=graph["uv_equal"]
    if respect_material:join=join&graph["same_material"]
    for a,b in zip(graph["face_a"][join],graph["face_b"][join]):
        a=find(int(a));b=find(int(b))
        if a!=b:parent[b]=a
    labels=np.array([find(i) for i in range(count)],np.int32)
    _,labels=np.unique(labels,return_inverse=True)
    return labels,graph

def unique_rows(data):
    data=np.ascontiguousarray(data)
    return len(np.unique(data.view(np.dtype((np.void,data.dtype.itemsize*data.shape[1]))).reshape(-1)))

def representation(obj,resolution=4096,include_render=True):
    xyz,tri,loops,mat,normals,uv,tangent=corner_data(obj,include_render)
    labels,graph=island_labels(obj) if uv is not None else (None,adjacency(obj))
    smooth=np.empty(len(obj.data.polygons),bool);obj.data.polygons.foreach_get("use_smooth",smooth)
    seams=np.empty(len(obj.data.edges),bool);obj.data.edges.foreach_get("use_seam",seams)
    sharp=obj.data.attributes.get("sharp_edge");sharp_count=0
    if sharp:
        values=np.empty(len(sharp.data),bool);sharp.data.foreach_get("value",values);sharp_count=int(values.sum())
    result={"geometry_vertices":len(xyz),"corners":len(loops)*3,"triangles":len(tri),"flat_faces":int((~smooth).sum()),"smooth_faces":int(smooth.sum()),
            "sharp_edges":sharp_count,"marked_seam_edges":int(seams.sum()),"normal_discontinuity_edges":int((~graph["normal_equal"]).sum()),
            "uv_discontinuity_edges":int((~graph["uv_equal"]).sum()),"material_boundary_edges":int((~graph["same_material"]).sum()),
            "boundary_edges":graph["boundary_edges"],"nonmanifold_edges":graph["nonmanifold_edges"],
            "boundary_scope":"index topology of this representation; render splits do not imply physical holes",
            "custom_corner_normals":bool(obj.data.has_custom_normals),"materials":{str(int(k)):int(v) for k,v in zip(*np.unique(mat,return_counts=True))},
            "signature":signature(obj,include_render)}
    if labels is not None:
        counts=np.bincount(labels);result.update(uv_islands=len(counts),island_triangle_quantiles=quantiles(counts))
        pins=np.empty(len(obj.data.loops),bool);obj.data.uv_layers.active.data.foreach_get("pin_uv",pins);result["pinned_uv_corners"]=int(pins.sum())
    if include_render:
        ids=tri.reshape(-1,1).astype(np.float32);n=normals[loops].reshape(-1,3)
        full=[ids,n]
        result["vertices_required_by_normals"]=unique_rows(np.concatenate(full,axis=1))
        if uv is not None:full.append(uv[loops].reshape(-1,2))
        result["vertices_required_by_normals_uv"]=unique_rows(np.concatenate(full,axis=1))
        if tangent is not None:full.append(tangent[loops].reshape(-1,4))
        full.append(np.repeat(mat,3).reshape(-1,1).astype(np.float32))
        result["render_vertices"]=unique_rows(np.concatenate(full,axis=1))
        result["render_vertex_identity"]="original geometric vertex index + corner normal + UV + tangent/sign + material; no spatial welding"
    return result

def uv_metrics(obj,resolution):
    xyz,tri,loops,mat,normals,uv,tangent=corner_data(obj)
    require(uv is not None,"UV_MISSING")
    labels,graph=island_labels(obj);points=xyz[tri].astype(np.float64);uv_tri=uv[loops].astype(np.float64)
    ab=points[:,1]-points[:,0];ac=points[:,2]-points[:,0];ab_length=np.linalg.norm(ab,axis=1)
    ac_x=np.einsum("ij,ij->i",ab,ac)/ab_length;ac_y=np.sqrt(np.maximum((ac*ac).sum(axis=1)-ac_x**2,0))
    require(np.all(ac_y>0),"UV_METRIC_DEGENERATE_GEOMETRY")
    u=(uv_tri[:,1]-uv_tri[:,0])*resolution;v=(uv_tri[:,2]-uv_tri[:,0])*resolution
    j0=u/ab_length[:,None];j1=(v-j0*ac_x[:,None])/ac_y[:,None]
    determinant=j0[:,0]*j1[:,1]-j0[:,1]*j1[:,0]
    sum_sq=(j0*j0).sum(axis=1)+(j1*j1).sum(axis=1)
    delta=np.sqrt(np.maximum(sum_sq**2-4*determinant**2,0));maximum=np.sqrt((sum_sq+delta)*.5)
    minimum=np.abs(determinant)/np.maximum(maximum,1e-30);stretch=maximum/np.maximum(minimum,1e-30)
    area=ab_length*ac_y*.5;pixel_area=np.abs(determinant)*area
    island_area=np.bincount(labels,weights=pixel_area);island_faces=np.bincount(labels)
    return {"islands":len(island_area),"island_triangle_quantiles":quantiles(island_faces),"island_pixel_area_quantiles":quantiles(island_area),
            "zero_uv_area_triangles":int(np.count_nonzero(pixel_area==0)),
            "islands_below_one_texel":int(np.count_nonzero(island_area<1)),"triangles_below_one_texel":int(np.count_nonzero(pixel_area<1)),
            "surface_fraction_in_subtexel_triangles":float(area[pixel_area<1].sum()/area.sum()),
            "triangle_pixel_area_quantiles":quantiles(pixel_area),"texel_density_area_weighted_quantiles":quantiles(np.sqrt(np.abs(determinant)),area),
            "conformal_stretch_area_weighted_quantiles":quantiles(stretch,area),"mirrored_triangles":int(np.count_nonzero(determinant<0)),
            "uv_area_sum":float(pixel_area.sum()/resolution**2),"measurement":"Triangle Jacobian singular values; density in texels per unknown source unit; stretch smax/smin; no area dilation counted",
            "uv_continuity_tolerance":1e-7}

def padding_measure(obj,resolution,padding,max_sample_segments=8192,max_pairs=2000000):
    """Exact segment distances for a deterministic bounded boundary sample."""
    _,tri,loops,_,_,uv,_=corner_data(obj);labels,_=island_labels(obj)
    unique,ids=np.unique(uv,axis=0,return_inverse=True);corners=ids[loops]
    pairs=np.stack((corners,corners[:,[1,2,0]]),axis=2).reshape(-1,2);pairs.sort(axis=1)
    keys=np.column_stack((pairs,np.repeat(labels,3)));_,first,counts=np.unique(keys,axis=0,return_index=True,return_counts=True)
    selected=first[counts==1];segments=unique[pairs[selected]].astype(np.float64)*resolution;groups=keys[selected,2]
    count=len(segments);distance=float(2*padding);cell=max(distance,1)
    lower=np.floor(segments.min(axis=1)/cell).astype(int);upper=np.floor(segments.max(axis=1)/cell).astype(int);buckets={}
    for i,(lo,hi) in enumerate(zip(lower,upper)):
        for x in range(lo[0],hi[0]+1):
            for y in range(lo[1],hi[1]+1):buckets.setdefault((x,y),[]).append(i)
    if count<=max_sample_segments:sampled=np.arange(count)
    else:
        # Include the longest edge of every chart before filling the sample.
        lengths=np.linalg.norm(segments[:,1]-segments[:,0],axis=1);order=np.argsort(-lengths)
        _,first_group=np.unique(groups[order],return_index=True);mandatory=order[np.sort(first_group)][:max_sample_segments]
        remaining=np.setdiff1d(np.arange(count),mandatory,assume_unique=False)
        needed=max(0,max_sample_segments-len(mandatory));rng=np.random.default_rng(72841)
        sampled=np.r_[mandatory,rng.choice(remaining,min(needed,len(remaining)),replace=False)]
    minimum=None;tested=0;processed=0;truncated=False
    def point_segment(p,a,b):
        ab=b-a;t=np.clip(((p-a)*ab).sum(axis=1)/np.maximum((ab*ab).sum(axis=1),1e-30),0,1)
        return np.linalg.norm(p-a-t[:,None]*ab,axis=1)
    cross=lambda a,b:a[:,0]*b[:,1]-a[:,1]*b[:,0]
    for i in sampled:
        lo=np.floor((segments[i].min(axis=0)-distance)/cell).astype(int);hi=np.floor((segments[i].max(axis=0)+distance)/cell).astype(int)
        neighbors=set()
        for x in range(lo[0],hi[0]+1):
            for y in range(lo[1],hi[1]+1):neighbors.update(buckets.get((x,y),()))
        other=np.array(sorted(j for j in neighbors if groups[j]!=groups[i]),np.int32)
        if tested+len(other)>max_pairs:other=other[:max_pairs-tested];truncated=True
        if len(other):
            a=np.broadcast_to(segments[i,0],(len(other),2));b=np.broadcast_to(segments[i,1],(len(other),2));c=segments[other,0];d=segments[other,1]
            dist=np.minimum.reduce((point_segment(a,c,d),point_segment(b,c,d),point_segment(c,a,b),point_segment(d,a,b)))
            ab=b-a;cd=d-c;den=cross(ab,cd);safe=np.abs(den)>1e-20
            u=np.divide(cross(c-a,cd),den,out=np.full(len(den),-1.),where=safe)
            v=np.divide(cross(c-a,ab),den,out=np.full(len(den),-1.),where=safe)
            dist[safe&(u>=0)&(u<=1)&(v>=0)&(v<=1)]=0
            value=float(dist.min());minimum=value if minimum is None else min(minimum,value)
        tested+=len(other);processed+=1
        if truncated:break
    passed=minimum is None or minimum>=distance-.05
    return {"status":"passed" if passed else "failed","expected_gap_pixels":distance,"observed_minimum_gap_pixels":minimum,
        "no_neighbor_within_search_radius":minimum is None,"boundary_segments":count,"sampled_boundary_segments":processed,
        "segment_pairs_checked":tested,"all_boundary_segments_sampled":processed==count,"pair_budget_reached":truncated,
        "sampled_charts":int(len(np.unique(groups[sampled[:processed]]))),"total_charts":int(len(np.unique(groups))),
        "search_radius_pixels":distance,"floating_tolerance_pixels":.05,"seed":72841,
        "precision":"Exact 2D segment distances within search radius for deterministic boundary sample; not a global minimum proof when sampled"}

def accessor(document,binary,index):
    a=document["accessors"][index];require("sparse" not in a,"SPARSE_ACCESSOR_UNSUPPORTED_DIAGNOSTIC")
    dtype={5120:"i1",5121:"u1",5122:"<i2",5123:"<u2",5125:"<u4",5126:"<f4"}[a["componentType"]]
    width={"SCALAR":1,"VEC2":2,"VEC3":3,"VEC4":4,"MAT4":16}[a["type"]];view=document["bufferViews"][a["bufferView"]]
    offset=view.get("byteOffset",0)+a.get("byteOffset",0);size=np.dtype(dtype).itemsize
    return np.ndarray((a["count"],width),dtype=dtype,buffer=binary,offset=offset,strides=(view.get("byteStride",width*size),size))

def glb_representation(document,binary):
    primitives=[]
    for mesh in document["meshes"]:
        for p in mesh["primitives"]:
            attrs={name:accessor(document,binary,index) for name,index in p["attributes"].items()}
            count=len(attrs["POSITION"]);combined=np.concatenate([attrs[k] for k in sorted(attrs)],axis=1)
            unique=unique_rows(combined);indices=accessor(document,binary,p["indices"]).reshape(-1) if "indices" in p else np.arange(count)
            require(indices.size%3==0 and indices.max()<count,"GLB_INDEX_LAYOUT")
            tangent_checks={}
            if "NORMAL" in attrs and "TANGENT" in attrs:
                n=attrs["NORMAL"];t=attrs["TANGENT"]
                require(np.isfinite(n).all() and np.isfinite(t).all(),"GLB_NONFINITE_TANGENT_FRAME")
                tangent_checks={"normal_length_max_error":float(np.abs(np.linalg.norm(n,axis=1)-1).max()),
                    "tangent_length_max_error":float(np.abs(np.linalg.norm(t[:,:3],axis=1)-1).max()),
                    "orthogonality_max_error":float(np.abs((n*t[:,:3]).sum(axis=1)).max()),
                    "handedness_max_error":float(np.abs(np.abs(t[:,3])-1).max())}
                require(max(tangent_checks.values())<=1e-4,"GLB_INVALID_TANGENT_FRAME")
            primitives.append({"attributes":{name:{"count":len(data),"width":data.shape[1],"component_type":document["accessors"][p["attributes"][name]]["componentType"]} for name,data in attrs.items()},
                "render_vertices":count,"indices":len(indices),"indexed":"indices" in p,"triangles":len(indices)//3,
                "identical_full_attribute_duplicates":count-unique,"unused_render_vertices":count-len(np.unique(indices)),"material":p.get("material"),"tangent_frame":tangent_checks})
    return {"scope":"Direct GLB accessors before import; full-attribute duplicate diagnostic only, no vertex welding",
            "primitives":primitives,"render_vertices":sum(p["render_vertices"] for p in primitives),"triangles":sum(p["triangles"] for p in primitives),
            "samplers":document.get("samplers",[])}
