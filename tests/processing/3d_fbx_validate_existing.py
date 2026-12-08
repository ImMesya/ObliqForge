"""Validate and package an immutable existing export in new output directories."""
import argparse,hashlib,json,os,pathlib,subprocess,time


def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def write(path,value):path.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
def inventory(path):return {p.relative_to(path).as_posix():sha(p) for p in sorted(path.rglob('*')) if p.is_file()}


def main():
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--export',type=pathlib.Path);group.add_argument('--reexport-request',type=pathlib.Path)
    parser.add_argument('--output',type=pathlib.Path,required=True);parser.add_argument('--run-authorized',action='store_true')
    args=parser.parse_args();assert args.run_authorized;args.output.mkdir(parents=True,exist_ok=False)
    root=pathlib.Path(__file__).resolve().parents[2]
    original_request=read(args.reexport_request) if args.reexport_request else None
    source=pathlib.Path(original_request['source_directory']).resolve() if original_request else args.export.resolve();before=inventory(source)
    params=original_request['params'] if original_request else read(source/'portable/export.json')['parameters']
    report={'state':'running','scope':'One bounded export/validation/package component proof, not a worker deliverable' if original_request else 'Existing immutable export revalidation/package only; no reexport or new worker deliverable',
        'source':str(source),'source_inventory':before,'stages':[]}
    def run(operation,input_directory):
        output=(args.output/operation).resolve();request=args.output/(operation+'-request.json')
        value={'operation':operation,'source_directory':str(input_directory),'output_directory':str(output),'params':params}
        if operation=='export_fbx':value.update({key:original_request[key] for key in ('source_artifact_id','source_manifest_sha256')})
        write(request,value)
        command=['C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe','--background','--factory-startup',
            '--disable-autoexec','--offline-mode','--threads','1','--python-exit-code','1','--python',str(root/'src/processing/fbx_engine.py'),'--','--request',str(request.resolve())]
        started=time.monotonic();env=os.environ.copy();env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',OPENBLAS_NUM_THREADS='1')
        with (args.output/(operation+'.log')).open('wb') as log:
            process=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,env=env,timeout=600,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        result=read(output/'result.json');report['stages'].append({'operation':operation,'exit_code':process.returncode,'seconds':time.monotonic()-started,
            'result':str(output/'result.json'),'result_sha256':sha(output/'result.json'),'state':result['state']})
        write(args.output/'report.json',report);assert process.returncode==0 and result['state']=='completed',result
        return output,result
    try:
        export_source,_=run('export_fbx',source) if original_request else (source,None)
        directory,validated=run('validate_fbx',export_source);portable=directory/validated['portable_directory']
        write(portable/'SHA256SUMS.json',{'schema_version':1,'files':inventory(portable)})
        _,packaged=run('package_fbx_bundle',portable)
        assert inventory(source)==before
        report.update(state='passed',source_inventory_unchanged=True,validation=validated['validation'],archive_sha256=packaged['archive_sha256'],
            archive_bytes=packaged['archive_bytes'],package_validation=packaged['validation'])
    except Exception as error:report.update(state='failed',error=str(error));raise
    finally:write(args.output/'report.json',report)


if __name__=='__main__':main()
