"""Deliberately damaged NEW analytic copies; original receipts remain untouched."""
import argparse,ast,copy,hashlib,io,json,os,pathlib,shutil,struct,subprocess,time,zipfile


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def write(path,value):path.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
def inventory(path):return {p.relative_to(path).as_posix():sha(p) for p in sorted(path.rglob('*')) if p.is_file() and p.name!='result.json'}


def change_expected_scale(path,factor):
    with zipfile.ZipFile(path) as archive:items={name:archive.read(name) for name in archive.namelist()}
    data=items['vertices.npy'];assert data[:6]==b'\x93NUMPY';major=data[6]
    size=struct.unpack_from('<H' if major==1 else '<I',data,8)[0];offset=10 if major==1 else 12
    header=ast.literal_eval(data[offset:offset+size].decode().strip());assert header['descr']=='<f8'
    body=data[offset+size:];values=struct.unpack('<'+'d'*(len(body)//8),body)
    items['vertices.npy']=data[:offset+size]+struct.pack('<'+'d'*len(values),*(value*factor for value in values))
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,value in items.items():archive.writestr(name,value)


def change_expected_basis(path,key):
    with zipfile.ZipFile(path) as archive:items={name:archive.read(name) for name in archive.namelist()}
    name=key+'.npy';data=items[name];major=data[6]
    size=struct.unpack_from('<H' if major==1 else '<I',data,8)[0];offset=10 if major==1 else 12
    header=ast.literal_eval(data[offset:offset+size].decode().strip());assert header['descr']=='<f8'
    body=bytearray(data[offset+size:]);struct.pack_into('<d',body,0,struct.unpack_from('<d',body)[0]+.01)
    items[name]=data[:offset+size]+body
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,value in items.items():archive.writestr(name,value)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=pathlib.Path,required=True);parser.add_argument('--route',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True);parser.add_argument('--run-authorized',action='store_true');args=parser.parse_args();assert args.run_authorized
    args.output.mkdir(parents=True,exist_ok=False);root=pathlib.Path(__file__).resolve().parents[2]
    source=args.source.resolve();route=args.route.resolve();source_sha=sha(source/'manifest.json');manifest=read(source/'manifest.json')
    basic={'operation':'export_fbx','source_directory':str(source),'source_artifact_id':manifest['artifact_id'],'source_manifest_sha256':source_sha,
        'params':{'format':'fbx','export_profile':'fbx-static-interchange-v1','source_axes':'z_up_y_forward','uniform_scale':1,
                  'units':{'mode':'source_units_unknown','acknowledge':True}}}
    report={'state':'running','scope':'Expected typed failures on owned new copies; inner-guard cases deliberately re-anchor only their synthetic outer inventory.',
            'original_source_manifest_sha256':source_sha,'cases':[]}
    def run(name,request,error):
        request['output_directory']=str(args.output/(name+'-result'));request_path=args.output/(name+'-request.json');write(request_path,request)
        command=['C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe','--background','--factory-startup','--disable-autoexec','--offline-mode','--threads','1','--python-exit-code','1','--python',str(root/'src/processing/fbx_engine.py'),'--','--request',str(request_path)]
        env=os.environ.copy();env.update(PYTHONDONTWRITEBYTECODE='1',OPENBLAS_NUM_THREADS='1');started=time.monotonic()
        with (args.output/(name+'.log')).open('wb') as stream:done=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,timeout=120,env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        result_path=pathlib.Path(request['output_directory'])/'result.json';result=read(result_path) if result_path.is_file() else {}
        passed=done.returncode!=0 and result.get('error_code')==error
        report['cases'].append({'name':name,'status':'passed' if passed else 'failed','expected_error':error,'actual_error':result.get('error_code'),
            'exit_code':done.returncode,'seconds':time.monotonic()-started,'result':str(result_path),'result_sha256':sha(result_path) if result_path.is_file() else None})
        write(args.output/'report.json',report);assert passed,(name,result)
    try:
        for name,key,value,error in (
            ('unknown-profile','export_profile','missing-profile','UNKNOWN_FBX_PROFILE'),
            ('unknown-axes','source_axes','arbitrary-affine','FBX_SOURCE_AXES_UNSUPPORTED'),
            ('negative-scale','uniform_scale',-1,'FBX_UNIFORM_SCALE_INVALID'),
            ('unknown-units-unacknowledged','units',{'mode':'source_units_unknown','acknowledge':False},'FBX_UNKNOWN_UNITS_ACKNOWLEDGEMENT_REQUIRED'),
            ('zero-declared-units','units',{'mode':'user_declared_units','meters_per_source_unit':0},'FBX_METERS_PER_SOURCE_UNIT_INVALID')):
            request=copy.deepcopy(basic);request['params'][key]=value;run(name,request,error)
        for name,changed,error in (('changed-source','asset.glb','FBX_SOURCE_FILE_CHANGED'),('changed-source-manifest','manifest.json','FBX_SOURCE_MANIFEST_CHANGED')):
            clone=args.output/(name+'-input');shutil.copytree(source,clone)
            with (clone/changed).open('ab') as stream:stream.write(b' ')
            request=copy.deepcopy(basic);request['source_directory']=str(clone);run(name,request,error)
        for name in ('scale-times100','scale-divide100','missing-texture','path-escape','double-green-inversion','swapped-slot-textures',
                     'changed-corner-normal','changed-corner-tangent'):
            clone=args.output/(name+'-input');shutil.copytree(route/'unreal-export',clone)
            exported=read(clone/'result.json');materials=read(clone/'portable/materials.json')
            normal=materials['materials'][0]['maps']['normal'];target=clone/'portable'/normal['path']
            error='FBX_CORNER_MAPPING_OR_WINDING_CHANGED'
            if name.startswith('scale-'):change_expected_scale(clone/'export-contract.npz',100 if name=='scale-times100' else .01)
            elif name.startswith('changed-corner-'):
                change_expected_basis(clone/'export-contract.npz','normals' if name.endswith('normal') else 'tangents')
                error='FBX_NORMALS_CHANGED' if name.endswith('normal') else 'FBX_TANGENT_BASIS_CHANGED'
            elif name=='missing-texture':
                target.unlink();error='FBX_DEPENDENCY_MISSING'
            elif name=='path-escape':
                normal['path']='../escape.png';shutil.copyfile(source/'textures/normal_0.png',clone/'escape.png');error='FBX_PATH_ESCAPE'
            elif name=='swapped-slot-textures':
                # All files still exist and their hashes/pixels remain valid.
                # Only the declared per-slot associations contradict the FBX.
                left,right=materials['materials'][:2]
                left['maps'],right['maps']=right['maps'],left['maps']
                error='FBX_IMPORTED_MATERIAL_TEXTURE_MISMATCH'
            else:
                # For this fixed fixture a second G inversion has exactly the
                # canonical source pixels; do not mutate the original map.
                shutil.copyfile(source/'textures/normal_0.png',target);normal['sha256']=sha(target);error='FBX_NORMAL_CANONICAL_PIXELS_CHANGED'
            write(clone/'portable/materials.json',materials)
            if name!='missing-texture':exported['files']=inventory(clone);write(clone/'result.json',exported)
            run(name,{'operation':'validate_fbx','source_directory':str(clone),'params':basic['params']},error)
        assert sha(source/'manifest.json')==source_sha
        for name,expected in manifest['files'].items():assert sha(source/name)==expected
        report.update(state='passed',original_source_inventory_unchanged=True)
    except Exception as error:report.update(state='failed',error=str(error));raise
    finally:write(args.output/'report.json',report)
    print(json.dumps({'state':report['state'],'output':str(args.output),'cases':len(report['cases'])}))


if __name__=='__main__':main()
