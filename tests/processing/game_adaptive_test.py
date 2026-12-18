"""Run inside the pinned Blender. Includes actual source-wall ray casts."""

from pathlib import Path
import sys
import unittest

import numpy as np
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "processing"))
from game_adaptive import bore, continuous_shading, exchange, fit_surface, interior, normals, rims, unit
from geometry import edge_counts
from quality import build_quality


def panel(count, scale=1.0):
    # A through hole, a front annulus and the inner wall of a short tube.
    a = np.arange(count) * 2 * np.pi / count
    ring = np.column_stack((np.cos(a), np.sin(a), np.zeros(count)))
    v = np.vstack((ring, ring * 2, ring - [0, 0, 1])) * scale
    t = []
    for i in range(count):
        j = (i + 1) % count
        t.extend(
            [
                [i, i + count, j],
                [j, i + count, j + count],
                [i, j, j + 2 * count],
                [i, j + 2 * count, i + 2 * count],
            ]
        )
    return v, np.array(t, np.int32)


def tree(v, t):
    return BVHTree.FromPolygons(v.tolist(), t.tolist(), all_triangles=True)


def grid():
    u, v = np.meshgrid(np.arange(9), np.arange(9))
    points = np.column_stack((u.ravel(), v.ravel(), np.zeros(u.size))) * 0.65
    faces = []
    for i in range(72):
        if i % 9 != 8:
            faces.extend([[i, i + 1, i + 10], [i, i + 10, i + 9]])
    return points + [6, 0, 0], np.array(faces, np.int32)


class Redistribution(unittest.TestCase):
    def test_rim_winding_and_wall_shape(self):
        for scale in (0.1, 1.0, 10.0):
            v, t = panel(5, scale)
            e, h = interior(t)
            n = unit(normals(v[t]))
            cosine = (n[h[:, 0] // 3] * n[h[:, 1] // 3]).sum(1)
            rings = list(rims(v, t, e, h, n, cosine))
            self.assertEqual(len(rings), 1)
            _, ring, center, axis, radius = rings[0]
            self.assertEqual(set(ring), set(range(5)))
            measured = bore(tree(*panel(80, scale)), center, axis, radius)
            self.assertAlmostEqual(measured[1] / scale, 1.0, places=4)
            self.assertIsNone(bore(tree(*panel(4, scale)), center, axis, radius))

    def test_inconsistent_or_open_edges_are_not_candidates(self):
        t = np.array([[0, 1, 2], [0, 1, 3]], np.int32)
        self.assertEqual(len(interior(t)[0]), 0)
        t[1] = t[1, ::-1]
        self.assertEqual(len(interior(t)[0]), 1)
        self.assertEqual(len(interior(np.vstack((t, [1, 0, 4])))[0]), 0)

    def test_actual_reallocation(self):
        def combined(n):
            v, t = panel(n)
            p, q = grid()
            return np.vstack((v, p)), np.vstack((t, q + len(v)))

        high = tree(*combined(80))
        # On the square annulus the candidate arc crosses a diagonal of
        # the planar flange. The orientation guard must veto those splits.
        p, q = combined(4)
        result = exchange(p, q, p[q, :2], np.zeros(len(p), bool), high, 4)
        self.assertEqual(result[-1].get("rim_splits", 0), 0)
        v, t = combined(6)
        uv = v[t, :2].copy()
        locked = np.zeros(len(v), bool)
        locked[18 + 40] = True
        args = (v, t, uv, locked, high, 4)
        a, f, tex, _, report = exchange(*args)
        self.assertGreater(report["rim_splits"], 0)
        self.assertEqual(report["collapses"], report["splits"])
        self.assertEqual(len(t), len(f))
        self.assertEqual(len(v), len(a))
        self.assertEqual(edge_counts(t), edge_counts(f))
        self.assertEqual(tex.shape, uv.shape)
        self.assertEqual(len(np.unique(f)), len(v))
        self.assertGreater((a[:, 0] < 3).sum(), 18)
        np.testing.assert_array_equal(f, exchange(*args)[1])
        np.testing.assert_array_equal(uv, v[t, :2])
        result = fit_surface(a, f, locked, high)
        np.testing.assert_array_equal(result[locked], v[locked])
        self.assertTrue(np.isfinite(result).all())

    def test_source_shading_is_read_only(self):
        import bpy

        mesh = bpy.data.meshes.new("test_shading")
        try:
            p, t = panel(6)
            mesh.from_pydata(p.tolist(), [], t.tolist())
            mesh.update()
            self.assertFalse(continuous_shading(mesh))
            mesh.polygons.foreach_set("use_smooth", np.ones(len(t), bool))
            self.assertTrue(continuous_shading(mesh))
            mesh.edges[1].use_edge_sharp = True
            self.assertFalse(continuous_shading(mesh))
            self.assertTrue(mesh.edges[1].use_edge_sharp)
            self.assertTrue(all(p.use_smooth for p in mesh.polygons))
        finally:
            bpy.data.meshes.remove(mesh)

    def test_no_unpaid_split(self):
        v, t = panel(5)
        result = exchange(v, t, v[t, :2], np.ones(len(v), bool), tree(*panel(80)), 4)
        self.assertEqual(result[-1], {})
        np.testing.assert_array_equal(result[1], t)

    def test_quality_receipt_follows_derivatives(self):
        entry = {"policy": "adaptive-surface-v1", "selected": True, "splits": 12, "collapses": 12}
        data = {"optimization": {"redistribution": entry, "surface_error": {"passed": True}}}
        q = build_quality("optimize_mesh", data, None, "prepared")
        for op in ("unwrap_uv", "bake_textures", "export_asset"):
            q = build_quality(op, {}, {"quality": q}, "derived")
            self.assertEqual(q["geometry"]["redistribution"], entry)
        q = build_quality("optimize_mesh", {}, {"quality": q}, "another")
        self.assertNotIn("redistribution", q["geometry"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Redistribution)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise AssertionError("Adaptive geometry checks failed")
