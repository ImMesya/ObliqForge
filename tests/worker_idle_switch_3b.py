"""Stop only an explicitly identified owned worker after checking every job page."""
import argparse, json, subprocess, uuid
from pathlib import Path
from runtime_recovery import HeldProcess


def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    report = dict(state='checking', runtime=str(args.runtime), passes=[])
    held = HeldProcess(args.pid, args.creation_filetime, args.worker)
    report['process'] = held.info

    def call(method, params):
        path = args.output / (str(uuid.uuid4()) + '.json')
        path.write_text(json.dumps(params), encoding='utf-8')
        run = subprocess.run([str(args.cli), '--runtime', str(args.runtime), method,
                              '--params-file', str(path), '--json'], capture_output=True,
                             text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        assert run.returncode == 0, run.stdout + run.stderr
        return json.loads(run.stdout)

    try:
        for _ in range(2):
            projects = call('list_projects', {})['projects']
            checked = []
            for project in projects:
                params = dict(project_id=project['project_id'], limit=10)
                active = []
                count = 0
                while True:
                    page = call('list_jobs', params)
                    jobs = page['jobs']; count += len(jobs)
                    active += [j['job_id'] for j in jobs if j['state'] in ('queued', 'running', 'cancel_requested')]
                    if not jobs or not page.get('next_cursor'):
                        break
                    params['before'] = page['next_cursor']
                checked.append(dict(project_id=project['project_id'], checked_jobs=count, active=active))
                assert not active, 'Active jobs prohibit worker switching'
            report['passes'].append(checked)
        assert not held.stopped(0), 'Owned worker already exited'
        held.kill()
        assert held.stopped(10000), 'Owned worker did not exit'
        report['state'] = 'passed'
    except Exception as error:
        report.update(state='failed', error=repr(error))
        raise
    finally:
        held.close()
        (args.output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(args.output / 'report.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('runtime', 'worker', 'cli', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--creation-filetime', required=True)
    main(parser.parse_args())
