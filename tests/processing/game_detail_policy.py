"""NumPy policy checks. In Blender, append -- <prepared> <budget> for a live check."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np

PROCESSING = Path(__file__).resolve().parents[2] / "src" / "processing"
sys.path.insert(0, str(PROCESSING))
from game_details import choose_anchors, feature_samples, improvement


class DetailPolicy(unittest.TestCase):
    def test_evidence_follows_the_selected_mesh(self):
        from quality import build_quality
        detail = {"policy": "feature-anchors-v1", "selected": "baseline", "anchors": [7, 8],
                  "baseline_detail": {"p95": .006}, "candidate_detail": {"p95": .008}}
        result = {"optimization": {"surface_error": {"passed": True}, "detail_preservation": detail}}
        quality = build_quality("optimize_mesh", result, None, "source")
        for op in ("unwrap_uv", "bake_textures", "export_asset"):
            quality = build_quality(op, {}, {"quality": quality}, "operand")
        summary = quality["geometry"]["detail_preservation"]
        self.assertEqual(summary["selected"], "baseline")
        self.assertNotIn("anchors", summary)
        self.assertEqual(summary["baseline_detail"], detail["baseline_detail"])
        quality = build_quality("optimize_mesh", {}, {"quality": quality}, "another")
        self.assertNotIn("detail_preservation", quality["geometry"])

    def test_bent_edge_and_coplanar_triangles(self):
        xyz = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], np.float32)
        faces = np.array([[0, 1, 2], [1, 0, 3]], np.int32)
        train, test = feature_samples(xyz, faces, 13)
        self.assertEqual(set(train) | set(test), {0, 1})
        self.assertFalse(set(train) & set(test))
        xyz[3] = (0, -1, 0)
        self.assertFalse(any(len(group) for group in feature_samples(xyz, faces, 13)))

    def test_independent_repeatable_sampling(self):
        base = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], np.float32)
        faces = np.array([[0, 1, 2], [1, 0, 3], [3, 0, 2], [3, 2, 1]], np.int32)
        xyz = np.tile(base, (12000, 1))
        triangles = (faces + 4 * np.arange(12000)[:, None, None]).reshape(-1, 3)
        duplicate = feature_samples(xyz, triangles, 91)
        self.assertFalse(set(map(tuple, xyz[duplicate[0]])) & set(map(tuple, xyz[duplicate[1]])))
        xyz[:, 0] += np.repeat(2 * np.arange(12000), 4)
        original = feature_samples(xyz, triangles, 91)
        repeated = feature_samples(xyz * .25, triangles, 91)
        self.assertEqual([len(x) for x in original], [16384, 8192])
        self.assertFalse(set(original[0]) & set(original[1]))
        for a, b in zip(original, repeated):
            np.testing.assert_array_equal(a, b)

    def test_locks_are_bounded_and_spaced(self):
        points = np.column_stack([np.arange(50), np.zeros((50, 2))])
        points[5] = points[4]
        distance = np.full(len(points), .001)
        distance[5] = .002
        first = choose_anchors(points, distance, 1000, 49)
        self.assertEqual(len(first), 10)
        self.assertEqual(first[0], 5)
        self.assertNotIn(4, first)
        self.assertFalse(len(choose_anchors(points, np.zeros(len(points)), 1000, 49)))
        np.testing.assert_array_equal(first, choose_anchors(points * 100, distance, 1000, 4900))

    def test_policy_rejects_overfitting(self):
        def metrics(distance):
            return {"surface_error": {side: {"p95": distance} for side in ("high_to_low", "low_to_high")}}
        before = dict(p95=2., rms=1., maximum=3.)
        improved = dict(p95=1.5, rms=.9, maximum=3.)
        self.assertTrue(improvement(metrics(1), metrics(1), before, improved))
        self.assertFalse(improvement(metrics(1), metrics(1), before, before))
        self.assertFalse(improvement(metrics(1), metrics(2), before, improved))
        self.assertFalse(improvement(metrics(1), metrics(1), before, dict(improved, maximum=4.)))


def real_mesh(directory, budget):
    from artifact_io import clear, load
    from geometry import hash_geometry
    from engine import optimize

    criteria = json.loads((PROCESSING / 'criteria.json').read_bytes())
    clear()
    obj = load(Path(directory).resolve())
    result = optimize(obj, int(budget), criteria, game_guard=True)
    evidence = result["detail_preservation"]
    chosen = "candidate" if evidence["selected"] == "feature_anchors" else "baseline"
    assert hash_geometry(obj) == evidence[chosen + "_geometry_sha256"]
    if chosen == "candidate":
        assert result["actual_triangles"] <= int(budget)
        assert evidence["retained_anchors"] == len(evidence["anchors"])
        assert result["surface_error"]["passed"]
    print("GAME_DETAIL", json.dumps(evidence, allow_nan=False), flush=True)


if __name__ == "__main__":
    if "--" in sys.argv:
        real_mesh(*sys.argv[sys.argv.index("--") + 1:])
    else:
        unittest.main()
