"""Version a corrected export-only package after proving this runtime's owned worker is idle."""
import hashlib,json,os,shutil,sqlite3,subprocess,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
from runtime_recovery import HeldProcess
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def write(path,value):Path(path).write_text(json.dumps(value,indent=2),encoding='utf-8')
def main():
    runtime=ROOT/'.local/runtime-3D';config_path=runtime/'config.json';config=read(config_path);owner=read(runtime/'worker-owned.json');discovery=read(runtime/'discovery.json')
    assert owner['pid']==discovery['pid'] and sha(owner['exe'])==owner['sha256']
    assert Path(owner['exe']).resolve()==ROOT/'out/build-3D/obliqforge-worker.exe'
    package=ROOT/'.local/export-packages-3D'/str(uuid.uuid4());package.mkdir(parents=True)
    files={}
    for source in (ROOT/'src/processing').iterdir():
        if source.is_file() and source.suffix in ('.py','.json'):
            shutil.copyfile(source,package/source.name);files[source.name]=sha(source);assert sha(package/source.name)==files[source.name]
    previous_binding=config['export_processing'];assert files!=previous_binding['script_sha256'],'No package change to install'
    assert sha(previous_binding['blender']['path'])==previous_binding['blender']['sha256']
    for module in previous_binding['fbx_modules'].values():assert sha(module['path'])==module['sha256']
    response=subprocess.check_output([str(ROOT/'out/build-3D/obliqforge-cli.exe'),'--runtime',str(runtime),'list_projects','--json'],encoding='utf-8')
    checks=[]
    for project in json.loads(response)['projects']:
        with sqlite3.connect(Path(project['path']).joinpath('obliqforge.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
            active=[list(row) for row in db.execute("SELECT id,state FROM jobs WHERE state IN ('queued','running','cancel_requested')")]
        checks.append({'project_id':project['project_id'],'active_jobs':active});assert not active,'Active job; update prohibited'
    history=runtime/'config-history'/str(uuid.uuid4());history.mkdir(parents=True)
    shutil.copyfile(config_path,history/'config-before.json');old_sha=sha(config_path);assert sha(history/'config-before.json')==old_sha
    report={'state':'prepared','created_utc':datetime.now(timezone.utc).isoformat(),'owned_idle_worker':owner,'active_job_checks':checks,'previous_config_path':str(history/'config-before.json'),'previous_config_sha256':old_sha,'previous_export_binding':previous_binding,'new_package':str(package),'source_hashes':files,'legacy_processing_changed':False,'historical_packages_modified':False}
    write(history/'transition.json',report)
    held=HeldProcess(owner['pid'],owner['creation_filetime'],owner['exe'])
    try:held.kill();assert held.stopped()
    finally:held.close()
    config['export_processing']={**previous_binding,'scripts_root':str(package),'script_sha256':files}
    temporary=runtime/('config.new-'+str(uuid.uuid4())+'.json');write(temporary,config)
    with temporary.open('rb+') as stream:stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,config_path)
    report.update(state='passed',new_config_sha256=sha(config_path),owned_idle_worker_stopped=True)
    write(history/'config-after.json',config);write(history/'transition.json',report);print(history/'transition.json')
if __name__=='__main__':main()
