"""Native and MCP typed rejection checks; never submit a valid heavy job."""
import argparse,asyncio,copy,json,subprocess,sys,uuid
from pathlib import Path
from jsonschema import Draft202012Validator
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters,stdio_client
from lod_runtime_3b1 import Run,ROOT

async def main(a):
    run=Run(a.runtime,a.output);base=json.loads(a.request.read_text(encoding='utf-8-sig'))['params'];checks=[]
    original=run.call('list_jobs',dict(project_id=base['project_id'],limit=100))['jobs']
    cases=[]
    def case(name,change):
        p=copy.deepcopy(base);p['idempotency_key']=str(uuid.uuid4());change(p['parameters']);cases.append((name,p))
    case('wrong_reference_sha',lambda p:p['levels'][1]['source_geometry'].update(manifest_sha256='a'*64))
    case('wrong_reuse_resolution',lambda p:p['levels'][0].update(texture_resolution=1024))
    case('wrong_geometry_budget',lambda p:p['levels'][1].update(target_triangles=8000))
    case('mixed_reference_modes',lambda p:p['levels'][1].update(reuse_export=p['levels'][0]['reuse_export']))
    case('reuse_uv_override',lambda p:p['levels'][0].update(uv={'padding_px':10}))
    case('conflicting_padding_alias',lambda p:p['levels'][1]['uv'].update(required_padding_px=8))
    case('dilation_exceeds_required',lambda p:p['levels'][1]['uv'].update(bake_dilation_px=11))
    case('legacy_guard_rejected',lambda p:p['levels'][1]['uv'].update(uv_profile='smart66-concave-v2'))
    case('arbitrary_command_rejected',lambda p:p.update(shell='never execute'))
    case('unknown_reference_field',lambda p:p['levels'][1]['source_geometry'].update(path='untrusted'))
    try:
        server=StdioServerParameters(command=sys.executable,args=['-I',str(ROOT/'src/mcp/bridge.py'),'--runtime',str(run.runtime)])
        async with stdio_client(server) as streams:
            async with ClientSession(*streams) as client:
                init=await client.initialize();assert init.server_info.version=='3B.1'
                tools=await client.list_tools();lod=next(t for t in tools.tools if t.name=='lod_generate')
                Draft202012Validator(lod.input_schema).validate(base)
                for name,p in cases:
                    file=run.output/(name+'.json');file.write_text(json.dumps(p),encoding='utf-8')
                    raw=subprocess.run([str(run.cli),'--runtime',str(run.runtime),'lod_generate','--params-file',str(file),'--json'],capture_output=True,text=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
                    assert raw.returncode!=0,(name,raw.stdout)
                    value=await client.call_tool('lod_generate',p)
                    assert value.is_error,(name,value)
                    checks.append(dict(name=name,cli_error=raw.stderr or raw.stdout,mcp_error=[v.text for v in value.content if v.type=='text'],state='passed'));run.report['checks']=checks;run.save()
        current=run.call('list_jobs',dict(project_id=base['project_id'],limit=100))['jobs']
        assert [j['job_id'] for j in current]==[j['job_id'] for j in original],'Rejected input queued work'
        run.report.update(state='passed',checks=checks,rejected_requests_queued_no_jobs=True)
    except Exception as error:run.report.update(state='failed',error=repr(error));raise
    finally:run.save();print(run.output/'report.json')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('runtime','output','request'):p.add_argument('--'+name,type=Path,required=True)
    asyncio.run(main(p.parse_args()))
