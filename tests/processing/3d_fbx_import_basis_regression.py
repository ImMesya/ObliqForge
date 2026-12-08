"""Actual failed LOD1 import and corruption controls on owned in-memory arrays."""
import argparse,pathlib,sys
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from fbx_adapter import activate,clean_scene,read,write,inventory
from fbx_profiles import CRITERIA_PATH,digest
from fbx_io import raw_fbx,transformed,imported_world_surface,compare_attributes
from fbx_viewer import preserve_basis,measure_native_basis


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--portable',type=pathlib.Path,required=True);parser.add_argument('--output',type=pathlib.Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);args.output.mkdir(parents=True,exist_ok=False)
    portable=args.portable.resolve();before=inventory(portable);activate();clean_scene();criteria=read(CRITERIA_PATH)
    raw,_=raw_fbx(portable/'asset.fbx');metadata=read(portable/'export.json')
    inverse=np.eye(4);inverse[:3,:3]=np.asarray(metadata['profile']['blender_to_output_rotation']).T*.01
    reference=transformed(raw,inverse)
    bpy.ops.import_scene.fbx(filepath=str(portable/'asset.fbx'),use_image_search=False,use_custom_normals=True,
        use_anim=False,use_subsurf=False,use_custom_props=False,global_scale=1)
    imported=imported_world_surface(next(obj for obj in bpy.context.scene.objects if obj.type=='MESH'))
    geometry,mapping=compare_attributes(reference,imported,criteria,check_basis=False)
    measured=measure_native_basis(reference,imported,mapping,criteria)
    assert measured['status']=='failed_invalid_basis' and measured['invalid_basis_corners']==1
    assert measured['fields']['tangents']['examples_triangle_corner']==[[1646,0]]
    preserved=preserve_basis(reference,imported,mapping);strict,_=compare_attributes(reference,preserved,criteria)
    cases=[]
    def clone(value):return {key:item.copy() for key,item in value.items()}
    def reject(name,operation,expected):
        try:operation()
        except ValueError as failure:
            actual=str(failure).split(':',1)[0];assert actual==expected,(name,actual,expected)
            cases.append({'name':name,'status':'passed','expected_error':expected,'actual_error':actual})
        else:raise AssertionError('Unexpected acceptance '+name)
    corrupt=clone(reference);corrupt['tangents'][0,0]=0
    reject('zero-serialized-tangent',lambda:transformed(corrupt,np.eye(4)),'FBX_INVALID_BASIS')
    reject('zero-preserved-tangent',lambda:compare_attributes(reference,corrupt,criteria),'FBX_INVALID_BASIS')
    corrupt=clone(reference);corrupt['normals'][0,0,0]=np.nan
    reject('nonfinite-serialized-normal',lambda:transformed(corrupt,np.eye(4)),'FBX_INVALID_BASIS')
    corrupt=clone(reference);corrupt['bitangents'][0,0]*=-1
    reject('reversed-serialized-handedness',lambda:compare_attributes(reference,corrupt,criteria),'FBX_TANGENT_HANDEDNESS_CHANGED')
    corrupt=clone(imported);corrupt['triangles'][0]=corrupt['triangles'][0,::-1]
    reject('changed-imported-winding',lambda:compare_attributes(reference,corrupt,criteria,check_basis=False),'FBX_CORNER_MAPPING_OR_WINDING_CHANGED')
    corrupt=clone(imported);corrupt['uv'][0,0,0]+=.01
    reject('changed-imported-uv',lambda:compare_attributes(reference,corrupt,criteria,check_basis=False),'FBX_CORNER_MAPPING_OR_WINDING_CHANGED')
    corrupt=clone(imported);corrupt['vertices'][0,0]=np.nan
    reject('nonfinite-imported-position',lambda:compare_attributes(reference,corrupt,criteria,check_basis=False),'FBX_NONFINITE_GEOMETRY_OR_UV')
    corrupt=clone(imported);corrupt['tangents'][0,0,0]=np.nan
    _,other_mapping=compare_attributes(reference,corrupt,criteria,check_basis=False)
    other=measure_native_basis(reference,corrupt,other_mapping,criteria)
    assert other['status']=='failed_invalid_basis' and other['fields']['tangents']['nonfinite_corners']==1
    assert other['maximum_errors']['tangents_l2'] is None
    compare_attributes(reference,preserve_basis(reference,corrupt,other_mapping),criteria)
    cases.append({'name':'invalid-native-remains-explicit-with-valid-preserved-raw','status':'passed','native_status':other['status']})
    assert inventory(portable)==before
    write(args.output/'report.json',{'state':'passed','scope':'Actual existing LOD1 native import plus owned in-memory corruption controls; no source or FBX mutation',
        'fbx_sha256':digest(portable/'asset.fbx'),'criteria_sha256':digest(CRITERIA_PATH),'imported_geometry':geometry,
        'native_blender_basis':measured,'preserved_fbx_basis':strict,'cases':cases,'input_inventory_unchanged':True})


if __name__=='__main__':main()
