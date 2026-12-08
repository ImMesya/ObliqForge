"""Separate official MCP SDK integration on an existing mask set; metadata only."""
import argparse,asyncio,json,uuid
from pathlib import Path
from mcp_client import session,call,save

async def main(a):
    for key in ('runtime','request','output'):setattr(a,key,getattr(a,key).resolve())
    a.output.mkdir(parents=True,exist_ok=False);a.allow_previews=False
    reference=json.loads(a.request.read_text(encoding='utf-8-sig'));params=reference['params']
    report={'state':'running','scope':'Official MCP Python SDK, separate from installed Codex','photos_or_geometry_sent':False,'calls':[]}
    try:
        async with session(a,'sdk') as client:
            tools=await client.list_tools();assert any(t.name=='import_mask_set' for t in tools.tools)
            for name,p in [('get_capabilities',{}),('list_photos',{'project_id':params['project_id'],'limit':2}),
                           ('list_mask_sets',{'project_id':params['project_id'],'limit':2}),
                           ('mask_set_info',{'project_id':params['project_id'],**params['mask_set'],'limit':2}),
                           ('plan_pipeline',{k:v for k,v in params.items() if k!='idempotency_key'})]:
                result=await call(client,name,p);size=len(json.dumps({'api_version':1,'result':result},ensure_ascii=False,separators=(',',':')).encode())
                assert size<=256*1024;report['calls'].append({'method':name,'metadata_bytes':size,'result':result})
        report['state']='passed'
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:save(a.output/'report.json',report)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('runtime','request','output'):parser.add_argument('--'+key,type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
