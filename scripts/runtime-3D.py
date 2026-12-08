"""Prepare a new local runtime and versioned export-only package; preserve all older bindings."""
import argparse,hashlib,json,shutil,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write(p,v):Path(p).write_text(json.dumps(v,indent=2),encoding='utf-8')
def main(args):
    runtime=ROOT/'.local/runtime-3D';runtime.mkdir(parents=True,exist_ok=True)
    config_path=runtime/'config.json'
    assert not config_path.exists(),'Existing3D runtime must be preserved; use an explicit later package binding receipt'
    config=read(ROOT/'.local/runtime-3C/config.json')
    probe=read(args.capability);assert probe['state']=='passed'
    assert sha(probe['binary'])==probe['binary_sha256']==config['processing']['blender']['sha256']
    for v in probe['modules'].values():assert sha(v['path'])==v['sha256']
    for key,path in [('runtime_dir',runtime),('staging_root',ROOT/'.local/staging-3D')]:
        path.mkdir(parents=True,exist_ok=True);config[key]=str(path)
    for key,paths in [('read_roots',['fixtures-3D','deliverables-3D']),('write_roots',['projects-3D','deliverables-3D'])]:
        for relative in paths:
            path=ROOT/'.local'/relative;path.mkdir(parents=True,exist_ok=True);config[key].append(str(path))
    package=ROOT/'.local/export-packages-3D'/str(uuid.uuid4());package.mkdir(parents=True)
    inputs=[p for p in (ROOT/'src/processing').iterdir() if p.is_file() and p.suffix in ['.py','.json']]
    assert any(p.name=='fbx_engine.py' for p in inputs)
    files={}
    for source in inputs:
        shutil.copyfile(source,package/source.name);files[source.name]=sha(source);assert sha(package/source.name)==files[source.name]
    binding={**config['processing'],'scripts_root':str(package),'script_sha256':files,'operation_family':'fbx-export/1',
             'fbx_modules':probe['modules'],'capability_receipt':{'path':str(args.capability.resolve()),'sha256':sha(args.capability)}}
    config['export_processing']=binding
    write(config_path,config)
    write(runtime/'preparation-receipt.json',{'state':'prepared','created_utc':datetime.now(timezone.utc).isoformat(),
        'base_runtime_sha256':sha(ROOT/'.local/runtime-3C/config.json'),'configuration':str(config_path),'configuration_sha256':sha(config_path),
        'package':str(package),'binding':binding,'legacy_processing_unchanged':config['processing']==read(ROOT/'.local/runtime-3C/config.json')['processing'],
        'old_workers_or_user_processes_stopped':False})
    print(runtime/'preparation-receipt.json')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--capability',type=Path,required=True);main(p.parse_args())
