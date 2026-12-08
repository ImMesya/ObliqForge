"""Actual RGBA FBX import followed by narrowly mutated node-graph negatives."""
import argparse,pathlib,sys
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from fbx_adapter import activate,import_portable,imported_material_bindings,read,write,inventory,clean_scene,export_fbx
from fbx_profiles import CRITERIA_PATH,digest


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--portable',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True)
    parser.add_argument('--translucent-source',type=pathlib.Path)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);args.output.mkdir(parents=True,exist_ok=False)
    portable=args.portable.resolve();before=inventory(portable);activate()
    result=import_portable(portable,read(CRITERIA_PATH),create_viewer=False)
    slots=result['material_bindings']['slots'];assert len(slots)==2 and all(row['alpha_datablock_distinct'] and row['alpha_pixels_checked']==16 for row in slots)
    materials=read(portable/'materials.json')['materials']
    obj=next(obj for obj in bpy.context.scene.objects if obj.type=='MESH')
    material=obj.material_slots[0].material;tree=material.node_tree
    shader=next(node for node in tree.nodes if node.type=='BSDF_PRINCIPLED')
    alpha=shader.inputs['Alpha'];node=alpha.links[0].from_node;original=node.image
    color=shader.inputs['Base Color'].links[0].from_node
    cases=[]
    def reject(name,error):
        try:imported_material_bindings(obj,materials,portable)
        except ValueError as failure:
            actual=str(failure).split(':',1)[0];assert actual==error,(name,actual,error)
            cases.append({'name':name,'status':'passed','expected_error':error,'actual_error':actual})
        else:raise AssertionError('Unexpected acceptance: '+name)
    other=bpy.data.images.load(str(portable/materials[1]['maps']['color']['path']),check_existing=False)
    node.image=other;reject('foreign-alpha-file','FBX_IMPORTED_OPACITY_BINDING_CHANGED');node.image=original
    tree.links.remove(alpha.links[0]);tree.links.new(node.outputs['Color'],alpha)
    reject('rgb-as-alpha','FBX_IMPORTED_MATERIAL_GRAPH_UNSUPPORTED')
    tree.links.remove(alpha.links[0]);tree.links.new(node.outputs['Alpha'],alpha)
    changed=original.copy();values=np.array(changed.pixels[:],np.float32);values[3]=0;changed.pixels.foreach_set(values)
    node.image=changed;reject('nonopaque-alpha-buffer','FBX_IMPORTED_OPACITY_CHANGED');node.image=original
    changed_color=color.image.copy();values=np.array(changed_color.pixels[:],np.float32);values[0]=.2;changed_color.pixels.foreach_set(values)
    old_color=color.image;color.image=changed_color;reject('true-black-buffer-changed','FBX_IMPORTED_TRUE_BLACK_CHANGED');color.image=old_color
    assert inventory(portable)==before
    if args.translucent_source:
        clean_scene();source=args.translucent_source.resolve();source_before=inventory(source);manifest=read(source/'manifest.json')
        output=args.output/'translucent-export';output.mkdir()
        try:export_fbx({'source_directory':str(source),'source_artifact_id':manifest['artifact_id'],
            'source_manifest_sha256':digest(source/'manifest.json'),'params':read(portable/'export.json')['parameters']},output)
        except ValueError as failure:
            actual=str(failure).split(':',1)[0];assert actual=='FBX_SOURCE_MATERIAL_NOT_OPAQUE',actual
            cases.append({'name':'actual-translucent-source-shader','status':'passed','expected_error':'FBX_SOURCE_MATERIAL_NOT_OPAQUE','actual_error':actual})
        else:raise AssertionError('Translucent source accepted as opaque')
        assert inventory(source)==source_before
    write(args.output/'report.json',{'state':'passed','scope':'Actual RGBA import; node/image negatives call production binding validator; optional true translucent source calls production exporter; no source files changed',
        'positive_material_bindings':result['material_bindings'],'negative_cases':cases,'input_inventory_unchanged':True})


if __name__=='__main__':main()
