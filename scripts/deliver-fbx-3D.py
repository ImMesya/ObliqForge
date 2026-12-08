"""Copy an already published worker FBX ZIP and verify its relocated public payload."""
import argparse, hashlib, json, shutil, subprocess, zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main(args):
    output = args.output.resolve(); output.mkdir(parents=True, exist_ok=False)
    evidence = output/'receipts'; evidence.mkdir()
    request = evidence/'artifact-request.json'
    request.write_text(json.dumps({'project_id': args.project_id,
                                  'artifact_id': args.artifact_id}), encoding='utf-8')
    done = subprocess.run([str(ROOT/'out/build-3D/obliqforge-cli.exe'), '--runtime',
                           str(args.runtime.resolve()), 'artifact_info', '--params-file',
                           str(request), '--json'], capture_output=True, encoding='utf-8',
                          timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
    assert done.returncode == 0, done.stderr
    (evidence/'artifact.json').write_text(done.stdout, encoding='utf-8')
    source = json.loads(done.stdout)
    assert source['effective_usability'] and source['integrity']['state'] == 'passed'
    manifest = source['manifest']; assert manifest['kind'] in ('fbx_asset', 'fbx_lod_set')
    archive = output/'bundle.zip'; shutil.copyfile(Path(source['directory'])/'bundle.zip', archive)
    assert sha(archive) == manifest['files']['bundle.zip']
    payload = output/'portable'; payload.mkdir()
    with zipfile.ZipFile(archive) as package:
        assert package.testzip() is None
        names = package.namelist(); assert len(names) == len(set(names))
        assert set(names) == set(manifest['files']) - {'bundle.zip'}
        for name in names:
            path = PurePosixPath(name)
            assert not path.is_absolute() and '..' not in path.parts and ':' not in name and '\\' not in name
            target = (payload/name).resolve(); assert target.is_relative_to(payload)
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(name) as incoming, target.open('xb') as outgoing:
                shutil.copyfileobj(incoming, outgoing)
            assert sha(target) == manifest['files'][name]
    inventory = json.loads((payload/'SHA256SUMS.json').read_text(encoding='utf-8'))['files']
    assert set(inventory) == set(names)-{'SHA256SUMS.json'}
    assert all(sha(payload/name) == digest for name, digest in inventory.items())
    report = {'state': 'passed', 'operation': 'distribution_copy_of_worker_package',
              'artifact_id': args.artifact_id, 'source_manifest_sha256': source['manifest_sha256'],
              'archive': str(archive), 'archive_sha256': sha(archive), 'archive_bytes': archive.stat().st_size,
              'portable_directory': str(payload), 'files': len(names), 'zip_crc': 'passed',
              'exact_inventory_sha256': 'passed', 'quality_status': manifest['quality_status'],
              'production_export_bypassed': False, 'independent_import_scope':
              'Worker already imported the relocated ZIP; desktop/UE acceptance uses this additional copy separately'}
    (evidence/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(evidence/'report.json', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('runtime', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    for name in ('project-id', 'artifact-id'):
        parser.add_argument('--'+name, required=True)
    main(parser.parse_args())
