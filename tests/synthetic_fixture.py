"""Blender-only deterministic image fixture with frozen pre-measurement criteria."""
import hashlib
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

CRITERIA = {
    "schema_version": 1, "fixture": "asymmetric-textured-surface-v1", "seed": 841701,
    "images": 32, "minimum_registered_images": 29, "surface_samples": 4096,
    "alignment": "One unweighted least-squares positive global Sim(3) fitted to all matched camera centers; no ICP, outlier removal or deformation",
    "normalization": "Ground-truth world-space bounding-box diagonal",
    "camera_center_rms_max": 0.03, "camera_rotation_median_degrees_max": 3.0,
    "camera_rotation_p95_degrees_max": 8.0,
    "visible_gt_to_reconstructed_triangle_median_max": 0.02,
    "visible_gt_to_reconstructed_triangle_p95_max": 0.05,
    "coverage": "4096 deterministic area-weighted GT surface samples visible in at least one fixture camera; one-sided distance, no claim about hidden surfaces or extra geometry",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def main(output):
    output.mkdir(parents=True, exist_ok=False)
    (output / "images").mkdir()
    # This file is written before any image or reconstruction exists.
    write_json(output / "criteria.json", CRITERIA)
    rng = np.random.default_rng(CRITERIA["seed"])
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=128, ring_count=64, radius=1)
    obj = bpy.context.object
    obj.name = "KnownAsymmetricSurface"
    mesh = obj.data
    points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", points)
    points = points.reshape(-1, 3).astype(np.float64)
    x, y, z = points.T.copy()
    points[:, 0] = x * (1 + 0.13 * z) + 0.10 * z * z
    points[:, 1] = 0.82 * y * (1 - 0.12 * x) + 0.06 * x * z
    points[:, 2] = 1.25 * z + 0.10 * x + 0.06 * y * y
    mesh.vertices.foreach_set("co", points.astype(np.float32).ravel())
    mesh.update()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    mesh.calc_loop_triangles()
    faces = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", faces)
    faces = faces.reshape(-1, 3)
    bounds = np.ptp(points, axis=0)
    diagonal = float(np.linalg.norm(bounds))

    # Unique, multiscale, high-contrast texture; no downloaded or learned content.
    height, width = 1024, 2048
    coarse = np.repeat(np.repeat(rng.random((32, 64, 3)), 32, axis=0), 32, axis=1)
    medium = np.repeat(np.repeat(rng.random((128, 256, 3)), 8, axis=0), 8, axis=1)
    texture = np.clip(0.06 + coarse * 0.69 + medium * 0.25, 0, 1)
    for axis in (0, 1):
        texture = (np.roll(texture, 1, axis) + 2 * texture + np.roll(texture, -1, axis)) / 4
    rgba = np.ones((height, width, 4), dtype=np.float32)
    rgba[:, :, :3] = texture
    image = bpy.data.images.new("FrozenKnownTexture", width=width, height=height, alpha=False)
    image.pixels.foreach_set(rgba.ravel())
    image.filepath_raw = str(output / "texture.png")
    image.file_format = "PNG"
    image.save()
    material = bpy.data.materials.new("UnlitCapturedColor")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    nodes.active = tex
    emission = nodes.new("ShaderNodeEmission")
    destination = nodes.new("ShaderNodeOutputMaterial")
    material.node_tree.links.new(tex.outputs["Color"], emission.inputs["Color"])
    material.node_tree.links.new(emission.outputs[0], destination.inputs["Surface"])
    obj.data.materials.append(material)

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.display.shading.light = "FLAT"
    scene.display.shading.color_type = "TEXTURE"
    scene.display.shading.show_shadows = False
    scene.display.shading.show_cavity = False
    scene.display.shading.show_specular_highlight = False
    scene.display.shading.background_type = "WORLD"
    scene.world.color = (0.025, 0.025, 0.025)
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    bpy.ops.object.camera_add()
    camera = bpy.context.object
    camera.data.type = "PERSP"
    camera.data.lens = 50
    camera.data.sensor_width = 36
    camera.data.sensor_fit = "HORIZONTAL"
    scene.camera = camera
    cameras = []
    for elevation in (15, 45):
        for index in range(16):
            angle = np.deg2rad(index * 22.5 + (11.25 if elevation == 45 else 0))
            elev = np.deg2rad(elevation)
            center = 5.6 * np.array([np.cos(elev) * np.cos(angle), np.cos(elev) * np.sin(angle), np.sin(elev)])
            camera.location = Vector(center)
            camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
            bpy.context.view_layer.update()
            rotation = np.diag([1., -1., -1.]) @ np.array(camera.matrix_world.to_3x3()).T
            name = f"view_{len(cameras) + 1:03d}.png"
            cameras.append({"name": name, "center": center.tolist(), "rotation_world_to_camera_cv": rotation.tolist(),
                            "fx": 1024 * 50 / 36, "fy": 1024 * 50 / 36, "cx": 512., "cy": 512., "width": 1024, "height": 1024})
    assert len(cameras) == 32
    write_json(output / "cameras.json", {"schema_version": 1, "coordinate_convention": "world Blender XYZ; cameras COLMAP right/down/forward", "cameras": cameras})

    triangles = points[faces]
    crosses = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    areas = np.linalg.norm(crosses, axis=1)
    selected = rng.choice(len(faces), 16000, p=areas / areas.sum())
    uv = rng.random((len(selected), 2))
    flip = uv.sum(axis=1) > 1
    uv[flip] = 1 - uv[flip]
    tris = triangles[selected]
    samples = tris[:, 0] + uv[:, :1] * (tris[:, 1] - tris[:, 0]) + uv[:, 1:] * (tris[:, 2] - tris[:, 0])
    normals = crosses[selected] / areas[selected, None]
    bvh = BVHTree.FromPolygons(points.tolist(), faces.tolist(), all_triangles=True)
    visible = np.zeros(len(samples), dtype=bool)
    for known in cameras:
        center = np.array(known["center"])
        toward = center - samples
        candidates = np.flatnonzero(~visible & (np.sum(toward * normals, axis=1) > 0))
        for index in candidates:
            direction = samples[index] - center
            distance = np.linalg.norm(direction)
            hit, _, _, _ = bvh.ray_cast(Vector(center), Vector(direction / distance), float(distance * 1.001))
            if hit is not None and np.linalg.norm(np.array(hit) - samples[index]) < diagonal * 1e-5:
                visible[index] = True
    samples = samples[visible][:CRITERIA["surface_samples"]]
    assert len(samples) == CRITERIA["surface_samples"]
    np.savez_compressed(output / "ground_truth.npz", vertices=points, faces=faces, visible_samples=samples, bbox_diagonal=diagonal)
    manifest = {"schema_version": 1, "fixture": CRITERIA["fixture"], "units": "synthetic arbitrary units",
                "criteria_sha256": sha(output / "criteria.json"), "cameras_sha256": sha(output / "cameras.json"),
                "ground_truth_sha256": sha(output / "ground_truth.npz"), "texture_sha256": sha(output / "texture.png"),
                "renderer": "Blender Workbench FLAT texture, Standard view, no denoiser", "blender": bpy.app.version_string,
                "generator_sha256": sha(Path(__file__)), "images": [], "state": "rendering"}
    write_json(output / "fixture.json", manifest)
    for known in cameras:
        camera.location = Vector(known["center"])
        camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(output / "images" / known["name"])
        bpy.ops.render.render(write_still=True)
        path = output / "images" / known["name"]
        manifest["images"].append({"name": path.name, "sha256": sha(path), "bytes": path.stat().st_size})
        write_json(output / "fixture.json", manifest)
    manifest["state"] = "complete"
    write_json(output / "fixture.json", manifest)


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve())
