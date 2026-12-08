"""Start an owned worker hidden; record startup exit/readiness diagnostics without stopping other processes."""
import hashlib,json,subprocess,sys,time,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
from runtime_recovery import HeldProcess
runtime=ROOT/'.local/runtime-3D';exe=ROOT/'out/build-3D/obliqforge-worker.exe'
out=runtime/('launch-'+str(uuid.uuid4()));out.mkdir(parents=True)
report=dict(state='starting',started_utc=datetime.now(timezone.utc).isoformat(),executable=str(exe),configuration=str(runtime/'config.json'))
def save():(out/'launcher.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
save()
try:
    with (out/'stdout.log').open('wb') as stdout,(out/'stderr.log').open('wb') as stderr:
        process=subprocess.Popen([str(exe),'--config',str(runtime/'config.json')],cwd=exe.parent,stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW)
    held=HeldProcess(process.pid,None,exe)
    owner={**held.info,'exe':str(exe),'sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'logs':str(out)}
    held.close();report.update(owner=owner,state='waiting_for_discovery');save()
    deadline=time.monotonic()+600
    while time.monotonic()<deadline:
        code=process.poll()
        if code is not None:
            report.update(exit_code=code,exit_code_hex=hex(code & 0xffffffff));raise RuntimeError('Worker exited before readiness')
        try:
            discovery=json.loads((runtime/'discovery.json').read_text())
            if discovery['pid']==process.pid:break
        except (OSError,ValueError):pass
        time.sleep(1)
    else:raise TimeoutError('Own worker readiness deadline; process not terminated')
    (runtime/'worker-owned.json').write_text(json.dumps(owner,indent=2),encoding='utf-8')
    report.update(state='ready',ready_utc=datetime.now(timezone.utc).isoformat());save()
except Exception as error:
    report.update(state='failed',error=repr(error));save();raise
finally:print(out/'launcher.json')

