"""Focused reference-view regressions for the bundled Blender Python runtime."""

import sys
import importlib.util
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "processing"))
import reference_views as reference  # noqa: E402


class ReferenceGeometryChecks(unittest.TestCase):
    def test_calibration_requires_a_shared_frame_wider_than_the_diagonal(self):
        calibration = dict(width_mm=450, depth_mm=600, height_mm=950, frame_width_mm=1200)
        bounds, frame = reference.calibrated_reference_frame(calibration)
        np.testing.assert_allclose(bounds, [450/950, 600/950, 1])
        self.assertAlmostEqual(frame, 1200/950)
        for overrides in ({"frame_width_mm": 750}, {"width_mm": 0}, {"height_mm": True}):
            with self.assertRaises(ValueError):
                reference.calibrated_reference_frame(calibration | overrides)
        with self.assertRaisesRegex(ValueError, "eight named views"):
            reference.calibrated_reference_hull({"front": object()}, calibration, {})

    def test_truncation_warning_requires_support_on_and_beyond_the_boundary(self):
        cameras = {name: SimpleNamespace(matrix=reference.axes(name, yaw, 0))
                   for name, yaw in (("left_front", 18), ("right_front", 25))}
        info = {"missing_roles": ["top"], "upper_lattice_boundary": {
            "supported_on_boundary": 150, "strictly_supported_one_cell_beyond": 0}}
        report = reference.reference_quality_notes(cameras, cameras, info)
        self.assertEqual(report["warnings"], ["close_oblique_poses"])
        info["upper_lattice_boundary"]["strictly_supported_one_cell_beyond"] = 18
        report = reference.reference_quality_notes(cameras, cameras, info)
        self.assertEqual(report["warnings"], ["upper_hull_truncation", "close_oblique_poses"])

    def test_captured_detail_cannot_overwrite_a_packed_chart(self):
        full = np.array([[[0., 0.], [1., 0.], [1., 1.]], [[0., 0.], [1., 1.], [0., 1.]]])
        self.assertIsNone(reference.unused_chart_rectangle(full, 128))
        x, y, width, height = reference.unused_chart_rectangle(full * .35, 128)
        self.assertEqual(height, width)
        self.assertGreaterEqual(width, 24)
        self.assertGreater(max(x, y), 128 * .35 + 6)

    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender mesh API required")
    def test_captured_detail_preserves_existing_faces_uvs_and_atlas(self):
        import bpy
        bpy.ops.wm.read_factory_settings(use_empty=True)
        points = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])
        triangles = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
        obj, points, triangles, uv, normals, _ = reference.prepare_surface(points, triangles, {}, 256)
        uv *= .35
        raw = uv.copy()
        raw[:, :, 1] = 1 - raw[:, :, 1]
        obj.data.uv_layers.active.data.foreach_set("uv", raw.astype(np.float32).ravel())
        original = np.full((256, 256, 3), 81, dtype=np.uint8)
        atlas = original.copy()
        detail = dict(vertices=points * .1 + [0, 0, .9], faces=triangles,
                      face_colors=np.tile([95, 70, 40], (4, 1)), evidence={})
        v, f, u, _ = reference.append_captured_detail(obj, points, triangles, uv, normals, atlas, {}, detail, 8)
        np.testing.assert_array_equal(f[:4], triangles)
        np.testing.assert_array_equal(v[:4], points)
        np.testing.assert_array_equal(f, [tuple(p.vertices) for p in obj.data.polygons])
        np.testing.assert_allclose(v, [tuple(p.co) for p in obj.data.vertices], atol=1e-7)
        actual_uv = np.array([tuple(item.uv) for item in obj.data.uv_layers.active.data]).reshape(-1, 3, 2)
        actual_uv[:, :, 1] = 1 - actual_uv[:, :, 1]
        np.testing.assert_allclose(u, actual_uv, atol=1e-7)
        x, y, width, height = detail["evidence"]["atlas_region"]
        changed = np.any(original != atlas, axis=2)
        self.assertTrue(changed[y:y+height, x:x+width].any())
        changed[y:y+height, x:x+width] = False
        self.assertFalse(changed.any())

    def test_local_seat_cannot_turn_a_face_inside_out(self):
        vs = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [2., 0., 0.]])
        fs = np.array([[0, 1, 2], [1, 3, 2]])
        moved = reference.fit_detail_seat(vs, fs, np.array([1]), np.array([[-1., 0., 0.]]))
        self.assertGreater(moved[1, 0], 0.)
        self.assertLess(moved[1, 0], vs[1, 0])
        np.testing.assert_array_equal(moved[[0, 2, 3]], vs[[0, 2, 3]])

    def test_unpatterned_end_and_unobserved_spindle_are_skipped(self):
        self.assertIsNone(reference.grille_pattern_score(np.full((100, 240), 110.)))
        self.assertIsNone(reference.captured_hanging_spindle(None, None, {}, {}))

    def test_diagonal_paint_requires_a_periodic_change_in_both_shaft_edges(self):
        yy, xx = np.indices((114, 90), dtype=float)
        roles = ("front", "left_front", "right_front")
        cameras = {role: SimpleNamespace(matrix=reference.axes(role, yaw, 0.))
                   for role, yaw in zip(roles, (0., 16., 25.))}
        observations = {role: dict(root_row=9, tip_y=99., slope=.001, intercept=44.2,
                                   diameter_px=12.) for role in roles}
        for shaped in (False, True):
            views = {}
            for role, camera in cameras.items():
                yaw = np.arctan2(*camera.matrix[0, [1, 0]])
                gray = np.zeros_like(xx)
                for dx in np.linspace(-.4375, .4375, 8):
                    for dy in np.linspace(-.4375, .4375, 8):
                        x = xx + dx - 44.2 - .001 * (yy + dy)
                        phase = 2*np.pi*3.15*(99-yy-dy)/90 - 2*yaw
                        width = 12 + (1.8*np.cos(phase) if shaped else 0.)
                        stripe = phase - 3.1*np.arcsin(np.clip(x/6., -1., 1.))
                        steel = 87 + 35*np.sin(stripe) + 49*np.sin(2*stripe)
                        gray += np.where(abs(x) < width/2, steel, 227)/64
                views[role] = SimpleNamespace(rgb=np.repeat(gray.clip(0, 255).astype(np.uint8)[:, :, None], 3, axis=2))
            detected = reference.spindle_measured_flute(views, observations, cameras)
            if shaped:
                self.assertAlmostEqual(detected["cycles_along_visible_shaft"], 3.15, delta=.12)
                self.assertLessEqual(detected["max_fractional_radial_cut"], .18)
            else:
                self.assertIsNone(detected)

    def test_horizontal_assembly_needs_matching_plan_and_opposite_elevations(self):
        views = {role: SimpleNamespace(aspect=2.) for role in
                 ("front", "back", "left_front", "right_front")}
        evidence = {}
        self.assertIsNone(reference.measured_horizontal_assembly(views, evidence))
        views["top"] = SimpleNamespace(aspect=2.)
        mask = np.ones((192, 192), bool)
        blank = np.full((192, 192, 3), 150., float)
        with patch.object(reference, "horizontal_capture", return_value=(mask, blank)):
            self.assertIsNone(reference.measured_horizontal_assembly(views, evidence))
        self.assertFalse(evidence)

    def test_enclosed_opening_is_distinct_from_a_slit_to_background(self):
        mask = np.zeros((17, 18), bool)
        mask[3:14, 3:15] = True
        mask[6:10, 6:11] = False
        holes = reference.attachment_holes(mask)
        self.assertEqual([len(hole) for hole in holes], [20])
        mask[:7, 7] = False
        self.assertFalse(reference.attachment_holes(mask))

    def test_smooth_shadow_below_object_keeps_pale_panel_and_dark_foot(self):
        rgb=np.full((60,60,3),220.,float)
        rgb[4:44,18:43]=190
        rgb[41:49,19:23]=45
        rgb[41:49,38:42]=45
        for y in range(49,58):
            rgb[y,14:47]=220-(58-y)*2
        bg=np.full((60,1,3),220.)
        mask=np.max(np.abs(rgb-bg),axis=2)>7
        cleaned=reference.separate_ground_shadow(rgb,bg,mask,0)
        np.testing.assert_array_equal(cleaned[:49],mask[:49])
        self.assertFalse(cleaned[49:].any())

    def test_highlight_with_measured_contrast_between_solid_pixels(self):
        mask=np.zeros((40,40),bool)
        mask[5:34,15:24]=True
        mask[6:33,18:20]=False
        contrast=np.where(mask,70.,0.)
        contrast[6:19,18:20]=17.
        recovered=reference.recover_interior_highlights(mask,contrast,2.)
        self.assertTrue(recovered[11,18])
        self.assertFalse(recovered[25,18])

    def test_fitted_bar_requires_three_views_and_a_real_socket(self):
        view=SimpleNamespace(crop=np.zeros((100,80),bool))
        view.crop[:55,37:43]=True
        view.crop[55:,:]=True
        views={r:view for r in ("front","left","left_front","back")}
        corners=np.array([[x,y,z] for x in (-.4,.4) for y in (-.4,.4) for z in (0.,1.)])
        cams={r:reference.Projection(corners,reference.axes(r,reference.YAWS[r],0)) for r in views}
        part=reference.fit_isolated_upper_bar(views,cams)
        self.assertIsNotNone(part)
        self.assertIsNone(reference.fit_isolated_upper_bar({k:views[k] for k in ("left","front")},cams))
        grid,_,spacing=reference.lattice(np.array([.8,.8,1.]),50)
        empty=np.full(grid.shape[:-1],-5.)
        self.assertFalse(reference.include_upper_bar(empty,grid,part,spacing))
        field=.45-grid[...,2]
        self.assertTrue(reference.include_upper_bar(field,grid,part,spacing))
        self.assertGreater(field[np.linalg.norm(grid-[0,0,.8],axis=3)<.02].max(),0)

    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender mesh API required")
    def test_scan_uv_repair_cuts_overlapping_interiors_and_keeps_shared_edges(self):
        import bpy
        from uv_profiles import separate_overlapping_faces
        uvs=np.array([[0,0],[1,0],[0,1], [1,0],[1,1],[0,1], [0,1],[1,0],[0,0]],np.float32)
        mesh=bpy.data.meshes.new("Overlap test")
        obj=bpy.data.objects.new("Overlap test",mesh)
        try:
            coordinates=np.column_stack((uvs,np.repeat([0.,1.,2.],3)))
            mesh.from_pydata(coordinates.tolist(),[],[(0,1,2),(3,4,5),(6,7,8)])
            mesh.update()
            layer=mesh.uv_layers.new()
            layer.data.foreach_set("uv",uvs.ravel())
            result=separate_overlapping_faces(obj)
            self.assertEqual(result,{"positive_area_intersections":1,"translated_faces":1})
            changed=np.empty_like(uvs)
            layer.data.foreach_get("uv",changed.ravel())
            np.testing.assert_array_equal(changed[:6],uvs[:6])
            np.testing.assert_array_equal(np.diff(changed[6:],axis=0),np.diff(uvs[6:],axis=0))
        finally:
            bpy.data.objects.remove(obj,do_unlink=True)
            bpy.data.meshes.remove(mesh)

    def test_remove_only_unresolved_degenerate_closed_islands(self):
        tetra = np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]])
        shell = np.array([[0,2,1],[0,1,3],[1,2,3],[0,3,2]])
        # A real small detail and a degenerate sub-grid island are separate components.
        vertices = np.vstack((tetra, 2+tetra*.05, 3+tetra*1e-8))
        faces = np.vstack((shell, shell+4, shell+8))
        invalid = np.repeat([False,False,True],4)
        evidence = {}
        v, f = reference.discard_invalid_subvoxel_shells(vertices,faces,invalid,.1,evidence)
        np.testing.assert_array_equal(v,vertices[:8])
        np.testing.assert_array_equal(f,faces[:8])
        self.assertEqual(evidence["discarded_invalid_subvoxel_shells"][0]["faces"],4)
        with self.assertRaisesRegex(ValueError,"resolved reference surface"):
            reference.discard_invalid_subvoxel_shells(vertices,faces,~invalid,.1)
        with self.assertRaisesRegex(ValueError,"resolved reference surface"):
            reference.discard_invalid_subvoxel_shells(vertices,faces[:-1],invalid[:-1],.1)

    def test_edge_contraction_preserves_resolved_shell(self):
        vertices=np.array([[0.,0,0],[1.,0,0],[0,1.,0],[0,0,1.],[1e-14,0,0]])
        faces=np.array([[0,2,4],[4,2,1],[0,4,3],[4,1,3],[1,2,3],[0,3,2]])
        a,b,c=vertices[faces].transpose(1,0,2)
        invalid=np.linalg.norm(np.cross(b-a,c-a),axis=1)<=1e-12
        evidence={}
        v,f=reference.discard_invalid_subvoxel_shells(vertices,faces,invalid,.1,evidence)
        self.assertEqual(len(f),4)
        self.assertIsNotNone(reference.surface_signature(v,f))
        self.assertEqual(len(evidence["contracted_level_set_edges_in_cells"]),1)
        self.assertFalse(evidence["discarded_invalid_subvoxel_shells"])

    def test_face_on_band_needs_two_coherent_photographic_boundaries(self):
        size = 201
        projected = np.zeros((size, size), bool)
        projected[100:113, 20:181] = True
        paint = np.zeros_like(projected)
        paint[110:170, 16:185] = True
        photo = np.zeros((size, size, 3), dtype=float)
        photo[:] = [40, 72, 108]
        photo[92:110] = [155, 88, 65]
        photo[110:] = [75, 110, 59]
        # Vertical markings within the band must not determine its height.
        photo[:, 77:82] = [30, 30, 30]
        fg = np.ones_like(projected)

        def sample(uv):
            xy = np.rint(uv * (size - 1)).astype(int)
            x, y = xy[..., 0], xy[..., 1]
            return photo[y, x], fg[y, x]

        view = SimpleNamespace(box=np.array([0, 0, 200, 200]), step=1, pixel=sample)
        fit = reference.face_on_band(view, projected, paint)
        self.assertIsNotNone(fit)
        np.testing.assert_allclose(fit["photo_y"], [92 / 200, 110 / 200], atol=0.015)
        # The same two model-space heights on adjoining pieces map to the same pixels.
        top, bottom = fit["mesh_y"]
        uv = np.array([[0.5, top], [0.5, bottom], [0.5, bottom], [0.5, bottom]])
        previous = np.array([[0.51, 0.54], [0.51, 0.58], [0.48, 0.53], [0.51, 0.61]])
        mapped, weight = reference.register_face_on_band(uv, previous, [True, True, True, False], np.ones(4), fit)
        np.testing.assert_allclose(mapped[:3, 1], [fit["photo_y"][0], fit["photo_y"][1], fit["photo_y"][1]])
        np.testing.assert_allclose(mapped[3], previous[3])
        self.assertEqual(weight[3], 0)
        fg[:, :100] = False
        self.assertIsNone(reference.face_on_band(view, projected, paint))
        fg[:] = True
        photo[:110] = photo[100]
        self.assertIsNone(reference.face_on_band(view, projected, paint))

    def test_deck_floor_and_outer_rim_share_closed_shell_edges(self):
        rings = []
        rail = np.full(8, 0.55)
        for width, y in zip(np.linspace(0.06, 0.35, 8), np.linspace(-1, 1, 8)):
            side = np.array(
                [[width * 0.09, y, 0.04], [width * 0.82, y, 0.26], [width, y, 0.42]]
            )
            rings.append(np.vstack([side, side[::-1] * [-1, 1, 1]]))
        vertices, faces, groups = reference.joined_loft_deck(rings, rail, 0.03, 0.012)
        self.assertEqual([label for label, _ in groups], ["Hull", "Deck rim"])
        self.assertEqual(sum(count for _, count in groups), len(faces))
        self.assertEqual(len(reference.mesh_components(faces, len(vertices))), 1)
        topology, _, volume = reference.surface_signature(vertices, faces)
        self.assertEqual(topology, 2)
        self.assertGreater(volume, 0)
        # Every oriented triangle edge has a twin in the opposite direction.
        edges = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
        directed = set(map(tuple, edges))
        self.assertTrue(all((b, a) in directed for a, b in directed))

    def test_transverse_pigment_line_requires_consistency_across_the_plan(self):
        image = np.full((101, 221, 3), 110, np.uint8)
        view = SimpleNamespace(
            rgb=image,
            crop=np.ones(image.shape[:2], bool),
            step=1,
            box=np.array([0, 0, 220, 100]),
        )
        self.assertIsNone(reference.observed_center_ridge(view, False))
        image[48:52] = 210
        self.assertAlmostEqual(
            reference.observed_center_ridge(view, False), 5 / 101, places=3
        )
        image[:, 50:] = 110
        self.assertIsNone(reference.observed_center_ridge(view, False))

    def test_tapered_sections_normalize_independently_rotated_plans(self):
        height, length = 63, 151
        yy, xx = np.mgrid[:height, :length]
        taper = np.minimum(1.0, 0.04 + xx / 55)
        shape = np.abs(yy - (height - 1) / 2) <= taper * (height - 1) / 2
        samples = np.linspace(0, 1, 51)
        views = {
            "top": SimpleNamespace(crop=shape[:, ::-1]),
            "bottom": SimpleNamespace(crop=shape.T),
        }
        widths, angles, _ = reference.tapered_plan_sections(
            views, length, height, samples
        )
        np.testing.assert_allclose(widths[0], widths[1], atol=0.02)
        self.assertLess(widths[0][1], widths[0][-2] / 3)
        self.assertEqual(angles, {"top": -90, "bottom": 0})

    def test_solid_loft_rejects_hollow_and_untapered_plans(self):
        mask = np.ones((51, 110), bool)
        samples = np.linspace(0, 1, 51)
        for hollow in [False, True]:
            with self.subTest(hollow=hollow):
                shape = mask.copy()
                if hollow:
                    y, x = np.mgrid[:51, :110]
                    shape &= abs(y - 25) <= np.minimum(25, 1 + x / 2)
                    shape[14:37, 50:99] = False
                views = {k: SimpleNamespace(crop=shape) for k in ("top", "bottom")}
                self.assertIsNone(
                    reference.tapered_plan_sections(views, 110, 51, samples)
                )

    def test_body_pigment_follows_observations_and_excludes_background(self):
        rgb = np.tile(
            np.array([[135, 42, 61], [40, 130, 95], [95, 95, 95]], dtype=np.uint8),
            (3, 1, 1),
        )
        crop = np.ones((3, 3), bool)
        crop[-1] = False
        view = SimpleNamespace(rgb=rgb, crop=crop, step=1, box=np.array([0, 0, 2, 2]))
        for column in (0, 1):
            pigment = rgb[0, column].astype(float)
            hue = reference.unit(pigment - pigment.mean())
            selected = reference.loft_pigment(view, hue)
            self.assertTrue(np.all(selected[:2, column]))
            self.assertEqual(selected.sum(), 2)

    def test_underside_evidence_requires_a_supported_local_footprint(self):
        raw = np.array(
            [
                [x, y, z]
                for x in (-0.065, 0, 0.065)
                for y in (0.49, 0.55)
                for z in (0.04, 0.10)
            ]
        )
        n = 257
        side = np.zeros((n, n), bool)
        side[227:246, 205:222] = True
        direction = reference.unit(np.array([2.0, 0.0, -2.0]))

        def solid_view(uv):
            station = 1 - uv[..., 0]
            beam = uv[..., 1] - 0.5
            inside = ((station - 0.83) / 0.041) ** 2 + (beam / 0.13) ** 2 < 1
            return np.where(inside[..., None], [140, 108, 64], [52, 78, 74]), np.ones(
                inside.shape, bool
            )

        vertices = raw.copy()
        box = reference.appendage_plan(
            vertices, SimpleNamespace(pixel=solid_view), -90, 1.6, 0.7, direction, side
        )
        self.assertIsNotNone(box)
        self.assertGreater(np.ptp(vertices[:, 0]), np.ptp(raw[:, 0]))
        np.testing.assert_array_equal(vertices[:, 2], raw[:, 2])
        vertices = raw.copy()
        rejected = reference.appendage_plan(
            vertices, SimpleNamespace(pixel=solid_view), 90, 1.6, 0.7, direction, side
        )
        self.assertIsNone(rejected)
        np.testing.assert_array_equal(vertices, raw)

    def test_appendage_color_rejects_matte_and_borrowed_hull_paint(self):
        direction = reference.unit(np.array([2.0, 0.0, -2.0]))
        pixels = np.array(
            [[198, 175, 151], [137, 106, 65], [225, 224, 223], [44, 73, 68]]
        )
        np.testing.assert_array_equal(
            reference.appendage_pigment(pixels, direction), [True, True, False, False]
        )

    def test_appendages_need_both_side_views_and_an_end_view(self):
        class Elevation:
            def __init__(self, role, gear=True):
                self.role, self.gear = role, gear

            def pixel(self, uv):
                x, down = uv.transpose(2, 0, 1)
                if self.role == "right":
                    x = 1 - x
                is_back = self.role == "back"
                fin_span = (0.493, 0.508) if is_back else (0.88, 0.93)
                fin = (
                    (x > fin_span[0])
                    & (x < fin_span[1])
                    & (down > 0.82)
                    & (down < 0.99)
                )
                center = 0.5 if is_back else 0.82
                width = 0.075 if is_back else 0.018
                blade = ((x - center) / width) ** 2 + ((down - 0.902) / 0.055) ** 2 < 1
                fg = (fin | blade) & self.gear
                rgb = np.full((*x.shape, 3), 215)
                rgb[fin & self.gear] = (55, 59, 59)
                rgb[blade & self.gear] = (129, 91, 45)
                return rgb, fg

        roles = ("left", "right", "back")
        views = {k: Elevation(k) for k in roles}
        args = (
            1.6,
            0.7,
            np.array([0.0, 1.0]),
            np.array([0.82, 0.82]),
            np.array([0.99, 0.99]),
            {"left": False, "right": True},
        )
        parts = reference.aft_meshes(views, *args)
        self.assertEqual(
            [p[0] for p in parts], ["Centerline fin", "Transverse appendage"]
        )
        for _, vs, fs in parts:
            self.assertIsNotNone(reference.surface_signature(vs, fs))
        for role in roles:
            with self.subTest(role=role):
                self.assertEqual(
                    reference.aft_meshes(views | {role: Elevation(role, False)}, *args),
                    [],
                )

    @unittest.skipUnless(importlib.util.find_spec("bmesh"), "Requires Blender")
    def test_reduction_keeps_a_narrow_painted_stripe_on_a_single_closed_shell(self):
        angle = np.linspace(0, 2 * np.pi, 48, endpoint=False)
        v, f = reference.closed_rings(
            [
                np.c_[np.cos(angle), np.sin(angle), np.full(len(angle), z)]
                for z in (0.0, 0.79, 0.80, 0.815, 0.825, 1.0)
            ]
        )
        z = v[f, 2]
        band = (z.min(1) >= 0.80) & (z.max(1) <= 0.815)
        fs = np.vstack((f[~band], f[band]))
        parts = {
            "kind": "layered_loft",
            "groups": [("Hull", int((~band).sum())), ("Deck rim", int(band.sum()))],
        }
        vs, faces, _ = reference.optimize_reference_mesh(v, fs, parts, "game", None)
        seam = faces[parts["groups"][0][1] :]
        self.assertGreater(len(seam), 0)
        self.assertGreaterEqual(vs[seam, 2].min(), 0.80 - 1e-6)
        self.assertLessEqual(vs[seam, 2].max(), 0.815 + 1e-6)
        self.assertEqual(reference.surface_signature(vs, faces)[0], 2)

    def test_uv_measurement_excludes_shared_edges_and_detects_stacked_faces(self):
        quad = np.array([[[0, 0], [1, 0], [0, 1]], [[1, 0], [1, 1], [0, 1]]], float)
        self.assertEqual(reference.atlas_overlap(quad, 64)["overlap_pixels"], 0)
        stacked = np.stack((quad[0], quad[0]))
        self.assertEqual(reference.atlas_overlap(stacked, 64)["overlap_fraction"], 1)

    def test_projected_detail_changes_continuously_at_a_view_tie(self):
        weights = np.array(
            [[0.5001, 0.4999, 0], [0.4999, 0.5001, 0], [0.8, 0.2, 0], [0, 0, 0]]
        )
        base, detail, observed = reference.reference_color_weights(weights)
        np.testing.assert_allclose(base.sum(axis=1), [1, 1, 1, 0])
        self.assertGreater(base[2, 0], weights[2, 0])
        np.testing.assert_array_equal(observed, [True, True, True, False])
        np.testing.assert_allclose(detail.sum(axis=1), [1, 1, 1, 0])
        self.assertLess(abs(detail[0, 0] - detail[1, 0]), 0.001)
        self.assertGreater(detail[2, 0], 0.95)
        self.assertTrue(np.all(detail[:, 2] == 0))

    def test_lowpass_excludes_white_matte_from_dark_foreground(self):
        mask = np.zeros((40, 40), bool)
        mask[7:35, 12:30] = True
        image = np.where(mask[:, :, None], [22, 35, 52], [255, 255, 255]).astype(
            np.uint8
        )
        view = SimpleNamespace(
            rgb=image, step=1, mask=mask, box=np.array([12, 7, 29, 34])
        )
        sampled = reference.sample_lowpass(
            reference.foreground_lowpass(view), view, np.array([[0, 0.5], [1, 1]])
        )
        np.testing.assert_allclose(sampled, [[22, 35, 52, 0]] * 2, atol=0.01)

    def test_depth_filter_blends_visibility_without_averaging_foreground_depth(self):
        depth = np.array([[1.0, 4.0], [1.0, 4.0]])
        positions = np.array([[0, 0.5], [0.25, 0.5], [0.75, 0.5], [1.0, 0.5]])
        actual = reference.depth_visibility(depth, positions, np.full(4, 1.0))
        np.testing.assert_allclose(actual, [1, 0.75, 0.25, 0])

    def test_reference_patch_registration_requires_repeatable_local_detail(self):
        guide = (
            np.random.default_rng(14).uniform(0, 255, (80, 80, 3)).astype(np.float32)
        )
        source = np.roll(guide, (-2, 4), axis=(0, 1))
        owner = np.zeros((80, 80), int)
        foreground = np.ones_like(owner, bool)
        depth = np.zeros_like(owner, float)
        field, count = reference.match_reference_patches(
            guide, source, owner, foreground, depth
        )
        self.assertGreater(count, 8)
        shift = field[40, 40] * 79
        self.assertGreater(shift[0], 1)
        self.assertAlmostEqual(shift[0] / shift[1], -2, places=3)
        for axis in (0, 1):
            self.assertLessEqual(
                np.abs(np.diff(field, axis=axis) * 79).sum(axis=2).max(), 0.451
            )
        blank = np.full_like(guide, 128)
        field, count = reference.match_reference_patches(
            blank, blank, owner, foreground, depth
        )
        self.assertEqual(count, 0)
        self.assertFalse(field.any())

    def test_bake_keeps_photo_contrast_when_sampling_an_axial_detail(self):
        vs = np.array([[0.0, 0, 0], [1.0, 0, 0], [0.0, 1, 0], [1.0, 1, 0]])
        fs = np.array([[0, 1, 2], [2, 1, 3]])
        normal = np.tile([0.0, 0, 1], (2, 3, 1))
        mask = np.ones((32, 32), bool)
        color = [71, 124, 173]
        matte = Mock(side_effect=lambda p: (np.ones(len(p)) * 80, 5))
        view = SimpleNamespace(
            rgb=np.full((32, 32, 3), color, np.uint8),
            step=1,
            mask=mask,
            crop=mask,
            missing=0,
            box=np.array([0, 0, 31, 31]),
            neutral=color,
            matte_evidence=matte,
            pixel=lambda p: (np.tile(color, (len(p), 1)), np.ones(len(p), bool)),
        )
        camera = reference.Projection(vs, reference.axes("top", 0, 0))
        axial = (
            "back",
            np.arange(4),
            np.arange(4),
            np.zeros((4, 4)),
            np.tile([0, 1], (4, 1)),
        )
        # A plane fills both camera frames with constant depth zero.
        with (
            patch.object(
                reference,
                "raster",
                side_effect=lambda v, f, c, size: (np.zeros(size), None),
            ),
            patch.object(
                reference, "oblique_color_registration", return_value=({}, {})
            ),
        ):
            atlas, _, _, _, sampling = reference.bake(
                vs,
                fs,
                vs[fs][:, :, :2],
                normal,
                dict(back=view, bottom=view),
                dict(back=camera, bottom=camera),
                {},
                bindings={"axial": axial},
                size=32,
            )
        self.assertGreater(matte.call_count, 0)
        self.assertGreater(sampling["directly_observed_texels"], 900)
        np.testing.assert_allclose(atlas[16, 16], color, atol=1)

    def test_large_atlas_face_is_split_without_changing_samples(self):
        edge = 1200
        points = np.array([[0, 0], [edge, 0], [0, edge], [edge, edge]], float)
        faces = np.array([[0, 1, 2], [1, 3, 2]])
        previous = [-1, -1]
        counts = [0, 0]
        for faces_hit, pixels, bary in reference.triangle_samples(points, faces, (edge + 1, edge + 1)):
            self.assertLessEqual(len(pixels), 600000)
            for face in np.unique(faces_hit):
                selected = faces_hit == face
                ordered = pixels[selected]
                self.assertGreater(ordered[0], previous[face])
                self.assertTrue(np.all(np.diff(ordered) > 0))
                previous[face] = ordered[-1]
                counts[face] += len(ordered)
                y, x = np.divmod(ordered, edge + 1)
                np.testing.assert_allclose(bary[selected] @ points[faces[face]], np.column_stack((x, y)), atol=1e-8)
        self.assertEqual(counts, [(edge + 1) * (edge + 2) // 2] * 2)

    def test_grayscale_png_with_and_without_alpha(self):
        with tempfile.TemporaryDirectory() as temp:
            for channels in (1, 2):
                path = Path(temp) / f"gray-{channels}.png"
                data = np.full((6, 9, channels), 85, np.uint8)
                if channels == 2:
                    data[:, :, 1] = 255
                    data[0] = 0
                output = reference.oiio.ImageOutput.create(str(path))
                self.assertTrue(output.open(str(path), reference.oiio.ImageSpec(9, 6, channels, reference.oiio.UINT8)))
                self.assertTrue(output.write_image(data))
                self.assertTrue(output.close())
                decoded = reference.read_image(path)
                self.assertEqual(decoded.shape, (6, 9, channels + 2))
                np.testing.assert_array_equal(decoded[:, :, :3], np.repeat(data[:, :, :1], 3, axis=2))
                if channels == 2:
                    np.testing.assert_array_equal(decoded[:, :, 3], data[:, :, 1])

    def test_native_axial_cap_recovers_taper_but_excludes_support_pin(self):
        xs = zs = np.arange(48, dtype=float)
        xx, zz = np.meshgrid(xs, zs)

        def blade(x, z):
            return ((x - 24) / 7) ** 2 + ((z - 18) / 9.7) ** 2 <= 1

        def evidence(p):
            x, z = p[..., 0], p[..., 2]
            pin = (np.abs(x - 24) <= 0.65) & (z >= 3) & (z <= 9)
            return np.where(blade(x, z) | pin, 120.0, 0.0), 6.0

        source = blade(xx, zz)
        source[:11] = False
        source[11] &= np.abs(xs - 24) <= 1
        low, high = 11, 28
        depths = np.tile([7.0, 9.0], (high - low, 1))
        layer = low, high, reference.silhouette_distance(source), depths
        view = SimpleNamespace(alpha=None, matte_evidence=evidence)
        camera = SimpleNamespace(project=lambda points: (points, None))
        bottom, top, refined, measured_depths = reference.refine_axial_tip(
            layer, view, camera, xs, zs
        )
        self.assertLess(bottom, low)
        self.assertEqual(top, high)
        self.assertGreater(refined[9, 24], 0)
        self.assertLess(refined[6, 24], 0)
        self.assertLess(refined[9, 29], 0)
        np.testing.assert_array_equal(measured_depths[low - bottom:], depths)

    def test_axle_crosses_gap_only_with_two_visible_side_profiles(self):
        x, y, z = np.mgrid[:45, :55, :55]
        grid = np.stack((x, y, z), axis=-1).astype(float)
        zz, xx = np.mgrid[:55, :45]
        material = reference.silhouette_distance(
            (xx - 22) ** 2 + (zz - 26) ** 2 < 11**2
        )
        layer = (16, 37, material, np.tile([39, 43], (21, 1)))
        side = np.zeros((55, 55), bool)
        side[22:32, 18:44] = True
        field = np.full(x.shape, -2.0)
        reference.attach_observed_axial_layer(
            field, grid, layer, side, np.zeros_like(side), [18, 29], 22, 1
        )
        self.assertLess(field.max(), 0)
        reference.attach_observed_axial_layer(
            field, grid, layer, side, side, [18, 29], 22, 1
        )
        self.assertTrue((field[22, 28:43, :].max(axis=1) > 0).all())
        self.assertLess(field[10].max(), 0)

    def test_distal_layer_requires_a_shared_material_in_two_views(self):
        z, along = np.mgrid[:100, :80]
        shaft = (along > 27) & (along < 47)
        thin_side = (z > 15) & (z < 32) & (along > 49) & (along < 57)
        axial = ((along - 40) / 12) ** 2 + ((z - 22) / 9) ** 2 < 1
        side_color = np.full((100, 80, 3), 60.0)
        face_color = np.full_like(side_color, 60.0)
        side_color[thin_side] = face_color[axial] = [146, 132, 119]
        args = (np.array([[4, 9], [70, 75]]), 46, 1, 43)
        result = reference.measured_axial_layer(
            side_color, shaft | thin_side, face_color, axial, *args
        )
        self.assertIsNotNone(result)
        lo, hi, field, depth = result
        self.assertLess(lo, 22)
        self.assertGreater(hi, 22)
        self.assertGreater(field[22, 40], 0)
        self.assertLess(field[22, 15], 0)
        self.assertTrue(np.all((depth > 48) & (depth < 57)))
        # A bright highlight loses the material hue and falls below the global
        # foreground threshold. A genuine adjacent gap has no matte contrast.
        highlight = axial & (along > 40) & (z < 20)
        gap = axial & (along >= 47) & (z < 20)
        low_contrast = face_color.copy()
        low_contrast[highlight] = [225, 225, 225]
        observed = np.where(axial, 120.0, 0.0)
        observed[highlight] = 11.0
        observed[gap] = 0
        recovered = reference.measured_axial_layer(
            side_color,
            shaft | thin_side,
            low_contrast,
            axial & ~highlight,
            *args,
            outline=(observed, 6.0),
        )
        self.assertGreater(recovered[2][18, 44], 0)
        self.assertLess(recovered[2][18, 49], 0)
        self.assertLess(recovered[2][18, 60], 0)
        self.assertIsNone(
            reference.measured_axial_layer(
                side_color,
                shaft | thin_side,
                np.full_like(face_color, 60),
                axial,
                *args,
            )
        )

    def test_native_matte_samples_below_the_global_cutoff_and_respects_alpha(self):
        rgb = np.full((16, 16, 3), 235, np.uint8)
        rgb[6:10, 6:10] = 224
        view = SimpleNamespace(
            rgb=rgb,
            alpha=None,
            box=np.array([0, 0, 15, 15]),
            step=1,
            noise_floor=6,
            row_background=np.full((16, 3), 235.0),
        )
        uv = np.array([[7, 7], [2, 2], [-1, 7]]) / 15
        contrast, floor = reference.View.matte_evidence(view, uv)
        np.testing.assert_allclose(contrast, [11, 0, 0])
        self.assertEqual(floor, 6)
        view.alpha = np.zeros((16, 16), np.uint8)
        view.alpha[2, 2] = 255
        opacity, threshold = reference.View.matte_evidence(view, uv)
        np.testing.assert_array_equal(opacity > threshold, [False, True, False])

    def test_parallel_tips_are_thin_even_with_parallax_in_a_side_view(self):
        # The two longer members are separated horizontally from above.
        # A nominal side view can show them as two narrow bands near the floor.
        x, y, z = np.mgrid[0:1:81j, 0:1:81j, 0:1:81j]
        grid = np.stack((x, y, z), axis=-1)
        field = np.ones(x.shape)
        yy, xx = np.mgrid[:81, :81] / 80
        plan = (yy > 0.25) | ((xx > 0.20) & (xx < 0.29)) | ((xx > 0.68) & (xx < 0.77))
        side = (xx > 0.25) | ((yy > 0.06) & (yy < 0.086)) | ((yy > 0.10) & (yy < 0.126))

        # The faint third band starts near the tips; treating it as metal
        # makes the elevation jump in precisely the region under test.
        def photometric_elevation(uv):
            columns, rows = np.clip(np.rint(uv * 80).astype(int), 0, 80).T
            contrast = np.where(side[rows, columns], 160.0, 0.0)
            shadow = (columns >= 6) & (rows >= 1) & (rows <= 2)
            return np.where(shadow, 35.0, contrast), 6.0

        cameras = {}
        views = {}
        for role in ("top", "bottom", "left", "right"):
            camera = reference.Projection.__new__(reference.Projection)
            horizontal = role in ("top", "bottom")
            camera.matrix = np.eye(3) if horizontal else np.eye(3)[[1, 2, 0]]
            camera.lo, camera.span = np.zeros(2), np.ones(2)
            cameras[role] = camera
            views[role] = SimpleNamespace(
                distance=reference.silhouette_distance(plan if horizontal else side),
                matte_evidence=photometric_elevation,
            )
        bindings = {}
        count = reference.recover_parallel_tips(field, grid, views, cameras, bindings)
        self.assertGreater(count, 10)
        self.assertGreater(field[20, 8].max(), 0)
        self.assertLess(field[20, 8, 45], 0)
        self.assertLess(field[40, 8].max(), 0)
        self.assertGreater(field[57, 8].max(), 0)
        top = np.arange(81)[None, :] * (field[20, 2:17] > 0)
        self.assertLessEqual(np.ptp(top.max(axis=1)), 1)
        # Colors follow the visible near strip; the solid lies midway
        # between its two measured projections, with one strip's thickness.
        _, _, heights, _, side_tracks = bindings["tips"][0]
        self.assertAlmostEqual(
            heights[5].mean() - side_tracks["left"][5].mean(), 0.025, delta=0.006
        )
        self.assertLess(np.ptp(heights[5]), 0.033)

    def test_oblique_tip_edges_constrain_the_paired_elevation_offset(self):
        ys = np.linspace(0, 1, 41)
        outlines = np.tile([[0.2, 0.28], [0.66, 0.74]], (len(ys), 1, 1))
        heights = np.tile([0.10, 0.12], (len(ys), 1))
        views, cameras = {}, {}
        for role, sign in (("left_front", 1), ("right_front", -1)):
            camera = reference.Projection.__new__(reference.Projection)
            camera.matrix = np.array([[1, sign, 0], [0, 0, 1], [0, 1, 0]])
            camera.lo, camera.span = np.zeros(2), np.ones(2)
            cameras[role] = camera
            views[role] = SimpleNamespace(aspect=1, matte_evidence=lambda uv: (
                120.0 * ((uv[..., 1] >= 0.106) & (uv[..., 1] <= 0.126)), 6.0
            ))
        for bound in (0.016, 0.004):
            offset = reference.oblique_tip_offset(ys, outlines, heights, True, views, cameras, bound)
            self.assertAlmostEqual(offset, min(bound, 0.006), delta=0.0005)

    def test_joined_supports_have_only_one_closed_exterior(self):
        blocks = [
            ("Panel", [[0, 3], [0, 1], [2, 3]]),
            ("Post", [[0, 1], [0, 1], [0, 2.5]]),
            ("Post", [[2, 3], [0, 1], [0, 2.5]]),
        ]
        vertices, faces, groups = reference.frame_boundary(blocks)
        tris = vertices[faces]
        area = (
            np.linalg.norm(
                np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1
            ).sum()
            / 2
        )
        self.assertAlmostEqual(area, 30)
        edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
        np.testing.assert_equal(np.unique(edges, axis=0, return_counts=True)[1], 2)
        self.assertEqual(sum(n for _, n in groups), len(faces))

    def test_corroborated_through_hole_stays_open(self):
        corners = np.array(
            [[x, y, z] for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (0, 1)]
        )
        roles = ("front", "back", "left", "right", "top", "bottom")
        projections = {
            r: reference.Projection(
                corners, reference.axes(r, reference.YAWS.get(r, 0), 0)
            )
            for r in roles
        }
        masks = {}
        for role in roles:
            mask = np.ones((64, 64), bool)
            if role in ("front", "back"):
                mask[20:48, 12:52] = False
            masks[role] = SimpleNamespace(distance=reference.silhouette_distance(mask))
        grid, _, _ = reference.lattice(np.ones(3), 48)
        occupancy = reference.carve(grid, masks, projections, False)
        self.assertLess(occupancy[26, 26, 26], 0)
        self.assertGreater(occupancy[6, 26, 26], 0)

    def test_profile_defaults_and_explicit_limits(self):
        self.assertEqual(reference.reference_options({}), ("balanced", 2048, None))
        self.assertEqual(
            reference.reference_options({"mesh_profile": "quality"}),
            ("quality", 4096, None),
        )
        self.assertEqual(
            reference.reference_options(
                {"mesh_profile": "game", "triangle_limit": 900, "texture_size": 2048}
            ),
            ("game", 2048, 900),
        )
        for options in (
            {"mesh_profile": "other"},
            {"triangle_limit": True},
            {"triangle_limit": 499},
            {"texture_size": 2000},
            {"triangle_limit": None},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                reference.reference_options(options)

    def test_explicit_ceiling_keeps_automatic_candidates(self):
        for profile in ("balanced", "game"):
            automatic = reference.triangle_candidates(94930, 161492, profile, None)
            for ceiling in (500, 6166, 20000):
                capped = reference.triangle_candidates(94930, 161492, profile, ceiling)
                self.assertTrue(set(automatic).issubset(capped))
                self.assertEqual(capped, sorted(set(capped)))

    def test_components_respect_disconnected_positions(self):
        triangles = np.array([[0, 1, 2], [3, 4, 5], [1, 6, 2]])
        chunks = reference.mesh_components(triangles, 7)
        self.assertEqual([indices.tolist() for indices in chunks], [[0, 2], [1]])

    @unittest.skipUnless(importlib.util.find_spec("bmesh"), "Requires Blender")
    def test_planar_profile_preserves_frame_and_material_boundaries(self):
        blocks = [("Panel", [[i, i + 1], [0, 2], [0, 1]]) for i in range(24)]
        vs, fs, _ = reference.frame_boundary(blocks)
        parts = {"kind": "measured_frame", "groups": [("Panel", len(fs))]}
        vertices, faces, report = reference.optimize_reference_mesh(
            vs, fs, parts, "game", None
        )
        self.assertLess(len(faces), len(fs) / 2)
        np.testing.assert_allclose(
            reference.surface_signature(vs, fs),
            reference.surface_signature(vertices, faces),
        )
        self.assertEqual(parts["groups"], [("Panel", len(faces))])
        self.assertEqual(report["components"][0]["strategy"], "coplanar dissolve")
        original_v, original_f, _ = reference.optimize_reference_mesh(
            vs, fs, {}, "quality", None
        )
        np.testing.assert_array_equal(original_v, vs)
        np.testing.assert_array_equal(original_f, fs)

    @unittest.skipUnless(importlib.util.find_spec("bmesh"), "Requires Blender")
    def test_impossible_limit_preserves_separate_small_parts(self):
        cube, faces, _ = reference.frame_boundary([("Part", [[0, 1], [0, 1], [0, 1]])])
        v = np.vstack([cube + [i * 3, 0, 0] for i in range(45)])
        f = np.vstack([faces + len(cube) * i for i in range(45)])
        with self.assertRaisesRegex(ValueError, "Triangle limit 500 could not be met"):
            reference.optimize_reference_mesh(v, f, {}, "game", 500)

    def test_rectangular_dock_does_not_rotate_insert_texture(self):
        base = [[x, y, 0] for x in (-0.5, 0.5) for y in (-0.5, 0.5)]
        insert = [[x, y, 1] for x in (-0.36, 0.36) for y in (-0.12, 0.31)]
        vertices = np.array(insert + base)

        # The outer silhouette is square. Only the raised feature disambiguates its orientation.
        class View:
            def pixel(self, uv):
                inside = (
                    (uv[..., 0] > 0.12)
                    & (uv[..., 0] < 0.86)
                    & (uv[..., 1] > 0.18)
                    & (uv[..., 1] < 0.56)
                )
                return np.repeat(
                    np.where(inside, 150.0, 51.0)[..., None], 3, axis=-1
                ), inside

        parts = {"handset_vertices": len(insert)}
        _, (yaw, _) = reference.fit_insert_top(View(), vertices, parts)
        self.assertEqual(yaw, 0)
        np.testing.assert_allclose(
            parts["top_reference_box"], [[0.12, 0.18], [0.86, 0.56]], atol=0.012
        )


class LayeredColorRegistration(unittest.TestCase):
    def test_glazing_correction_requires_the_same_inclined_pane_in_both_sides(self):
        class PaintedWall:
            def __init__(self, role):
                self.role = role

            def pixel(self, uv):
                x, y = uv[..., 0], uv[..., 1]
                if self.role == "left" or self.role == "right":
                    pos = x if self.role == "left" else 1 - x
                    dark = np.abs(pos - (0.19 - 0.16 * y)) < 0.062
                    dark |= (pos > 0.42) & (pos < 0.77)
                else:
                    dark = (x > 0.12) & (x < 0.38) | (x > 0.52) & (x < 0.83)
                color = np.where(dark[..., None], 64.0, 190.0)
                return np.repeat(color, 3, axis=-1), np.ones_like(x, bool)

        bounds = np.array([0.0, 1.0])
        trace = np.tile(bounds, (16, 1))
        strip = bounds, bounds, trace, trace
        roles = ("front", "back", "left", "right")
        views = {k: PaintedWall(k) for k in roles}
        cameras = {k: SimpleNamespace(matrix=reference.axes(k, 90 if k == "left" else -90, 0)) for k in roles}
        strips = {k: [("Cabin", 0, 20, strip, None)] for k in roles}
        pair = reference.end_glazing(views, cameras, strips)
        self.assertEqual(set(pair), {"left", "right"})
        self.assertTrue(pair["left"][0])
        self.assertFalse(pair["right"][0])
        views["right"] = PaintedWall("front")
        self.assertFalse(reference.end_glazing(views, cameras, strips))

    def test_dark_fitting_across_a_gap_does_not_extend_painted_side(self):
        rgb = np.full((60, 100, 3), 205.0)
        rgb[17:20] = 54
        rgb[20:38] = [25, 56, 53]
        rgb[38:44] = 30
        rgb[48:52] = 31
        view = SimpleNamespace(crop=np.ones((60, 100), bool))
        hue = reference.unit(np.array([-2.0, 1.1, 0.9]))
        with patch.object(reference, "loft_image", return_value=rgb):
            side = reference.painted_body_mask(view, hue)
            trim = reference.captured_rim(view, hue, "Deck rim")
        self.assertTrue(side[41, 40])
        self.assertFalse(side[50, 40])
        self.assertTrue(trim[18, 40])
        self.assertFalse(trim[24, 40])

    def test_local_trim_gap_keeps_contour_height(self):
        mask = np.zeros((100, 100), bool)
        mask[38:41, 10:86] = True
        mask[:, 44:47] = False
        bounds, edges = reference.material_strip(mask, ribbon=True)
        np.testing.assert_allclose(bounds, [10 / 99, 85 / 99])
        np.testing.assert_allclose(edges[36], [38 / 99, 40 / 99])

    def test_strip_follows_material_without_warping_points_on_other_surfaces(self):
        source = np.zeros((100, 100), bool)
        source[25:65, 20:75] = True
        target = np.zeros_like(source)
        target[31:71, 25:80] = True
        target[41:55, 38:51] = False  # glazing inside the painted wall
        strip = reference.fit_texture_strip(source, target)
        self.assertIsNotNone(strip)
        points = np.array([[0.4, 0.45], [0.4, 0.71], [0.9, 0.45]])
        mapped, valid = reference.map_texture_strip(points, strip)
        np.testing.assert_array_equal(valid, [True, False, False])
        np.testing.assert_allclose(mapped[0] - points[0], [5 / 99, 6 / 99])
        unrelated = np.zeros_like(target)
        unrelated[3:11, 8:17] = True
        self.assertIsNone(reference.fit_texture_strip(source, unrelated))

    def test_same_paint_on_wider_deck_is_excluded_from_elevated_wall(self):
        color = np.zeros((100, 100, 3), float) + 90
        color[18:53, 27:74] = [183, 167, 151]
        color[27:43, 33:54] = 64
        color[57:65, 6:95] = [183, 167, 151]
        surface = np.zeros((100, 100), bool)
        surface[21:57, 29:76] = True
        hull_hue = reference.unit(np.array([-2.0, 1, 1]))
        mask = reference.cabin_wall_mask(color, np.ones_like(surface), surface, hull_hue)
        self.assertTrue(mask[21, 31])
        self.assertFalse(mask[38, 43])
        self.assertFalse(mask[60, 41])


if __name__ == "__main__":
    unittest.main()
