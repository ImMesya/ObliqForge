"""Frozen synthetic-only geometry evaluation. Never used by reconstruction.

One similarity uses all registered camera centers. There is no ICP, RANSAC,
alignment search, foreground-distance-based sample selection, or tuning.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import time

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(8*1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()


def colmap_centers(path):
    result={}
    with Path(path).open('rb') as f:
        def read(fmt):
            n=struct.calcsize(fmt);data=f.read(n)
            if len(data)!=n: raise ValueError('Truncated COLMAP image table')
            return struct.unpack(fmt,data)
        count,=read('<Q')
        if count>100000: raise ValueError('Unexpected camera count')
        for _ in range(count):
            image_id,=read('<I');w,x,y,z=read('<4d');translation=np.array(read('<3d'));camera_id,=read('<I')
            name=bytearray()
            while True:
                char=f.read(1)
                if not char: raise ValueError('Truncated camera name')
                if char==b'\0': break
                name+=char
                if len(name)>32768: raise ValueError('Oversized camera name')
            n,=read('<Q');f.seek(n*24,1)
            rotation=np.array([[1-2*y*y-2*z*z,2*x*y-2*z*w,2*x*z+2*y*w],
                               [2*x*y+2*z*w,1-2*x*x-2*z*z,2*y*z-2*x*w],
                               [2*x*z-2*y*w,2*y*z+2*x*w,1-2*x*x-2*y*y]])
            key=name.decode('utf8')
            if key in result: raise ValueError('Duplicate camera name')
            result[key]={'center':(-rotation.T@translation).tolist(),'image_id':image_id,'camera_id':camera_id}
        if f.read(1): raise ValueError('Unexpected image table trailing bytes')
    return result


def similarity(source,target):
    xm,ym=source.mean(axis=0),target.mean(axis=0);x=source-xm;y=target-ym
    variance=np.sum(x*x)/len(x)
    u,d,vt=np.linalg.svd((y.T@x)/len(x))
    sign=np.ones(3);sign[-1]=1 if np.linalg.det(u@vt)>=0 else -1
    rotation=u@np.diag(sign)@vt;scale=float(np.dot(d,sign)/variance);translation=ym-scale*rotation@xm
    if not np.isfinite(scale) or scale<=0 or not np.all(np.isfinite(rotation)): raise ValueError('Invalid closed-form alignment')
    return scale,rotation,translation


def obj_mesh(path):
    vertices=[];triangles=[]
    with Path(path).open(encoding='utf8') as stream:
        for line in stream:
            fields=line.split()
            if not fields: continue
            if fields[0]=='v': vertices.append(list(map(float,fields[1:4])))
            elif fields[0]=='f':
                face=[int(value.split('/')[0]) for value in fields[1:]]
                face=[index-1 if index>0 else len(vertices)+index for index in face]
                for i in range(1,len(face)-1):triangles.append([face[0],face[i],face[i+1]])
    xyz=np.asarray(vertices,float);tri=np.asarray(triangles,np.int32)
    if xyz.ndim!=2 or xyz.shape[1]!=3 or tri.ndim!=2 or tri.shape[1]!=3 or not np.isfinite(xyz).all(): raise ValueError('Invalid reconstruction mesh')
    if tri.min()<0 or tri.max()>=len(xyz):raise ValueError('Invalid OBJ indices')
    return xyz,tri


def samples(vertices,triangles,count,seed):
    p=vertices[triangles];area=np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1)*.5
    if not np.isfinite(area).all() or area.sum()<=0:raise ValueError('Invalid mesh area')
    rng=np.random.default_rng(seed);faces=rng.choice(len(triangles),size=count,p=area/area.sum())
    a=np.sqrt(rng.random(count));b=rng.random(count)
    points=(1-a)[:,None]*p[faces,0]+(a*(1-b))[:,None]*p[faces,1]+(a*b)[:,None]*p[faces,2]
    return points,faces


def distances(points,tree,diagonal):
    return np.array([tree.find_nearest(Vector(point))[3] for point in points],float)/diagonal


def quantiles(values):
    if not len(values): return {'samples':0,'median':None,'p95':None,'maximum_sampled':None}
    return {'samples':len(values),'median':float(np.median(values)),'p95':float(np.percentile(values,95)),
            'maximum_sampled':float(np.max(values))}


def foreground_by_masks(points,cameras,mask_folder):
    inside=np.zeros(len(points),np.int16);in_frame=np.zeros(len(points),np.int16)
    for camera in cameras:
        image=bpy.data.images.load(str(mask_folder/camera['name']),check_existing=False)
        image.colorspace_settings.name='Non-Color';width,height=image.size
        data=np.empty(len(image.pixels),np.float32);image.pixels.foreach_get(data)
        mask=data.reshape(height,width,4)[::-1,:,0]>.5
        bpy.data.images.remove(image)
        projected=(points-np.array(camera['center']))@np.array(camera['world_to_camera_rotation']).T
        valid=projected[:,2]>0
        indices=np.where(valid)[0];p=projected[indices];k=np.array(camera['intrinsics'])
        x=np.floor(k[0,0]*p[:,0]/p[:,2]+k[0,2]).astype(np.int64)
        y=np.floor(k[1,1]*p[:,1]/p[:,2]+k[1,2]).astype(np.int64)
        valid=(x>=0)&(y>=0)&(x<width)&(y<height);indices=indices[valid];x=x[valid];y=y[valid]
        in_frame[indices]+=1;inside[indices]+=mask[y,x]
    return (inside>=2)&(inside*2>=in_frame),inside,in_frame


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--fixture',type=Path,required=True)
    parser.add_argument('--sparse',type=Path,required=True);parser.add_argument('--mesh',type=Path,required=True)
    parser.add_argument('--mapping',type=Path,help='JSON object: computational image name -> original fixture image name')
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--control-report',type=Path)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=False);start=time.monotonic()
    plan_path=args.fixture/'frozen-plan.json';plan=json.loads(plan_path.read_text());criteria=plan['criteria']
    truth_path=args.fixture/'truth/object-surface.npz';data=np.load(truth_path,allow_pickle=False)
    gt,gt_tri,labels=data['vertices'],data['triangles'],data['labels']
    truth=json.loads((args.fixture/'truth/cameras.json').read_text());cameras=truth['cameras']
    ground={item['name']:item for item in cameras};registered=colmap_centers(args.sparse/'images.bin')
    mapping=json.loads(args.mapping.read_text()) if args.mapping else {name:name for name in registered}
    names=sorted(registered);mapped=[mapping[name] for name in names]
    if len(set(mapped))!=len(mapped) or any(name not in ground for name in mapped):raise ValueError('Invalid camera correspondence mapping')
    estimate_centers=np.array([registered[name]['center'] for name in names]);truth_centers=np.array([ground[name]['center'] for name in mapped])
    if len(names)<3:raise ValueError('Insufficient camera centers for one similarity')
    scale,rotation,translation=similarity(estimate_centers,truth_centers)
    diagonal=float(np.linalg.norm(gt.max(axis=0)-gt.min(axis=0)))
    residual=np.linalg.norm(scale*(estimate_centers@rotation.T)+translation-truth_centers,axis=1)/diagonal
    vertices,triangles=obj_mesh(args.mesh);vertices=scale*(vertices@rotation.T)+translation
    gt_tree=BVHTree.FromPolygons(gt.tolist(),gt_tri.tolist(),all_triangles=True)
    mesh_tree=BVHTree.FromPolygons(vertices.tolist(),triangles.tolist(),all_triangles=True)
    n=plan['evaluation']['uniform_surface_samples_each_direction'];seed=plan['evaluation']['surface_sampling_seed']
    gp,gfaces=samples(gt,gt_tri,n,seed);rp,_=samples(vertices,triangles,n,seed+1)
    gt_distance=distances(gp,mesh_tree,diagonal);reconstructed_distance=distances(rp,gt_tree,diagonal)
    vertex_distance=distances(vertices,gt_tree,diagonal)
    foreground,inside,in_frame=foreground_by_masks(rp,cameras,args.fixture/'masks')
    foreground_distance=reconstructed_distance[foreground]
    coverage=float(np.mean(gt_distance<=criteria['gt_surface_coverage_distance_diagonal']))
    background_fraction=float(np.mean(vertex_distance>criteria['background_vertex_distance_diagonal_threshold']))
    fg_stats=quantiles(foreground_distance)
    geometry_pass=coverage>=criteria['gt_surface_coverage_fraction_minimum'] and fg_stats['p95'] is not None and fg_stats['p95']<=criteria['reconstructed_foreground_p95_distance_diagonal_maximum']
    subset={}
    for label in sorted(set(labels.tolist())):
        values=gt_distance[labels[gfaces]==label]
        subset[label]={**quantiles(values),'coverage_fraction':float(np.mean(values<=criteria['gt_surface_coverage_distance_diagonal'])) if len(values) else None}
    report={'schema_version':1,'fixture':plan['fixture'],'status':'passed' if geometry_pass and len(names)>=criteria['registered_cameras_minimum'] else 'quality_limited',
            'criteria_sha256':sha(plan_path),'evaluator_sha256':sha(__file__),'truth_sha256':sha(truth_path),
            'source_mesh_sha256':sha(args.mesh),'source_images_bin_sha256':sha(args.sparse/'images.bin'),
            'registered_images':len(names),'expected_images':len(cameras),'geometry_passed':geometry_pass,
            'alignment':{'method':plan['evaluation']['alignment'],'correspondences':len(names),'rejected_correspondences':0,
                         'scale':scale,'rotation':rotation.tolist(),'translation':translation.tolist(),'camera_residual_diagonal':quantiles(residual)},
            'ground_truth_diagonal':diagonal,'geometry_vertices':len(vertices),'triangles':len(triangles),
            'gt_to_reconstructed':quantiles(gt_distance),'gt_surface_coverage_fraction':coverage,
            'reconstructed_to_gt_all':quantiles(reconstructed_distance),'reconstructed_foreground_to_gt':fg_stats,
            'foreground_sample_fraction':float(np.mean(foreground)),'foreground_classification':plan['evaluation']['foreground_classification'],
            'background_vertex_fraction':background_fraction,'background_vertices':int(np.count_nonzero(vertex_distance>criteria['background_vertex_distance_diagonal_threshold'])),
            'subsets':subset,'seconds':time.monotonic()-start,
            'limitations':['Sampled surface coverage and maximum, not exact Hausdorff distance.','Foreground classification is fixed silhouette support, not semantic recognition.','Thin/open subset coverage does not establish topological hole preservation.','This report does not qualify keypoints, depth backend, masks, or artifact integrity; those have separate receipts.']}
    if args.mapping:report['mapping_sha256']=sha(args.mapping)
    if args.control_report:
        control=json.loads(args.control_report.read_text())
        if control['truth_sha256']!=report['truth_sha256'] or control['criteria_sha256']!=report['criteria_sha256']:raise ValueError('Incompatible unmasked comparison')
        improved=background_fraction<control['background_vertex_fraction']
        report['unmasked_comparison']={'report_sha256':sha(args.control_report),'background_fraction':control['background_vertex_fraction'],
                                      'masked_background_fraction':background_fraction,'strict_reduction_passed':improved}
        if not improved:report['status']='quality_limited'
    (output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({'status':report['status'],'output':str(output),'coverage':coverage,'background_fraction':background_fraction}),flush=True)


if __name__=='__main__':main()
