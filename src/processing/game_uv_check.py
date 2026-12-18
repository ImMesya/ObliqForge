"""Check the serialized UV candidate's native tangent basis before baking maps."""
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_io import clear, load
from diagnostics import corner_data, invalid_tangent_corners, TANGENT_TOLERANCE
from geometry import write


request = json.loads(Path(sys.argv[-1]).read_text(encoding='utf-8'))
clear()
obj = load(request['source_directory'])
_, _, _, _, normals, _, tangents = corner_data(obj, tangents=True)
invalid = invalid_tangent_corners(normals, tangents)
report = {'status': 'passed' if not invalid.any() else 'failed', 'corners': len(invalid),
          'invalid_corners': int(invalid.sum()), 'tolerance': TANGENT_TOLERANCE,
          'scope': 'Native MikkTSpace on the saved UV state before baking'}
if invalid.any():
    report.update(error_code='UV_INVALID_TANGENT_FRAME', invalid_loop_sample=np.flatnonzero(invalid)[:32].tolist(),
                  error=f"The UV layout produced {report['invalid_corners']} invalid tangent corners")
write(Path(request['output_directory']) / 'result.json', report)
sys.exit(int(invalid.any()))
