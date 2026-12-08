"""Finish the already interrupted LOD test without another cancellation or worker kill."""
import argparse
import hashlib
import json
import time
import uuid
from pathlib import Path
from lod_runtime import Run


def main(args):
    prior = json.loads(args.interrupted_report.read_text())
    assert prior['owned_tree_stopped_after_worker_exit'] is True
    interrupted = prior['at_software_interruption']
    run = Run(args.runtime, args.output)
    run.report.update(prior_receipt=str(args.interrupted_report.resolve()),
                      scope='Continuation of the same single software interruption; no further process termination')
    try:
        project_id = interrupted['project_id']
        deadline = time.monotonic() + 600
        while True:
            try:
                status = run.call('job_status', dict(project_id=project_id, job_id=interrupted['job_id']))
                break
            except AssertionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1)
        assert status['state'] == 'interrupted', status
        run.report['recovered_status'] = status
        run.save()
        if args.completed_job:
            final_job = args.completed_job
            completed = run.call('job_status', dict(project_id=project_id, job_id=final_job))
            assert completed['state'] == 'succeeded'
            final = run.call('artifact_info', dict(project_id=project_id, artifact_id=completed['result']['artifact_id']))
            run.report['already_completed_retry'] = completed
        else:
            final = run.step('retry_job', dict(project_id=project_id, job_id=interrupted['job_id'], resume=True,
                                              idempotency_key='3b-finish-recovery-' + str(uuid.uuid4())))
            final_job = run.report['steps'][-1]['accepted']['job_id']
        fixture = json.loads(args.fixture_report.read_text())
        project = Path(fixture['fixture_seed']['project_path'])
        report = json.loads((project / 'jobs' / final_job / 'lod-report.json').read_text())
        original_binding = prior['cancelled_checkpoint']['binding']
        # Retry intentionally resolves scripts from the preserved job snapshot.
        assert {k: v for k, v in report['binding'].items() if k != 'scripts_root'} == {k: v for k, v in original_binding.items() if k != 'scripts_root'}
        for name, digest in report['binding']['script_sha256'].items():
            assert hashlib.sha256((Path(report['binding']['scripts_root']) / name).read_bytes()).hexdigest() == digest
        for stage in report['stages']:
            if stage.get('lod_index') == 1 or (stage.get('lod_index') == 2 and stage['stage'] in ('lod_optimize', 'unwrap_uv')):
                assert stage['result']['cache_hit'], stage
        run.report.update(state='passed', final_artifact_id=final['artifact_id'], resumed_report=report,
                          software_interruption_count=1, physical_power_loss='unverified',
                          first_restart='failed before discovery; original receipt retained, cause not established')
    except Exception as error:
        run.report.update(state='failed', error=repr(error))
        raise
    finally:
        run.save()
        print(run.output / 'report.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ['runtime', 'output', 'interrupted-report', 'fixture-report']:
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--completed-job')
    main(parser.parse_args())
