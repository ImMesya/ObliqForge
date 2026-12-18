"""Pinned Blender mesh operations; all coordinates stay in the source numeric frame."""
import hashlib, json, math
from pathlib import Path
import bpy, bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

def require(ok,message):
    if not ok: raise ValueError(message)

def sha(path):
    with Path(path).open("rb") as stream:
        digest=hashlib.sha256()
        for chunk in iter(lambda:stream.read(8*1024*1024),b""):digest.update(chunk)
    return digest.hexdigest()

def write(path,value):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    temporary=p.with_name(p.name+".writing")
    temporary.write_text(json.dumps(value,indent=2,allow_nan=False),encoding="utf-8")
    temporary.replace(p)

def arrays(obj):
    m=obj.data;m.calc_loop_triangles()
    xyz=np.empty(len(m.vertices)*3,np.float32);m.vertices.foreach_get("co",xyz);xyz=xyz.reshape(-1,3)
    tri=np.empty(len(m.loop_triangles)*3,np.int32);m.loop_triangles.foreach_get("vertices",tri);tri=tri.reshape(-1,3)
    loops=np.empty(len(m.loop_triangles)*3,np.int32);m.loop_triangles.foreach_get("loops",loops);loops=loops.reshape(-1,3)
    material=np.empty(len(m.loop_triangles),np.int32);m.loop_triangles.foreach_get("material_index",material)
    return xyz,tri,loops,material

def hash_geometry(obj):
    xyz,tri,loops,mat=arrays(obj)
    return hashlib.sha256(xyz.tobytes()+tri.tobytes()).hexdigest()

def hash_uv(obj):
    require(obj.data.uv_layers.active is not None,"UV_MISSING")
    uv=np.empty(len(obj.data.loops)*2,np.float32)
    obj.data.uv_layers.active.data.foreach_get("uv",uv)
    return hashlib.sha256(uv.tobytes()).hexdigest()

def components(obj):
    xyz,tri,_,mat=arrays(obj)
    parent=np.arange(len(xyz),dtype=np.int32);size=np.ones(len(xyz),np.int32)
    def find(a):
        while parent[a]!=a:
            parent[a]=parent[parent[a]];a=int(parent[a])
        return a
    edges=np.empty(len(obj.data.edges)*2,np.int32);obj.data.edges.foreach_get("vertices",edges)
    for a,b in edges.reshape(-1,2):
        a=find(int(a));b=find(int(b))
        if a==b:continue
        if size[a]<size[b]:a,b=b,a
        parent[b]=a;size[a]+=size[b]
    labels=np.array([find(i) for i in range(len(xyz))],np.int32)
    # Group faces once, retaining first-face component IDs and stable face order.
    face_roots=labels[tri[:,0]]
    grouped=np.argsort(face_roots,kind="stable")
    starts=np.r_[0,np.flatnonzero(np.diff(face_roots[grouped]))+1,len(tri)]
    area=np.linalg.norm(np.cross(xyz[tri[:,1]]-xyz[tri[:,0]],xyz[tri[:,2]]-xyz[tri[:,0]]),axis=1)*.5
    result=[];face_labels=np.empty(len(tri),np.int32)
    for index,group in enumerate(np.argsort(grouped[starts[:-1]])):
        faces=grouped[starts[group]:starts[group+1]];vertices=np.unique(tri[faces])
        face_labels[faces]=index
        slots,counts=np.unique(mat[faces],return_counts=True)
        result.append({"id":f"component-{index:04d}","triangles":len(faces),"vertices":len(vertices),
                       "surface_area":float(area[faces].sum()),"bounds_min":xyz[vertices].min(axis=0).tolist(),
                       "bounds_max":xyz[vertices].max(axis=0).tolist(),"first_triangle":int(faces[0]),
                       "materials":{str(int(k)):int(v) for k,v in zip(slots,counts)}})
    return result,face_labels

def edge_counts(tri):
    """Sort undirected edge IDs with the winding stored in the low bit."""
    # Vertex indices are nonnegative int32. Each pair plus one bit fits in
    # signed int64, including meshes with more than 65535 distinct vertices.
    keys=np.empty((3,len(tri)),np.int64)
    for i in range(3):
        a,b=tri[:,i],tri[:,(i+1)%3]
        keys[i]=np.minimum(a,b)
        keys[i]<<=31
        keys[i]|=np.maximum(a,b)
        keys[i]<<=1
        keys[i]|=a<b
    keys=keys.ravel()
    keys.sort()
    starts=np.r_[0,np.flatnonzero((keys[:-1]^keys[1:])>1)+1,len(keys)]
    counts=np.diff(starts)
    pairs=starts[:-1][counts==2]
    return {"boundary_edges":int(np.count_nonzero(counts==1)),
            "nonmanifold_edges":int(np.count_nonzero(counts>2)),
            "inconsistent_oriented_shared_edges":int(np.count_nonzero(keys[pairs]==keys[pairs+1]))}

def stats(obj,with_components=False):
    xyz,tri,_,_=arrays(obj)
    require(len(xyz)>0 and len(tri)>0,"EMPTY_MESH: expected nonempty triangles")
    require(np.isfinite(xyz).all(),"NONFINITE_GEOMETRY")
    require(tri.min()>=0 and tri.max()<len(xyz),"INVALID_INDEX")
    diagonal=float(np.linalg.norm(xyz.max(axis=0)-xyz.min(axis=0)))
    require(diagonal>0,"ZERO_EXTENT")
    doubled=np.linalg.norm(np.cross(xyz[tri[:,1]]-xyz[tri[:,0]],xyz[tri[:,2]]-xyz[tri[:,0]]),axis=1)
    result={"vertices":len(xyz),"faces":len(obj.data.polygons),"triangles":len(tri),"bounds_min":xyz.min(axis=0).tolist(),
            "bounds_max":xyz.max(axis=0).tolist(),"diagonal":diagonal,"surface_area":float(doubled.sum()*.5),
            "degenerate_triangles":int(np.count_nonzero(doubled<=diagonal*diagonal*1e-12)),
            "unused_vertices":len(xyz)-len(np.unique(tri)),**edge_counts(tri),
            "component_rule":"connected by shared vertex indices; UV seams do not split topology"}
    if with_components:result["components"]=components(obj)[0]
    return result

def active(obj):
    bpy.ops.object.select_all(action="DESELECT");obj.select_set(True);bpy.context.view_layer.objects.active=obj

def triangulate(obj):
    bm=bmesh.new();bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm,faces=list(bm.faces),quad_method="FIXED",ngon_method="EAR_CLIP")
    bm.to_mesh(obj.data);bm.free();obj.data.update()

def copy_object(obj,name):
    new=obj.copy();new.data=obj.data.copy();new.name=name;bpy.context.scene.collection.objects.link(new)
    return new

def apply_recipe(obj,recipe):
    triangulate(obj);before=stats(obj)
    inventory,labels=components(obj);known={c["id"]:i for i,c in enumerate(inventory)}
    keep=recipe.get("keep_components",[]);remove=recipe.get("remove_components",[])
    require(not (set(keep)&set(remove)),"COMPONENT_SELECTION_CONFLICT")
    require(all(c in known for c in keep+remove),"UNKNOWN_COMPONENT_ID")
    selected=np.ones(len(labels),bool)
    if keep:selected=np.isin(labels,[known[c] for c in keep])
    if remove:selected&=~np.isin(labels,[known[c] for c in remove])
    bm=bmesh.new();bm.from_mesh(obj.data);bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm,geom=[bm.faces[i] for i in np.flatnonzero(~selected)],context="FACES")
    for plane in recipe.get("planes",[]):
        n=np.asarray(plane["normal"],float);offset=float(plane["offset"])
        require(n.shape==(3,) and np.isfinite(n).all() and np.isfinite(offset) and np.linalg.norm(n)>1e-12,"INVALID_PLANE")
        require(plane["keep"] in ("positive","negative"),"INVALID_PLANE_SIDE")
        nlength=float(np.linalg.norm(n));unit=n/nlength;point=unit*(offset/nlength)
        bmesh.ops.bisect_plane(bm,geom=list(bm.verts)+list(bm.edges)+list(bm.faces),dist=before["diagonal"]*1e-9,
                              plane_co=Vector(point),plane_no=Vector(unit),
                              clear_inner=plane["keep"]=="positive",clear_outer=plane["keep"]=="negative")
    bmesh.ops.delete(bm,geom=[v for v in bm.verts if not v.link_faces],context="VERTS")
    bmesh.ops.triangulate(bm,faces=list(bm.faces),quad_method="FIXED",ngon_method="EAR_CLIP")
    bm.to_mesh(obj.data);bm.free();obj.data.update()
    after=stats(obj)
    require(after["degenerate_triangles"]==0,"CLIP_DEGENERATE: no automatic welding or repair applied")
    return {"before":before,"after":after,"recipe":recipe,"component_inventory":inventory,
            "clip_method":"BMesh exact plane bisect with loop UV interpolation; no cap, smoothing, welding or hole fill",
            "coordinate_frame":"source OBJ numeric frame; identity transform","new_slices_open":True}

def sample(obj,n,seed):
    xyz,tri,loops,_=arrays(obj)
    triangles=xyz[tri].astype(np.float64)
    area=np.linalg.norm(np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0]),axis=1)
    require(np.isfinite(area).all() and area.sum()>0,"INVALID_SURFACE")
    rng=np.random.default_rng(seed);chosen=rng.choice(len(tri),n,p=area/area.sum())
    r=np.sqrt(rng.random(n));s=rng.random(n)
    w=np.stack((1-r,r*(1-s),r*s),axis=1)
    return np.einsum("ij,ijk->ik",w,triangles[chosen]),chosen,w

def bvh(obj):
    xyz,tri,_,_=arrays(obj)
    return BVHTree.FromPolygons(xyz.tolist(),tri.tolist(),all_triangles=True)

def distance_stats(points,tree,diagonal):
    d=np.array([tree.find_nearest(Vector(p))[3] for p in points],float)/diagonal
    require(np.isfinite(d).all(),"NONFINITE_DISTANCE")
    return {"samples":len(d),"median":float(np.median(d)),"p95":float(np.percentile(d,95)),"maximum_sampled":float(np.max(d))}

def compare(high,low,criteria):
    n=criteria["sampling"]["samples_each_direction"];seed=criteria["sampling"]["seed"]
    diagonal=stats(high)["diagonal"]
    hp,_,_=sample(high,n,seed);lp,_,_=sample(low,n,seed)
    f=distance_stats(hp,bvh(low),diagonal);r=distance_stats(lp,bvh(high),diagonal)
    passed=all(x["p95"]<=criteria["surface_p95_diagonal_max"] and x["maximum_sampled"]<=criteria["surface_sampled_max_diagonal_max"] for x in (f,r))
    return {"method":"fixed area-weighted bidirectional samples; no alignment; sampled maximum is not Hausdorff",
            "seed":seed,"source_diagonal":diagonal,"high_to_low":f,"low_to_high":r,"passed":passed}

def unwrap(obj,resolution,padding,criteria):
    active(obj);bpy.ops.object.mode_set(mode="EDIT");bpy.ops.mesh.select_all(action="SELECT")
    # Blender FRACTION is per-island clearance, also applied at the atlas edge.
    # Two neighboring islands therefore have 2*padding clearance. Doubling this
    # parameter and adding another border wasted almost the entire noisy scan atlas.
    bpy.ops.uv.smart_project(angle_limit=math.radians(66),margin_method="FRACTION",island_margin=padding/resolution,
                             area_weight=0.0,correct_aspect=True,scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    return uv_check(obj,resolution,padding,criteria)

def raster_counts(triangles,labels,size):
    """Test pixel centers in bounded batches, preserving first-face ownership."""
    counts=np.zeros(size*size,np.uint32)
    owners=np.full(size*size,len(triangles),np.int32)
    intra=np.zeros(size*size,bool)
    inter=np.zeros(size*size,bool)
    for start in range(0,len(triangles),32768):
        q=triangles[start:start+32768]*size
        low=np.maximum(0,np.floor(q.min(axis=1)-.5).astype(np.int64))
        high=np.minimum(size-1,np.ceil(q.max(axis=1)-.5).astype(np.int64))
        extent=np.maximum(0,high+1-low)
        a=q[:,0]
        ab=q[:,1]-a
        ac=q[:,2]-a
        det=ab[:,0]*ac[:,1]-ab[:,1]*ac[:,0]
        areas=extent[:,0]*extent[:,1]
        areas[np.abs(det)<1e-14]=0
        ends=np.cumsum(areas)
        # Even one large bounding box can span the whole atlas.
        for first in range(0,int(ends[-1]),131072):
            index=np.arange(first,min(first+131072,ends[-1]),dtype=np.int64)
            face=np.searchsorted(ends,index,side="right")
            offset=index-(ends[face]-areas[face])
            y,x=np.divmod(offset,extent[face,0])
            x+=low[face,0]
            y+=low[face,1]
            dx=x+.5-a[face,0]
            dy=y+.5-a[face,1]
            u=(dx*ac[face,1]-dy*ac[face,0])/det[face]
            v=(ab[face,0]*dy-ab[face,1]*dx)/det[face]
            inside=(u>1e-7)&(v>1e-7)&(u+v<1-1e-7)
            hits=face[inside]+start
            pixels=y[inside]*size+x[inside]
            np.add.at(counts,pixels,1)
            np.minimum.at(owners,pixels,hits)
            previous=owners[pixels]
            same=labels[previous]==labels[hits]
            intra[pixels[same&(previous!=hits)]]=True
            inter[pixels[~same]]=True
    return tuple(int(np.count_nonzero(c)) for c in (counts,counts>1,intra,inter))

def uv_check(obj,resolution,padding,criteria):
    from diagnostics import island_labels
    xyz,tri,loops,_=arrays(obj);require(obj.data.uv_layers.active is not None,"UV_MISSING")
    uv=np.empty(len(obj.data.loops)*2,np.float32);obj.data.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
    require(np.isfinite(uv).all(),"UV_NONFINITE")
    t=uv[loops];cross=np.abs(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]))
    require(np.all(cross>1e-16),"UV_ZERO_AREA")
    require(uv.min()>=-1e-6 and uv.max()<=1+1e-6,"UV_OUT_OF_BOUNDS")
    size=min(criteria["uv_raster_resolution"],resolution)
    labels,_=island_labels(obj)
    used,overlap,intra,inter=raster_counts(t,labels,size)
    require(used>0,"UV_NO_RASTER_COVERAGE")
    fraction=overlap/used
    border=float(min(uv.min(),1-uv.max())*resolution)
    report={"finite":True,"nonzero_triangle_area":True,"within_unit_atlas":True,"raster_resolution":size,
            "raster_covered_pixels":used,"raster_overlap_pixels":overlap,"raster_overlap_fraction":fraction,
            "raster_intrachart_overlap_pixels":intra,"raster_interchart_overlap_pixels":inter,
            "uv_triangle_area_sum":float(cross.sum()*.5),"raster_coverage_fraction":used/(size*size),
            "precision":"pixel-center raster estimate, not exact intersection proof",
            "packing_margin_pixels":padding*2,"bake_dilation_pixels":padding,"border_margin_pixels":border,
            "island_padding_method":"Blender FRACTION per-island margin padding/resolution; expected inter-island gap 2*padding and atlas border padding; not an exact minimum-distance proof",
            "resolution":resolution,"uv_sha256":hash_uv(obj),"status":"passed"}
    for accepted,code in ((fraction<=criteria["uv_overlap_sample_fraction_max"],"UV_OVERLAP"),(border+0.01>=padding,"UV_BORDER_PADDING")):
        if not accepted:
            report["status"]="failed";error=ValueError(code);error.uv_report=report;raise error
    return report

