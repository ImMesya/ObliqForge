"""Run in Blender, optionally pass -- <0.4.1 geometry.py> <prepared directory> <UV directory>."""

import importlib.util
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/processing"))
import geometry
from artifact_io import load, clear
from game_slivers import tangent_risk, stabilize_game_tangents, remove_collapsed_flaps


def check_source_normal_sampling():
    import bpy
    from baking import _shaded_normals, _source_normal_image

    # The seam at u=1 blends the right and left pixels. Negative handedness
    # must flip the green component without changing the red component.
    pixels = np.array([[[1, .5, .5, 1], [.5, 1, .5, 1]],
                       [[.5, .5, 1, 1], [.5, .5, 1, 1]]])
    uv = np.array([[.25, .25], [.75, .25], [1., .25],
                   [-.25, .25], [.25, .75], [.25, 1.25]])
    tangents = np.tile([1., 0., 0.], (6, 1))
    sign = np.array([1, 1, 1, -1, 1, 1])
    indices = np.arange(6)[:, None].repeat(3, axis=1)
    weights = np.tile([.2, .3, .5], (6, 1))
    normals = np.tile([0., 0., 1.], (6, 1))
    result = _shaded_normals((uv, tangents, sign, pixels), indices, weights, normals)
    d = 1 / np.sqrt(2)
    np.testing.assert_allclose(result, [[1, 0, 0], [0, 1, 0], [d, d, 0],
                                        [0, -1, 0], [0, 0, 1], [1, 0, 0]])

    material = bpy.data.materials.new("Source relief")
    material.use_nodes = True
    image = bpy.data.images.new("Test image", 2, 2)
    try:
        image.source = 'FILE'
        image.colorspace_settings.name = 'Non-Color'
        tree = material.node_tree
        shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        tex = tree.nodes.new('ShaderNodeTexImage')
        tex.image = image
        node = tree.nodes.new('ShaderNodeNormalMap')
        node.uv_map = 'Atlas'
        tree.links.new(tex.outputs['Color'], node.inputs['Color'])
        assert _source_normal_image(material, 'Atlas') is None
        tree.links.new(node.outputs['Normal'], shader.inputs['Normal'])
        assert _source_normal_image(material, 'Atlas') == image
        assert _source_normal_image(material, 'Unrelated UV') is None
        tex.extension = 'CLIP'
        assert _source_normal_image(material, 'Atlas') is None
        tex.extension = 'REPEAT'
        node.inputs['Strength'].default_value = .5
        assert _source_normal_image(material, 'Atlas') is None
    finally:
        bpy.data.materials.remove(material)
        bpy.data.images.remove(image)


def check_collapsed_flaps():
    import bpy

    # A four-face edge has two legitimate neighbours and a collapsed flap.
    # A separate two-sided triangle must be left untouched.
    mesh = bpy.data.meshes.new("Folded edge")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, .01),
                      (2, 0, 0), (3, 0, 0), (2, 1, 0)], [],
                     [(0, 1, 2), (1, 0, 3), (0, 1, 4), (1, 0, 4), (5, 6, 7), (7, 6, 5)])
    mesh.update()
    obj = bpy.data.objects.new("Flap", mesh)
    bpy.context.collection.objects.link(obj)
    assert remove_collapsed_flaps(obj) == 1
    assert len(mesh.polygons) == 4 and len(mesh.vertices) == 7
    assert remove_collapsed_flaps(obj) == 0
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def check_local_tangents():
    import bpy
    from mathutils import Vector
    from diagnostics import corner_data, invalid_tangent_corners, signature

    mesh = bpy.data.meshes.new("Thin smooth triangle at a UV seam")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (.35, .0007, 0), (0, -.03, 1), (1, .5, 0)],
                     [], [(0, 1, 2), (0, 3, 1), (2, 1, 4)])
    mesh.update()
    obj = bpy.data.objects.new("Thin face", mesh)
    bpy.context.collection.objects.link(obj)
    for poly in mesh.polygons:
        poly.use_smooth = True
    layer = mesh.uv_layers.new(name="UV")
    for loop in mesh.loops:
        offset = loop.index // 3 * .1
        layer.data[loop.index].uv = mesh.vertices[loop.vertex_index].co.xy + Vector((offset, offset))
    mesh.update()

    def invalid():
        _, _, _, _, normals, _, tangents = corner_data(obj, True)
        return invalid_tangent_corners(normals, tangents).sum()

    before = signature(obj, False)
    uv = dict(attributes_before=before, attributes_after=before, invariant_checks={})
    assert invalid() == 1
    stabilize_game_tangents(obj, uv)
    assert invalid() == 0 and uv["tangent_repair"]["flat_faces"] == [0]
    assert [p.use_smooth for p in mesh.polygons] == [False, True, True]
    assert not uv["invariant_checks"]["corner_normals"]
    for key in ("positions", "triangulation", "uv", "material_assignment"):
        assert before[key] == uv["attributes_after"][key]
    stabilize_game_tangents(obj, uv)
    assert signature(obj, False) == uv["attributes_after"]
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def check_edges():
    from collections import defaultdict

    rng = np.random.default_rng(123)
    for faces in (
        [[0, 1, 2], [2, 1, 3], [0, 1, 4], [0, 1, 5], [3, 2, 6]],
        [[0, 0, 1], [0, 0, 1]],
        rng.integers(0, 31, (500, 3)),
        rng.integers(2**31 - 35, 2**31 - 1, (800, 3)),
    ):
        tri = np.array(faces, dtype=np.int32)
        edges = defaultdict(list)
        for face in tri:
            for a, b in zip(face, np.roll(face, -1)):
                edges[tuple(sorted((a, b)))].append(a < b)
        assert geometry.edge_counts(tri) == {
            "boundary_edges": sum(len(e) == 1 for e in edges.values()),
            "nonmanifold_edges": sum(len(e) > 2 for e in edges.values()),
            "inconsistent_oriented_shared_edges": sum(
                len(e) == 2 and e[0] == e[1] for e in edges.values()
            ),
        }


def check_raster():
    # Reference with strict interior, pixel-center samples, and first island as owner.
    rng = np.random.default_rng(929)
    tris = rng.random((64, 3, 2), dtype=np.float32)
    tris[0:4] = [[0, 0], [0, 1], [1, 0]]
    tris[4] = [[0, 1], [1, 1], [1, 0]]
    tris[5] = tris[5, 0]
    labels = np.arange(len(tris)) % 3
    for size in (1, 16, 64):
        samples = {}
        for i, (a, b, c) in enumerate(tris * size):
            ab, ac = b - a, c - a
            det = ab[0] * ac[1] - ab[1] * ac[0]
            if abs(det) < 1e-14:
                continue
            y, x = np.indices((size, size))
            dx, dy = x + 0.5 - a[0], y + 0.5 - a[1]
            u = (dx * ac[1] - dy * ac[0]) / det
            v = (ab[0] * dy - ab[1] * dx) / det
            for pixel in np.flatnonzero((u > 1e-7) & (v > 1e-7) & (u + v < 1 - 1e-7)):
                samples.setdefault(pixel, []).append(labels[i])
        assert geometry.raster_counts(tris, labels, size) == (
            len(samples),
            sum(len(v) > 1 for v in samples.values()),
            sum(v[0] in v[1:] for v in samples.values()),
            sum(len(set(v)) > 1 for v in samples.values()),
        )
    # More than 16 bits of overlap, including faces crossing a batch boundary.
    dense = np.repeat(tris[:1], 65536, axis=0)
    labels = np.zeros(len(dense), dtype=np.int32)
    labels[-1] = 1
    assert geometry.raster_counts(dense, labels, 2) == (1, 1, 1, 1)
    assert geometry.raster_counts(tris[:1], labels[:1], 1024) == (
        1024 * 1023 // 2,
        0,
        0,
        0,
    )


def comparison(previous, source, uv):
    spec = importlib.util.spec_from_file_location("legacy", previous)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    clear()
    high, low = load(source, "high"), load(uv, "low")
    criteria = json.loads(
        (Path(geometry.__file__).parent / "criteria.json").read_text()
    )
    data = json.loads((Path(uv) / "result.json").read_text())["uv"]
    args = (low, data["resolution"], data["bake_dilation_pixels"], criteria)
    report = {}
    for name, inputs in (
        ("stats", (high,)),
        ("components", (low,)),
        ("uv_check", args),
    ):
        before = perf_counter()
        a = getattr(old, name)(*inputs)
        middle = perf_counter()
        b = getattr(geometry, name)(*inputs)
        end = perf_counter()
        if name == "components":
            assert a[0] == b[0] and np.array_equal(a[1], b[1])
        else:
            assert a == b, (a, b)
        report[name] = {
            "old_seconds": middle - before,
            "new_seconds": end - middle,
            "equal": True,
        }
    report["risk"] = tangent_risk(high, low)
    return report


if __name__ == "__main__":
    check_edges()
    check_raster()
    check_local_tangents()
    check_collapsed_flaps()
    check_source_normal_sampling()
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    print(
        json.dumps(
            {
                "geometry_checks": "passed",
                "comparison": comparison(*args) if args else None,
            }
        ),
        flush=True,
    )
