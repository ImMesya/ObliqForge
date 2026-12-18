"""ObliqForge Stage 2 pinned Blender worker adapter. No public arbitrary-code parameters."""
import argparse,hashlib,json,math,re,shutil,sys,time,traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bpy
import numpy as np
from geometry import *
from artifact_io import *
from baking import bake_maps,normal_check,choose_device
from diagnostics import representation,signature,glb_representation,uv_metrics
from uv_profiles import apply_profile,uv_preview
from quality import build_quality

VERSION="blender-processing/3B.1"
CRITERIA=Path(__file__).with_name("criteria.json")

def copy_uv_preview(source_directory,out,uv):
    source=Path(source_directory)/uv.get("preview","previews/uv.png")
    if source.is_file():
        target=Path(out)/"previews/uv.png";target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
        uv["preview"]="previews/uv.png"

def check_bake_signature(obj,previous):
    actual=signature(obj,True);expected=previous.get("bake",{}).get("target_signature")
    if expected:
        for key in ("positions","triangulation","corner_normals","uv","corner_tangents"):
            require(actual[key]==expected.get(key),"STALE_BAKED_ATTRIBUTES: "+key)
        return {"status":"passed","version":"bake-attribute-contract/1","checked":["positions","triangulation","corner_normals","uv","corner_tangents"],"signature":actual}
    # Historical exports keep their original evidence; they cannot acquire a
    # fabricated normal/tangent signature retroactively.
    require(hash_geometry(obj)==previous["geometry_sha256"] and hash_uv(obj)==previous["uv_sha256"],"STALE_LEGACY_BAKED_GEOMETRY_OR_UV")
    return {"status":"legacy_partial","checked":["geometry","uv"],"unverified":["historical pre-bake corner normals","historical tangents"]}

def quality_warnings(before,after):
    warnings=[]
    if after["boundary_edges"]>before["boundary_edges"]:warnings.append("Boundary edge count increased; source and cuts may remain open.")
    if after["nonmanifold_edges"]>before["nonmanifold_edges"]:warnings.append("New non-manifold edges detected.")
    if after["inconsistent_oriented_shared_edges"]>before["inconsistent_oriented_shared_edges"]:warnings.append("Oriented shared-edge inconsistency increased.")
    return warnings

def optimize(obj,budget,criteria,protected_vertices=None,*,game_guard=False,game_detail_baseline=False,
             game_adaptive=False):
    before=stats(obj);budget=int(budget);require(budget>0,"INVALID_TRIANGLE_BUDGET")
    if before["triangles"]<=budget:
        return {"requested_triangles":budget,"actual_triangles":before["triangles"],"before":before,"after":before,
                "algorithm":"Blender Decimate collapse; skipped because source below budget","reduction":0,"attempts":[],"budget_reachable":False,
                "warnings":["Source is already below requested budget; no subdivision applied."]}
    source=copy_object(obj,"comparison_high")
    try:
        def collapse(target,locked):
            return _collapse(source,target,before,budget,criteria,locked,game_guard)
        result=collapse(obj,protected_vertices)
        if game_guard and not protected_vertices and not game_detail_baseline and 500<=budget<=25000 and budget*5<=before["triangles"]:
            from game_details import refine
            result,report=refine(source,obj,result,budget,criteria,collapse)
            result["detail_preservation"]=report
            # Feature anchors and a retry for invalid tangents are separate policies.
            result.pop("tangent_guard",None)
        if game_guard and game_adaptive and 500 <= budget <= 25000 and budget*5 <= before["triangles"]:
            from game_adaptive import redistribute
            redistribute(source,obj,result,criteria,protected_vertices)
        return result
    finally:
        bpy.data.objects.remove(source,do_unlink=True)

def _collapse(source,obj,before,budget,criteria,protected_vertices,game_guard):
    ratio=min(1,budget/before["triangles"]);attempts=[]
    # One collapse attempt preserves independent source provenance; no cumulative reduction chain.
    active(obj);modifier=obj.modifiers.new("Triangle_budget","DECIMATE");modifier.decimate_type="COLLAPSE";modifier.ratio=ratio
    modifier.use_collapse_triangulate=True;modifier.use_symmetry=False
    if protected_vertices:
        require(all(0<=i<len(obj.data.vertices) for i in protected_vertices),"INVALID_PROTECTED_VERTEX")
        group=obj.vertex_groups.new(name="Game_tangent_guard" if game_guard else "LOD_protected_boundary")
        movable=sorted(set(range(len(obj.data.vertices)))-set(protected_vertices))
        if movable:group.add(movable,1.0,'REPLACE')
        group.add(sorted(protected_vertices),0.0,'REPLACE')
        group_name=group.name
        modifier.vertex_group=group_name;modifier.invert_vertex_group=False;modifier.vertex_group_factor=1.0
    started=time.monotonic();bpy.ops.object.modifier_apply(modifier=modifier.name);triangulate(obj)
    after=stats(obj)
    if game_guard and after["nonmanifold_edges"]:
        from game_slivers import remove_collapsed_flaps
        flaps = remove_collapsed_flaps(obj)
        if flaps:
            prior = after
            after = stats(obj)
            require(after["boundary_edges"] == prior["boundary_edges"] and
                    after["nonmanifold_edges"] == prior["nonmanifold_edges"] - flaps,
                    "INVALID_FLAP_TOPOLOGY")
            attempts.append({"operation": "remove_collapsed_flaps", "pairs": flaps,
                             "before": prior["triangles"], "after": after["triangles"]})
    attempts.append({"ratio":ratio,"triangles":after["triangles"],"wall_seconds":time.monotonic()-started})
    require(after["degenerate_triangles"]==0,"DECIMATE_DEGENERATE")
    comparison=compare(source,obj,criteria)
    budget_ok=abs(after["triangles"]-budget)<=max(2,budget*criteria["triangle_budget_relative_tolerance"])
    warnings=quality_warnings(before,after)
    if not budget_ok:warnings.append("Requested budget not reached within fixed tolerance.")
    if not comparison["passed"]:warnings.append("Fixed derivative surface-error criteria exceeded; quality_limited.")
    result={"requested_triangles":budget,"actual_triangles":after["triangles"],"before":before,"after":after,
            "algorithm":"Blender Decimate COLLAPSE, triangulated, no symmetry, one bounded ratio attempt",
            "reduction":1-after["triangles"]/before["triangles"],"attempts":attempts,"budget_reachable":budget_ok,
            "surface_error":comparison,"warnings":warnings,"quality_status":"passed" if budget_ok and comparison["passed"] and not warnings else "quality_limited"}
    if game_guard:
        from game_slivers import tangent_risk
        result["tangent_risk"]=tangent_risk(source,obj)
        if protected_vertices:
            result["tangent_guard"]={"weighted_source_vertices":len(protected_vertices),
                "scope":"Independent collapse from prepared mesh with local zero-weight vertex group"}
            # Applying a modifier replaces the mesh and invalidates RNA handles.
            remaining=obj.vertex_groups.get(group_name)
            if remaining is not None:obj.vertex_groups.remove(remaining)
    return result

def analysis_preview(obj,recipe):
    before=stats(obj,True)
    if not recipe:return obj,{"proposal_only":True,"before":before,"after":before,"recipe":{}}
    kept=copy_object(obj,"kept_preview");clean=apply_recipe(kept,recipe)
    # Exact kept geometry and original rejected face regions provide an explicitly labeled comparison.
    _,tri,_,_=arrays(obj);xyz,_,_,_=arrays(obj);centers=xyz[tri].mean(axis=1)
    inventory,labels=components(obj);known={c["id"]:i for i,c in enumerate(inventory)}
    selected=np.ones(len(tri),bool)
    if recipe.get("keep_components"):selected=np.isin(labels,[known[k] for k in recipe["keep_components"]])
    if recipe.get("remove_components"):selected&=~np.isin(labels,[known[k] for k in recipe["remove_components"]])
    for plane in recipe.get("planes",[]):
        dots=centers@np.array(plane["normal"])-plane["offset"]
        selected&=dots>=0 if plane["keep"]=="positive" else dots<=0
    green=color_material("kept",(0.05,.65,.15));red=color_material("removed",(.7,.04,.02))
    obj.data.materials.clear();obj.data.materials.append(green);obj.data.materials.append(red)
    for index,polygon in enumerate(obj.data.polygons):polygon.material_index=0 if selected[index] else 1
    bpy.data.objects.remove(kept,do_unlink=True)
    return obj,{"proposal_only":True,"before":before,"after":clean["after"],"recipe":recipe,
                "preview":"Original triangles colored by centroid for visibility only; numerical after stats and applied recipe use exact clipping.",
                "removed_triangle_centroid_count":int(np.count_nonzero(~selected)),"component_inventory":inventory}

def export_bundle(obj,out,parameters,*,verify_game_basis=False):
    require(parameters.get("allow_unknown_scale") is True,"UNKNOWN_PHYSICAL_SCALE: explicit allow_unknown_scale required")
    scale=float(parameters.get("scale",1));require(math.isfinite(scale) and scale>0,"INVALID_EXPORT_SCALE")
    xyz,tri,_,_=arrays(obj)
    obj.data.vertices.foreach_set("co",(xyz*scale).ravel());obj.data.update()
    roughness=float(parameters.get("roughness",.8));metallic=float(parameters.get("metallic",0))
    # Let the native exporter write the original color, normal and AO PNGs.
    # The game ORM is attached separately to preserve all four image hashes.
    orm=(Path(out)/"orm.png").is_file()
    final_material(obj,out,roughness,metallic,use_orm=False);active(obj)
    fmt=parameters.get("format","both");require(fmt in ("glb","obj","both"),"INVALID_EXPORT_FORMAT")
    # A user-specified uniform scale is intentional. Freeze the scaled mesh
    # before the exporter can validate or modify it in place.
    frozen = signature(obj, True) if verify_game_basis else None
    precision=None
    if fmt in ("glb","both"):
        obj["physical_scale_known"]=False;obj["allow_unknown_scale"]=True
        obj["scale_policy"]="Arbitrary numeric source units mapped to glTF metres by explicit scale, not measured physical scale"
        obj["source_to_gltf_column_major"]=[scale,0,0,0,0,0,-scale,0,0,scale,0,0,0,0,0,1]
        precision=export_gltf_preserving_basis(filepath=str(Path(out)/"asset.glb"),export_format="GLB",use_selection=True,
                                  export_texcoords=True,export_normals=True,export_tangents=True,export_materials="EXPORT",
                                  export_yup=True,export_apply=False,export_animations=False,export_extras=True,
                                  export_image_format="AUTO")
        if frozen is not None:
            require(signature(obj, True) == frozen, "GAME_EXPORT_CHANGED_MESH")
        if orm:
            from game_pbr import embed_orm
            embed_orm(Path(out)/"asset.glb",read_glb)
        gltf,_=read_glb(Path(out)/"asset.glb")
        for material in gltf.get("materials",[]):
            require("baseColorTexture" in material.get("pbrMetallicRoughness",{}),"GLB_COLOR_BINDING_MISSING")
            require("normalTexture" in material and "occlusionTexture" in material,"GLB_MAP_BINDING_MISSING")
    extras={}
    if orm:
        from game_pbr import CHANNELS
        final_material(obj,out,roughness,metallic)
        extras["orm"]={"path":"orm.png","channels":CHANNELS,"color_space":"Non-Color",
                       "obj_binding":"manual","gltf_binding":"metallicRoughnessTexture; separate occlusionTexture"}
    write(Path(out)/"export-metadata.json",{**extras,"physical_scale_known":False,"allow_unknown_scale":True,"scale":scale,
        "source_to_glTF_column_major":[scale,0,0,0,0,0,-scale,0,0,scale,0,0,0,0,0,1],
        "axes":"Source numeric frame interpreted as right-handed Blender Z-up; glTF right-handed +Y-up, +Z-front",
        "triangulation":"Final triangulation frozen before UV and bake","color":"captured_appearance sRGB",
        "normal":"OpenGL tangent +Y data, MikkTSpace","occlusion":"red channel, linear data","basis_export_precision":precision,
        "OBJ_limit":"OBJ/MTL map_Kd is portable; normal/AO sidecars are declared in metadata, not universally interpreted by OBJ importers"})
    return {"format":fmt,"scale":scale,"physical_scale_known":False,"allow_unknown_scale":True,"glb":"asset.glb" if fmt!="obj" else None,
            "obj":"model.obj","roundtrip":"required in separate Blender process","basis_export_precision":precision}

def validate_export(directory,out,criteria,request=None):
    directory=Path(directory);out=Path(out)
    previous=json.loads((directory/"result.json").read_text());native_reference=None
    orm=previous.get("bake",{}).get("maps",{}).get("ao",{}).get("orm")
    if orm:
        from game_pbr import verify_orm
        verify_orm(directory/"orm.png",orm)
    if previous.get('native_topology'):
        from quad_geometry import load_quad_state
        from quad_pipeline import tangent_execution_policy
        native_reference,source,native_mapping=load_quad_state(directory)
        execution_policy=tangent_execution_policy(request or {},source)
    else:
        source=load(directory,"reference")
        if previous.get('lod_metadata'):
            from quad_pipeline import tangent_execution_policy
            from lod_pipeline import check_lod_binding
            execution_policy=tangent_execution_policy(request or {},source)
            check_lod_binding(source,previous,request or {})
    before=stats(source);report={"status":"passed","geometry_before":before,"checks":[],"representations":{"pre_export":representation(source)}}
    if native_reference is not None or previous.get('lod_metadata'):report['execution_policy']=execution_policy
    if (directory/"asset.glb").is_file():
        gltf,binary=read_glb(directory/"asset.glb")
        report["representations"]["direct_glb"]=glb_representation(gltf,binary)
        require(all(p.get("mode",4)==4 for m in gltf["meshes"] for p in m["primitives"]),"GLB_NOT_TRIANGULATED")
        for material in gltf.get("materials",[]):
            require(material.get("alphaMode","OPAQUE")=="OPAQUE","GLB_NOT_OPAQUE")
            require("baseColorTexture" in material["pbrMetallicRoughness"] and "normalTexture" in material and "occlusionTexture" in material,"GLB_MAP_BINDINGS")
        old=set(bpy.data.objects);bpy.ops.import_scene.gltf(filepath=str(directory/"asset.glb"),import_pack_images=True)
        objects=[o for o in bpy.data.objects if o not in old and o.type=="MESH"];require(objects,"GLB_IMPORT_EMPTY")
        active(objects[0])
        for o in objects:o.select_set(True)
        if len(objects)>1:bpy.ops.object.join()
        imported=bpy.context.view_layer.objects.active;bpy.ops.object.transform_apply(location=True,rotation=True,scale=True);triangulate(imported)
        after=stats(imported);require(after["triangles"]==before["triangles"],"ROUNDTRIP_TRIANGLES_CHANGED")
        report["representations"]["glb_reimport"]=representation(imported)
        bound_error=max(np.max(np.abs(np.array(before[k])-np.array(after[k]))) for k in ("bounds_min","bounds_max"))/before["diagonal"]
        require(bound_error<=criteria["roundtrip_bounds_diagonal_max"],"ROUNDTRIP_TRANSFORM_CHANGED")
        comparison=compare(source,imported,criteria)
        require(all(comparison[k]["p95"]<=criteria["roundtrip_surface_p95_diagonal_max"] for k in ("high_to_low","low_to_high")),"ROUNDTRIP_SURFACE_CHANGED")
        uv=uv_check(imported,previous.get("uv",{}).get("resolution",2048),0,criteria)
        # The desktop representation below is rebuilt from the imported GLB and
        # its embedded maps, never the pre-export OBJ. Our exporter uses one PBR material.
        require(len(gltf["materials"])==1,"ROUNDTRIP_MATERIAL_LAYOUT")
        material=gltf["materials"][0];embedded_maps={}
        bindings={"color":material["pbrMetallicRoughness"]["baseColorTexture"],
                  "normal":material["normalTexture"],"ao":material["occlusionTexture"]}
        if orm:
            pbr=material["pbrMetallicRoughness"]
            bindings["orm"]=pbr.get("metallicRoughnessTexture",{})
            require("index" in bindings["orm"] and bindings["orm"].get("texCoord",0)==0 and
                    pbr.get("metallicFactor",1)==pbr.get("roughnessFactor",1)==1,"GLB_ORM_BINDING_MISSING")
        for kind,binding in bindings.items():
            texture=gltf["textures"][binding["index"]];image=gltf["images"][texture["source"]]
            require(image["mimeType"]=="image/png","ROUNDTRIP_MAP_FORMAT")
            view=gltf["bufferViews"][image["bufferView"]];offset=view.get("byteOffset",0)
            (out/(kind+".png")).write_bytes(binary[offset:offset+view["byteLength"]])
            embedded_maps[kind]={"path":kind+".png","sha256":sha(out/(kind+".png")),"source":"GLB embedded image bufferView"}
        roughness=material["pbrMetallicRoughness"].get("roughnessFactor",1)
        metallic=material["pbrMetallicRoughness"].get("metallicFactor",1)
        if orm:
            verify_orm(out/"orm.png",orm)
            shader=next((n for n in imported.data.materials[0].node_tree.nodes if n.type=="BSDF_PRINCIPLED"),None)
            require(shader and all(shader.inputs[s].is_linked for s in ("Metallic","Roughness")),
                    "GLB_REIMPORT_ORM_NOT_LINKED")
            report["checks"].append("GLB ORM hash, linear channel factors and independent shader connections")
            roughness=previous["display"]["material"]["roughness"]
            metallic=previous["display"]["material"]["metallic"]
        final_material(imported,out,roughness,metallic)
        basis = None
        if previous.get("export", {}).get("game_basis_frozen"):
            require(len(arrays(imported)[1]) == previous["statistics"]["triangles"], "GAME_GLB_FACE_COUNT")
            basis = glb_viewer_basis(imported, gltf, binary)
        report["display"]=export_obj(imported,out,tangents=True,viewer_basis=basis)
        report["display"]["material"]={"color":"color.png","normal":"normal.png","ao":"ao.png",
            "roughness":roughness,"metallic":metallic,"normal_convention":"OpenGL","color_interpretation":"captured_appearance"}
        if orm:report["display"]["material"]["orm"]="orm.png"
        report["display"]["provenance"]="Separate-process GLB reimport and embedded maps"
        report["representations"]["viewer"]={"geometry_vertices":len(imported.data.vertices),"corners":after["triangles"]*3,
            "triangles":after["triangles"],"render_vertices":after["triangles"]*3,
            "scope":"Viewer OBJ position records from GLB reimport; native viewer expands OBJ face corners into GPU vertices",
            "boundary_scope":"GPU corner buffers have no editable topology; these counts are not physical holes"}
        report["embedded_maps"]=embedded_maps
        report.update(glb_document={"meshes":len(gltf["meshes"]),"materials":len(gltf["materials"]),"images":len(gltf["images"]),
                        "embedded_buffers":True,"embedded_images":True,"material_bindings":[{"base_color":m["pbrMetallicRoughness"]["baseColorTexture"],"normal":m["normalTexture"],"occlusion":m["occlusionTexture"]} for m in gltf["materials"]]},
                      geometry_after=after,bounds_error_diagonal=bound_error,surface_error=comparison,uv=uv)
        report["previews"]=render_previews(imported,out)
        if orm:report["glb_document"]["material_bindings"][0]["metallic_roughness"]=bindings["orm"]
        report["checks"]+=["self-contained GLB","separate-process Blender reimport","surface/bounds/triangle/UV checks","color/normal/AO material bindings","local final render"]
    else:report["previews"]=[]
    # Independently import the portable OBJ/MTL bundle, not merely check a lone OBJ path.
    objdir=out/"obj-check";objdir.mkdir()
    for p in directory.iterdir():
        if p.suffix.lower() in (".obj",".mtl",".png",".jpg"):shutil.copy2(p,objdir/p.name)
    state=directory/"state.blend"
    old=set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=str(objdir/"model.obj"),forward_axis="Y",up_axis="Z",use_split_objects=False,use_split_groups=False)
    imported_obj=[o for o in bpy.data.objects if o not in old and o.type=="MESH"];require(imported_obj,"OBJ_REIMPORT_EMPTY")
    require(sum(stats(o)["triangles"] for o in imported_obj)==before["triangles"],"OBJ_TRIANGLES_CHANGED")
    report["obj_material_inventory"]=[material_inventory(o) for o in imported_obj]
    require(len(imported_obj)==1,"EDITABLE_OBJ_OBJECT_LAYOUT")
    editable=imported_obj[0];editable_stats=stats(editable)
    require(editable_stats["vertices"]==before["vertices"] and editable_stats["boundary_edges"]==before["boundary_edges"],"EDITABLE_OBJ_CONNECTIVITY_CHANGED")
    report["representations"]["editable_obj_reimport"]=representation(editable)
    report["editable_obj_contract"]={"status":"passed","path":"model.obj","scope":"original geometric position indices plus separate corner UV/normals, not the render viewer buffer",
        "geometry_vertices":before["vertices"],"index_boundary_edges":before["boundary_edges"]}
    if "display" not in report:
        active(imported_obj[0])
        for obj in imported_obj:obj.select_set(True)
        if len(imported_obj)>1:bpy.ops.object.join()
        imported=bpy.context.view_layer.objects.active;bpy.ops.object.transform_apply(location=True,rotation=True,scale=True);triangulate(imported)
        after=stats(imported)
        bound_error=max(np.max(np.abs(np.array(before[k])-np.array(after[k]))) for k in ("bounds_min","bounds_max"))/before["diagonal"]
        require(bound_error<=criteria["roundtrip_bounds_diagonal_max"],"OBJ_ROUNDTRIP_TRANSFORM_CHANGED")
        comparison=compare(source,imported,criteria)
        require(all(comparison[k]["p95"]<=criteria["roundtrip_surface_p95_diagonal_max"] for k in ("high_to_low","low_to_high")),"OBJ_ROUNDTRIP_SURFACE_CHANGED")
        report.update(geometry_after=after,bounds_error_diagonal=bound_error,surface_error=comparison,
                      uv=uv_check(imported,previous.get("uv",{}).get("resolution",2048),0,criteria))
        for kind in ("color","normal","ao"):shutil.copy2(directory/(kind+".png"),out/(kind+".png"))
        if orm:shutil.copy2(directory/"orm.png",out/"orm.png")
        material=previous["display"]["material"];final_material(imported,out,material.get("roughness",.8),material.get("metallic",0))
        report["display"]=export_obj(imported,out,tangents=True)
        report["display"].update(material=material,provenance="Separate-process portable OBJ reimport and declared map sidecars")
        report["representations"]["viewer"]={"geometry_vertices":len(imported.data.vertices),"corners":after["triangles"]*3,
            "triangles":after["triangles"],"render_vertices":after["triangles"]*3,"scope":"Viewer expands the reimported OBJ corners; editable OBJ remains separate"}
        report["previews"]=render_previews(imported,out)
    report["checks"].append("portable OBJ/MTL and texture reimport")
    if native_reference is not None:
        from quad_pipeline import validate_quad_bundle
        validate_quad_bundle(directory,out,previous,native_reference,source,report)
    write(out/"roundtrip-report.json",report)
    return report

def main(request_path):
    request=json.loads(Path(request_path).read_text(encoding="utf-8-sig"))
    operation=request["operation"];out=Path(request["output_directory"]).resolve()
    require(not out.exists() or not any(out.iterdir()),"NEW_OUTPUT_DIRECTORY_REQUIRED")
    out.mkdir(parents=True,exist_ok=True);started=time.monotonic()
    criteria=json.loads(CRITERIA.read_text())
    result={"schema_version":1,"state":"running","operation":operation,"algorithm":VERSION,"blender_version":bpy.app.version_string,
            "criteria_sha256":sha(CRITERIA),"source_artifact_id":request.get("source_artifact_id"),
            "source_manifest_sha256":request.get("source_manifest_sha256"),"parameters":request.get("params",{}),
            "physical_scale_known":False,"quality_status":"passed","warnings":[],"files":{}}
    write(out/"result.json",result)
    try:
        clear();params=request.get("params",{})
        if operation=='unwrap_uv' and params.get('uv_profile')=='smart66-clearance-v1':
            origin=json.loads((Path(request['source_directory'])/'result.json').read_text(encoding='utf-8-sig'))
            require(origin.get('kind')=='optimized_mesh' and origin.get('lod_metadata') and not origin.get('native_topology'),
                'UV_CLEARANCE_REQUIRES_OPTIMIZED_TRIANGLE_LOD')
            require(params.get('required_padding_px',params.get('padding_px'))==params.get('padding_px'),'UV_REQUIRED_PADDING_ALIAS_CONFLICT')
        if operation=="probe":
            scene=bpy.context.scene;scene.render.engine="CYCLES";scene.cycles.use_denoising=False
            result.update(kind="capability_probe",device=choose_device(params.get("device_policy","gpu_required"),False),
                          validation={"status":"passed","previews":[]},warning="Capability only; actual bake qualification separate")
        elif operation=="validate_export":
            result.update(kind="export_validation",validation=validate_export(request["source_directory"],out,criteria,request))
        elif operation in ('validate_lod_bundle','package_lod_bundle'):
            from lod_bundle import process_bundle
            result=process_bundle(request,out,result,criteria)
        elif operation=='lod_optimize':
            from lod_pipeline import optimize_level
            result=optimize_level(request,out,result,criteria,optimize)
        elif operation=='remesh_quad' or (Path(request['source_directory'],'result.json').is_file() and
                json.loads(Path(request['source_directory'],'result.json').read_text(encoding='utf-8-sig')).get('native_topology')):
            from quad_pipeline import process_quad
            source_result=Path(request['source_directory'])/'result.json'
            inherited=json.loads(source_result.read_text(encoding='utf-8-sig')) if source_result.is_file() else {}
            result=process_quad(request,out,result,criteria,inherited,export_bundle)
        else:
            inherited={}
            obj=load(request["source_directory"]);result["source_materials"]=material_inventory(obj)
            source_result=Path(request["source_directory"])/"result.json"
            if source_result.is_file():
                inherited=json.loads(source_result.read_text(encoding="utf-8-sig"))
                result["source_quality_status"]=inherited.get("quality_status","not_reported")
            if inherited.get('lod_metadata'):
                from lod_pipeline import lod_bake_binding,check_lod_binding
                from quad_pipeline import tangent_execution_policy
                result['lod_metadata']=inherited['lod_metadata']
                result['attribution']=inherited.get('attribution',{})
                if inherited.get('optimization'):result['optimization']=inherited['optimization']
                if operation in ('bake_textures','export_asset'):
                    result['execution_policy']=tangent_execution_policy(request,obj)
            before=stats(obj);result["source_statistics"]=before
            if (operation in ("bake_textures", "export_asset")
                    and (params.get("game_sparse_transfer") or inherited.get("parameters", {}).get("game_sparse_transfer"))):
                from quad_pipeline import tangent_execution_policy
                result["execution_policy"] = tangent_execution_policy(request, obj)
            if operation=="analyze_mesh":
                result["kind"]="mesh_analysis";result["analysis"]=stats(obj,True)
                result["representations"]={"source":representation(obj,include_render=before["triangles"]<=500000)}
                obj,proposal=analysis_preview(obj,params.get("recipe",{}));result["proposal"]=proposal
            elif operation=="prepare_mesh":
                result["kind"]="prepared_mesh";result["cleanup"]=apply_recipe(obj,params.get("recipe",{}))
                result["warnings"]+=quality_warnings(before,result["cleanup"]["after"])
            elif operation=="optimize_mesh":
                result["kind"]="optimized_mesh"
                result["optimization"]=optimize(obj,params["triangle_budget"],criteria,
                    protected_vertices=params.get("game_protected_vertices"),game_guard=params.get("game_tangent_guard",False),
                    game_detail_baseline=params.get("game_detail_baseline",False),
                    game_adaptive=params.get("game_adaptive",False))
                result["quality_status"]=result["optimization"].get("quality_status","passed");result["warnings"]+=result["optimization"]["warnings"]
            elif operation=="unwrap_uv":
                result["kind"]="uv_mesh";resolution=int(params.get("resolution",2048));padding=int(params.get("padding_px",8))
                require(resolution in (256,512,1024,2048,4096,8192),"UNSUPPORTED_RESOLUTION")
                result["representations"]={"source":representation(obj,resolution)}
                try:result["uv"]=apply_profile(obj,resolution,padding,criteria,params.get("uv_profile","legacy-smart66-v1"),params.get("shading_policy","preserve"),
                    packing_guard_px=params.get('packing_guard_px'),bake_dilation_px=params.get('bake_dilation_px'))
                except ValueError as error:
                    result["uv_failure"]={**getattr(error,"uv_profile_diagnostics",{}),"validation":getattr(error,"uv_report",{})}
                    save_state(obj,out);result["uv_failure"]["preview"]=uv_preview(obj,out)
                    raise
                if params.get("game_atlas") == "game-atlas-v1":
                    from game_atlas import select_layout
                    result["uv"] = select_layout(obj, resolution, padding, criteria, result["uv"])
                if (inherited.get("parameters", {}).get("game_tangent_guard")
                        and result["uv"]["shading_policy"] == "preserve" and not inherited.get("lod_metadata")):
                    from game_slivers import stabilize_game_tangents
                    stabilize_game_tangents(obj, result["uv"])
                result["representations"]["after_uv"]=representation(obj,resolution)
                result["uv"]["preview"]=uv_preview(obj,out)
                result["warnings"].append("New UV geometry requires a bake; original texture preview is not the transferred captured color.")
            elif operation=="bake_textures":
                result["kind"]="baked_mesh";high=load(request["high_directory"],"prepared_high")
                result["high_materials"]=material_inventory(high)
                required_padding=int(params.get('padding_px',8))
                if inherited.get('uv',{}).get('profile')=='smart66-clearance-v1':
                    from uv_clearance import check_final
                    stored=inherited['uv']['clearance'];required_padding=stored['required_padding_px']
                    require(int(params.get('padding_px',8))==stored['bake_dilation_px'],'UV_BAKE_DILATION_BINDING_MISMATCH')
                    require(int(params.get('resolution',2048))==inherited['uv']['resolution'],'UV_BAKE_RESOLUTION_BINDING_MISMATCH')
                    _,historical,complete=check_final(obj,inherited['uv']['resolution'],required_padding,stored['packing_guard_px'],criteria)
                    require(historical['status']=='passed' and complete['status']=='passed','UV_BAKE_CLEARANCE_FAILED')
                result["uv"]={**inherited.get("uv",{}),**uv_check(obj,int(params.get("resolution",2048)),required_padding,criteria)}
                if inherited.get('uv',{}).get('profile')=='smart66-clearance-v1':result['uv']['bake_dilation_pixels']=stored['bake_dilation_px']
                result["uv"]["diagnostics"]=uv_metrics(obj,int(params.get("resolution",2048)))
                copy_uv_preview(request["source_directory"],out,result["uv"])
                result["representations"]={"source":inherited.get("representations",{}).get("source",{}),"after_uv":representation(obj)}
                lod_binding=lod_bake_binding(obj,inherited['lod_metadata'],request,inherited.get('uv')) if inherited.get('lod_metadata') else None
                result["bake"]=bake_maps(high,obj,out,params,criteria,request.get("reuse_directory"),
                    binding_identity=lod_binding,binding_kind='lod_binding' if lod_binding else 'quad_binding')
                if lod_binding:result['bake']['lod_binding']=lod_bake_binding(obj,inherited['lod_metadata'],request,inherited.get('uv'))
                if result["bake"]["normal_validation"]["aliasing_quality_limited"]:
                    result["quality_status"]="quality_limited"
                    result["warnings"].append("Normal texel directions pass; finite-resolution normal detail versus continuous high-poly exceeds the fixed angular criterion. "+
                        ("No smoothing was applied during this bake; LOD shading was fixed at geometry generation." if inherited.get('lod_metadata') else "No geometry or shading smoothing was applied."))
                bpy.data.objects.remove(high,do_unlink=True)
                bpy.ops.outliner.orphans_purge(do_local_ids=True,do_linked_ids=False,do_recursive=True)
                result["representations"]["bake"]=representation(obj)
            elif operation=="export_asset":
                result["kind"]="asset_export"
                previous=json.loads((Path(request["source_directory"])/"result.json").read_text())
                result["bake_contract_validation"]=check_bake_signature(obj,previous)
                if inherited.get('lod_metadata'):
                    result['bake_contract_validation']['lod_binding']=check_lod_binding(obj,inherited,request)
                for kind in ("color","normal","ao","mask"):
                    source=Path(request["source_directory"])/(kind+".png");require(source.is_file(),"BAKED_MAP_MISSING: "+kind);shutil.copy2(source,out/source.name)
                orm=previous.get("bake",{}).get("maps",{}).get("ao",{}).get("orm")
                if orm:
                    from game_pbr import verify_orm
                    shutil.copy2(Path(request["source_directory"])/"orm.png",out/"orm.png")
                    verify_orm(out/"orm.png",orm)
                game_export = bool(inherited.get("parameters", {}).get("game_sparse_transfer"))
                result["export"]=export_bundle(obj,out,params,verify_game_basis=game_export)
                if game_export:
                    if float(params.get("scale", 1)) == 1:
                        check_bake_signature(obj, previous)
                    result["export"]["game_basis_frozen"] = True
                result["bake"]=previous.get("bake",{});result["uv"]=previous.get("uv",{})
                copy_uv_preview(request["source_directory"],out,result["uv"])
                result["representations"]={**previous.get("representations",{}),"pre_export":representation(obj)}
                if (out/"asset.glb").is_file():
                    gltf,binary=read_glb(out/"asset.glb");result["representations"]["direct_glb"]=glb_representation(gltf,binary)
                result["representations"]["editable_obj"]={**representation(obj),"path":"model.obj","scope":"Editable native geometric connectivity with separate corner indices; not viewer render data"}
                result["export"].update(editable_obj="model.obj",editable_obj_contract="native position indices + separate corner UV/normals",render_obj="separate validator display representation")
            else:raise ValueError("UNSUPPORTED_OPERATION")
            result["statistics"]=stats(obj);result["geometry_sha256"]=hash_geometry(obj);result["uv_sha256"]=hash_uv(obj)
            result["display"]=export_obj(obj,out,tangents=result["kind"] in ("baked_mesh","asset_export"))
            if result["kind"] in ("baked_mesh","asset_export"):
                result["display"]["material"]={"color":"color.png","normal":"normal.png","ao":"ao.png","roughness":params.get("roughness",.8),
                    "metallic":params.get("metallic",0),"normal_convention":"OpenGL","color_interpretation":"captured_appearance"}
                if result["bake"]["maps"]["ao"].get("orm"):
                    result["display"]["material"]["orm"]="orm.png"
            save_state(obj,out)
            if result.get('uv',{}).get('profile')=='smart66-clearance-v1':
                from uv_clearance import verify_serialized
                verify_serialized(obj,out,result['uv'],criteria)
            modes=("solid","wireframe","captured","final") if result["kind"] in ("baked_mesh","asset_export") else ("solid","wireframe","captured")
            result["validation"]={"status":"passed","previews":render_previews(obj,out,modes),"scope":"native mesh, map and local preview checks; export requires separate-process roundtrip"}
            if result.get("uv",{}).get("preview"):
                result["validation"]["previews"].append({"path":result["uv"]["preview"],"mode":"uv","width":1024,"height":1024})
            result["quality"]=build_quality(operation,result,inherited,request.get("source_artifact_id"))
            result["quality_status"]=result["quality"]["aggregate_status"]
        result["state"]="completed";result["wall_seconds"]=time.monotonic()-started
    except Exception as error:
        if hasattr(error,'preflight'):result['remesh_preflight']=error.preflight
        if hasattr(error,'solver_coordinate_policy'):result['solver_coordinate_policy']=error.solver_coordinate_policy
        if hasattr(error,'operator_return'):result['operator_return']=error.operator_return
        prefix=str(error).split(":",1)[0]
        code=prefix if isinstance(error,ValueError) and re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}",prefix) else "PROCESSING_FAILED"
        result.update(state="failed",error_code=code,error=str(error),traceback=traceback.format_exc(),wall_seconds=time.monotonic()-started)
        raise
    finally:
        result["files"]={str(p.relative_to(out)).replace("\\","/"):sha(p) for p in sorted(out.rglob("*")) if p.is_file() and p.name!="result.json"}
        write(out/"result.json",result)
        print("OBLIQFORGE_PROCESSING_RESULT",str(out/"result.json"),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--request",required=True)
    args=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    main(args.request)

