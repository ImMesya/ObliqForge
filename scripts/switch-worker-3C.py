"""Replace only the recorded, idle3B.1 worker after checking its identity and queues."""
import argparse,asyncio,hashlib,json,shutil,sqlite3,subprocess,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
from websockets.asyncio.client import connect
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
from runtime_recovery import HeldProcess

async def main(args):
    old=ROOT/'.local'/args.from_runtime;new=ROOT/'.local/runtime-3C'
    output=new/('switch-'+str(uuid.uuid4()));output.mkdir(parents=True)
    report={'state':'checking','utc':datetime.now(timezone.utc).isoformat(),'scope':'Idle recorded worker version change; no crash-recovery campaign'}
    def save():(output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    save()
    owner=json.loads((old/'worker-owned.json').read_text(encoding='utf-8'))
    assert hashlib.sha256(Path(owner['exe']).read_bytes()).hexdigest()==owner['sha256']
    discovery=json.loads((old/'discovery.json').read_text());assert discovery['pid']==owner['pid']
    token=Path(discovery['token_file']).read_text().strip()
    async with connect(discovery['url'],additional_headers={'Authorization':'Bearer '+token}) as ws:
        await ws.send(json.dumps({'jsonrpc':'2.0','id':1,'method':'list_projects','params':{'api_version':1}}))
        projects=json.loads(await asyncio.wait_for(ws.recv(),30))['result']['projects']
    queues=[]
    for project in projects:
        db=sqlite3.connect(Path(project['path'],'obliqforge.sqlite').resolve().as_uri()+'?mode=ro',uri=True)
        active=db.execute("SELECT id,state FROM jobs WHERE state IN ('queued','running','cancel_requested')").fetchall();db.close()
        queues.append({'project_id':project['project_id'],'active':active});assert not active,'Active jobs prohibit worker replacement'
    report['queues']=queues
    assert (ROOT/'out/build-3C/obliqforge-worker.exe').is_file()
    held=HeldProcess(owner['pid'],owner['creation_filetime'],owner['exe'])
    try:
        report['verified_old_owner']=held.info;save()
        # The old worker has no shutdown RPC. Stop its verified idle process only.
        held.kill();assert held.stopped()
    finally:held.close()
    report['old_idle_worker_stopped']=True;save()
    if args.stop_for_build:
        snapshot=ROOT/'.local/binaries-3C'/('worker-before-build-'+str(uuid.uuid4()));snapshot.mkdir(parents=True)
        for file in (ROOT/'out/build-3C').glob('*.exe'):shutil.copyfile(file,snapshot/file.name)
        report.update(state='passed',binary_snapshot=str(snapshot),new_worker_not_started='Explicit stop-for-build mode');save();print(output/'report.json');return
    completed=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/start-worker-3C.py')],cwd=ROOT,creationflags=subprocess.CREATE_NO_WINDOW)
    report['new_launcher_exit_code']=completed.returncode;report['state']='passed' if completed.returncode==0 else 'failed';save()
    print(output/'report.json');assert completed.returncode==0

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--from-runtime',choices=['runtime-3B1','runtime-3C'],default='runtime-3B1');parser.add_argument('--stop-for-build',action='store_true')
    asyncio.run(main(parser.parse_args()))
