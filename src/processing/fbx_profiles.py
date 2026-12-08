"""Typed export-only profiles. No public arbitrary exporter kwargs."""
import hashlib
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROFILE_PATH = HERE / 'fbx-profiles.json'
CRITERIA_PATH = HERE / 'fbx-criteria.json'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def profiles():
    document = json.loads(PROFILE_PATH.read_text(encoding='utf-8'))
    require(document['schema_version'] == 1, 'FBX_PROFILE_SCHEMA')
    return document


def positive(value, label):
    require(isinstance(value, (int, float)) and not isinstance(value, bool), label)
    value = float(value)
    require(math.isfinite(value) and 1e-9 <= value <= 1e6, label)
    return value


def resolve(parameters):
    require(isinstance(parameters, dict), 'FBX_PARAMETERS_REQUIRED')
    require(not set(parameters) - {'format', 'export_profile', 'units', 'source_axes', 'uniform_scale'}, 'FBX_UNKNOWN_PARAMETER')
    require(parameters.get('format', 'fbx') == 'fbx', 'FBX_FORMAT_REQUIRED')
    selected = [p for p in profiles()['profiles'] if p['id'] == parameters.get('export_profile')]
    require(len(selected) == 1, 'UNKNOWN_FBX_PROFILE')
    profile = selected[0]
    axes = parameters.get('source_axes', 'z_up_y_forward')
    require(axes in profile['input_frames'], 'FBX_SOURCE_AXES_UNSUPPORTED')
    units = parameters.get('units', {})
    require(isinstance(units, dict), 'FBX_UNITS_REQUIRED')
    mode = units.get('mode')
    if mode == 'source_units_unknown':
        require(set(units) <= {'mode', 'acknowledge'} and units.get('acknowledge') is True, 'FBX_UNKNOWN_UNITS_ACKNOWLEDGEMENT_REQUIRED')
        meters = 1.0
        provenance = 'Explicit conditional convention: one source unit is exported as one meter before uniform_scale; not a physical measurement.'
    elif mode == 'user_declared_units':
        require(set(units) <= {'mode', 'meters_per_source_unit'}, 'FBX_UNITS_PARAMETER')
        meters = positive(units.get('meters_per_source_unit'), 'FBX_METERS_PER_SOURCE_UNIT_INVALID')
        provenance = 'User declaration of units; not independently measured by ObliqForge.'
    else:
        raise ValueError('FBX_UNITS_MODE_UNSUPPORTED')
    scale = positive(parameters.get('uniform_scale', 1.0), 'FBX_UNIFORM_SCALE_INVALID')
    source_to_blender = [[1, 0, 0], [0, 1, 0], [0, 0, 1]] if axes == 'z_up_y_forward' else [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
    target = profile['blender_to_output_rotation']
    rotation = [[sum(target[i][k] * source_to_blender[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    factor = meters * scale * 100.0
    matrix = [[rotation[i][j] * factor for j in range(3)] + [0.0] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]
    transform = {'source_axes': axes, 'output_frame': profile['output_frame'], 'units_mode': mode,
                 'meters_per_source_unit': meters, 'uniform_scale': scale,
                 'centimeters_per_source_unit': factor, 'source_to_output_row_major': matrix,
                 'source_to_blender_rotation': source_to_blender,
                 'physical_scale_known': False, 'unit_provenance': provenance,
                 'source_up_verified': False, 'origin_policy': 'Origin retained; no centering or Fit',
                 'scale_policy': 'Input copy scaled to meters once; exporter all-local unit conversion multiplies by100 once; FBX UnitScaleFactor1 centimeter'}
    return profile, transform
