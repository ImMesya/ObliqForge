"""Extract a real published LOD ZIP into a new independent delivery directory and verify every member."""
import argparse,hashlib,json,zipfile
from pathlib import Path,PurePosixPath
from jsonschema import Draft202012Validator

def check_native_wire(level,root,actual):
    """Optional wire references must name the same registered file in both views."""
    viewer=json.loads((root/level['viewer_manifest']).read_text())
    wire=level['display'].get('native_wire')
    local=viewer['display'].get('native_wire')
    if not wire:
        assert not local, 'LOD_NATIVE_WIRE_VIEW_MISMATCH: missing portable reference'
        return dict(index=level['index'],present=False)
    assert isinstance(wire,dict) and isinstance(wire.get('path'),str) and wire['path'], 'LOD_NATIVE_WIRE_PATH'
    path=wire['path'];registered={entry['path']:entry for entry in level['files']}
    assert path in registered and path in actual, 'LOD_NATIVE_WIRE_UNREGISTERED: '+path
    target=(root/path).resolve()
    assert target.is_relative_to(root.resolve()) and target.is_file(), 'LOD_NATIVE_WIRE_MISSING: '+path
    assert actual[path]==registered[path]['sha256'], 'LOD_NATIVE_WIRE_SHA: '+path
    assert target.stat().st_size==registered[path]['bytes'], 'LOD_NATIVE_WIRE_SIZE: '+path
    assert isinstance(local,dict) and isinstance(local.get('path'),str) and local['path'], 'LOD_NATIVE_WIRE_VIEW_MISMATCH'
    expected=dict(local,path=(PurePosixPath(level['viewer_manifest']).parent/local['path']).as_posix())
    assert expected==wire, 'LOD_NATIVE_WIRE_VIEW_MISMATCH: '+path
    assert viewer['files'].get(local['path'])==actual[path], 'LOD_NATIVE_WIRE_VIEW_INVENTORY: '+path
    return dict(index=level['index'],present=True,path=path,sha256=actual[path],bytes=target.stat().st_size)

def main(a):
    a.output=a.output.resolve();assert not a.output.exists();a.output.mkdir(parents=True)
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    report=dict(state='running',source=str(a.artifact.resolve()),output=str(a.output),checks=[])
    try:
        manifest=json.loads((a.artifact/'manifest.json').read_text());assert manifest['kind']=='lod_set'
        archive=a.artifact/'bundle.zip';assert sha(archive)==manifest['files']['bundle.zip']
        with zipfile.ZipFile(archive) as bundle:
            assert bundle.testzip() is None
            names=bundle.namelist();assert len(names)==len(set(names))
            for name in names:
                relative=PurePosixPath(name)
                assert not relative.is_absolute() and '..' not in relative.parts and '\\' not in name and ':' not in name
                assert name in manifest['files'] and not name.endswith(('.blend','.py','.sqlite','.log'))
                data=bundle.read(name);assert hashlib.sha256(data).hexdigest()==manifest['files'][name]
                target=a.output/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
        sums=json.loads((a.output/'SHA256SUMS.json').read_text())
        actual={f.relative_to(a.output).as_posix():sha(f) for f in a.output.rglob('*') if f.is_file()}
        assert set(actual)==set(sums['files'])|{'SHA256SUMS.json'}
        assert all(actual[name]==digest for name,digest in sums['files'].items())
        lods=json.loads((a.output/'lods.json').read_text());assert lods==manifest['lods']
        schema=json.loads((Path(__file__).resolve().parents[1]/'api/lods-v1.schema.json').read_text())
        Draft202012Validator(schema).validate(lods)
        def no_private_paths(value):
            if isinstance(value,dict):
                for child in value.values():no_private_paths(child)
            elif isinstance(value,list):
                for child in value:no_private_paths(child)
            elif isinstance(value,str):
                assert '.local/' not in value and '.local\\' not in value
                assert not (len(value)>2 and value[1]==':' and value[2] in '/\\')
        no_private_paths(lods)
        native_wire_checks=[]
        for level in lods['levels']:
            for entry in level['files']:
                assert actual[entry['path']]==entry['sha256']
                assert (a.output/entry['path']).stat().st_size==entry['bytes']
            native_wire_checks.append(check_native_wire(level,a.output,actual))
        report.update(state='passed',zip_sha256=sha(archive),zip_bytes=archive.stat().st_size,entries=len(names),
            lods_sha256=sha(a.output/'lods.json'),checks=['zip_crc','all_entry_sha_against_registered_manifest','exact_inventory',
                'extracted_member_sha_and_sizes','portable_metadata_no_private_paths','optional_native_wire_inventory_and_view_binding'],
            native_wire_checks=native_wire_checks,levels=lods['levels'],
            scope='Independent extraction and references; actual standalone desktop opening is reported separately')
    except Exception as error:report.update(state='failed',error=repr(error));raise
    finally:
        # Keep the receipt outside the exact portable inventory.
        receipt=a.output.with_name(a.output.name+'-verification.json')
        receipt.write_text(json.dumps(report,indent=2),encoding='utf-8');print(receipt)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('artifact','output'):p.add_argument('--'+name,type=Path,required=True)
    main(p.parse_args())
