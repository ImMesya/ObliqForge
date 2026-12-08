"""High detail onto a flat target makes an incorrect +Y/-Y normal convention detectable."""
import argparse,json,sys
from pathlib import Path
import bpy,numpy as np
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
from geometry import *
from artifact_io import *
from baking import bake_maps,normal_check,image_values

def main(source,out,uv_variant="original"):
    out=Path(out);require(not out.exists(),"NEW_OUTPUT_REQUIRED");out.mkdir(parents=True)
    criteria=json.loads((ROOT/"src/processing/criteria.json").read_text());clear()
    high=load(source,"high");low=copy_object(high,"flat_target")
    for vertex in low.data.vertices:vertex.co.z=0
    low.data.update();unwrap(low,256,4,criteria)
    if uv_variant!="original":
        uv=np.empty(len(low.data.loops)*2,np.float32);low.data.uv_layers.active.data.foreach_get("uv",uv);uv=uv.reshape(-1,2)
        uv=np.column_stack((uv[:,1],1-uv[:,0])) if uv_variant=="rotated" else np.column_stack((1-uv[:,0],uv[:,1]))
        low.data.uv_layers.active.data.foreach_set("uv",uv.ravel())
    parameters={"resolution":256,"padding_px":4,"maps":["color","normal","ao"],"device_policy":"cpu_only",
                "cage_extrusion_ratio":.1,"ray_distance_ratio":.25,"ao_distance_ratio":.1,"samples":16,"seed":17}
    bake=bake_maps(high,low,out,parameters,criteria)
    image=bpy.data.images.load(str(out/"normal.png"),check_existing=False);image.colorspace_settings.name="Non-Color"
    values=image_values(image);values[...,1]=1-values[...,1]
    image.pixels.foreach_set(values.ravel());image.filepath_raw=str(out/"normal-green-flipped.png");image.file_format="PNG";image.save()
    rejection=None
    try:normal_check(high,low,out/"normal-green-flipped.png",parameters,criteria)
    except ValueError as error:
        require("NORMAL_DIRECTION_MISMATCH" in str(error),"WRONG_NORMAL_ERROR");rejection=str(error)
    require(rejection is not None,"NORMAL_GREEN_FLIP_NOT_DETECTED")
    low.data.calc_tangents(uvmap=low.data.uv_layers.active.name);sign=np.empty(len(low.data.loops),np.float32);low.data.loops.foreach_get("bitangent_sign",sign)
    require(np.all(sign==-1) if uv_variant=="mirrored" else np.all(sign==1),"WRONG_UV_TANGENT_HANDEDNESS")
    write(out/"normal-direction-result.json",{"status":"passed","source":"known analytical fixture; not scan", "bake":bake,"uv_variant":uv_variant,"tangent_sign_values":np.unique(sign).tolist(),
                "negative_test":"Green channel inverted in a copied map", "rejection":rejection,"criteria_sha256":sha(ROOT/"src/processing/criteria.json")})
    print("NORMAL_GREEN_FLIP_DETECTED",rejection)

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--source",required=True);p.add_argument("--output",required=True);p.add_argument("--uv-variant",choices=("original","rotated","mirrored"),default="original")
    a=p.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.source,a.output,a.uv_variant)
