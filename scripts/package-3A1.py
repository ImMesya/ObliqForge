"""Package a production artifact only after worker receipt-anchored integrity checks."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid
import zipfile


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def flush_file(path):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    start = time.perf_counter()
    native = str(Path(path).resolve())
    if not native.startswith('\\\\?\\'):
        native = '\\\\?\\UNC\\' + native[2:] if native.startswith('\\\\') else '\\\\?\\' + native
    handle = kernel.CreateFileW(native, 0xC0000000, 1, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.FlushFileBuffers(handle):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if not kernel.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())
    return (time.perf_counter() - start) * 1000


def main(a):
    a.output = a.output.resolve()
    a.output.parent.mkdir(parents=True, exist_ok=True)
    assert not a.output.exists() and not a.output.with_suffix('.json').exists()
    evidence = a.output.parent / (a.output.stem + '-checks')
    evidence.mkdir(exist_ok=False)
    report = {'state': 'running', 'artifact_id': a.artifact_id, 'project_id': a.project_id,
              'scope': 'Public quad OBJ/maps, packed BLEND, GLB; full source checked by worker before packaging',
              'physical_power_loss': 'unverified'}

    def call(method, params, wait=False):
        request = evidence / (method + '.request.json')
        request.write_text(json.dumps(params), encoding='utf-8')
        command = [str(a.cli.resolve()), '--runtime', str(a.runtime.resolve()), method,
                   '--params-file', str(request), '--json'] + (['--wait'] if wait else [])
        done = subprocess.run(command, capture_output=True, encoding='utf-8', timeout=600,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        (evidence / (method + '.response.json')).write_text(done.stdout, encoding='utf-8')
        (evidence / (method + '.stderr.log')).write_text(done.stderr, encoding='utf-8')
        assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
        return json.loads(done.stdout)

    try:
        params = {'project_id': a.project_id, 'artifact_id': a.artifact_id}
        job = call('verify_artifact', {**params, 'idempotency_key': 'package-' + str(uuid.uuid4())}, True)
        assert job['result']['integrity']['effective_usability'] is True
        info = call('artifact_info', params)
        assert info['integrity']['state'] == 'passed' and info['effective_usability'] is True
        source = Path(info['directory'])
        manifest = info['manifest']
        assert sha(source / 'manifest.json') == info['manifest_sha256']
        assert manifest['kind'] == 'asset_export'
        validation = manifest['processing']['roundtrip_validation']['validation']
        assert validation['status'] == validation['quad_obj']['status'] == validation['blend']['status'] == 'passed'
        names = ['asset.glb', 'asset.blend', 'model_quad.obj', 'model_quad.mtl',
                 'color.png', 'normal.png', 'ao.png', 'export-metadata.json', 'EDITING.txt']
        names += sorted(n for n in manifest['files'] if n.startswith('previews/') and n.endswith('.png'))
        inventory = {n: manifest['files'][n] for n in names}
        inventory['manifest.json'] = info['manifest_sha256']
        generated = {
            'validation.json': json.dumps(validation, indent=2).encode('utf-8'),
            'package-inventory.json': json.dumps(inventory, indent=2).encode('utf-8'),
        }
        generated_hashes = {n: hashlib.sha256(data).hexdigest() for n, data in generated.items()}
        archive_inventory = {**inventory, **generated_hashes}
        pending = a.output.with_name('.pending-' + str(uuid.uuid4()) + '.zip')
        report.update(source=str(source), archive=str(a.output), pending=str(pending),
                      verification_job_id=job['job_id'], quality_status=manifest['quality_status'],
                      manifest_sha256=info['manifest_sha256'])
        with zipfile.ZipFile(pending, 'x', zipfile.ZIP_DEFLATED, compresslevel=5) as bundle:
            for name, digest in inventory.items():
                path = (source / name).resolve(strict=True)
                assert path.is_relative_to(source.resolve()) and sha(path) == digest
                bundle.write(path, name)
            for name, data in generated.items():
                bundle.writestr(name, data)
        report['flush_ms'] = flush_file(pending)
        start = time.perf_counter()
        with zipfile.ZipFile(pending) as bundle:
            assert bundle.testzip() is None
            assert len(bundle.namelist()) == len(archive_inventory)
            assert set(bundle.namelist()) == set(archive_inventory)
            for name, digest in archive_inventory.items():
                assert hashlib.sha256(bundle.read(name)).hexdigest() == digest
            for name, digest in inventory.items():
                assert sha(source / name) == digest
        report['verification_ms'] = (time.perf_counter() - start) * 1000
        # The new name is in the same directory. Windows rename never replaces an existing target.
        pending.rename(a.output)
        report.update(state='passed', sha256=sha(a.output), bytes=a.output.stat().st_size,
                      files=archive_inventory, source_files=inventory, generated_files=generated_hashes,
                      archive_file_count=len(archive_inventory), source_unchanged=True)
    except Exception as error:
        report.update(state='failed', error=repr(error))
        raise
    finally:
        receipt = a.output.with_suffix('.json')
        temporary = receipt.with_name('.pending-' + str(uuid.uuid4()) + '.json')
        temporary.write_text(json.dumps(report, indent=2), encoding='utf-8')
        flush_file(temporary)
        temporary.rename(receipt)
        print(receipt, flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    for name in ('cli', 'runtime', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    for name in ('project-id', 'artifact-id'):
        p.add_argument('--' + name, required=True)
    main(p.parse_args())
