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
    roots,first=np.unique(labels[tri[:,0]],return_index=True)
    ordered=roots[np.argsort(first)]
    area=np.linalg.norm(np.cross(xyz[tri[:,1]]-xyz[tri[:,0]],xyz[tri[:,2]]-xyz[tri[:,0]]),axis=1)*.5
    result=[];face_labels=np.empty(len(tri),np.int32)
    for index,root in enumerate(ordered):
        faces=np.flatnonzero(labels[tri[:,0]]==root);vertices=np.unique(tri[faces])
        face_labels[faces]=index
        slots,counts=np.unique(mat[faces],return_counts=True)
        result.append({"id":f"component-{index:04d}","triangles":len(faces),"vertices":len(vertices),
                       "surface_area":float(area[faces].sum()),"bounds_min":xyz[vertices].min(axis=0).tolist(),
                       "bounds_max":xyz[vertices].max(axis=0).tolist(),"first_triangle":int(faces[0]),
                       "materials":{str(int(k)):int(v) for k,v in zip(slots,counts)}})
    return result,face_labels

def stats(obj,with_components=False):
    xyz,tri,_,_=arrays(obj)
    require(len(xyz)>0 and len(tri)>0,"EMPTY_MESH: expected nonempty triangles")
    require(np.isfinite(xyz).all(),"NONFINITE_GEOMETRY")
    require(tri.min()>=0 and tri.max()<len(xyz),"INVALID_INDEX")
    diagonal=float(np.linalg.norm(xyz.max(axis=0)-xyz.min(axis=0)))
    require(diagonal>0,"ZERO_EXTENT")
    doubled=np.linalg.norm(np.cross(xyz[tri[:,1]]-xyz[tri[:,0]],xyz[tri[:,2]]-xyz[tri[:,0]]),axis=1)
    e=np.concatenate((tri[:,[0,1]],tri[:,[1,2]],tri[:,[2,0]]))
    direction=np.where(e[:,0]<e[:,1],1,-1)
    unique,inverse,counts=np.unique(np.sort(e,axis=1),axis=0,return_inverse=True,return_counts=True)
    sums=np.bincount(inverse,weights=direction)
    result={"vertices":len(xyz),"faces":len(obj.data.polygons),"triangles":len(tri),"bounds_min":xyz.min(axis=0).tolist(),
            "bounds_max":xyz.max(axis=0).tolist(),"diagonal":diagonal,"surface_area":float(doubled.sum()*.5),
            "degenerate_triangles":int(np.count_nonzero(doubled<=diagonal*diagonal*1e-12)),
            "unused_vertices":len(xyz)-len(np.unique(tri)),"boundary_edges":int(np.count_nonzero(counts==1)),
            "nonmanifold_edges":int(np.count_nonzero(counts>2)),
            "inconsistent_oriented_shared_edges":int(np.count_nonzero((counts==2)&(sums!=0))),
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

def uv_check(obj,resolution,padding,criteria):
    from diagnostics import island_labels
    xyz,tri,loops,_=arrays(obj);require(obj.data.uv_layers.active is not None,"UV_MISSING")
    uv=np.empty(len(obj.data.loops)*2,np.float32);obj.data.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
    require(np.isfinite(uv).all(),"UV_NONFINITE")
    t=uv[loops];cross=np.abs(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]))
    require(np.all(cross>1e-16),"UV_ZERO_AREA")
    require(uv.min()>=-1e-6 and uv.max()<=1+1e-6,"UV_OUT_OF_BOUNDS")
    size=min(criteria["uv_raster_resolution"],resolution)
    counts=np.zeros((size,size),np.uint16);owners=np.zeros((size,size),np.int32)
    intra=np.zeros((size,size),bool);inter=np.zeros((size,size),bool);labels,_=island_labels(obj)
    for triangle_index,corners in enumerate(t):
        q=corners*size
        low=np.maximum(0,np.floor(q.min(axis=0)-.5).astype(int));high=np.minimum(size-1,np.ceil(q.max(axis=0)-.5).astype(int))
        if np.any(high<low):continue
        yy,xx=np.mgrid[low[1]:high[1]+1,low[0]:high[0]+1];pts=np.stack((xx+.5,yy+.5),axis=-1)
        a,b,c=q;v0=b-a;v1=c-a;v2=pts-a;den=v0[0]*v1[1]-v0[1]*v1[0]
        if abs(den)<1e-14:continue
        u=(v2[...,0]*v1[1]-v2[...,1]*v1[0])/den
        v=(v0[0]*v2[...,1]-v0[1]*v2[...,0])/den
        inside=(u>1e-7)&(v>1e-7)&(u+v<1-1e-7)
        area=np.s_[low[1]:high[1]+1,low[0]:high[0]+1];owner=owners[area];label=int(labels[triangle_index])+1
        intra[area]|=inside&(owner==label);inter[area]|=inside&(owner!=0)&(owner!=label)
        owner[inside&(owner==0)]=label
        counts[area]+=inside.astype(np.uint16)
    used=int(np.count_nonzero(counts));overlap=int(np.count_nonzero(counts>1))
    require(used>0,"UV_NO_RASTER_COVERAGE")
    fraction=overlap/used
    border=float(min(uv.min(),1-uv.max())*resolution)
    report={"finite":True,"nonzero_triangle_area":True,"within_unit_atlas":True,"raster_resolution":size,
            "raster_covered_pixels":used,"raster_overlap_pixels":overlap,"raster_overlap_fraction":fraction,
            "raster_intrachart_overlap_pixels":int(np.count_nonzero(intra)),"raster_interchart_overlap_pixels":int(np.count_nonzero(inter)),
            "uv_triangle_area_sum":float(cross.sum()*.5),"raster_coverage_fraction":used/(size*size),
            "precision":"pixel-center raster estimate, not exact intersection proof",
            "packing_margin_pixels":padding*2,"bake_dilation_pixels":padding,"border_margin_pixels":border,
            "island_padding_method":"Blender FRACTION per-island margin padding/resolution; expected inter-island gap 2*padding and atlas border padding; not an exact minimum-distance proof",
            "resolution":resolution,"uv_sha256":hash_uv(obj),"status":"passed"}
    for accepted,code in ((fraction<=criteria["uv_overlap_sample_fraction_max"],"UV_OVERLAP"),(border+0.01>=padding,"UV_BORDER_PADDING")):
        if not accepted:
            report["status"]="failed";error=ValueError(code);error.uv_report=report;raise error
    return report

