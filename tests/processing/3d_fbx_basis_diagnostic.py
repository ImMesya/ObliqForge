"""Read-only source and failed-export basis diagnosis; never writes source data."""
import argparse,json,pathlib,sys
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from fbx_adapter import activate,load_source,read,write,clean_scene
from fbx_profiles import resolve,digest
from fbx_io import surface,transformed,raw_fbx,compare_attributes


def errors(expected,actual):
    return {key:{'maximum':float(np.linalg.norm(actual[key]-expected[key],axis=-1).max()),
                 'changed_components':int(np.count_nonzero(actual[key]!=expected[key]))}
            for key in ('vertices','normals','tangents','bitangents','uv')}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);args.output.mkdir(parents=True,exist_ok=False)
    request=read(args.request);activate();obj,previous,manifest,binding=load_source(request)
    original=surface(obj);profile,transform=resolve(request['params'])
    meter=np.eye(4);meter[:3,:3]=np.asarray(transform['source_to_blender_rotation'])*transform['meters_per_source_unit']*transform['uniform_scale']
    expected=transformed(original,meter)
    obj.data.vertices.foreach_set('co',expected['vertices'].astype(np.float32).ravel());obj.data.update()
    after_positions=surface(obj)
    obj.data.normals_split_custom_set(expected['normals'].reshape(-1,3).tolist());obj.data.update()
    after_normals=surface(obj)
    raw,_=raw_fbx(pathlib.Path(request['output_directory'])/'portable/asset.fbx')
    # Native exporter retains polygon order here; assert before correspondence diagnostics.
    assert np.array_equal(raw['triangles'],original['triangles'])
    final_expected=transformed(original,np.asarray(transform['source_to_output_row_major']))
    final_reencoded=transformed(after_normals,np.asarray(transform['source_to_output_row_major']))
    report={'state':'completed','source_binding':binding,'request_sha256':digest(args.request),
        'failed_fbx_sha256':digest(pathlib.Path(request['output_directory'])/'portable/asset.fbx'),
        'meter_matrix':meter.tolist(),'positions_write':errors(expected,after_positions),
        'normal_reencode':errors(expected,after_normals),'failed_fbx_vs_original':errors(final_expected,raw),
        'failed_fbx_vs_reencoded':errors(final_reencoded,raw),
        'scope':'Read-only original files; in-memory copies only; no texture pixels or new export'}
    clean_scene()
    bpy.ops.import_scene.fbx(filepath=str(pathlib.Path(request['output_directory'])/'portable/asset.fbx'),
        use_image_search=False,use_custom_normals=True,use_anim=False,use_subsurf=False,use_custom_props=False,global_scale=1)
    imported=surface(next(obj for obj in bpy.context.scene.objects if obj.type=='MESH'),world=True)
    inverse=np.eye(4);inverse[:3,:3]=np.asarray(profile['blender_to_output_rotation']).T*.01
    report['imported_vs_raw']=errors(transformed(raw,inverse),imported)
    write(args.output/'report.json',report)


if __name__=='__main__':main()
