"""Read-only source/raw/imported corner diagnosis; no new export or map decode."""
import argparse,pathlib,sys
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src/processing'))
import bpy,numpy as np
from fbx_adapter import activate,clean_scene,load_source,read,write
from fbx_profiles import digest,resolve
from fbx_io import surface,raw_fbx


def basis_stats(data):
    result={}
    for key in ('normals','tangents','bitangents'):
        values=data[key];length=np.linalg.norm(values,axis=-1);finite=np.isfinite(values).all(axis=-1)
        bad=~finite|(length<=1e-12)
        result[key]={'invalid_corners':int(np.count_nonzero(bad)),'nonfinite_corners':int(np.count_nonzero(~finite)),
            'minimum_length':float(length[finite].min()) if np.any(finite) else None,
            'maximum_length':float(length[finite].max()) if np.any(finite) else None,
            'examples':np.argwhere(bad)[:16].tolist()}
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=pathlib.Path,required=True);parser.add_argument('--output',type=pathlib.Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);args.output.mkdir(parents=True,exist_ok=False)
    request=read(args.request);activate();obj,previous,manifest,binding=load_source(request);source=surface(obj)
    fbx=pathlib.Path(request['output_directory'])/'portable/asset.fbx';raw,_=raw_fbx(fbx)
    clean_scene();bpy.ops.import_scene.fbx(filepath=str(fbx.resolve()),use_image_search=False,use_custom_normals=True,
        use_anim=False,use_subsurf=False,use_custom_props=False,global_scale=1)
    obj=next(obj for obj in bpy.context.scene.objects if obj.type=='MESH');native=surface(obj)
    assert np.array_equal(source['triangles'],raw['triangles']) and np.array_equal(raw['triangles'],native['triangles'])
    assert np.array_equal(source['uv'],raw['uv']) and np.array_equal(raw['uv'],native['uv'])
    invalid=np.zeros(native['uv'].shape[:2],bool)
    for key in ('normals','tangents','bitangents'):invalid|=~np.isfinite(native[key]).all(axis=-1)|(np.linalg.norm(native[key],axis=-1)<=1e-12)
    examples=[]
    for face in np.unique(np.argwhere(invalid)[:,0])[:16]:
        uv=native['uv'][face];xyz=native['vertices'][native['triangles'][face]]
        examples.append({'triangle':int(face),'vertices':native['triangles'][face].tolist(),'imported_local_positions':xyz.tolist(),'uv':uv.tolist(),
            'uv_determinant':float(np.linalg.det(np.column_stack((uv[1]-uv[0],uv[2]-uv[0])))),
            'geometry_double_area':float(np.linalg.norm(np.cross(xyz[1]-xyz[0],xyz[2]-xyz[0]))),
            'source':{key:source[key][face].tolist() for key in ('normals','tangents','bitangents')},
            'raw_fbx':{key:raw[key][face].tolist() for key in ('normals','tangents','bitangents')},
            'native_blender':{key:native[key][face].tolist() for key in ('normals','tangents','bitangents')}})
    write(args.output/'report.json',{'state':'completed','scope':'Read-only actual source and failed FBX; native local arrays before normalization; no pixel decode or export',
        'source_binding':binding,'request_sha256':digest(args.request),'fbx_sha256':digest(fbx),'native_world_matrix':np.asarray(obj.matrix_world).tolist(),
        'counts':{'triangles':len(raw['triangles']),'corners':len(raw['triangles'])*3},
        'source_basis':basis_stats(source),'raw_fbx_basis':basis_stats(raw),'native_blender_basis':basis_stats(native),
        'unchanged_triangle_indices_and_uv':True,'invalid_examples':examples})


if __name__=='__main__':main()
