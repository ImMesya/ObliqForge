"""Package only public Stage 3A assets after inventory and roundtrip verification."""
import argparse, hashlib, json, zipfile
from pathlib import Path


def sha(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def main(args):
    source = args.artifact.resolve()
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8-sig'))
    assert manifest['kind'] == 'asset_export'
    validation = manifest['processing']['roundtrip_validation']['validation']
    assert validation['status'] == validation['quad_obj']['status'] == validation['blend']['status'] == 'passed'
    names = ['asset.glb', 'asset.blend', 'model_quad.obj', 'model_quad.mtl',
             'color.png', 'normal.png', 'ao.png', 'export-metadata.json', 'EDITING.txt']
    for name in names:
        assert sha(source / name) == manifest['files'][name], name
    names += ['manifest.json']
    names += sorted(n for n in manifest['files'] if n.startswith('previews/') and n.endswith('.png'))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    assert not args.output.exists(), 'A new package path is required'
    inventory = {name: sha(source / name) for name in names}
    with zipfile.ZipFile(args.output, 'x', zipfile.ZIP_DEFLATED, compresslevel=5) as bundle:
        for name in names:
            assert (source / name).resolve().is_relative_to(source)
            bundle.write(source / name, name)
        bundle.writestr('validation.json', json.dumps(validation, indent=2, ensure_ascii=False))
        bundle.writestr('package-inventory.json', json.dumps(inventory, indent=2))
    with zipfile.ZipFile(args.output) as bundle:
        assert bundle.testzip() is None
        for name, digest in inventory.items():
            assert hashlib.sha256(bundle.read(name)).hexdigest() == digest
    receipt = dict(state='passed', artifact_id=manifest['artifact_id'], quality_status=manifest['quality_status'],
                   source=str(source), archive=str(args.output.resolve()), sha256=sha(args.output),
                   bytes=args.output.stat().st_size, files=inventory,
                   scope='Public quad OBJ/maps, packed BLEND, runtime GLB and metadata; no private high-poly or checkpoint')
    args.output.with_suffix('.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps({k: receipt[k] for k in ['state', 'artifact_id', 'archive', 'sha256', 'bytes']}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--artifact', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    main(parser.parse_args())
