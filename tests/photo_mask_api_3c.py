"""Real common-worker photo-mask contracts; pixels stay on the local machine."""
from __future__ import annotations
import argparse, asyncio, hashlib, json, sqlite3, struct, time, uuid, zlib
from pathlib import Path
from websockets.asyncio.client import connect

def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
def png(path, width, height, color, pixels):
    def chunk(kind, data): return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
    channels={0:1,2:3,6:4}[color]
    rows=b''.join(b'\0'+pixels[y*width*channels:(y+1)*width*channels] for y in range(height))
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,color,0,0,0))+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b''))

async def main(args):
    for key in ('runtime','output','projects','fixtures'):setattr(args,key,getattr(args,key).resolve())
    args.output.mkdir(parents=True,exist_ok=False)
    report={'state':'running','scope':'Actual worker/CLI-compatible typed operations; no pixel disclosure','checks':[]}
    def passed(name, **details):
        report['checks'].append({'name':name,'status':'passed',**details});save(args.output/'report.json',report)
    discovery=json.loads((args.runtime/'discovery.json').read_text(encoding='utf-8'))
    token=Path(discovery['token_file']).read_text().strip()
    async def rpc(method, params=None, error=None):
        request={'jsonrpc':'2.0','id':str(uuid.uuid4()),'method':method,'params':{'api_version':1,**(params or {})}}
        async with connect(discovery['url'],additional_headers={'Authorization':'Bearer '+token},max_size=2**20) as ws:
            await ws.send(json.dumps(request));raw=await asyncio.wait_for(ws.recv(),90)
        assert len(raw.encode())<=256*1024,(method,'metadata overflow')
        value=json.loads(raw)
        if error is not None:
            assert 'error' in value and error in value['error']['message'],value
            return value
        assert 'result' in value,value
        return value['result']
    async def job(method, params, state='succeeded', expected_error=None):
        accepted=await rpc(method,{**params,'idempotency_key':str(uuid.uuid4())})
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            result=await rpc('job_status',{'project_id':params['project_id'],'job_id':accepted['job_id']})
            if result['state'] not in ('queued','running','cancel_requested'):break
            await asyncio.sleep(.1)
        else: raise TimeoutError(method)
        save(args.output/(accepted['job_id']+'.json'),result)
        assert result['state']==state,result
        if expected_error: assert expected_error in result.get('error',''),result
        return result
    try:
        caps=await rpc('get_capabilities');save(args.output/'capabilities.json',caps)
        fixture=args.fixtures/('API Unicode Мàски '+str(uuid.uuid4()));fixture.mkdir(parents=True)
        originals={}
        for n in range(4):
            path=fixture/('same_'+str(n))/'photo.png'
            pixels=bytes(((x*17+y*31+c*67+n*89) ^ ((x*y+n*11)%251))%256 for y in range(64) for x in range(96) for c in range(3))
            png(path,96,64,2,pixels);originals[str(path)]=sha(path)
        project_path=args.projects/('Masks API '+str(uuid.uuid4()))
        project=(await rpc('create_project',{'path':str(project_path),'name':'Masks API','idempotency_key':str(uuid.uuid4())}))['project_id']
        report.update(project_id=project,project_path=str(project_path),fixture=str(fixture))
        await job('import_photos',{'project_id':project,'paths':[str(fixture)]})
        photos=(await rpc('list_photos',{'project_id':project,'limit':100}))['photos'];assert len(photos)==4
        first=(await rpc('list_photos',{'project_id':project,'limit':2}));assert len(first['photos'])==2 and first['next_offset']==2
        assert len((await rpc('list_photos',{'project_id':project,'offset':2,'limit':2}))['photos'])==2
        await rpc('list_photos',{'project_id':project,'limit':101},error='PAGE_RANGE')
        await rpc('list_photos',{'project_id':project,'limit':True},error='integer')
        passed('recursive_unicode_same_name_import_and_stable_pagination',image_ids=[p['image_id'] for p in photos])
        transfer=Path(caps['photo_masks']['transfer_root'])/str(uuid.uuid4());transfer.mkdir(parents=True)
        maskdir=transfer/'masks';maskdir.mkdir()
        rows=[]
        for p in photos:
            path=maskdir/(p['image_id']+'.png');png(path,96,64,0,bytes(255 if x<48 else 0 for y in range(64) for x in range(96)))
            rows.append({'image_id':p['image_id'],'state':'masked','mask_path':str(path),'mask_sha256':sha(path),'binary_policy':'strict'})
        manifest={'schema_version':1,'coordinate_frame':'exif-upright-v1','name':'Initial','images':rows}
        counter=0
        async def import_set(value, **expect):
            nonlocal counter
            counter+=1;path=transfer/('import-'+str(counter)+'.json')
            if isinstance(value,str):path.write_text(value,encoding='utf-8')
            else:save(path,value)
            params={'project_id':project,'manifest_path':str(path),'manifest_sha256':sha(path)}
            if 'error' in expect:return await rpc('import_mask_set',{**params,'idempotency_key':str(uuid.uuid4())},error=expect['error'])
            return await job('import_mask_set',params,**expect)
        preview=await rpc('plan_mask_import',{'project_id':project,'directory':str(maskdir),'limit':100})
        assert all(p['mapping_status']=='matched' for p in preview['images']),preview
        await import_set({**manifest,'images':rows[:-1]},error='MASK_SET_INCOMPLETE')
        await import_set({**manifest,'images':rows+[rows[0]]},error='MASK_IMAGE_BINDING_OR_DUPLICATE')
        await import_set({**manifest,'coordinate_frame':'raw'},error='MASK_IMPORT_FRAME_OR_SCHEMA')
        duplicate=json.dumps(manifest).replace('"schema_version": 1','"schema_version": 1, "schema_version": 1')
        await import_set(duplicate,error='MASK_JSON_DUPLICATE_KEY')
        passed('mapping_preview_missing_duplicate_id_duplicate_json_key_wrong_frame')
        initial=await import_set(manifest);ref={k:initial['result'][k] for k in ('artifact_id','manifest_sha256')}
        info=await rpc('mask_set_info',{'project_id':project,**ref,'limit':100});assert len(info['images'])==4
        assert len(set(e['mask_sha256'] for e in info['images']))==1
        compact=await rpc('artifact_info',{'project_id':project,'artifact_id':ref['artifact_id']});assert 'images' not in compact
        repeated=await import_set({**manifest,'name':'Only label changed'})
        assert repeated['result']['artifact_id']==ref['artifact_id'] and repeated['result']['cache_hit']
        passed('immutable_publication_identical_masks_different_ids_content_cache_and_bounded_info',reference=ref)
        variants=[('gray',0,96,64,bytes([127])*6144,'MASK_IMPORT_NONBINARY'),
                  ('color',2,96,64,bytes([0,0,0])*6144,'MASK_IMPORT_SINGLE_CHANNEL_REQUIRED'),
                  ('alpha',6,96,64,bytes([255,255,255,255])*6144,'MASK_IMPORT_SINGLE_CHANNEL_REQUIRED'),
                  ('size',0,95,64,bytes([255])*6080,'MASK_IMPORT_DIMENSIONS')]
        for name,color,w,h,pixels,error in variants:
            path=transfer/(name+'.png');png(path,w,h,color,pixels)
            changed={**rows[0],'mask_path':str(path),'mask_sha256':sha(path)}
            await import_set({**manifest,'images':[changed,*rows[1:]]},state='failed',expected_error=error)
        gray=transfer/'gray.png'
        normalized=await import_set({**manifest,'images':[{**rows[0],'mask_path':str(gray),'mask_sha256':sha(gray),'binary_policy':'threshold','threshold':128},*rows[1:]]})
        assert normalized['state']=='succeeded'
        corrupt=transfer/'corrupt.png';corrupt.write_bytes(b'broken')
        await import_set({**manifest,'images':[{**rows[0],'mask_path':str(corrupt),'mask_sha256':sha(corrupt)},*rows[1:]]},state='failed',expected_error='MASK_IMPORT_PNG_REQUIRED')
        await import_set({**manifest,'images':[{**rows[0],'mask_sha256':'0'*64},*rows[1:]]},state='failed',expected_error='MASK_IMPORT_SHA_CHANGED')
        passed('strict_binary_rejections_explicit_threshold_corrupt_wrong_dimensions_tamper')
        plan_params={'project_id':project,'profile':'cuda-masks-v1','fixture':'custom','mask_set':ref}
        plan=await rpc('plan_pipeline',plan_params);assert plan['photo_masks']['mask_set']==ref
        await rpc('plan_pipeline',{**plan_params,'mask_mode':True},error='mask_mode must be a string')
        await rpc('plan_pipeline',{'project_id':project,'profile':'cuda-masks-v1'},error='MASK_MODE_EXPLICIT_REQUIRED')
        await rpc('plan_pipeline',{**plan_params,'profile':'cuda-roi-off-v1'},error='MASK_PROFILE_REQUIRED')
        old_hashes={p:sha(p) for p in (project_path/'artifacts'/ref['artifact_id']).rglob('*') if p.is_file()}
        edited=await job('edit_mask_set',{'project_id':project,'parent':ref,'name':'One pixel edit','edits':[{'image_id':photos[0]['image_id'],'operation':'brush','mode':'restore','radius_px':2,'points':[[70,20]]}]})
        assert edited['result']['artifact_id']!=ref['artifact_id']
        assert all(sha(p)==h for p,h in old_hashes.items())
        assert (await rpc('plan_pipeline',plan_params))['photo_masks']['dependency_sha256']==plan['photo_masks']['dependency_sha256']
        new_ref={k:edited['result'][k] for k in ('artifact_id','manifest_sha256')}
        new_plan=await rpc('plan_pipeline',{**plan_params,'mask_set':new_ref})
        assert new_plan['photo_masks']['dependency_sha256']!=plan['photo_masks']['dependency_sha256']
        exported=await job('export_mask_set',{'project_id':project,**ref,'output_directory':str(Path(caps['photo_masks']['export_root'])/str(uuid.uuid4()))})
        reimport=await job('import_mask_set',{'project_id':project,'manifest_path':exported['result']['manifest_path'],'manifest_sha256':exported['result']['manifest_sha256']})
        assert reimport['result']['artifact_id']==ref['artifact_id']
        passed('one_edit_new_version_old_unchanged_dependency_identity_portable_reimport',new_reference=new_ref)
        black_edits=[edit for p in photos for edit in ({'image_id':p['image_id'],'operation':'reset'},{'image_id':p['image_id'],'operation':'invert'})]
        black=await job('edit_mask_set',{'project_id':project,'parent':ref,'name':'Explicit all black feature probe','edits':black_edits})
        black_ref={k:black['result'][k] for k in ('artifact_id','manifest_sha256')}
        rejected=await job('reconstruct',{'project_id':project,'profile':'cpu-masks-v1','fixture':'custom','mask_set':black_ref},state='failed',expected_error='zero usable SIFT')
        assert rejected['result']['failure']['code']=='MASK_NO_FEATURES'
        after_black=await job('edit_mask_set',{'project_id':project,'parent':black_ref,'name':'New version after failure','edits':[{'image_id':photos[0]['image_id'],'operation':'reset'}]})
        retried=await job('retry_job',{'project_id':project,'job_id':rejected['job_id'],'resume':True},state='failed',expected_error='zero usable SIFT')
        assert retried['params']['photo_mask_inputs']['mask_set']==black_ref
        assert retried['params']['photo_mask_inputs']['dependency_sha256']==rejected['params']['photo_mask_inputs']['dependency_sha256']
        passed('actual_all_black_typed_feature_failure_retry_pins_original_version',failed_job=rejected['job_id'],retry_job=retried['job_id'],later_version=after_black['result']['artifact_id'])
        # Damage only a newly created test artifact, preserving its receipt and damaged bytes.
        altered=await rpc('mask_set_info',{'project_id':project,**new_ref})
        damaged=Path(altered['images'][0]['mask_path']);preserved=damaged.read_bytes();(args.output/'before-controlled-damage.png').write_bytes(preserved)
        damaged.write_bytes(preserved[:-9])
        await rpc('mask_set_info',{'project_id':project,**new_ref},error='integrity')
        await rpc('plan_pipeline',{**plan_params,'mask_set':new_ref},error='integrity')
        assert all(sha(path)==expected for path,expected in originals.items())
        passed('controlled_damaged_copy_rejected_original_photos_unchanged')
        report.update(state='passed',initial_reference=ref,photos=photos)
    except Exception as error:
        report.update(state='failed',error=repr(error));raise
    finally:save(args.output/'report.json',report)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('runtime','output','projects','fixtures'):parser.add_argument('--'+name,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
