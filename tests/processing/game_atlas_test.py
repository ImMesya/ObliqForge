"""Regression tests for deterministic non-overlapping game UV layouts."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/processing'))
with patch.dict(sys.modules, {name: SimpleNamespace(Vector=None, BVHTree=None)
                              for name in ('bpy', 'bmesh', 'mathutils', 'mathutils.bvhtree')}):
    import game_atlas as atlas


class GameAtlas(unittest.TestCase):
    def test_contact_is_not_overlap_but_fold_is(self):
        labels = np.zeros(3, np.int32)
        touching = np.array([[[0, 0], [1, 0], [0, 1]], [[1, 1], [0, 1], [1, 0]],
                             [[1, 1], [2, 0], [1, 0]]], float)
        np.testing.assert_array_equal(atlas.split_conflicts(None, labels, touching), labels)
        touching[-1] = [[.1, .1], [.3, .2], [.1, .2]]
        graph = dict(face_a=np.array([0, 1]), face_b=np.array([1, 2]))
        with patch.object(atlas, 'adjacency', return_value=graph):
            np.testing.assert_array_equal(atlas.split_conflicts(None, labels, touching), [0, 0, 1])

    def test_aspect_rotation_clearance_and_winding(self):
        rng = np.random.default_rng(42)
        coords = np.array([[[0, 0], [1, 0], [0, 1]]]) * rng.uniform(.03, 2., (109, 1, 2))
        tri = np.arange(109 * 3).reshape(-1, 3)
        xyz = np.column_stack((coords.reshape(-1, 2), np.zeros(tri.size)))
        def layout():
            return atlas.repack(coords, np.arange(len(tri)), xyz, tri, 512, 5).reshape(-1, 3, 2) * 512
        uv = layout()
        np.testing.assert_array_equal(uv, layout())
        self.assertGreater(uv.min(), 5)
        self.assertLess(uv.max(), 507)
        self.assertTrue((np.linalg.det(uv[:, 1:] - uv[:, :1]) > 0).all())
        lo, hi = uv.min(1), uv.max(1)
        gap = (lo[:, None] - hi[None]).max(2)
        self.assertGreater(np.maximum(gap, gap.T)[np.triu_indices(len(uv), k=1)].min(), 10)

    def test_impossible_padding_fails(self):
        with self.assertRaisesRegex(ValueError, 'UV_ISLAND_PADDING'):
            atlas.pack_rectangles(np.ones((2, 2)), 32, 8)


if __name__ == '__main__':
    unittest.main()
