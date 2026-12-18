"""Read-only check for direct roughness and metallic image inputs on one material.

Run in a fresh Blender process with -- <game-export-folder>. Independently trace
interior texel centers to the prepared source and sample its original UV layer.
"""
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/processing"))
from artifact_io import load
from baking import image_values
from geometry import arrays, bvh, sha


def mesh_data(obj):
    xyz, tri, loops, _ = arrays(obj)
    uv = np.empty((len(obj.data.loops), 2), np.float32)
    obj.data.uv_layers.active.data.foreach_get("uv", uv.ravel())
    return xyz[tri].astype(float), uv[loops].astype(float), loops


def source_sample(shader, name, coords):
    node = shader.inputs[name].links[0].from_node
    assert node.type == 'TEX_IMAGE' and not node.inputs['Vector'].is_linked
    assert node.image.colorspace_settings.is_data and node.extension == 'REPEAT'
    assert node.interpolation == 'Linear'
    pixels = image_values(node.image)
    h, w = pixels.shape[:2]
    pos = coords * [w, h] - .5
    left = np.floor(pos).astype(int)
    u, v = (pos - left).T
    x, y = left.T
    # Single-channel source textures may be stored as RGB.
    result = np.zeros((len(x), 3))
    for dy, wy in enumerate((1-v, v)):
        for dx, wx in enumerate((1-u, u)):
            result += (wx*wy)[:, None] * pixels[(y+dy) % h, (x+dx) % w, :3]
    assert np.max(np.ptp(result, axis=1)) < .015, 'requires monochrome input'
    return result.mean(axis=1)


def check(folder):
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    assert sha(folder / 'orm.png') == manifest['files']['orm.png']
    projection = manifest['processing']['bake']['projection']
    source = load(folder.parent / manifest['lineage']['prepared_artifact_id'], 'high')
    target = load(folder.parent / manifest['lineage']['uv_artifact_id'], 'low')
    assert len(source.data.materials) == 1
    shader = next(n for n in source.data.materials[0].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    tree = bvh(source)
    high, ref_uv, _ = mesh_data(source)
    low, uv, loops = mesh_data(target)
    normals = np.empty((len(target.data.loops), 3), np.float32)
    target.data.corner_normals.foreach_get('vector', normals.ravel())
    image = bpy.data.images.load(str(folder / 'orm.png'), check_existing=False)
    image.colorspace_settings.name = "Non-Color"
    pixels = image_values(image)
    size = np.array(image.size)
    # A deterministic mix of small and large faces. No nearest-face
    # substitution when the texel misses a face or the ray has no hit.
    faces = np.random.default_rng(32153).permutation(len(uv))[:8192]
    points, actual = [], []
    interior = 0
    for f in faces:
        tri = uv[f] * size
        xy = np.floor(tri.mean(axis=0)).astype(int)
        weights = np.linalg.solve(np.vstack((tri.T, np.ones(3))), [*(xy + .5), 1])
        if min(weights) <= .001:
            continue
        interior += 1
        p = weights @ low[f]
        n = weights @ normals[loops[f]]
        n /= np.linalg.norm(n)
        hit, _, face, _ = tree.ray_cast(Vector(p + n*projection['cage_source_units']),
                                         Vector(-n), projection['ray_source_units'])
        if hit is None:
            continue
        a, b, c = high[face]
        t, s = np.linalg.lstsq(np.stack((b-a, c-a), axis=1), np.array(hit)-a, rcond=None)[0]
        points.append(np.array([1-t-s, t, s]) @ ref_uv[face])
        actual.append(pixels[xy[1], xy[0], 1:3])
    assert len(points) >= 256
    report = dict(faces=len(faces), interior=interior, hits=len(points))
    for index, channel in enumerate(('Roughness', 'Metallic')):
        expected = source_sample(shader, channel, np.array(points))
        observed = np.array(actual)[:, index]
        error = np.abs(expected-observed)
        report[channel] = dict(mae=float(error.mean()), p95=float(np.percentile(error, 95)),
                               maximum=float(error.max()), source_range=[float(expected.min()), float(expected.max())],
                               mean_error_previous_constant=float(np.abs(expected-(.8 if index == 0 else 0.)).mean()))
    print("PROJECTION " + json.dumps(report))


if __name__ == '__main__':
    check(Path(sys.argv[sys.argv.index('--') + 1]))
