"""Targeted real-worker edge checks on the isolated API fixture, never a user project."""
import argparse,asyncio,json,shutil,struct,time,uuid,zlib
from pathlib import Path
from websockets.asyncio.client import connect
from photo_mask_api_3c import png,save,sha

async def main(a):
    for key in ('runtime','source_report','output','jpeg'):setattr(a,key,getattr(a,key).resolve())
    a.output.mkdir(parents=True,exist_ok=False)
    source=json.loads(a.source_report.read_text(encoding='utf-8'));assert source['state']=='passed'
    project=source['project_id'];project_path=Path(source['project_path']).resolve()
    assert '.local\\projects-3C\\Masks API ' in str(project_path)
    report={'state':'running','checks':[],'project_id':project}
    def passed(name,**detail):report['checks'].append({'name':name,'status':'passed',**detail});save(a.output/'report.json',report)
    discovery=json.loads((a.runtime/'discovery.json').read_text());token=Path(discovery['token_file']).read_text().strip()
    async def rpc(method,params,raw=None,error=None):
        message=raw or json.dumps({'jsonrpc':'2.0','id':str(uuid.uuid4()),'method':method,'params':{'api_version':1,**params}})
        async with connect(discovery['url'],additional_headers={'Authorization':'Bearer '+token},max_size=2**20) as ws:
            await ws.send(message);value=json.loads(await asyncio.wait_for(ws.recv(),90))
        if error:assert 'error' in value and error in value['error']['message'],value;return value
        assert 'result' in value,value
        return value['result']
    async def job(method,params,state='succeeded'):
        accepted=await rpc(method,{'project_id':project,**params,'idempotency_key':str(uuid.uuid4())});deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            status=await rpc('job_status',{'project_id':project,'job_id':accepted['job_id']})
            if status['state'] not in ('queued','running','cancel_requested'):break
            await asyncio.sleep(.1)
        assert status['state']==state,status;save(a.output/(accepted['job_id']+'.json'),status);return status
    try:
        original=(await rpc('mask_set_info',{'project_id':project,**source['initial_reference'],'limit':100}))['images']
        fixture=Path(source['fixture']);long=fixture/('a'*90)/('b'*90)/('c'*90)
        png(long/'same.png',96,64,2,bytes((x*73+31)%256 for x in range(96*64*3)))
        shutil.copyfile(a.jpeg,long/'same.jpg')
        assert len(str(long/'same.png'))>260
        await job('import_photos',{'paths':[str(long)]})
        photos=(await rpc('list_photos',{'project_id':project,'limit':100}))['photos'];assert len(photos)==6
        config=json.loads((a.runtime/'config.json').read_text(encoding='utf-8'))
        transfer=Path(config['mask_transfer_root'])/str(uuid.uuid4());transfer.mkdir()
        for p in photos:
            if p['image_id'] in {sha(long/'same.png'),sha(long/'same.jpg')}:
                png(transfer/(p['image_id']+'.png'),p['width'],p['height'],0,bytes([255])*(p['width']*p['height']))
        preview=await rpc('plan_mask_import',{'project_id':project,'directory':str(transfer),'limit':100})
        assert sum(e['mapping_status']=='matched' for e in preview['images'])==2
        passed('long_path_unicode_and_same_stem_distinct_extensions',maximum_path_length=len(str(long/'same.png')))
        probe=next(c for c in source['checks'] if c['name']=='actual_all_black_typed_feature_failure_retry_pins_original_version')
        original_job=await rpc('job_status',{'project_id':project,'job_id':probe['failed_job']})
        retry=await job('retry_job',{'job_id':probe['failed_job'],'resume':True},'failed')
        assert retry['params']['photo_mask_inputs']==original_job['params']['photo_mask_inputs']
        assert retry['params']['photo_mask_inputs']['image_count']==4 and retry['result']['failure']['code']=='MASK_NO_FEATURES'
        inputs=json.loads((project_path/'jobs'/retry['job_id']/'inputs.json').read_text());assert len(inputs)==4
        await rpc('plan_pipeline',{'project_id':project,'profile':'cpu-masks-v1','mask_set':source['initial_reference']},error='MASK_SET_PHOTO_COLLECTION_CHANGED')
        passed('retry_pins_four_photos_after_project_grows_to_six',retry_job=retry['job_id'])
        raw='{"jsonrpc":"2.0","id":1,"method":"edit_mask_set","params":{"api_version":1,"project_id":"'+project+'","parent":{},"parent":{},"edits":[],"idempotency_key":"duplicate"}}'
        await rpc('edit_mask_set',{},raw=raw,error='MASK_JSON_DUPLICATE_KEY');passed('duplicate_rpc_json_keys_rejected')
        # Gray PNG tRNS must not be silently converted to an opaque gray mask.
        target=transfer/'transparent-gray.png';png(target,96,64,0,bytes([255])*6144)
        chunk=b'tRNS'+b'\0\xff';data=target.read_bytes();target.write_bytes(data[:33]+struct.pack('>I',2)+chunk+struct.pack('>I',zlib.crc32(chunk))+data[33:])
        rows=[{'image_id':p['image_id'],'state':'unmasked'} for p in photos]
        rows[0]={'image_id':original[0]['image_id'],'state':'masked','mask_path':str(target),'mask_sha256':sha(target),'binary_policy':'strict'}
        # Preserve one entry per ID after selecting the source-sized photo.
        rows=[{'image_id':p['image_id'],'state':'masked','mask_path':str(target),'mask_sha256':sha(target),'binary_policy':'strict'} if p['image_id']==original[0]['image_id'] else {'image_id':p['image_id'],'state':'unmasked'} for p in photos]
        manifest=transfer/'transparent-import.json';save(manifest,{'schema_version':1,'coordinate_frame':'exif-upright-v1','images':rows})
        failed=await job('import_mask_set',{'manifest_path':str(manifest),'manifest_sha256':sha(manifest)},'failed');assert 'SINGLE_CHANNEL_REQUIRED' in failed['error']
        passed('grayscale_transparency_rejected')
        # The preceding API run intentionally damaged this NEW test artifact. Preserve and remove only that file.
        edited=next(c for c in source['checks'] if c['name']=='one_edit_new_version_old_unchanged_dependency_identity_portable_reimport')['new_reference']
        directory=project_path/'artifacts'/edited['artifact_id'];entries=json.loads((directory/'mask-set.json').read_text())['images']
        path=(directory/entries[0]['path']).resolve();assert path.is_relative_to(directory.resolve()) and path.is_file()
        path.rename(a.output/'preserved-intentionally-damaged-mask.png')
        await rpc('mask_set_info',{'project_id':project,**edited},error='ARTIFACT_INTEGRITY_BLOCKED')
        passed('missing_published_mask_is_error_without_white_fallback',artifact_id=edited['artifact_id'])
        report['state']='passed'
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:save(a.output/'report.json',report)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('runtime','source-report','output','jpeg'):parser.add_argument('--'+key,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
