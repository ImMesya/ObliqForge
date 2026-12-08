"""Package validated editable OBJ files without changing immutable artifacts."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path


def sha(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(8*1024*1024),b''):value.update(block)
    return value.hexdigest()


def main(args):
    report=json.loads(args.report.read_text(encoding='utf-8-sig'))
    args.output.mkdir(parents=True,exist_ok=False)
    receipt={'state':'passed','scope':'Portable editable OBJ package, not an additional processing candidate','packages':[]}
    for variant in report['variants']:
        source=Path(variant['artifacts']['export']['directory'])
        manifest=json.loads((source/'manifest.json').read_text(encoding='utf-8-sig'))
        names=['model.obj','model.mtl','source_material_000.png','color.png','normal.png','ao.png','mask.png','export-metadata.json']
        hashes={name:sha(source/name) for name in names}
        assert all(manifest['files'][name]==value for name,value in hashes.items())
        resolution=variant['after']['uv']['resolution']
        target=args.output/f"Buddha-{variant['budget']//1000}k-{resolution//1024}K-editable-OBJ.zip"
        with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
            for name in names:archive.write(source/name,name)
            archive.writestr('README.txt',
                'ObliqForge iteration 2.1 / editable OBJ\n'
                f"Artifact: {manifest['artifact_id']}\n"
                f"Native triangles: {variant['triangles']}\n"
                'Keep the MTL and textures alongside model.obj. MTL binds captured diffuse color; '
                'normal and AO require explicit bindings in the receiving DCC. GLB is the separately validated PBR representation.\n'
                'Unknown physical scale. Captured appearance is not measured albedo. '
                'Quality remains limited by finite-resolution continuous normal fidelity.\n'
                'Source: Buddha v1, Simone Gasparini, Fabien Castan, Yann Lanthony. '
                'CC BY 4.0: https://creativecommons.org/licenses/by/4.0/ ; '
                'dataset https://doi.org/10.5281/zenodo.1203283 . '
                'Changes: reconstruction, explicit cleanup, decimation, UV and texture baking.\n')
            archive.writestr('inventory.json',json.dumps({'artifact_id':manifest['artifact_id'],'files':hashes},indent=2))
        with zipfile.ZipFile(target) as archive:
            assert archive.testzip() is None
            assert all(hashlib.sha256(archive.read(name)).hexdigest()==value for name,value in hashes.items())
        receipt['packages'].append({'budget':variant['budget'],'artifact_id':manifest['artifact_id'],
            'path':str(target.resolve()),'sha256':sha(target),'bytes':target.stat().st_size,'source_files':hashes})
    (args.output/'packages.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    print(args.output/'packages.json')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
