"""Inspect actual imported alpha binding without changing the exported package."""
import argparse,pathlib,sys
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from fbx_adapter import activate,clean_scene,write
from fbx_profiles import digest


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--portable',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True)
    parser.add_argument('--pixels',action='store_true')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);args.output.mkdir(parents=True,exist_ok=False)
    activate();clean_scene();fbx=args.portable/'asset.fbx'
    bpy.ops.import_scene.fbx(filepath=str(fbx.resolve()),use_image_search=False,use_custom_normals=True,
        use_anim=False,use_subsurf=False,use_custom_props=False,global_scale=1)
    materials=[]
    for obj in bpy.context.scene.objects:
        if obj.type!='MESH':continue
        for slot in obj.material_slots:
            material=slot.material;shader=next(node for node in material.node_tree.nodes if node.type=='BSDF_PRINCIPLED')
            sockets={}
            for key in ('Base Color','Alpha'):
                socket=shader.inputs[key];links=[]
                for link in socket.links:
                    node=link.from_node;image=getattr(node,'image',None)
                    record={'node_type':node.type,'output':link.from_socket.name}
                    if image:
                        path=pathlib.Path(bpy.path.abspath(image.filepath)).resolve()
                        record.update(image_name=image.name,image_pointer=image.as_pointer(),path=str(path),sha256=digest(path),
                            color_space=image.colorspace_settings.name,alpha_mode=image.alpha_mode,channels=image.channels,depth=image.depth)
                        if args.pixels:
                            values=np.empty(len(image.pixels),np.float32);image.pixels.foreach_get(values);values=values.reshape(-1,4)
                            record['decoded_pixels']={'count':len(values),'alpha_min':float(values[:,3].min()),'alpha_max':float(values[:,3].max()),
                                'nonopaque_alpha_count':int(np.count_nonzero(values[:,3]!=1)),
                                'zero_alpha_count':int(np.count_nonzero(values[:,3]==0)),'true_black_count':int(np.count_nonzero(np.all(values[:,:3]==0,axis=1)))}
                            del values
                    links.append(record)
                sockets[key]={'linked':socket.is_linked,'links':links}
            materials.append({'name':material.name,'sockets':sockets})
    write(args.output/'report.json',{'state':'completed','fbx_sha256':digest(fbx),'materials':materials,
        'scope':'Read-only actual relocated import; no pixel mutation or export'})


if __name__=='__main__':main()
