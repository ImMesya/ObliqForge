"""Compare actual native-worker CPU/GPU images using the frozen map tolerances."""
import argparse, json, sys
from pathlib import Path
import bpy
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"src/processing"))
from baking import image_values
from geometry import require, sha, write

def pixels(path,kind):
    image=bpy.data.images.load(str(path),check_existing=False)
    image.colorspace_settings.name="sRGB" if kind=="color" else "Non-Color"
    values=image_values(image);bpy.data.images.remove(image);return values
def main(a):
    a.output.mkdir(parents=True,exist_ok=False);criteria=json.loads((ROOT/"src/processing/criteria.json").read_text())
    report={"state":"running","criteria_sha256":sha(ROOT/"src/processing/criteria.json"),"cpu":str(a.cpu),"gpu":str(a.gpu),"checks":{}}
    try:
        cpu=json.loads((a.cpu/"result.json").read_text());gpu=json.loads((a.gpu/"result.json").read_text())
        require(cpu["bake"]["device"]["effective"]=="CPU" and gpu["bake"]["device"]["effective"]=="CUDA","DEVICE_MODES")
        require(cpu["geometry_sha256"]==gpu["geometry_sha256"] and cpu["uv_sha256"]==gpu["uv_sha256"],"SOURCE_GEOMETRY_DIFFERS")
        mask=pixels(a.cpu/"mask.png","mask")[...,0]>.99
        report["valid_cpu_mask_pixels"]=int(mask.sum())
        for kind in ("color","normal","ao"):
            left=pixels(a.cpu/(kind+".png"),kind)[...,:3];right=pixels(a.gpu/(kind+".png"),kind)[...,:3]
            require(left.shape==right.shape,"MAP_DIMENSIONS")
            value=float(np.abs(left-right)[mask].mean());limit=criteria["cpu_gpu_"+kind+"_mean_abs_max"]
            report["checks"][kind]={"mean_absolute_difference":value,"frozen_limit":limit,"state":"passed" if value<=limit else "failed"}
            require(value<=limit,"CPU_GPU_DIFFERENCE_"+kind)
        report["state"]="passed"
    except Exception as error:
        report.update(state="failed",error=str(error));raise
    finally:write(a.output/"report.json",report);print(a.output/"report.json")
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("cpu","gpu","output"):p.add_argument("--"+name,type=Path,required=True)
    main(p.parse_args(sys.argv[sys.argv.index("--")+1:]))
