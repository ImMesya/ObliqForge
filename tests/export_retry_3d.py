"""Real managed FBX cancellation, pinned retry and verified cache reuse."""
import argparse, hashlib, json, time, uuid
from pathlib import Path
from export_runtime_3d import Run


def snapshot(path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.iterdir() if p.is_file()}


def main(args):
    run = Run(args.runtime, args.output)
    request = json.loads(args.request.read_text(encoding='utf-8-sig'))
    params = request['params']; project_id = params['project_id']
    try:
        source = run.call('artifact_info', {'project_id': project_id,
                         'artifact_id': params['source_artifact_id']})
        cancelled = run.step(request['operation'], params, cancel_at='export_fbx')
        original_binding = cancelled['processing_binding']
        project = next(p for p in run.call('list_projects', {})['projects']
                       if p['project_id'] == project_id)
        original_scripts = Path(project['path'])/'jobs'/cancelled['job_id']/'processing-scripts'
        before = snapshot(original_scripts)
        assert before == original_binding['script_sha256']
        retry_params = {'project_id': project_id, 'job_id': cancelled['job_id'],
                        'resume': True, 'idempotency_key': '3d-retry-'+str(uuid.uuid4())}
        artifact = run.step('retry_job', retry_params)
        retry = run.report['steps'][-1]['status']
        retry_binding = retry['processing_binding']
        assert retry_binding['script_sha256'] == original_binding['script_sha256']
        assert retry_binding['blender'] == original_binding['blender']
        assert retry_binding['fbx_modules'] == original_binding['fbx_modules']
        assert retry['params'] == cancelled['params']
        assert snapshot(original_scripts) == before
        retry_scripts = Path(project['path'])/'jobs'/retry['job_id']/'processing-scripts'
        assert snapshot(retry_scripts) == before
        repeated_params = {**params, 'idempotency_key': '3d-cache-'+str(uuid.uuid4())}
        repeated = run.step('export_asset', repeated_params)
        cached = run.report['steps'][-1]['status']
        assert repeated['artifact_id'] == artifact['artifact_id']
        assert cached['result']['cache_hit'] is True
        cached_report = json.loads((Path(project['path'])/'jobs'/cached['job_id']/'export-report.json').read_text(encoding='utf-8'))
        assert cached_report['stages'] == []
        duplicate = run.call('export_asset', repeated_params)
        assert duplicate['job_id'] == cached['job_id']
        after = run.call('artifact_info', {'project_id': project_id,
                        'artifact_id': params['source_artifact_id']})
        assert source['manifest_sha256'] == after['manifest_sha256']
        assert source['manifest']['files'] == after['manifest']['files']
        run.report.update(state='passed', source_manifest_sha256=source['manifest_sha256'],
            pinned_retry={'params_equal': True, 'script_sha256_equal': True,
                          'original_snapshot_unchanged': True, 'blender_modules_equal': True},
            exact_cache={'artifact_id': artifact['artifact_id'], 'job_id': cached['job_id'],
                         'executed_stages': [], 'idempotency_job_id_unchanged': True})
    except Exception as error:
        run.report.update(state='failed', error=repr(error)); raise
    finally:
        run.save(); print(run.output/'report.json', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('runtime', 'request', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    main(parser.parse_args())
