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
    base_path=(args.base_config or ROOT/'.local/runtime-3C/config.json').resolve()
    config=read(base_path)
    probe=read(args.capability);assert probe['state']=='passed'
    binary=Path(probe['binary']).resolve(strict=True)
    assert sha(binary)==probe['binary_sha256']
    registry=read(ROOT/'src/processing/blender-builds.json')
    build=registry[probe['binary_sha256']]
    assert (probe['blender_version'].removesuffix(' LTS'),probe['build_hash'])==(build['version'],build['build_hash'])
    modules={name:{'path':str(binary.parent/spec['path']),'sha256':spec['sha256']}
             for name,spec in build['fbx_modules'].items()}
    assert set(modules)==set(probe['modules'])
    for name,spec in modules.items():
        assert sha(spec['path'])==spec['sha256']==probe['modules'][name]['sha256']
        assert Path(spec['path']).resolve()==Path(probe['modules'][name]['path']).resolve()
    if args.isolated_output:
        runtime=args.isolated_output.resolve()
        runtime.mkdir(parents=True,exist_ok=False)
        staging=runtime/'staging'
        projects=runtime/'projects';projects.mkdir()
        config['write_roots']=[str(projects)]
        package=runtime/'export-package'
    else:
        assert args.base_config is None
        assert probe['binary_sha256']==config['processing']['blender']['sha256']
        runtime=ROOT/'.local/runtime-3D';runtime.mkdir(parents=True,exist_ok=True)
        staging=ROOT/'.local/staging-3D'
        for key,paths in [('read_roots',['fixtures-3D','deliverables-3D']),('write_roots',['projects-3D','deliverables-3D'])]:
            for relative in paths:
                path=ROOT/'.local'/relative;path.mkdir(parents=True,exist_ok=True);config[key].append(str(path))
        package=ROOT/'.local/export-packages-3D'/str(uuid.uuid4())
    config_path=runtime/'config.json'
    assert not config_path.exists(),'Existing3D runtime must be preserved; use an explicit later package binding receipt'
    for key,path in [('runtime_dir',runtime),('staging_root',staging)]:
        path.mkdir(parents=True,exist_ok=True);config[key]=str(path)
    package.mkdir(parents=True)
    inputs=[p for p in (ROOT/'src/processing').iterdir() if p.is_file() and p.suffix in ['.py','.json']]
    assert any(p.name=='fbx_engine.py' for p in inputs)
    files={}
    for source in inputs:
        shutil.copyfile(source,package/source.name);files[source.name]=sha(source);assert sha(package/source.name)==files[source.name]
    blender={'path':str(binary),'sha256':probe['binary_sha256'],'version':build['version'],'runtime_dirs':[]}
    binding={**config.get('processing',{}),'adapter':'blender-assets/1','blender':blender,
             'scripts_root':str(package),'script_sha256':files,'operation_family':'fbx-export/1',
             'fbx_modules':modules,'capability_receipt':{'path':str(args.capability.resolve()),'sha256':sha(args.capability)}}
    config['export_processing']=binding
    if args.isolated_output:config['reference_blender']=blender
    write(config_path,config)
    write(runtime/'preparation-receipt.json',{'state':'prepared','created_utc':datetime.now(timezone.utc).isoformat(),
        'base_runtime_sha256':sha(base_path),'configuration':str(config_path),'configuration_sha256':sha(config_path),
        'package':str(package),'binding':binding,'legacy_processing_unchanged':config.get('processing')==read(base_path).get('processing'),
        'old_workers_or_user_processes_stopped':False})
    print(runtime/'preparation-receipt.json')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--capability',type=Path,required=True)
    p.add_argument('--isolated-output',type=Path,help='Prepare a new runtime without changing any existing workspace')
    p.add_argument('--base-config',type=Path,help='Configuration to copy when preparing an isolated runtime')
    args=p.parse_args()
    if args.base_config and not args.isolated_output:p.error('--base-config requires --isolated-output')
    main(args)
