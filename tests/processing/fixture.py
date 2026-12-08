"""Known control asset; not a scan. High-frequency sheet with cavity and two real source textures."""
import argparse,json,math,sys
from pathlib import Path
import bpy,numpy as np
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/"src/processing"))
from geometry import *
from artifact_io import *

def main(out):
    out=Path(out);require(not out.exists(),"NEW_FIXTURE_REQUIRED");out.mkdir(parents=True)
    clear()
    n=49;x,y=np.meshgrid(np.linspace(-1,1,n),np.linspace(-1,1,n))
    z=.045*np.sin(10*x)*np.cos(9*y)-.22*np.exp(-((x-.35)**2+(y-.15)**2)/.09)
    points=np.stack((x,y,z),axis=-1).reshape(-1,3)
    faces=[]
    for row in range(n-1):
        for col in range(n-1):
            a=row*n+col
            faces.extend(((a,a+1,a+n+1),(a,a+n+1,a+n)))
    mesh=bpy.data.meshes.new("known_surface");mesh.from_pydata(points.tolist(),[],faces);mesh.update()
    obj=bpy.data.objects.new("asset",mesh);bpy.context.scene.collection.objects.link(obj);active(obj)
    uv=mesh.uv_layers.new(name="SourceUV")
    xyz,tri,loops,_=arrays(obj)
    values=(points[tri].reshape(-1,3)[:,:2]+1)*.5
    uv.data.foreach_set("uv",values.astype(np.float32).ravel())
    for index in range(2):
        mat=color_material("source_"+str(index),(0,0,0) if index==0 else (.6,.2,.07))
        image=diffuse_image(mat);bpy.data.images.remove(image)
        image=bpy.data.images.new("atlas_"+str(index),width=128,height=128,alpha=False)
        yy,xx=np.mgrid[:128,:128];pixels=np.ones((128,128,4),np.float32)
        if index==0:
            pixels[...,:3]=np.where((((xx//16)+(yy//16))%2)[...,None]==0,0,np.array([.05,.08,.15]))
        else:
            pixels[...,:3]=np.where((((xx//8)+(yy//8))%2)[...,None]==0,np.array([.8,.12,.05]),np.array([.02,.6,.2]))
        image.pixels.foreach_set(pixels.ravel());image.filepath_raw=str(out/f"atlas_{index}.png");image.file_format="PNG";image.save();image.pack()
        tex=next(node for node in mat.node_tree.nodes if node.type=="TEX_IMAGE");tex.image=image;mesh.materials.append(mat)
    for face in mesh.polygons:
        face.material_index=0 if face.center.x<0 else 1;face.use_smooth=True
    triangulate(obj)
    result={"schema_version":1,"state":"completed","kind":"prepared_mesh","fixture":"analytic multimat corrugated cavity; not photogrammetry",
            "statistics":stats(obj,True),"geometry_sha256":hash_geometry(obj),"uv_sha256":hash_uv(obj),
            "source_materials":material_inventory(obj),"display":export_obj(obj,out),"physical_scale_known":False,
            "validation":{"status":"passed","previews":[]},"parameters":{}}
    save_state(obj,out)
    result["files"]={p.name:sha(p) for p in out.iterdir() if p.is_file()}
    write(out/"result.json",result)
    print(out/"result.json")
if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--output",required=True)
    a=parser.parse_args(sys.argv[sys.argv.index("--")+1:]);main(a.output)

