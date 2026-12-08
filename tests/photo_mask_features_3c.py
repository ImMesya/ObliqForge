"""Actual pinned COLMAP CPU-SIFT white/black/half-plane probes; read-only DB audit."""
import argparse,hashlib,json,os,shutil,sqlite3,struct,subprocess,time
from pathlib import Path
from photo_mask_api_3c import png,save,sha

def main(a):
    for key in ('photos','profile','output'):setattr(a,key,getattr(a,key).resolve())
    a.output.mkdir(parents=True,exist_ok=False)
    profile=json.loads(a.profile.read_text(encoding='utf-8-sig'));tool=profile['tools']['colmap']
    assert sha(tool['path'])==tool['sha256']
    images=sorted(a.photos.glob('*.png'))[:3];assert len(images)==3
    report={'state':'running','scope':'Real pinned CPU-SIFT; exact saved center audit, no descriptor-footprint claim','cases':[]}
    before={str(p):sha(p) for p in images}
    try:
        for case in ('white','black','half'):
            root=a.output/case;(root/'images').mkdir(parents=True);(root/'masks').mkdir()
            for image in images:
                data=image.read_bytes();w,h=struct.unpack('>II',data[16:24]);shutil.copyfile(image,root/'images'/image.name)
                pixels=bytes(255 if case=='white' or (case=='half' and x<w//2) else 0 for y in range(h) for x in range(w))
                png(root/'masks'/(image.name+'.png'),w,h,0,pixels)
            command=[tool['path'],'feature_extractor','--database_path',str(root/'sfm.db'),'--image_path',str(root/'images'),
                '--ImageReader.mask_path',str(root/'masks'),'--SiftExtraction.use_gpu','0','--SiftExtraction.num_threads','6','--SiftExtraction.max_image_size','1600']
            env=os.environ.copy();env['PATH']=';'.join(tool.get('runtime_dirs',[]))+';'+env.get('PATH','');env['OPENBLAS_NUM_THREADS']='1'
            start=time.monotonic()
            with (root/'native.log').open('wb') as log:
                completed=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,cwd=root,env=env,timeout=600,creationflags=subprocess.CREATE_NO_WINDOW)
            assert completed.returncode==0,(case,completed.returncode)
            db=sqlite3.connect((root/'sfm.db').resolve().as_uri()+'?mode=ro',uri=True)
            rows=db.execute('SELECT name,rows,cols,data FROM images JOIN keypoints USING(image_id)').fetchall();db.close()
            total=0;leaks=0
            for name,n,columns,data in rows:
                data=data or b''
                w,h=struct.unpack('>II',(root/'images'/name).read_bytes()[16:24]);assert len(data)==n*columns*4
                for index in range(n):
                    x,y=struct.unpack_from('<ff',data,index*columns*4)
                    valid=0<=int(x)<w and 0<=int(y)<h and (case=='white' or (case=='half' and int(x)<w//2))
                    leaks+=not valid
                total+=n
            assert len(rows)==3 and leaks==0
            if case=='black':assert total==0
            else:assert total>0
            result={'name':case,'state':'passed','keypoints':total,'excluded_centers':leaks,'seconds':time.monotonic()-start,'command':command,'database_sha256':sha(root/'sfm.db')}
            report['cases'].append(result);save(a.output/'report.json',report)
        assert report['cases'][2]['keypoints']<report['cases'][0]['keypoints']
        assert all(sha(path)==value for path,value in before.items())
        report.update(state='passed',source_sha256=before,original_rgb_unchanged=True,tool=tool)
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:save(a.output/'report.json',report)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('photos','profile','output'):parser.add_argument('--'+name,type=Path,required=True)
    main(parser.parse_args())
