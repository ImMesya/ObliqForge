"""Bounded local mask-file root/junction rejection probes; no jobs are submitted."""
import argparse,asyncio,json,subprocess,uuid
from pathlib import Path
from websockets.asyncio.client import connect
from photo_mask_api_3c import png,save,sha

async def main(a):
    for key in ('runtime','source_report','output'):setattr(a,key,getattr(a,key).resolve())
    a.output.mkdir(parents=True,exist_ok=False)
    source=json.loads(a.source_report.read_text(encoding='utf-8'));project=source['project_id']
    config=json.loads((a.runtime/'config.json').read_text(encoding='utf-8'))
    transfer=Path(config['mask_transfer_root'])/str(uuid.uuid4());transfer.mkdir()
    discovery=json.loads((a.runtime/'discovery.json').read_text());token=Path(discovery['token_file']).read_text().strip()
    report={'state':'running','checks':[],'jobs_submitted':0}
    async def rpc(method,params,reject=False):
        async with connect(discovery['url'],additional_headers={'Authorization':'Bearer '+token},max_size=2**20) as ws:
            await ws.send(json.dumps({'jsonrpc':'2.0','id':str(uuid.uuid4()),'method':method,'params':{'api_version':1,**params}}))
            result=json.loads(await asyncio.wait_for(ws.recv(),30))
        if reject:assert 'error' in result,result;return result
        assert 'result' in result,result
        return result['result']
    try:
        photos=(await rpc('list_photos',{'project_id':project,'limit':100}))['photos']
        outside=a.output/'outside';outside.mkdir();png(outside/'mask.png',photos[0]['width'],photos[0]['height'],0,bytes([255])*(photos[0]['width']*photos[0]['height']))
        link=transfer/'junction'
        quote=lambda value:"'"+str(value).replace("'","''")+"'"
        command='New-Item -ItemType Junction -Path '+quote(link)+' -Value '+quote(outside)+' | Out-Null'
        subprocess.run(['pwsh','-NoProfile','-Command',command],capture_output=True,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
        for name,path in [('outside_read_root',outside/'mask.png'),('junction_escape',link/'mask.png')]:
            rows=[{'image_id':p['image_id'],'state':'unmasked'} for p in photos]
            rows[0]={'image_id':photos[0]['image_id'],'state':'masked','mask_path':str(path),'mask_sha256':sha(outside/'mask.png'),'binary_policy':'strict'}
            manifest=transfer/(name+'.json');save(manifest,{'schema_version':1,'coordinate_frame':'exif-upright-v1','images':rows})
            result=await rpc('import_mask_set',{'project_id':project,'manifest_path':str(manifest),'manifest_sha256':sha(manifest),'idempotency_key':str(uuid.uuid4())},True)
            report['checks'].append({'name':name,'status':'passed','response':result})
        result=await rpc('plan_mask_import',{'project_id':project,'directory':str(link)},True)
        report['checks'].append({'name':'mapping_preview_junction_rejected','status':'passed','response':result})
        report['state']='passed'
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:save(a.output/'report.json',report)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('runtime','source-report','output'):parser.add_argument('--'+key,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
