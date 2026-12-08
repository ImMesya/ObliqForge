"""Read installed FBX capability in one isolated factory Blender process."""
import sys
sys.dont_write_bytecode = True
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import time

import bpy
import addon_utils


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def operator_description(category, name):
    try:
        operator = getattr(getattr(bpy.ops, category), name)
        rna = operator.get_rna_type()
    except Exception as error:
        return {'available': False, 'error': str(error)}
    properties = {}
    for prop in rna.properties:
        item = {'type': prop.type, 'readonly': prop.is_readonly}
        if prop.type == 'ENUM':
            item['items'] = [value.identifier for value in prop.enum_items]
            item['default'] = sorted(prop.default_flag) if prop.is_enum_flag else prop.default
        elif prop.type in ('BOOLEAN', 'INT', 'FLOAT', 'STRING'):
            item['default'] = list(prop.default_array) if getattr(prop, 'is_array', False) else prop.default
        if prop.type in ('INT', 'FLOAT'):
            item['minimum'] = prop.hard_min
            item['maximum'] = prop.hard_max
        properties[prop.identifier] = item
    return {'available': True, 'identifier': rna.identifier, 'properties': properties}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    before = {name: operator_description(*name.split('.')) for name in
              ('export_scene.fbx', 'import_scene.fbx', 'wm.fbx_import')}
    addon_utils.enable('io_scene_fbx', default_set=False, persistent=False)
    modules = {}
    for name in ('io_scene_fbx', 'io_scene_fbx.export_fbx_bin', 'io_scene_fbx.import_fbx',
                 'io_scene_fbx.parse_fbx', 'io_scene_fbx.fbx_utils', 'bpy_extras.io_utils'):
        module = importlib.import_module(name)
        modules[name] = {'path': module.__file__, 'sha256': sha(module.__file__)}
    after = {name: operator_description(*name.split('.')) for name in before}
    available = after['export_scene.fbx']['available'] and after['import_scene.fbx']['available']
    report = {'schema_version': 1, 'state': 'passed' if available else 'capability_unavailable',
              'blender_version': bpy.app.version_string, 'build_hash': bpy.app.build_hash.decode(),
              'binary': bpy.app.binary_path, 'binary_sha256': sha(bpy.app.binary_path),
              'probe_sha256': sha(__file__), 'modules': modules, 'before_enable': before,
              'operators': after, 'activation': {'module': 'io_scene_fbx', 'default_set': False,
              'persistent': False, 'preferences_saved': False, 'installed_files_modified': False},
              'arguments': sys.argv, 'device': 'cpu', 'seconds': time.monotonic() - started,
              'scope': 'RNA availability only; export/import behavior requires separate analytic execution.'}
    (args.output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({'state': report['state'], 'version': report['blender_version'],
                      'operators': {key: value['available'] for key, value in after.items()},
                      'output': str(args.output)}), flush=True)
    if not available:
        raise RuntimeError('FBX_CAPABILITY_UNAVAILABLE')


if __name__ == '__main__':
    main()
