"""Bounded real frozen-surface basis-only export/import; no source map decoding."""
import argparse,hashlib,pathlib,sys
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from fbx_adapter import activate,load_source,read,write,clean_scene,MODULES
from fbx_profiles import resolve,digest,CRITERIA_PATH
from fbx_io import surface,transformed,raw_fbx,compare_attributes,export_native
from fbx_viewer import preserve_basis,measure_native_basis,export_float_viewer


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);args.output.mkdir(parents=True,exist_ok=False)
    request=read(args.request);activate();obj,previous,manifest,binding=load_source(request)
    profile,transform=resolve(request['params']);criteria=read(CRITERIA_PATH)
    source=surface(obj);assignment=source['materials'].copy();obj.data.materials.clear()
    for name in source['material_names']:
        material=bpy.data.materials.new('Basis_'+str(name));material.use_nodes=True;obj.data.materials.append(material)
    obj.data.polygons.foreach_set('material_index',assignment)
    source=surface(obj)
    meter=np.eye(4);meter[:3,:3]=np.asarray(transform['source_to_blender_rotation'])*transform['meters_per_source_unit']*transform['uniform_scale']
    policy=export_native(obj,args.output/'basis-only.fbx',profile,MODULES['io_scene_fbx.export_fbx_bin'],meter.tolist())
    after=surface(obj);assert all(np.array_equal(source[key],after[key]) for key in source)
    raw,raw_report=raw_fbx(args.output/'basis-only.fbx')
    exported,mapping=compare_attributes(transformed(source,np.asarray(transform['source_to_output_row_major'])),raw,criteria)
    clean_scene();bpy.ops.import_scene.fbx(filepath=str(args.output/'basis-only.fbx'),use_image_search=False,
        use_custom_normals=True,use_anim=False,use_subsurf=False,use_custom_props=False,global_scale=1)
    imported=surface(next(obj for obj in bpy.context.scene.objects if obj.type=='MESH'),world=True)
    inverse=np.eye(4);inverse[:3,:3]=np.asarray(profile['blender_to_output_rotation']).T*.01
    reference=transformed(raw,inverse)
    geometry,mapping=compare_attributes(reference,imported,criteria,check_basis=False)
    preserved=preserve_basis(reference,imported,mapping);preserved_check,_=compare_attributes(reference,preserved,criteria)
    # Display fixture is intentionally not a textured asset or user deliverable.
    mats=[{'maps':{'color':{'path':'unavailable-basis-only.png'}}} for _ in source['material_names']]
    display,serialization=export_float_viewer(preserved,args.output,mats,criteria)
    native_basis=measure_native_basis(reference,imported,mapping,criteria)
    write(args.output/'report.json',{'state':'passed','scope':'Real frozen native LOD0 basis-only coordinate export/import, no map decoding or reconstruction; not a textured deliverable',
        'source_binding':binding,'criteria_sha256':digest(CRITERIA_PATH),'coordinate_policy':policy,
        'source_copy_attributes_unchanged':True,'raw_fbx':raw_report,'source_to_raw':exported,
        'imported_geometry':geometry,'native_blender_basis':native_basis,
        'preserved_fbx_basis':preserved_check,'viewer_serialization':serialization,
        'mapping_sha256':hashlib.sha256(mapping.tobytes()).hexdigest()})


if __name__=='__main__':main()
