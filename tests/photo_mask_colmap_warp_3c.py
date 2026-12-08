"""Actual pinned COLMAP undistorter and native mask-warp integration controls."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import time
from photo_mask_texture_3c import png, read_png


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cameras(path):
    result={}
    with path.open('rb') as f:
        n,=struct.unpack('<Q',f.read(8))
        for _ in range(n):
            camera,model,w,h=struct.unpack('<IiQQ',f.read(24))
            counts={0:3,1:4,2:4,3:5};p=struct.unpack('<'+'d'*counts[model],f.read(counts[model]*8))
            result[camera]={'model':model,'width':w,'height':h,'parameters':p}
    return result


def image_points(path):
    result={}
    with path.open('rb') as f:
        n,=struct.unpack('<Q',f.read(8))
        for _ in range(n):
            image_id,=struct.unpack('<I',f.read(4));f.read(56);camera_id,=struct.unpack('<I',f.read(4));name=bytearray()
            while (value:=f.read(1))!=b'\0':
                if not value:raise ValueError('Truncated name')
                name+=value
            count,=struct.unpack('<Q',f.read(8));points=[struct.unpack('<ddQ',f.read(24)) for _ in range(count)]
            result[image_id]={'name':name.decode(),'camera':camera_id,'points':points}
    return result


def forward(model,p,u,v):
    if model==1:fx,fy,cx,cy=p;k1=k2=0
    else:fx=fy=p[0];cx,cy=p[1:3];k1=p[3] if model in (2,3) else 0;k2=p[4] if model==3 else 0
    radius=u*u+v*v;radial=k1*radius+k2*radius*radius
    return fx*(u+u*radial)+cx,fy*(v+v*radial)+cy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--colmap',type=Path,required=True)
    parser.add_argument('--warp-exe',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    root=args.output.resolve();root.mkdir(parents=True,exist_ok=False);reports=[];commands=[]
    def run(name,argv,expected_failure=False):
        start=time.monotonic()
        with (root/(name+'.log')).open('wb') as log:result=subprocess.run([str(x) for x in argv],cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=120,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        commands.append({'name':name,'argv':list(map(str,argv)),'exit_code':result.returncode,'seconds':time.monotonic()-start})
        if result.returncode and not expected_failure:raise ValueError('Native command failed: '+name)
        return result.returncode
    models=[('SIMPLE_PINHOLE',0,[70,48,32],96,False),('PINHOLE',1,[70,80,48,32],96,False),('SIMPLE_RADIAL',2,[70,48,32,.2],48,False),('RADIAL',3,[70,48,32,.2,.05],48,False),
            ('SIMPLE_PINHOLE',0,[70,48,32],48,True),('PINHOLE',1,[70,80,48,32],48,True)]
    for model_name,model_id,params,maximum,expected_rejection in models:
        case_name=model_name+('-resize-rejection' if expected_rejection else '')
        case=root/case_name
        for folder in ('text','binary','images','masks','undistorted'):(case/folder).mkdir(parents=True,exist_ok=False)
        points=[(x,y,2) for y in (-.4,0,.4) for x in (-.8,-.4,0,.4,.8)]
        mask=bytes(255 if 15<=x<=80 and 8<=y<=55 and not(43<=x<=51 and 24<=y<=39) else 0 for y in range(64) for x in range(96))
        image_lines=[]
        for index,t in enumerate(((0,0,0),(.1,0,0),(-.1,.05,0)),start=1):
            name=f'view_{index}.png'
            image_lines.append(f'{index} 1 0 0 0 {t[0]} {t[1]} {t[2]} 1 {name}')
            projections=[forward(model_id,params,(p[0]+t[0])/(p[2]+t[2]),(p[1]+t[1])/(p[2]+t[2])) for p in points]
            image_lines.append(' '.join(f'{p[0]:.17g} {p[1]:.17g} {i}' for i,p in enumerate(projections,start=1)))
            rgb=bytes(c for y in range(64) for x in range(96) for c in (x*2,y*3,(x+y)%256))
            png(case/'images'/name,96,64,3,rgb);png(case/'masks'/(name+'.png'),96,64,1,mask)
        (case/'text/cameras.txt').write_text('1 '+model_name+' 96 64 '+' '.join(map(str,params))+'\n')
        (case/'text/images.txt').write_text('\n'.join(image_lines)+'\n')
        (case/'text/points3D.txt').write_text('\n'.join(f'{i} {p[0]} {p[1]} {p[2]} 128 128 128 0 1 {i-1} 2 {i-1} 3 {i-1}' for i,p in enumerate(points,start=1))+'\n')
        run(case_name+'-convert',[args.colmap.resolve(),'model_converter','--input_path',case/'text','--output_path',case/'binary','--output_type','BIN'])
        run(case_name+'-undistort',[args.colmap.resolve(),'image_undistorter','--image_path',case/'images','--input_path',case/'binary','--output_path',case/'undistorted','--output_type','COLMAP','--max_image_size',str(maximum)])
        code=run(case_name+'-warp',[args.warp_exe.resolve(),'--workspace',case/'binary',case/'undistorted',case/'masks',case/'warped'],expected_rejection)
        before=image_points(case/'binary/images.bin');after=image_points(case/'undistorted/sparse/images.bin');target=cameras(case/'undistorted/sparse/cameras.bin');max_error=0;pixels_checked=0
        if expected_rejection:
            actual=read_png(case/'undistorted/images/view_1.png')[:2]
            camera=target[1]
            assert code==1 and actual==(48,32) and (camera['width'],camera['height'])==(96,64)
            assert 'Actual undistorted image dimensions differ from its camera' in (root/(case_name+'-warp.log')).read_text()
            reports.append({'model':model_name,'status':'passed','case':'pinned_undistorter_resize_camera_mismatch_rejected',
                            'actual_image_dimensions':list(actual),'actual_camera_dimensions':[camera['width'],camera['height']],
                            'scope':'Known upstream IsUndistorted camera-skip limitation; no silent intrinsics repair'})
            continue
        for image_id,image in after.items():
            camera=target[image['camera']];p=camera['parameters'];fx,fy,cx,cy=p if camera['model']==1 else (p[0],p[0],p[1],p[2])
            assert max(camera['width'],camera['height'])<=maximum
            for original,final in zip(before[image_id]['points'],image['points']):
                projected=forward(model_id,params,(final[0]-cx)/fx,(final[1]-cy)/fy)
                max_error=max(max_error,math.hypot(projected[0]-original[0],projected[1]-original[1]))
            width,height,channels,rows=read_png(case/'warped'/(Path(image['name']).stem+'.mask.png'))
            assert width==camera['width'] and height==camera['height'] and channels==1
            for y in range(height):
                for x in range(width):
                    sx,sy=forward(model_id,params,(x+.5-cx)/fx,(y+.5-cy)/fy)
                    valid=math.isfinite(sx+sy) and 0<=math.floor(sx-.5)<95 and 0<=math.floor(63.5-sy)<63
                    ix,iy=math.floor(sx),math.floor(sy)
                    expected=mask[iy*96+ix] if valid and 0<=ix<96 and 0<=iy<64 else 0
                    if rows[y][x]!=expected:raise ValueError(f'Actual final-camera mask differs at {model_name}/{x}/{y}')
                    pixels_checked+=1
        if max_error>.05:raise ValueError('Pinned undistorted point controls exceed original0.05px convention bound')
        reports.append({'model':model_name,'status':'passed','actual_colmap_max_rescale':maximum,'point_roundtrip_error_pixels_maximum':max_error,'all_mask_pixels_checked':pixels_checked,'source_cameras_sha256':sha(case/'binary/cameras.bin'),'target_cameras_sha256':sha(case/'undistorted/sparse/cameras.bin'),'mapping_report_sha256':sha(case/'warped/mask-warp-report.json')})
    report={'schema_version':1,'status':'passed','colmap_sha256':sha(args.colmap),'warp_executable_sha256':sha(args.warp_exe),'cases':reports,'commands':commands,
            'scope':'Actual COLMAP camera undistortion/resize and all binary pixels; RGB interpolation footprint equivalence is not claimed'}
    (root/'report.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'status':'passed','report':str(root/'report.json')}))


if __name__=='__main__':main()
