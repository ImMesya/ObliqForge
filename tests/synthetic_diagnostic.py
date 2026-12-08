"""Read-only diagnostic of frozen synthetic accuracy failure; no threshold changes."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from synthetic_accuracy import module, ROOT


def main(accuracy_path, output):
    output.mkdir(parents=True, exist_ok=False)
    report = json.loads(accuracy_path.read_text())
    fixture = Path(report["fixture"])
    truth = np.load(fixture / "ground_truth.npz")
    cameras = json.loads((fixture / "cameras.json").read_text())["cameras"]
    gt_vertices, gt_faces, points = truth["vertices"], truth["faces"], truth["visible_samples"]
    diagonal = float(truth["bbox_diagonal"])
    validation = module("check_master", ROOT / "tests/e2e/check_master.py")
    vertices, faces, *_ = validation.parse_obj(Path(report["master"]))
    transform = report["alignment"]
    vertices = transform["scale"] * (vertices @ np.array(transform["rotation"]).T) + transform["translation"]
    tree = BVHTree.FromPolygons(vertices.tolist(), faces.tolist(), all_triangles=True)
    gt_tree = BVHTree.FromPolygons(gt_vertices.tolist(), gt_faces.tolist(), all_triangles=True)
    distances = np.array([tree.find_nearest(Vector(point))[3] for point in points]) / diagonal
    gt_self_distance = np.array([gt_tree.find_nearest(Vector(point))[3] for point in points]) / diagonal
    counts = np.zeros(len(points), dtype=int)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.object.camera_add()
    camera = bpy.context.object
    camera.data.lens = 50
    camera.data.sensor_width = 36
    camera.data.sensor_fit = "HORIZONTAL"
    scene = bpy.context.scene
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    projection_delta = 0.
    for known in cameras:
        center = np.array(known["center"])
        rotation = np.array(known["rotation_world_to_camera_cv"])
        cv = (points - center) @ rotation.T
        pixels = cv[:, :2] / cv[:, 2:] * np.array([known["fx"], known["fy"]]) + np.array([known["cx"], known["cy"]])
        candidate = (cv[:, 2] > 0) & (pixels[:, 0] >= 0) & (pixels[:, 0] < 1024) & (pixels[:, 1] >= 0) & (pixels[:, 1] < 1024)
        for index in np.flatnonzero(candidate):
            ray = points[index] - center
            length = np.linalg.norm(ray)
            hit, _, _, _ = gt_tree.ray_cast(Vector(center), Vector(ray / length), float(length * 1.001))
            if hit is not None and np.linalg.norm(np.array(hit) - points[index]) < diagonal * 1e-5:
                counts[index] += 1
        camera.location = Vector(center)
        camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        for index in range(0, len(points), 128):
            clip = world_to_camera_view(scene, camera, Vector(points[index]))
            actual = np.array([clip.x * 1024, (1-clip.y) * 1024])
            projection_delta = max(projection_delta, float(np.linalg.norm(actual - pixels[index])))
    slices = []
    for low, high in [(-1.5, -.75), (-.75, -.25), (-.25, .25), (.25, .75), (.75, 1.5)]:
        mask = (points[:, 2] >= low) & (points[:, 2] < high)
        if mask.any():
            slices.append({"z_interval": [low, high], "samples": int(mask.sum()),
                           "median_distance": float(np.median(distances[mask])), "p95_distance": float(np.percentile(distances[mask], 95)),
                           "median_visible_camera_count": float(np.median(counts[mask]))})
    detail = {"source_accuracy": str(accuracy_path), "criteria_sha256": report["criteria_sha256"],
              "thresholds_changed": False, "gt_visible_samples_self_distance_max": float(gt_self_distance.max()),
              "all_gt_samples_in_frame_and_unoccluded": bool((counts > 0).all()),
              "camera_projection_vs_blender_max_pixel_error": projection_delta,
              "gt_bounds": [gt_vertices.min(axis=0).tolist(), gt_vertices.max(axis=0).tolist()],
              "aligned_reconstructed_bounds": [vertices.min(axis=0).tolist(), vertices.max(axis=0).tolist()],
              "surface_distance_by_gt_height": slices,
              "fraction_exceeding_frozen_p95_tolerance": float(np.mean(distances > .05))}
    (output / "diagnostic.json").write_text(json.dumps(detail, indent=2), encoding="utf-8")

    for title, coords, triangles, offset, color in [
            ("Ground truth", gt_vertices, gt_faces, -1.5, (.65, .65, .65, 1)),
            ("Reconstructed", vertices, faces, 1.5, (.3, .55, .8, 1))]:
        mesh = bpy.data.meshes.new(title)
        mesh.from_pydata(coords.tolist(), [], triangles.tolist())
        mesh.update()
        obj = bpy.data.objects.new(title, mesh)
        scene.collection.objects.link(obj)
        obj.location.x = offset
        obj.color = color
        for face in mesh.polygons:
            face.use_smooth = True
        curve = bpy.data.curves.new(title + " label", "FONT")
        curve.body, curve.align_x, curve.size = title, "CENTER", .23
        label = bpy.data.objects.new(title + " label", curve)
        scene.collection.objects.link(label)
        label.location = (offset, 0, 1.55)
        label.rotation_euler = (np.pi / 2, 0, 0)
        label.color = (1, 1, 1, 1)
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 6.5
    camera.location = (0, -8, 0)
    camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x, scene.render.resolution_y = 1200, 720
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "OBJECT"
    scene.display.shading.show_shadows = False
    scene.display.shading.background_type = "WORLD"
    scene.world.color = (.035, .035, .035)
    scene.view_settings.view_transform = "Standard"
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(output / "geometry-comparison.png")
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[sys.argv.index("--") + 1:]))
