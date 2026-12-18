"""Portable own-artifact IO, material inventory and deterministic OBJ corner ordering."""
import importlib,json, math, shutil, struct
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector, Matrix, Color
from geometry import active,arrays,require,sha,write,triangulate,stats

def export_gltf_preserving_basis(**arguments):
    # This pinned exporter rounds normals/tangents to four decimals before
    # deduplication. Preserve the float32 bake basis in this process only.
    module=importlib.import_module("io_scene_gltf2.blender.exp.primitive_extract")
    original=module.ROUNDING_DIGIT
    require(original==4,"UNSUPPORTED_EXPORTER_PRECISION_POLICY")
    try:
        module.ROUNDING_DIGIT=8
        bpy.ops.export_scene.gltf(**arguments)
    finally:module.ROUNDING_DIGIT=original
    return {"profile":"preserve-float32-basis-v1","upstream_decimal_rounding":original,"process_local_decimal_rounding":8,
            "installed_files_modified":False,"restored_after_export":True,"exporter_source_sha256":sha(module.__file__),
            "reason":"Avoid rounding the baked normal/tangent basis to four decimal places or merging distinct corner attributes"}

def clear():
    bpy.ops.object.select_all(action="SELECT");bpy.ops.object.delete(use_global=False)

def load(directory,name="asset"):
    directory=Path(directory)
    if (directory/"state.blend").is_file():
        with bpy.data.libraries.load(str(directory/"state.blend"),link=False) as (src,dst):
            require("asset" in src.objects,"STATE_OBJECT_MISSING")
            dst.objects=["asset"]
        obj=dst.objects[0];bpy.context.scene.collection.objects.link(obj)
    else:
        objpath=directory/("master.obj" if (directory/"master.obj").is_file() else "model.obj")
        require(objpath.is_file(),"SOURCE_MESH_MISSING")
        before=set(bpy.data.objects)
        bpy.ops.wm.obj_import(filepath=str(objpath),forward_axis="Y",up_axis="Z",use_split_objects=False,use_split_groups=False)
        found=[o for o in bpy.data.objects if o not in before and o.type=="MESH"]
        require(found,"SOURCE_MESH_EMPTY")
        active(found[0])
        for o in found:o.select_set(True)
        if len(found)>1:bpy.ops.object.join()
        obj=bpy.context.view_layer.objects.active
        bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
    obj.name=name;active(obj);triangulate(obj)
    return obj

def material_inventory(obj):
    _,tri,_,assignment=arrays(obj);result=[]
    for i,slot in enumerate(obj.material_slots):
        material=slot.material;require(material is not None,"MATERIAL_MISSING")
        images=[]
        if material.use_nodes:
            for node in material.node_tree.nodes:
                if node.type=="TEX_IMAGE" and node.image:
                    im=node.image
                    if im.packed_file is None:
                        path=Path(bpy.path.abspath(im.filepath));require(path.is_file(),"TEXTURE_MISSING: "+str(path))
                        digest=sha(path)
                    else:digest="packed"
                    require(im.size[0]>0 and im.size[1]>0,"TEXTURE_UNDECODABLE")
                    images.append({"name":im.name,"path":im.filepath,"sha256":digest,"width":im.size[0],"height":im.size[1],
                                   "color_space":im.colorspace_settings.name})
        result.append({"slot":i,"name":material.name,"triangles":int(np.count_nonzero(assignment==i)),"images":images})
    require(result,"MATERIALS_MISSING")
    return result

def source_color_input(material):
    """Blender imports glTF unlit base color on an Emission node."""
    if not material.use_nodes:
        return None
    nodes = material.node_tree.nodes
    for kind, name in (("BSDF_PRINCIPLED", "Base Color"), ("EMISSION", "Color")):
        shader = next((node for node in nodes if node.type == kind), None)
        if shader is not None:
            return shader.inputs[name]
    return None

def display_color(material):
    """Resolve the color input only. Normal, roughness and AO are never albedo."""
    socket = source_color_input(material)
    if socket is None:
        return None, material.diffuse_color[:3]
    if not socket.is_linked:
        return None, socket.default_value[:3]
    factor = (1.0, 1.0, 1.0)
    # Blender's glTF importer uses an RGBA Multiply for baseColorFactor and
    # another Multiply for vertex color. OBJ/MTL can represent a constant tint.
    while socket.is_linked:
        node = socket.links[0].from_node
        if node.type == "TEX_IMAGE":
            return node.image, factor
        if (node.type != "MIX" or node.data_type != "RGBA" or node.blend_type != "MULTIPLY"
                or node.inputs[0].is_linked or node.inputs[0].default_value != 1.0):
            break
        socket, tint = node.inputs[6], node.inputs[7]
        if not tint.is_linked:
            factor = tuple(a*b for a,b in zip(factor, tint.default_value[:3]))
    return None, material.diffuse_color[:3]

def diffuse_image(material):
    return display_color(material)[0]

def color_material(name,color):
    mat=bpy.data.materials.new(name);mat.use_nodes=True
    bsdf=mat.node_tree.nodes.get("Principled BSDF");bsdf.inputs["Base Color"].default_value=(*color,1)
    image=bpy.data.images.new(name+"_map",width=4,height=4,alpha=False)
    image.generated_color=(*color,1);image.colorspace_settings.name="sRGB"
    tex=mat.node_tree.nodes.new("ShaderNodeTexImage");tex.image=image
    mat.node_tree.links.new(tex.outputs["Color"],bsdf.inputs["Base Color"])
    return mat

def glb_viewer_basis(obj, document, binary):
    """Read the baked corner frames from our GLB after checking the actual import order."""
    from diagnostics import accessor, corner_data, invalid_tangent_corners
    primitives = [p for mesh in document["meshes"] for p in mesh["primitives"]]
    require(len(primitives) == 1, "GAME_GLB_PRIMITIVE_LAYOUT")
    primitive = primitives[0]
    attrs = primitive["attributes"]
    indices = accessor(document, binary, primitive["indices"]).reshape(-1)
    xyz, faces, loops, _, imported_normals, imported_uv, imported_tangents = corner_data(obj, True)
    require(indices.size == faces.size, "GAME_GLB_CORNER_COUNT")

    def corners(key):
        values = accessor(document, binary, attrs[key])[indices]
        if key == "TEXCOORD_0":
            values[:, 1] = 1 - values[:, 1]
        else:
            # Invert the right-handed glTF Y-up rotation. Preserve tangent.w.
            values[:, [1, 2]] = values[:, [2, 1]]
            values[:, 1] *= -1
        return values

    require(np.array_equal(corners("POSITION"), xyz[faces.ravel()]), "GAME_GLB_IMPORT_POSITION_ORDER")
    require(np.array_equal(corners("TEXCOORD_0"), imported_uv[loops.ravel()]), "GAME_GLB_IMPORT_UV_ORDER")
    normals, tangents = corners("NORMAL"), corners("TANGENT")
    require(not invalid_tangent_corners(normals, tangents).any(), "GAME_GLB_INVALID_BASIS")
    return normals, tangents, {
        "source": "GLB NORMAL and TANGENT accessors in verified imported position and UV order",
        "corners": len(indices), "invalid_serialized_corners": 0,
        "invalid_regenerated_corners": int(invalid_tangent_corners(imported_normals, imported_tangents).sum()),
    }


def export_obj(obj,out,tangents=False,*,viewer_basis=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    mesh=obj.data;xyz,tri,loops,materials=arrays(obj)
    require(mesh.uv_layers.active is not None,"UV_MISSING_FOR_DISPLAY")
    uv=np.empty(len(mesh.loops)*2,np.float32);mesh.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
    normals=np.empty(len(mesh.corner_normals)*3,np.float32);mesh.corner_normals.foreach_get("vector",normals);normals=normals.reshape(-1,3)
    require(len(normals)==len(mesh.loops),"NORMAL_LAYOUT")
    slot_names=[];mtl=[]
    for i,slot in enumerate(obj.material_slots):
        mat=slot.material;name=f"material_{i:03d}";slot_names.append(name)
        image,rgb=display_color(mat)
        kd="Kd 1 1 1"
        if image is None:
            # Byte-backed generated images take encoded samples. Shader socket
            # constants are scene-linear, like the input to the Cycles bake.
            image=bpy.data.images.new(name+"_constant",width=4,height=4,alpha=False)
            image.colorspace_settings.name="sRGB"
            image.generated_color=(*Color(rgb).from_scene_linear_to_srgb(),1)
        else:
            kd="Kd %.9g %.9g %.9g" % tuple(rgb)
        target=out/f"source_material_{i:03d}.png"
        # Load before changing filepath: newly loaded final maps are lazy in Blender.
        if image.packed_file is None:image.pack()
        image.filepath_raw=str(target);image.file_format="PNG";image.save()
        mtl.extend([f"newmtl {name}","Ka 0 0 0",kd,"Ks 0 0 0","d 1.000000",f"map_Kd {target.name}",""])
    (out/"model.mtl").write_text("\n".join(mtl),encoding="utf-8")
    ordered=loops.reshape(-1)
    corner_uv=uv[ordered];corner_normals=normals[ordered]
    if viewer_basis is not None:
        corner_normals,packed,basis_info=viewer_basis
        require(tangents and corner_normals.shape==(len(ordered),3) and packed.shape==(len(ordered),4),
                "INVALID_VIEWER_BASIS_LAYOUT")
    with (out/"model.obj").open("w",encoding="ascii",newline="\n",buffering=1024*1024) as stream:
        stream.write("# ObliqForge source frame, right handed, numeric scale unknown\nmtllib model.mtl\n")
        np.savetxt(stream,xyz,fmt="v %.9g %.9g %.9g")
        np.savetxt(stream,corner_uv,fmt="vt %.9g %.9g")
        np.savetxt(stream,corner_normals,fmt="vn %.9g %.9g %.9g")
        current=-1
        for index,face in enumerate(tri):
            mat=int(materials[index]);require(0<=mat<len(slot_names),"MATERIAL_INDEX")
            if mat!=current:stream.write("usemtl "+slot_names[mat]+"\n");current=mat
            base=index*3+1
            stream.write(f"f {face[0]+1}/{base}/{base} {face[1]+1}/{base+1}/{base+1} {face[2]+1}/{base+2}/{base+2}\n")
    result={"obj":"model.obj","source_frame":"source OBJ numeric coordinates, identity","physical_scale_known":False}
    if tangents and viewer_basis is None:
        mesh.calc_tangents(uvmap=mesh.uv_layers.active.name)
        tangent=np.empty(len(mesh.loops)*3,np.float32);mesh.loops.foreach_get("tangent",tangent)
        signs=np.empty(len(mesh.loops),np.float32);mesh.loops.foreach_get("bitangent_sign",signs)
        packed=np.column_stack((tangent.reshape(-1,3)[ordered],signs[ordered])).astype("<f4")
    if tangents:
        if viewer_basis is not None:
            result["basis"]=basis_info
        packed.astype("<f4",copy=False).tofile(out/"viewer-tangents.bin")
        result.update(tangents="viewer-tangents.bin",tangent_format="float32le xyzw per OBJ face corner; w=bitangent_sign")
    return result

def save_state(obj,out):
    obj.name="asset"
    for mat in obj.data.materials:
        if mat and mat.use_nodes:
            for node in mat.node_tree.nodes:
                if node.type=="TEX_IMAGE" and node.image:
                    if node.image.packed_file is None:node.image.pack()
    bpy.data.libraries.write(str(Path(out)/"state.blend"),{obj},path_remap="RELATIVE_ALL",fake_user=True,compress=True)

def final_material(obj,out,roughness=.8,metallic=0,*,use_orm=True):
    out=Path(out);mat=bpy.data.materials.new("Captured_appearance");mat.use_nodes=True
    tree=mat.node_tree;bsdf=tree.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value=roughness;bsdf.inputs["Metallic"].default_value=metallic
    color_node=None
    for kind in ("color","normal","ao"):
        path=out/(kind+".png")
        if not path.is_file():continue
        image=bpy.data.images.load(str(path),check_existing=False);image.colorspace_settings.name="sRGB" if kind=="color" else "Non-Color"
        tex=tree.nodes.new("ShaderNodeTexImage");tex.image=image;tex.label=kind
        if kind=="color":
            tree.links.new(tex.outputs["Color"],bsdf.inputs["Base Color"]);color_node=tex
        elif kind=="normal":
            n=tree.nodes.new("ShaderNodeNormalMap");n.space="TANGENT";tree.links.new(tex.outputs["Color"],n.inputs["Color"]);tree.links.new(n.outputs["Normal"],bsdf.inputs["Normal"])
        else:
            group=bpy.data.node_groups.new("glTF Material Output","ShaderNodeTree")
            group.interface.new_socket(name="Occlusion",in_out="INPUT",socket_type="NodeSocketFloat")
            node=tree.nodes.new("ShaderNodeGroup");node.node_tree=group;tree.links.new(tex.outputs["Color"],node.inputs["Occlusion"])
    if use_orm and (out/"orm.png").is_file():
        from game_pbr import bind_material
        bind_material(tree,bsdf,out/"orm.png")
    obj.data.materials.clear();obj.data.materials.append(mat)
    for p in obj.data.polygons:p.material_index=0
    if color_node:tree.nodes.active=color_node
    return mat

def render_previews(obj,out,modes=("solid","wireframe","captured","final")):
    out=Path(out);folder=out/"previews";folder.mkdir(parents=True,exist_ok=True)
    scene=bpy.context.scene
    for other in scene.objects:
        if other.type=="MESH":other.hide_render=other!=obj
    xyz,tri,_,_=arrays(obj);minimum=xyz.min(axis=0);maximum=xyz.max(axis=0);center=(minimum+maximum)*.5
    diagonal=float(np.linalg.norm(maximum-minimum))
    camera_data=bpy.data.cameras.new("preview_camera");camera=bpy.data.objects.new("preview_camera",camera_data);scene.collection.objects.link(camera)
    camera.location=Vector(center)+Vector((1,-1,.65)).normalized()*diagonal*1.4
    camera.rotation_euler=(Vector(center)-camera.location).to_track_quat("-Z","Y").to_euler()
    camera_data.type="ORTHO";camera_data.ortho_scale=diagonal*1.1;camera_data.clip_end=diagonal*20;scene.camera=camera
    scene.render.resolution_x=640;scene.render.resolution_y=640;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG";scene.view_settings.view_transform="Standard"
    scene.world.color=(.12,.12,.12)
    # Only previews use lights; captured color bake never uses this scene illumination.
    lights=[]
    for location,energy in [((1,-2,3),1000),((-2,-1,1),500)]:
        data=bpy.data.lights.new("preview_area","AREA");data.energy=energy*diagonal*diagonal/10;data.shape="DISK";data.size=diagonal
        light=bpy.data.objects.new("preview_area",data);scene.collection.objects.link(light)
        light.location=Vector(center)+Vector(location)*diagonal;light.rotation_euler=(Vector(center)-light.location).to_track_quat("-Z","Y").to_euler();lights.append(light)
    active(obj);results=[]
    for mode in modes:
        preview_links=[];wire=None
        saved_materials=None;temporary_materials=[]
        if mode in ('neutral_normal','neutral_no_normal'):
            saved_materials=list(obj.data.materials)
            for index,original in enumerate(saved_materials):
                material=original.copy();temporary_materials.append(material);obj.data.materials[index]=material
                tree=material.node_tree;bsdf=next(n for n in tree.nodes if n.type=='BSDF_PRINCIPLED')
                for link in list(bsdf.inputs['Base Color'].links):tree.links.remove(link)
                bsdf.inputs['Base Color'].default_value=(.45,.45,.45,1)
                if mode=='neutral_no_normal':
                    for link in list(bsdf.inputs['Normal'].links):tree.links.remove(link)
        if mode in ("solid","wireframe","captured"):
            scene.render.engine="BLENDER_WORKBENCH";scene.display.shading.light="STUDIO" if mode!="captured" else "FLAT"
            scene.display.shading.color_type="TEXTURE" if mode=="captured" else "SINGLE"
            scene.display.shading.show_shadows=False;obj.show_wire=mode=="wireframe";obj.show_all_edges=mode=="wireframe"
            if mode=="wireframe":
                wire=obj.modifiers.new("Preview_only_wireframe","WIREFRAME")
                wire.thickness=diagonal*.0003;wire.use_replace=True;wire.use_even_offset=False
        else:
            scene.render.engine="CYCLES";scene.cycles.device="CPU";scene.cycles.samples=16;scene.cycles.use_denoising=False
            # Preview-only AO shading. Stored captured color and exported baseColor stay unmultiplied.
            for material in obj.data.materials:
                if not material.use_nodes:continue
                tree=material.node_tree;bsdf=next((n for n in tree.nodes if n.type=="BSDF_PRINCIPLED"),None)
                group=next((n for n in tree.nodes if n.type=="GROUP" and n.node_tree.name.startswith("glTF Material Output")),None)
                if bsdf and group and group.inputs.get("Occlusion") and group.inputs["Occlusion"].is_linked and bsdf.inputs["Base Color"].is_linked:
                    color=bsdf.inputs["Base Color"].links[0].from_socket;ao=group.inputs["Occlusion"].links[0].from_socket
                    multiply=tree.nodes.new("ShaderNodeMixRGB");multiply.blend_type="MULTIPLY";multiply.inputs[0].default_value=1
                    tree.links.new(color,multiply.inputs[1]);tree.links.new(ao,multiply.inputs[2]);tree.links.new(multiply.outputs[0],bsdf.inputs["Base Color"])
                    preview_links.append((tree,bsdf,color,multiply))
        scene.render.filepath=str(folder/(mode+".png"));bpy.ops.render.render(write_still=True)
        if wire:obj.modifiers.remove(wire)
        results.append({"path":"previews/"+mode+".png","mode":mode,"width":640,"height":640})
        for tree,bsdf,color,multiply in preview_links:
            tree.nodes.remove(multiply);tree.links.new(color,bsdf.inputs["Base Color"])
        if saved_materials is not None:
            for index,material in enumerate(saved_materials):obj.data.materials[index]=material
            for material in temporary_materials:bpy.data.materials.remove(material)
    obj.show_wire=False
    for o in lights+[camera]:bpy.data.objects.remove(o,do_unlink=True)
    return results

def read_glb(path):
    raw=Path(path).read_bytes();magic,version,length=struct.unpack_from("<III",raw)
    require(magic==0x46546c67 and version==2 and length==len(raw),"INVALID_GLB_HEADER")
    offset=12;document=None;binary=None
    while offset<len(raw):
        size,kind=struct.unpack_from("<II",raw,offset);offset+=8
        chunk=raw[offset:offset+size];offset+=size
        if kind==0x4e4f534a:document=json.loads(chunk)
        elif kind==0x004e4942:binary=chunk
    require(document and binary is not None,"GLB_CHUNKS")
    require(all("uri" not in item for item in document.get("buffers",[])),"GLB_EXTERNAL_BUFFER")
    require(all("bufferView" in item and "uri" not in item for item in document.get("images",[])),"GLB_EXTERNAL_IMAGE")
    return document,binary

