"""Bounded installed-exporter probe; generator expectations precede import."""
import sys
sys.dont_write_bytecode = True
import argparse
import importlib
import json
from pathlib import Path
import time
import traceback

import bpy
import addon_utils
import numpy as np


def build_fixture(directory,rgba=False,coverage_alpha=False):
    # An offset asymmetric box has independently specified X/Y/Z extents2/3/4.
    xyz = [(0.4,-.3,.2),(2.4,-.3,.2),(2.4,2.7,.2),(.4,2.7,.2),
           (.4,-.3,4.2),(1.8,-.3,4.2),(2.4,2.7,4.2),(.4,2.7,4.2)]
    faces = [(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
             (1,2,6),(1,6,5),(2,3,7),(2,7,6),(3,0,4),(3,4,7)]
    mesh = bpy.data.meshes.new('AnalyticTriangleMesh'); mesh.from_pydata(xyz, [], faces); mesh.update()
    obj = bpy.data.objects.new('AnalyticFrozenSurface',mesh);bpy.context.scene.collection.objects.link(obj)
    layer = mesh.uv_layers.new(name='FrozenUV')
    uv = []
    for index, face in enumerate(faces):
        triangle = np.array([[.1,.1],[.9,.1],[.9,.9]]) if index % 2 == 0 else np.array([[.1,.1],[.9,.9],[.1,.9]])
        if index // 2 % 3 == 1: triangle = np.column_stack((triangle[:,1],1-triangle[:,0]))
        if index // 2 % 3 == 2: triangle[:,0] = 1-triangle[:,0]
        uv.extend(triangle)
    layer.data.foreach_set('uv',np.array(uv,np.float32).ravel())
    for polygon in mesh.polygons: polygon.use_smooth = polygon.index < 4; polygon.material_index = polygon.index % 2
    directory.mkdir(parents=True)
    for slot in range(2):
        material=bpy.data.materials.new('OF_Material_'+str(slot));material.use_nodes=True
        bsdf=next(n for n in material.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
        for kind in ('color','normal'):
            image=bpy.data.images.new(f'{kind}_{slot}',width=4,height=4,alpha=rgba)
            image.colorspace_settings.name='sRGB' if kind=='color' else 'Non-Color'
            vector=np.array([.24,.36,np.sqrt(1-.24**2-.36**2)])
            pixel=([0,0,0,1] if slot==0 else [.52,.18,.06,1]) if kind=='color' else [*(vector*.5+.5),1]
            values=np.tile(pixel,16).astype(np.float32)
            if coverage_alpha and kind=='color' and slot==0:values[3]=0
            image.pixels.foreach_set(values);image.filepath_raw=str(directory/f'{kind}_{slot}.png');image.file_format='PNG';image.save()
            node=material.node_tree.nodes.new('ShaderNodeTexImage');node.image=image
            if kind=='color':material.node_tree.links.new(node.outputs['Color'],bsdf.inputs['Base Color'])
            else:
                normal=material.node_tree.nodes.new('ShaderNodeNormalMap');normal.space='TANGENT'
                material.node_tree.links.new(node.outputs['Color'],normal.inputs['Color']);material.node_tree.links.new(normal.outputs['Normal'],bsdf.inputs['Normal'])
        mesh.materials.append(material)
    return obj


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--processing',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);sys.path.insert(0,str(args.processing))
    args.output = args.output.resolve()
    from fbx_profiles import resolve,digest,CRITERIA_PATH,require
    from fbx_io import surface,transformed,statistics,export_native,raw_fbx,compare_attributes
    args.output.mkdir(parents=True,exist_ok=False);started=time.monotonic();cases=[]
    try:
        addon_utils.enable('io_scene_fbx',default_set=False,persistent=False)
        criteria=json.loads(CRITERIA_PATH.read_text());module=importlib.import_module('io_scene_fbx.export_fbx_bin');module_sha=digest(module.__file__)
        for index,(profile_id,meters) in enumerate((('fbx-static-interchange-v1',1.0),('fbx-unreal-static-v1',.01))):
            directory=args.output/f'case{index}';directory.mkdir()
            obj=build_fixture(directory/'textures')
            source=surface(obj);params={'format':'fbx','export_profile':profile_id,'source_axes':'z_up_y_forward',
                'units':{'mode':'source_units_unknown','acknowledge':True} if index==0 else {'mode':'user_declared_units','meters_per_source_unit':meters},'uniform_scale':1}
            profile,transform=resolve(params)
            xyz=source['vertices']*meters;obj.data.vertices.foreach_set('co',xyz.astype(np.float32).ravel());obj.data.update()
            export=export_native(obj,directory/'asset.fbx',profile,module_sha)
            direct,raw=raw_fbx(directory/'asset.fbx')
            if profile_id == 'fbx-unreal-static-v1':
                flags = raw['edge_smoothing']
                require(export['mesh_smooth_type']=='EDGE' and flags and flags['edges']==len(obj.data.edges)
                        and 0 < flags['smooth'] < flags['edges'], 'FBX_ANALYTIC_EDGE_SMOOTHING')
            else:
                require(export['mesh_smooth_type']=='OFF' and raw['edge_smoothing'] is None,
                        'FBX_ANALYTIC_INTERCHANGE_CHANGED')
            expected=transformed(source,np.array(transform['source_to_output_row_major']))
            attributes,_=compare_attributes(expected,direct,criteria)
            expected_dimensions=np.array([2,4,3] if index==0 else [3,2,4])*meters*100
            measured=np.ptp(direct['vertices'],axis=0)
            dimensions_error=float(np.max(np.abs(measured-expected_dimensions)/expected_dimensions))
            require(dimensions_error<=criteria['direct_expected_dimension_relative_max'],'FBX_ANALYTIC_DIMENSIONS_CHANGED')
            require(raw['settings']['UnitScaleFactor']==1,'FBX_ANALYTIC_UNITS_CHANGED')
            # Clear source data so import cannot reuse textures or acquire
            # artificial .001 material names from this calibration process.
            for item in list(bpy.data.objects):bpy.data.objects.remove(item,do_unlink=True)
            for item in list(bpy.data.materials):bpy.data.materials.remove(item,do_unlink=True)
            for item in list(bpy.data.images):bpy.data.images.remove(item,do_unlink=True)
            old=set(bpy.data.objects)
            outcome=bpy.ops.import_scene.fbx(filepath=str(directory/'asset.fbx'),use_image_search=False,use_custom_normals=True,use_anim=False)
            imported=[item for item in bpy.data.objects if item not in old and item.type=='MESH']
            require(outcome=={'FINISHED'} and len(imported)==1,'FBX_PROBE_IMPORT_LAYOUT')
            reference=transformed(source,np.diag([meters,meters,meters,1]))
            roundtrip,_=compare_attributes(reference,surface(imported[0],world=True),criteria)
            cases.append({'profile':profile_id,'params':params,'expected_dimensions_cm':expected_dimensions.tolist(),'measured_dimensions_cm':measured.tolist(),
                'dimensions_relative_error':dimensions_error,'export':export,'raw_fbx':raw,'direct_attributes':attributes,'roundtrip':roundtrip,
                'statistics':statistics(direct),'physical_scale_known':transform['physical_scale_known']})
            for item in imported:bpy.data.objects.remove(item,do_unlink=True)
            for item in list(bpy.data.materials):bpy.data.materials.remove(item,do_unlink=True)
            for item in list(bpy.data.images):bpy.data.images.remove(item,do_unlink=True)
        report={'state':'passed','cases':cases,'criteria_sha256':digest(CRITERIA_PATH),'seconds':time.monotonic()-started,
            'scope':'Tiny analytic exporter calibration; same-process import only. Production acceptance requires separate relocated process.'}
    except Exception as error:
        report={'state':'failed','cases':cases,'error':str(error),'traceback':traceback.format_exc(),'criteria_sha256':digest(CRITERIA_PATH)}
        (args.output/'report.json').write_text(json.dumps(report,indent=2)+'\n');raise
    (args.output/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'state':report['state'],'output':str(args.output)}),flush=True)


if __name__=='__main__':main()
