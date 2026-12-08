"""Stage3A source-frame comparisons with one camera and explicit topology differences."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"src/processing"))
import bpy,numpy as np
from mathutils import Vector
from geometry import arrays,require,stats,write,sha
from artifact_io import clear,read_glb
from baking import choose_device

def imported(directory):
    clear();bpy.ops.outliner.orphans_purge(do_local_ids=True,do_linked_ids=False,do_recursive=True)
    bpy.ops.import_scene.gltf(filepath=str(Path(directory)/"asset.glb"),import_pack_images=True)
    objects=[o for o in bpy.context.scene.objects if o.type=="MESH"];require(len(objects)==1,"COMPARISON_OBJECT_COUNT")
    obj=objects[0];bpy.context.view_layer.objects.active=obj;obj.select_set(True);bpy.ops.object.transform_apply(location=True,rotation=True,scale=True)
    return obj

def material_mode(original,mode):
    material=original.copy();tree=material.node_tree;bsdf=next(n for n in tree.nodes if n.type=="BSDF_PRINCIPLED")
    output=next(n for n in tree.nodes if n.type=="OUTPUT_MATERIAL")
    if mode=="captured":
        color=bsdf.inputs["Base Color"].links[0].from_socket;emission=tree.nodes.new("ShaderNodeEmission");tree.links.new(color,emission.inputs[0]);tree.links.new(emission.outputs[0],output.inputs["Surface"])
        return material
    if mode.startswith("neutral"):
        for link in list(bsdf.inputs["Base Color"].links):tree.links.remove(link)
        bsdf.inputs["Base Color"].default_value=(.45,.45,.45,1)
    if mode=="neutral_no_normal":
        for link in list(bsdf.inputs["Normal"].links):tree.links.remove(link)
    group=next((n for n in tree.nodes if n.type=="GROUP" and n.node_tree and n.node_tree.name.startswith("glTF Material Output")),None)
    if group and group.inputs.get("Occlusion") and group.inputs["Occlusion"].is_linked:
        mix=tree.nodes.new("ShaderNodeMixRGB");mix.blend_type="MULTIPLY";mix.inputs[0].default_value=1
        if bsdf.inputs["Base Color"].is_linked:tree.links.new(bsdf.inputs["Base Color"].links[0].from_socket,mix.inputs[1])
        else:mix.inputs[1].default_value=bsdf.inputs["Base Color"].default_value
        tree.links.new(group.inputs["Occlusion"].links[0].from_socket,mix.inputs[2]);tree.links.new(mix.outputs[0],bsdf.inputs["Base Color"])
    return material

def main(old,new,out,size,device):
    out=Path(out);require(not out.exists(),"NEW_OUTPUT_REQUIRED");out.mkdir(parents=True)
    reference=imported(old);xyz,_,_,_=arrays(reference);center=(xyz.min(axis=0)+xyz.max(axis=0))*.5;diagonal=float(np.linalg.norm(xyz.max(axis=0)-xyz.min(axis=0)))
    camera_location=Vector(center)+Vector((1,-1,.65)).normalized()*diagonal*1.4
    report={"scope":"Separate-process GLB reimport renders; no geometry, UV, shading or input file mutation",
        "camera":{"location":list(camera_location),"target":center.tolist(),"orthographic_scale":diagonal*1.1},
        "render":{"size":size,"samples":32,"seed":17,"view_transform":"Standard","exposure":0,"gamma":1,"denoising":False},"variants":{}}
    reference_stats=stats(reference)
    for name,directory in (("old",old),("new",new)):
        obj=imported(directory);s=stats(obj)
        bound_delta=max(np.abs(np.array(s[k])-reference_stats[k]).max() for k in ("bounds_min","bounds_max"))
        report.setdefault("frame_comparison",{})[name]={"bounds_delta_source_units":float(bound_delta),"scope":"Different topology, same source frame without transforms/ICP; bounds need not match exactly"}
        scene=bpy.context.scene;scene.render.engine="CYCLES";scene.cycles.samples=32;scene.cycles.seed=17;scene.cycles.use_denoising=False
        scene.render.threads_mode="FIXED";scene.render.threads=6
        backend=choose_device("gpu_required" if device=="gpu" else "cpu_only",False)
        scene.render.resolution_x=size;scene.render.resolution_y=size;scene.render.resolution_percentage=100
        scene.render.image_settings.file_format="PNG";scene.view_settings.view_transform="Standard";scene.view_settings.exposure=0;scene.view_settings.gamma=1
        scene.world.use_nodes=True;scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value=.12
        data=bpy.data.cameras.new("fixed_comparison_camera");camera=bpy.data.objects.new("fixed_comparison_camera",data);scene.collection.objects.link(camera)
        camera.location=camera_location;camera.rotation_euler=(Vector(center)-camera.location).to_track_quat("-Z","Y").to_euler()
        data.type="ORTHO";data.ortho_scale=diagonal*1.1;data.clip_end=diagonal*20;scene.camera=camera
        for location,energy in [((1,-2,3),1000),((-2,-1,1),500)]:
            light_data=bpy.data.lights.new("fixed_area","AREA");light_data.energy=energy*diagonal**2/10;light_data.shape="DISK";light_data.size=diagonal
            light=bpy.data.objects.new("fixed_area",light_data);scene.collection.objects.link(light)
            light.location=Vector(center)+Vector(location)*diagonal;light.rotation_euler=(Vector(center)-light.location).to_track_quat("-Z","Y").to_euler()
        require(len(obj.data.materials)==1,"COMPARISON_MATERIAL_LAYOUT");original=obj.data.materials[0];previews=[];folder=out/name;folder.mkdir()
        for mode in ("captured","neutral_normal","neutral_no_normal","final"):
            temporary=material_mode(original,mode);obj.data.materials[0]=temporary
            path=folder/(mode+".png");scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
            previews.append({"mode":mode,"path":str(path),"sha256":sha(path)});obj.data.materials[0]=original;bpy.data.materials.remove(temporary)
        report["variants"][name]={"source":str(directory),"glb_sha256":sha(Path(directory)/"asset.glb"),"statistics":s,"device":backend,"previews":previews}
        write(out/"comparison.json",report)
    print(str(out/"comparison.json"))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--old",required=True);p.add_argument("--new",required=True);p.add_argument("--output",required=True)
    p.add_argument("--size",type=int,default=1600);p.add_argument("--device",choices=("cpu","gpu"),default="gpu")
    a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.old,a.new,a.output,a.size,a.device)
