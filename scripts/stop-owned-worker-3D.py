"""Preserve binaries and stop only this preparation's identity-checked idle worker."""
import hashlib, json, shutil, sqlite3, subprocess, sys, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tests'))
from runtime_recovery import HeldProcess


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


runtime = ROOT/'.local/runtime-3D'
owner = read(runtime/'worker-owned.json'); discovery = read(runtime/'discovery.json')
assert owner['pid'] == discovery['pid'] and sha(owner['exe']) == owner['sha256']
assert Path(owner['exe']).resolve() == ROOT/'out/build-3D/obliqforge-worker.exe'
projects = json.loads(subprocess.check_output([str(ROOT/'out/build-3D/obliqforge-cli.exe'),
    '--runtime', str(runtime), 'list_projects', '--json'], encoding='utf-8'))['projects']
checks = []
for project in projects:
    with sqlite3.connect((Path(project['path'])/'obliqforge.sqlite').resolve().as_uri()+'?mode=ro', uri=True) as db:
        active = [list(row) for row in db.execute("SELECT id,state FROM jobs WHERE state IN ('queued','running','cancel_requested')")]
    checks.append({'project_id': project['project_id'], 'active_jobs': active})
    assert not active, 'Active work prohibits stopping the worker'
output = ROOT/'.local/binaries-3D'/str(uuid.uuid4()); output.mkdir(parents=True)
files = {}
for path in (ROOT/'out/build-3D').glob('*.exe'):
    digest = sha(path); shutil.copyfile(path, output/path.name)
    assert sha(output/path.name) == digest == sha(path)
    files[path.name] = digest
report = {'state': 'prepared', 'owner': owner, 'active_job_checks': checks,
          'preserved_binaries': files, 'configuration_sha256': sha(runtime/'config.json')}
receipt = output/'idle-stop.json'
receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
held = HeldProcess(owner['pid'], owner['creation_filetime'], owner['exe'])
try:
    held.kill(); assert held.stopped()
finally:
    held.close()
report.update(state='passed', owned_idle_process_stopped=True)
receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
print(receipt, flush=True)
