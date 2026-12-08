"""Create a labelled analytic already-exported source; no photogrammetry/bake."""
import sys
sys.dont_write_bytecode=True
import argparse,importlib.util,json,uuid
from pathlib import Path
import bpy,numpy as np


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--processing',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--rgba',action='store_true')
    parser.add_argument('--coverage-alpha',action='store_true');parser.add_argument('--translucent',action='store_true')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);sys.path.insert(0,str(args.processing))
    args.output=args.output.resolve()
    from fbx_adapter import write,inventory
    from fbx_profiles import digest
    from diagnostics import signature
    from artifact_io import export_gltf_preserving_basis
    specification=importlib.util.spec_from_file_location('analytic_generator',Path(__file__).with_name('3d_fbx_analytic.py'))
    generator=importlib.util.module_from_spec(specification);specification.loader.exec_module(generator)
    args.output.mkdir(parents=True,exist_ok=False);obj=generator.build_fixture(args.output/'textures',rgba=args.rgba or args.coverage_alpha,coverage_alpha=args.coverage_alpha);obj.name='asset'
    if args.translucent:
        shader=next(node for node in obj.data.materials[0].node_tree.nodes if node.type=='BSDF_PRINCIPLED')
        shader.inputs['Alpha'].default_value=.5
    descriptors=[]
    for index in range(2):
        path=args.output/'textures'/f'ao_{index}.png';image=bpy.data.images.new(f'ao_{index}',width=4,height=4,alpha=False)
        image.colorspace_settings.name='Non-Color';image.pixels.foreach_set(np.ones(64,np.float32));image.filepath_raw=str(path);image.file_format='PNG';image.save()
        descriptors.append({'name':f'material_{index:03d}','slot_index':index,'color':f'textures/color_{index}.png',
            'normal':f'textures/normal_{index}.png','ao':f'textures/ao_{index}.png','roughness':.8,'metallic':0,
            'normal_convention':'OpenGL','color_interpretation':'analytic fixture appearance'})
    original_signature=signature(obj,True)
    for item in bpy.context.selected_objects:item.select_set(False)
    obj.select_set(True);bpy.context.view_layer.objects.active=obj
    export_gltf_preserving_basis(filepath=str(args.output/'asset.glb'),export_format='GLB',use_selection=True,
        export_texcoords=True,export_normals=True,export_tangents=True,export_materials='EXPORT',export_yup=True,
        export_apply=False,export_animations=False,export_extras=False)
    bpy.data.libraries.write(str(args.output/'state.blend'),{obj},path_remap='RELATIVE_ALL',fake_user=True,compress=True)
    assert (args.output/'state.blend').is_file()
    assert all((args.output/descriptor[kind]).is_file() for descriptor in descriptors for kind in ('color','normal','ao'))
    expected={'schema_version':1,'fixture':'asymmetric-static-export-v1','source_bounds_min':[.4,-.3,.2],
        'source_bounds_max':[2.4,2.7,4.2],'source_dimensions':[2,3,4],'triangles':12,'material_slots':2,
        'normal_tangent_vector':[.24,.36,float(np.sqrt(1-.24**2-.36**2))],
        'color_normal_png_channels':'RGBA' if args.rgba or args.coverage_alpha else 'RGB',
        'unused_coverage_alpha':args.coverage_alpha,'translucent_source_negative':args.translucent,
        'features':['true black material','hard/smooth face regions','rotated UV charts','mirrored UV charts','nonzero origin'],
        'scope':'Analytic generator expectations, never estimated by the FBX importer'}
    write(args.output/'fixture-expected.json',expected)
    result={'schema_version':1,'state':'completed','kind':'asset_export','quality_status':'passed',
        'quality':{'scope':'analytic generated source only; not photogrammetry qualification'},
        'display':{'materials':descriptors},'bake':{'target_signature':original_signature},
        'validation':{'status':'passed','scope':'Analytic fixed geometry/UV/normal maps; not a high-poly bake'},
        'source_kind':'analytic_fixture'}
    write(args.output/'result.json',result)
    artifact=str(uuid.uuid4());manifest={'schema_version':1,'kind':'asset_export','artifact_id':artifact,
        'files':inventory(args.output),'quality_status':'passed','quality':result['quality'],
        'validation':result['validation'],'fixture':expected}
    write(args.output/'manifest.json',manifest)
    print(json.dumps({'state':'completed','source_artifact_id':artifact,'source_manifest_sha256':digest(args.output/'manifest.json')}),flush=True)


if __name__=='__main__':main()
