"""Versioned Blender generator for the declared Stage 3C synthetic fixture.

Run only in a coordinated backend slot. Truth is never reconstruction input.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys
import time

import bpy
import numpy as np
from mathutils import Vector


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def texture_material(name, seed, background=False):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    output = nodes.new('ShaderNodeOutputMaterial')
    diffuse = nodes.new('ShaderNodeBsdfDiffuse')
    diffuse.inputs['Roughness'].default_value = 0.6
    coordinates = nodes.new('ShaderNodeTexCoord')
    noise = nodes.new('ShaderNodeTexNoise')
    noise.noise_dimensions = '4D'
    noise.inputs['Scale'].default_value = 26 if not background else 7
    noise.inputs['Detail'].default_value = 3
    noise.inputs['Roughness'].default_value = 0.65
    noise.inputs['W'].default_value = seed / 13
    links.new(coordinates.outputs['Object'], noise.inputs['Vector'])
    ramp = nodes.new('ShaderNodeValToRGB')
    ramp.color_ramp.elements.remove(ramp.color_ramp.elements[1])
    colors = [(0.27, (0.015,0.025,0.035,1)), (0.43,(0.32,0.09,0.025,1)),
              (0.52,(0.07,0.33,0.17,1)), (0.60,(0.70,0.62,0.45,1)), (0.74,(0.96,0.96,0.91,1))]
    for index, (position, color) in enumerate(colors):
        item = ramp.color_ramp.elements[0] if index == 0 else ramp.color_ramp.elements.new(position)
        item.position, item.color = position, color
    links.new(noise.outputs['Fac'], ramp.inputs['Fac'])
    links.new(ramp.outputs['Color'], diffuse.inputs['Color'])
    links.new(diffuse.outputs['BSDF'], output.inputs['Surface'])
    return material


def constant_material(name, color):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    output = nodes.new('ShaderNodeOutputMaterial')
    diffuse = nodes.new('ShaderNodeBsdfDiffuse')
    diffuse.inputs['Color'].default_value = (*color,1)
    diffuse.inputs['Roughness'].default_value = 1
    links.new(diffuse.outputs['BSDF'],output.inputs['Surface'])
    return material


def assign(obj, material, object_id):
    obj.data.materials.clear()
    obj.data.materials.append(material)
    obj.pass_index = object_id
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return obj


def body_point(latitude, longitude):
    radial = 1 + .10 * math.sin(3*longitude + .7) * math.cos(latitude) + .07*math.sin(2*latitude+.4)
    return (0.55*radial*math.cos(latitude)*math.cos(longitude) + .11*math.sin(latitude),
            0.40*radial*math.cos(latitude)*math.sin(longitude),
            .85+.73*math.sin(latitude))


def build_scene(plan):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = plan['cycles_samples']
    scene.cycles.use_denoising = False
    scene.cycles.seed = plan['seed']
    scene.render.resolution_x, scene.render.resolution_y = plan['width'], plan['height']
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.render.film_transparent = False
    scene.world = bpy.data.worlds.new('FixedWorld')
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.12,.12,.12,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .3
    surface = texture_material('FixedObjectTexture', plan['seed'])
    background = texture_material('DistinctBackgroundTexture', plan['seed']+19, True)
    black = constant_material('TrueBlackDiffuse', (0,0,0))
    bpy.ops.mesh.primitive_uv_sphere_add(segments=96, ring_count=64)
    body = bpy.context.object
    body.name = 'AsymmetricBody'
    for vertex in body.data.vertices:
        co = vertex.co.normalized()
        latitude = math.asin(max(-1,min(1,co.z)))
        longitude = math.atan2(co.y,co.x)
        vertex.co = body_point(latitude,longitude)
    assign(body,surface,1)
    foreground = [body]
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1, location=(-.42,.22,1.13))
    detail = bpy.context.object; detail.name='OffAxisRaisedDetail'; detail.scale=(.24,.18,.29)
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    assign(detail,surface,1); foreground.append(detail)
    bpy.ops.mesh.primitive_torus_add(major_segments=80, minor_segments=16, major_radius=.26, minor_radius=.045,
                                   location=(.63,0,.94), rotation=(math.pi/2,0,0))
    handle=bpy.context.object; handle.name='ThinOpenHandle'
    assign(handle,surface,1); foreground.append(handle)
    # A curved, non-specular black patch remains an explicit part of the object.
    vertices=[]; faces=[]
    for y in range(13):
        for x in range(13):
            latitude=-.12+y*.027
            longitude=-math.pi/2-.24+x*.04
            p=Vector(body_point(latitude,longitude))
            p += Vector((p.x,p.y,p.z-.85)).normalized()*.003
            vertices.append(p)
    for y in range(12):
        for x in range(12):
            a=y*13+x;faces.append((a,a+1,a+14,a+13))
    mesh=bpy.data.meshes.new('BlackPatchMesh');mesh.from_pydata(vertices,[],faces);mesh.update()
    patch=bpy.data.objects.new('TrueBlackPatch',mesh);scene.collection.objects.link(patch)
    assign(patch,black,1);foreground.append(patch)
    bpy.ops.mesh.primitive_plane_add(size=14,location=(0,0,-.08))
    floor=bpy.context.object;floor.name='BackgroundFloor';assign(floor,background,0)
    # Four stationary textured walls form an external scene, never a billboard.
    for index,(location,rotation) in enumerate([((0,5,2),(math.pi/2,0,0)),((0,-5,2),(math.pi/2,0,0)),
                                               ((5,0,2),(0,math.pi/2,0)),((-5,0,2),(0,math.pi/2,0))]):
        bpy.ops.mesh.primitive_plane_add(size=12,location=location,rotation=rotation)
        wall=bpy.context.object;wall.name=f'BackgroundWall{index}';assign(wall,background,0)
    for index,location in enumerate(((2,-2,4),(-3,-1,3),(0,3,4))):
        light=bpy.data.lights.new(f'FixedArea{index}','AREA');light.energy=450;light.shape='DISK';light.size=4
        obj=bpy.data.objects.new(light.name,light);scene.collection.objects.link(obj);obj.location=location
        obj.rotation_euler=(Vector((0,0,.8))-obj.location).to_track_quat('-Z','Y').to_euler()
    camera_data=bpy.data.cameras.new('FixedCamera');camera_data.lens=52;camera_data.sensor_width=36;camera_data.sensor_fit='HORIZONTAL'
    camera=bpy.data.objects.new('FixedCamera',camera_data);scene.collection.objects.link(camera);scene.camera=camera
    scene.view_layers[0].use_pass_object_index=True
    scene.view_layers[0].update_render_passes()
    if hasattr(scene,'compositing_node_group'):
        group=bpy.data.node_groups.new('PhotoMaskCompositor','CompositorNodeTree')
        scene.compositing_node_group=group
    else:
        scene.use_nodes=True;group=scene.node_tree
    group.nodes.clear()
    layers=group.nodes.new('CompositorNodeRLayers')
    layers.scene=scene
    threshold=group.nodes.new('ShaderNodeMath');threshold.operation='GREATER_THAN';threshold.inputs[1].default_value=.5
    group.links.new(layers.outputs['Object Index'],threshold.inputs[0])
    output=group.nodes.new('CompositorNodeOutputFile');output.format.media_type='IMAGE';output.format.file_format='PNG';output.format.color_mode='BW';output.format.color_depth='8'
    output.file_output_items.new('FLOAT','Mask');output.save_as_render=False
    group.links.new(threshold.outputs[0],output.inputs[0])
    if hasattr(group,'interface') and hasattr(scene,'compositing_node_group'):
        group.interface.new_socket(name='Image',in_out='OUTPUT',socket_type='NodeSocketColor')
        composite=group.nodes.new('NodeGroupOutput');group.links.new(layers.outputs['Image'],composite.inputs['Image'])
    else:
        composite=group.nodes.new('CompositorNodeComposite');group.links.new(layers.outputs['Image'],composite.inputs['Image'])
    return scene,camera,foreground,output


def ground_truth(objects, path):
    vertices=[];triangles=[];labels=[]
    for obj in objects:
        mesh=obj.data;mesh.calc_loop_triangles();offset=len(vertices)
        vertices.extend([list(obj.matrix_world @ v.co) for v in mesh.vertices])
        triangles.extend([[offset+i for i in triangle.vertices] for triangle in mesh.loop_triangles])
        labels.extend([obj.name]*len(mesh.loop_triangles))
    xyz=np.asarray(vertices,dtype=np.float64);tri=np.asarray(triangles,dtype=np.int32)
    np.savez_compressed(path,vertices=xyz,triangles=tri,labels=np.asarray(labels))
    return {'vertices':len(vertices),'triangles':len(triangles),'bounds_min':xyz.min(axis=0).tolist(),
            'bounds_max':xyz.max(axis=0).tolist(),'diagonal':float(np.linalg.norm(xyz.max(axis=0)-xyz.min(axis=0)))}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--device',choices=['cpu','cuda'],default='cpu')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    plan_path=Path(__file__).with_name('photo_mask_fixture_3c_plan.json');plan=json.loads(plan_path.read_text())
    root=args.output.resolve();root.mkdir(parents=True,exist_ok=False)
    for folder in ('images','masks','truth'): (root/folder).mkdir()
    shutil.copyfile(plan_path,root/'frozen-plan.json')
    preflight={'plan_sha256':sha(plan_path),'generator_sha256':sha(__file__),
               'evaluator_sha256':sha(Path(__file__).with_name('photo_mask_evaluate_3c.py')),
               'blender_version':bpy.app.version_string,'blender_build_hash':bpy.app.build_hash.decode(),
               'requested_device':args.device,'status':'rendering'}
    (root/'render-receipt.json').write_text(json.dumps(preflight,indent=2)+'\n')
    scene,camera,objects,output=build_scene(plan)
    devices=[]
    if args.device=='cuda':
        prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type='CUDA';prefs.get_devices()
        for device in prefs.devices:
            device.use=device.type=='CUDA'
            if device.use: devices.append({'name':device.name,'id':device.id,'type':device.type})
        if not devices: raise RuntimeError('CUDA render device unavailable; no fallback')
        scene.cycles.device='GPU'
    else: scene.cycles.device='CPU'
    scene.render.threads_mode='FIXED';scene.render.threads=6
    bpy.context.view_layer.update()
    truth=ground_truth(objects,root/'truth/object-surface.npz')
    cameras=[];images=[];start=time.monotonic()
    for index in range(plan['views']):
        angle=2*math.pi*index/plan['views'];elevation=1.55+.15*math.sin(2*angle+.3)
        camera.location=(3.2*math.cos(angle),3.2*math.sin(angle),elevation)
        camera.rotation_euler=(Vector((0,0,.85))-camera.location).to_track_quat('-Z','Y').to_euler()
        bpy.context.view_layer.update()
        world=np.array(camera.matrix_world,dtype=float);rotation=np.diag([1,-1,-1]) @ world[:3,:3].T
        focal=52/36*plan['width'];name=f'view_{index:03d}.png'
        cameras.append({'name':name,'center':world[:3,3].tolist(),'world_to_camera_rotation':rotation.tolist(),
                        'intrinsics':[[focal,0,plan['width']/2],[0,focal,plan['height']/2],[0,0,1]]})
        scene.frame_set(index+1);scene.render.filepath=str(root/'images'/name)
        output.directory=str(root/'masks');output.file_name=f'view_{index:03d}_'
        bpy.ops.render.render(write_still=True)
        generated=list((root/'masks').glob(f'view_{index:03d}_*.png'))
        if len(generated)!=1: raise RuntimeError('Expected one object-index PNG output')
        generated[0].rename(root/'masks'/name)
        header=(root/'masks'/name).read_bytes()[:29]
        if header[:8]!=b'\x89PNG\r\n\x1a\n' or header[24]!=8 or header[25]!=0:
            raise RuntimeError('Mask PNG is not strict 8-bit grayscale without alpha')
        # Validate actual mask pixels without transmitting imagery.
        mask=bpy.data.images.load(str(root/'masks'/name),check_existing=False)
        mask.colorspace_settings.name='Non-Color';pixels=np.empty(len(mask.pixels),dtype=np.float32);mask.pixels.foreach_get(pixels)
        samples=pixels.reshape(-1,4)[:,0];values=np.unique(samples)
        if not np.array_equal(values,np.array([0.,1.],np.float32)): raise RuntimeError('Object-index mask is not binary')
        bpy.data.images.remove(mask)
        images.append({'name':name,'image_sha256':sha(root/'images'/name),'mask_sha256':sha(root/'masks'/name),
                       'keep_pixels':int(np.count_nonzero(samples)),'pixels':int(samples.size),'exif_orientation':1})
        print(f'OBLIQFORGE_PHOTO_FIXTURE view={index+1}/{plan["views"]}',flush=True)
    (root/'truth/cameras.json').write_text(json.dumps({'cameras':cameras,'surface':truth},indent=2)+'\n')
    (root/'fixture-bindings.json').write_text(json.dumps({'schema_version':1,'frame':'exif-upright-v1','images':images},indent=2)+'\n')
    (root/'mask-import.json').write_text(json.dumps({'schema_version':1,'coordinate_frame':'exif-upright-v1','name':'Synthetic object masks v1',
        'images':[{'image_id':item['image_sha256'],'state':'masked','mask_path':'masks/'+item['name'],
                   'mask_sha256':item['mask_sha256'],'binary_policy':'strict'} for item in images]},indent=2)+'\n')
    preflight.update(status='passed',seconds=time.monotonic()-start,devices=devices,views=len(images),surface=truth,
                     images=images,truth_files={p.name:sha(p) for p in sorted((root/'truth').iterdir())})
    (root/'render-receipt.json').write_text(json.dumps(preflight,indent=2)+'\n')
    print(json.dumps({'status':'passed','output':str(root),'seconds':preflight['seconds']}),flush=True)


if __name__=='__main__': main()
