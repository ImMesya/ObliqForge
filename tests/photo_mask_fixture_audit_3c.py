"""Read-only local numeric audit of rendered RGB/object-ID masks. No image output."""
import argparse
from collections import deque
import hashlib
import json
from pathlib import Path
import sys
import bpy
import numpy as np


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pixels(path):
    image=bpy.data.images.load(str(path),check_existing=False);image.colorspace_settings.name='Non-Color'
    width,height=image.size;data=np.empty(len(image.pixels),np.float32);image.pixels.foreach_get(data)
    bpy.data.images.remove(image)
    return data.reshape(height,width,4)[::-1]


def holes(mask):
    ys,xs=np.where(mask)
    crop=mask[max(0,ys.min()-1):ys.max()+2,max(0,xs.min()-1):xs.max()+2]
    height,width=crop.shape;outside=np.zeros(crop.shape,bool);queue=deque()
    for y,x in [(0,x) for x in range(width)]+[(height-1,x) for x in range(width)]+[(y,0) for y in range(height)]+[(y,width-1) for y in range(height)]:
        if not crop[y,x] and not outside[y,x]:outside[y,x]=True;queue.append((y,x))
    while queue:
        y,x=queue.popleft()
        for yy,xx in ((y-1,x),(y+1,x),(y,x-1),(y,x+1)):
            if 0<=yy<height and 0<=xx<width and not crop[yy,xx] and not outside[yy,xx]:
                outside[yy,xx]=True;queue.append((yy,xx))
    return int(np.count_nonzero(~crop&~outside))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--fixture',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:]);root=args.fixture.resolve();output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    receipt=json.loads((root/'render-receipt.json').read_text());assert receipt['status']=='passed'
    truth=json.loads((root/'truth/cameras.json').read_text());cameras={item['name']:item for item in truth['cameras']}
    vertices=np.load(root/'truth/object-surface.npz',allow_pickle=False)['vertices'];reports=[]
    for item in receipt['images']:
        image_path=root/'images'/item['name'];mask_path=root/'masks'/item['name']
        assert sha(image_path)==item['image_sha256'] and sha(mask_path)==item['mask_sha256']
        raw=pixels(mask_path)[:,:,0];assert set(np.unique(raw).tolist())=={0.,1.};mask=raw>0.5
        image=pixels(image_path)[:,:,:3];height,width=mask.shape
        ys,xs=np.where(mask);touch=bool(mask[0].any() or mask[-1].any() or mask[:,0].any() or mask[:,-1].any())
        black=int(np.count_nonzero(np.all(image==0,axis=2)&mask))
        camera=cameras[item['name']];p=(vertices-np.array(camera['center']))@np.array(camera['world_to_camera_rotation']).T;k=np.array(camera['intrinsics'])
        x=np.floor(k[0,0]*p[:,0]/p[:,2]+k[0,2]).astype(int);y=np.floor(k[1,1]*p[:,1]/p[:,2]+k[1,2]).astype(int)
        valid=(x>=1)&(y>=1)&(x<width-1)&(y<height-1)&(p[:,2]>0)
        accepted=np.zeros(len(vertices),bool)
        for dy in (-1,0,1):
            for dx in (-1,0,1):accepted[valid]|=mask[y[valid]+dy,x[valid]+dx]
        reports.append({'name':item['name'],'mask_sha256':item['mask_sha256'],'keep_pixels':int(mask.sum()),
                        'true_zero_rgb_foreground_pixels':black,'bbox_min':[int(xs.min()),int(ys.min())],
                        'bbox_max':[int(xs.max()),int(ys.max())],'touches_frame':touch,'enclosed_background_hole_pixels':holes(mask),
                        'gt_vertices_project_within_one_pixel_of_object_mask_fraction':float(np.mean(accepted))})
    report={'schema_version':1,'status':'passed' if len(reports)==24 and not any(r['touches_frame'] for r in reports) and sum(r['true_zero_rgb_foreground_pixels'] for r in reports)>0 and all(r['gt_vertices_project_within_one_pixel_of_object_mask_fraction']>.99 for r in reports) else 'failed',
            'render_receipt_sha256':sha(root/'render-receipt.json'),'audit_script_sha256':sha(__file__),
            'images':reports,'scope':'Rendered input data and declared camera projection only; not reconstructed geometry qualification'}
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'status':report['status'],'report':str(output/'report.json')}),flush=True)
    if report['status']!='passed':raise RuntimeError('Synthetic pixel/camera sanity failed; preserve inputs and report')


if __name__=='__main__':main()
