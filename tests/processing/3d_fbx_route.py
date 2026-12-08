"""Serial offline production-entry analytic route, no app or user processes."""
import argparse,hashlib,json,os,pathlib,shutil,subprocess,time,uuid


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def write(path,value):path.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
def inventory(path):return {p.relative_to(path).as_posix():sha(p) for p in sorted(path.rglob('*')) if p.is_file()}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=pathlib.Path,required=True);parser.add_argument('--output',type=pathlib.Path,required=True)
    parser.add_argument('--run-authorized',action='store_true');args=parser.parse_args();assert args.run_authorized
    root=pathlib.Path(__file__).resolve().parents[2];engine=root/'src/processing/fbx_engine.py'
    executable=pathlib.Path('C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
    args.output.mkdir(parents=True,exist_ok=False);source=args.source.resolve();manifest=read(source/'manifest.json')
    report={'state':'running','source':str(source),'source_manifest_sha256':sha(source/'manifest.json'),'engine_sha256':sha(engine),'cases':[]}
    def run(name,request,expected_error=None):
        request_path=args.output/(name+'-request.json');log=args.output/(name+'.log');request['output_directory']=str(args.output/name);write(request_path,request)
        started=time.monotonic();env=os.environ.copy();env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',OPENBLAS_NUM_THREADS='1')
        command=[str(executable),'--background','--factory-startup','--disable-autoexec','--offline-mode','--threads','1','--python-exit-code','1','--python',str(engine),'--','--request',str(request_path)]
        with log.open('wb') as stream:done=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,timeout=180,env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        result_path=args.output/name/'result.json';result=read(result_path) if result_path.is_file() else {}
        passed=(done.returncode==0 and result.get('state')=='completed') if expected_error is None else done.returncode!=0 and result.get('error_code')==expected_error
        report['cases'].append({'name':name,'status':'passed' if passed else 'failed','exit_code':done.returncode,'seconds':time.monotonic()-started,
            'expected_error':expected_error,'actual_error':result.get('error_code'),'result':str(result_path),'result_sha256':sha(result_path) if result_path.is_file() else None})
        write(args.output/'report.json',report);assert passed,(name,result.get('error'),log)
        return result
    try:
        variants=[('static',{'format':'fbx','export_profile':'fbx-static-interchange-v1','source_axes':'z_up_y_forward','uniform_scale':1,
                            'units':{'mode':'source_units_unknown','acknowledge':True}}),
                  ('unreal',{'format':'fbx','export_profile':'fbx-unreal-static-v1','source_axes':'z_up_y_forward','uniform_scale':1,
                            'units':{'mode':'user_declared_units','meters_per_source_unit':.01}}),
                  ('static-y-up',{'format':'fbx','export_profile':'fbx-static-interchange-v1','source_axes':'y_up_minus_z_forward','uniform_scale':2,
                            'units':{'mode':'user_declared_units','meters_per_source_unit':.5}})]
        for label,params in variants:
            exported=run(label+'-export',{'operation':'export_fbx','source_directory':str(source),'source_artifact_id':manifest['artifact_id'],
                'source_manifest_sha256':report['source_manifest_sha256'],'params':params})
            validated=run(label+'-validate',{'operation':'validate_fbx','source_directory':str(args.output/(label+'-export')),'params':params})
            slots=validated['validation']['material_bindings']['slots']
            assert validated['validation']['preserved_fbx_basis']['status']=='passed'
            assert validated['validation']['viewer_serialization']['status']=='passed'
            assert validated['validation']['native_blender_basis']['status'] in ('passed','failed_tolerance','failed_invalid_basis')
            if validated['validation']['native_blender_basis']['status']!='passed':
                assert validated['validation']['quality_status']=='quality_limited' and validated['validation']['limitations']
            assert len(slots)==2 and all(slot['status']=='passed' and slot['opacity']==1 for slot in slots)
            assert slots[0]['true_black_pixels']>0 and slots[1]['true_black_pixels']==0
            assert all(set(slot['resolved_texture_paths'])=={'color','normal'} for slot in slots)
            expected_dimensions={'static':[200,400,300],'unreal':[3,2,4],'static-y-up':[200,300,400]}[label]
            measured=[b-a for a,b in zip(exported['export']['fbx_statistics']['bounds_min'],exported['export']['fbx_statistics']['bounds_max'])]
            assert max(abs(a-b)/b for a,b in zip(measured,expected_dimensions))<=1e-6
            assert exported['unit_transform']['physical_scale_known'] is False
            portable=args.output/(label+'-validate')/validated['portable_directory']
            descriptor=read(portable/'viewer-manifest.json')
            assert 'artifact_id' not in descriptor and descriptor['identity_scope']=='portable_viewer_descriptor_not_project_artifact'
            assert descriptor['source_artifact_id']==manifest['artifact_id'] and uuid.UUID(descriptor['descriptor_id'])
            assert descriptor['unit_transform']==exported['unit_transform'] and descriptor['parameters']==params
            portable_metadata=read(portable/'export.json')
            assert portable_metadata['native_blender_basis']==validated['validation']['native_blender_basis']
            assert portable_metadata['quality_status']==validated['validation']['quality_status']
            write(portable/'SHA256SUMS.json',{'schema_version':1,'files':inventory(portable)})
            run(label+'-package',{'operation':'package_fbx_bundle','source_directory':str(portable),'params':params})
        report['state']='passed';report['scope']='Actual export, separate relocated Blender import, ZIP extraction and actual second import for both profiles and both source frames; independent expected dimensions; analytic source only.'
    except Exception as error:report.update(state='failed',error=str(error));raise
    finally:write(args.output/'report.json',report)
    print(json.dumps({'state':report['state'],'output':str(args.output)}))


if __name__=='__main__':main()
