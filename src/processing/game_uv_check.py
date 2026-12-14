"""Check the serialized UV candidate's native tangent basis before baking maps."""
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_io import clear, load
from diagnostics import corner_data
from geometry import write


request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))
clear()
obj = load(request['source_directory'])
_, _, _, _, normals, _, tangents = corner_data(obj, tangents=True)
directions, sign = tangents[:, :3], tangents[:, 3]
tolerance = 1e-4  # Same tangent-frame tolerance as the independent GLB validator.
errors = np.column_stack((abs(np.linalg.norm(normals, axis=1) - 1),
                          abs(np.linalg.norm(directions, axis=1) - 1),
                          abs((normals * directions).sum(axis=1)), abs(abs(sign) - 1)))
invalid = np.any((errors > tolerance) | ~np.isfinite(errors), axis=1)
report = {'status': 'passed' if not invalid.any() else 'failed', 'corners': len(errors),
          'invalid_corners': int(invalid.sum()), 'tolerance': tolerance,
          'scope': 'Native MikkTSpace on the saved UV state before baking'}
if invalid.any():
    report.update(error_code='UV_INVALID_TANGENT_FRAME',
                  error=f"The UV layout produced {report['invalid_corners']} invalid tangent corners")
write(Path(request['output_directory']) / 'result.json', report)
sys.exit(int(invalid.any()))
