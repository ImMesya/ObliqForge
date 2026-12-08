"""Verify and render a textured OpenMVS OBJ in background Blender."""

import json
import re
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local_file(base, name, root, suffixes):
    path = Path(name)
    require(not path.drive and not path.root and ".." not in path.parts, f"Unsafe reference: {name}")
    resolved = (base / path).resolve(strict=True)
    require(resolved.is_relative_to(root) and resolved.is_file(), f"External reference: {name}")
    require(resolved.suffix.lower() in suffixes, f"Unsupported file: {name}")
    return resolved


def read_mtl(path, root):
    materials = {}
    current = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        fields = line.split("#", 1)[0].strip().split(maxsplit=1)
        if not fields:
            continue
        require(len(fields) == 2, "Incomplete MTL statement")
        key, value = fields
        if key == "newmtl":
            require(value not in materials, f"Duplicate material: {value}")
            current = value
            materials[current] = None
        elif key == "map_Kd":
            require(current and materials[current] is None, "Unexpected diffuse texture statement")
            materials[current] = local_file(path.parent, value, root, {".png", ".jpg", ".jpeg"})
        else:
            require(key in {"Ka", "Kd", "Ks", "Tr", "d", "Ns", "illum"}, f"Unsupported MTL statement: {key}")
            require(current and np.isfinite([float(x) for x in value.split()]).all(), f"Invalid {key}")
            if key in {"d", "Tr"}:
                opacity = float(value) if key == "d" else 1 - float(value)
                require(abs(opacity - 1) <= 1e-6, f"Nonopaque photo material {current}: {key} {value}")
    return materials


# The OpenMVS writer emits triangles with absolute indices. Parse bounded runs in
# compiled regex/NumPy code, retaining only geometry used for topology checks.
NUMBER = rb"[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?|nan|inf)"
INDEX = rb"[1-9][0-9]{0,9}"
COMMAND = re.compile(rb"[^\s]+")
PREFIX = re.compile(rb"(?m)^(?:v|vt|vn|f)[ \t]+")


def record_run(key, field, count):
    return re.compile(b"(?:" + key + (rb"[ \t]+" + field) * count + rb"[ \t]*\n)+", re.I)


FLOAT_RUNS = {key: record_run(key, NUMBER, dim) for key, dim in ((b"v", 3), (b"vt", 2), (b"vn", 3))}
FACE_RUNS = {n: record_run(b"f", b"/".join([INDEX] * n), 3) for n in (2, 3)}


def obj_blocks(stream):
    while block := stream.read(1024 * 1024):
        if not block.endswith(b"\n"):
            tail = stream.readline(1024 * 1024)
            require(len(tail) < 1024 * 1024, "Oversized OBJ line")
            block += tail
        yield (block.rstrip(b"\r\n") + b"\n").replace(b"\r\n", b"\n")


def parse_obj(path):
    root = path.parent
    vertices, triangles = [], []
    counts = {b"v": 0, b"vt": 0, b"vn": 0}
    material_faces = {}
    materials = {}
    mtl_paths = []
    current_material = None
    with path.open("rb") as reader:
        for block in obj_blocks(reader):
            pos = 0
            while pos < len(block):
                head = COMMAND.match(block, pos)
                if not head:
                    pos += 1
                    continue
                key = head[0]
                end = block.index(b"\n", pos)
                if key in FLOAT_RUNS or key == b"f":
                    if key == b"f":
                        width = block.count(b"/", pos, end) // 3 + 1
                        require(width in FACE_RUNS, "Face lacks texture indices or is not triangular")
                        rule = FACE_RUNS[width]
                    else:
                        rule = FLOAT_RUNS[key]
                    match = rule.match(block, pos)
                    require(match, f"Invalid OpenMVS OBJ record: {block[pos:end][:100]!r}")
                    raw = match[0]
                    flat = PREFIX.sub(b"", raw).replace(b"/", b" ")
                    if key == b"f":
                        require(current_material in materials, "Face has no declared material")
                        require(materials[current_material] is not None, f"Missing map_Kd: {current_material}")
                        refs = np.fromstring(flat, dtype=np.int64, sep=" ").reshape(-1, 3, width)
                        limits = [counts[b"v"], counts[b"vt"], counts[b"vn"]][:width]
                        require(np.all(refs <= limits), "OBJ vertex, texture or normal index out of range")
                        triangles.append((refs[:, :, 0] - 1).astype(np.int32))
                        material_faces[current_material] = material_faces.get(current_material, 0) + len(refs)
                    else:
                        coords = np.fromstring(flat, dtype=np.float64, sep=" ")
                        require(np.isfinite(coords).all(), f"Non-finite {key.decode()} coordinates")
                        counts[key] += raw.count(b"\n")
                        if key == b"v":
                            vertices.append(coords.reshape(-1, 3))
                    pos = match.end()
                    continue
                value = block[head.end():end].strip().decode("utf-8")
                if key == b"mtllib":
                    mtl = local_file(root, value, root, {".mtl"})
                    definitions = read_mtl(mtl, root)
                    require(not materials.keys() & definitions.keys(), "Repeated MTL material definition")
                    materials.update(definitions)
                    mtl_paths.append(mtl.relative_to(root).as_posix())
                elif key == b"usemtl":
                    require(value in materials, f"Undefined material: {value}")
                    current_material = value
                else:
                    require(key.startswith(b"#") or key in {b"o", b"g", b"s"}, f"Unsupported OBJ directive: {key!r}")
                pos = end + 1
    require(vertices and triangles and counts[b"vt"] > 0, "Expected nonempty textured geometry")
    return (np.concatenate(vertices), np.concatenate(triangles), counts[b"vt"], mtl_paths,
            material_faces, {name: materials[name] for name in material_faces})


def component_labels(vertex_count, edges):
    # Hook roots in parallel, then compress paths. Isolated vertices keep their labels.
    labels = np.arange(vertex_count, dtype=np.int32)
    while len(edges):
        roots = labels[edges]
        roots = roots[roots[:, 0] != roots[:, 1]]
        if not len(roots):
            break
        hi = np.maximum(roots[:, 0], roots[:, 1])
        lo = np.minimum(roots[:, 0], roots[:, 1])
        np.minimum.at(labels, hi, lo)
        while not np.array_equal(labels, labels[labels]):
            labels = labels[labels]
        edges = roots
    return labels


def geometry_stats(xyz, tris):
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    extent = high - low
    require(np.isfinite(extent).all(), "Invalid 3D bounding box")
    area_limit = np.linalg.norm(extent) ** 2 * 1e-14
    degenerate = 0
    for start in range(0, len(tris), 100_000):
        corners = xyz[tris[start:start + 100_000]]
        cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        doubled_area = np.linalg.norm(cross, axis=1)
        require(np.isfinite(doubled_area).all(), "Invalid face area")
        degenerate += int(np.count_nonzero(doubled_area <= area_limit))
    edges = np.concatenate((tris[:, :2], tris[:, 1:], tris[:, ::2]), axis=0)
    edges.sort(axis=1)
    edges = edges[edges[:, 0] != edges[:, 1]]
    unique, counts = np.unique(edges, axis=0, return_counts=True)
    labels = component_labels(len(xyz), unique)
    used = np.unique(tris)
    boundary = unique[counts == 1]
    boundary_vertices, degree = np.unique(boundary, return_counts=True)
    boundary_labels = component_labels(len(xyz), boundary)
    groups = np.unique(boundary_labels[boundary_vertices])
    branched = np.unique(boundary_labels[boundary_vertices[degree != 2]])
    return {
        "vertices": len(xyz), "triangles": len(tris), "bounds_min": low.tolist(),
        "bounds_max": high.tolist(), "extents": extent.tolist(),
        "degenerate_faces": degenerate, "degenerate_max_doubled_area": float(area_limit),
        "components_via_shared_vertices": int(len(np.unique(labels[used]))),
        "unused_vertices": int(len(xyz) - len(used)), "boundary_edges": len(boundary),
        "boundary_closed_loops": int(len(groups) - len(branched)),
        "boundary_branched_components": int(len(branched)),
        "nonmanifold_edges_over_two_faces": int(np.count_nonzero(counts > 2)),
    }


def check_atlas_file(path):
    # Image codecs can display partial content from a truncated file.
    with path.open("rb") as file:
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            require(file.read(2) == b"\xff\xd8", f"Invalid JPEG header: {path.name}")
            file.seek(-2, 2)
            require(file.read(2) == b"\xff\xd9", f"Incomplete JPEG: {path.name}")
            return
        require(file.read(8) == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {path.name}")
        while True:
            chunk = file.read(8)
            require(len(chunk) == 8, f"Incomplete PNG: {path.name}")
            size = int.from_bytes(chunk[:4], "big")
            kind = chunk[4:]
            checksum = zlib.crc32(kind)
            remaining = size
            while remaining:
                data = file.read(min(remaining, 1024 * 1024))
                require(data, f"Incomplete PNG data: {path.name}")
                checksum = zlib.crc32(data, checksum)
                remaining -= len(data)
            encoded = file.read(4)
            require(len(encoded) == 4 and checksum == int.from_bytes(encoded, "big"), f"Invalid PNG checksum: {path.name}")
            if kind == b"IEND":
                require(size == 0, f"Invalid PNG trailer: {path.name}")
                return


def srgb_luma(rgb, is_float):
    # Blender's RNA exposes byte-backed PNG/JPEG pixels already normalized in file space.
    # Float-backed color images expose linear values. The dark-swatch test checks this distinction.
    rgb = np.maximum(rgb, 0)
    encoded = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1/2.4) - 0.055) if is_float else rgb
    return encoded @ [0.2126, 0.7152, 0.0722]


def color_metrics(values, weights=None):
    if weights is None:
        weights = np.ones(len(values))
    weights = weights / weights.sum()
    order = np.argsort(values)
    cumulative = np.cumsum(weights[order]) - weights[order] * 0.5
    low, median, high = np.interp([0.10,0.50,0.90], cumulative, values[order])
    return {"samples": len(values), "median_srgb_luma": float(median),
            "p10_srgb_luma": float(low), "p90_srgb_luma": float(high),
            "near_black_fraction_below_0.08": float(weights[values < 0.08].sum())}


def sample_used_texture(mesh, uv, assigned, index, image, rng):
    # Sample visible material assignments in proportion to triangle area. Atlas padding is excluded.
    areas = np.empty(len(mesh.polygons), dtype=np.float32)
    mesh.polygons.foreach_get("area", areas)
    faces = np.flatnonzero((assigned == index) & (areas > 0))
    require(len(faces), "Empty material surface")
    weights = areas[faces].astype(np.float64)
    chosen = rng.choice(faces, 4096, p=weights/weights.sum())
    starts = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    corners = uv.reshape(-1, 2)[starts[chosen, None] + np.arange(3)]
    a, b = rng.random((2, len(chosen)))
    a = np.sqrt(a)
    coords = corners[:, 0]*(1-a[:, None]) + corners[:, 1]*(a*(1-b))[:, None] + corners[:, 2]*(a*b)[:, None]
    width, height = image.size[:]
    # The qualification profile emits up to 4K. Limit diagnostic memory for other masters.
    sampled = image
    if width*height > 4096**2:
        ratio = 4096 / max(width,height)
        sampled = bpy.data.images.load(bpy.path.abspath(image.filepath), check_existing=False)
        sampled.scale(max(1,round(width*ratio)),max(1,round(height*ratio)))
    try:
        width,height = sampled.size[:]
        is_float = sampled.is_float
        rgba = np.empty(len(sampled.pixels), dtype=np.float32)
        sampled.pixels.foreach_get(rgba)
    finally:
        if sampled != image:
            bpy.data.images.remove(sampled)
    x, y = np.clip((coords * [width,height]).astype(np.int64), [0,0], [width-1,height-1]).T
    values = srgb_luma(rgba.reshape(height, width, -1)[y,x,:3], is_float)
    require(np.isfinite(values).all(), "Non-finite sampled texture color")
    return values, float(weights.sum())


def buddha_reference(folder):
    selected = [1, 12, 23, 34, 45, 56, 67]
    values = []
    for number in selected:
        file = folder / f"{number:05d}._c.png"
        image = bpy.data.images.load(str(file), check_existing=False)
        try:
            # The center third of each fixed photograph is occupied chiefly by the sculpture.
            image.scale(96, 72)
            pixels = np.empty(96*72*4, dtype=np.float32)
            image.pixels.foreach_get(pixels)
            values.append(srgb_luma(pixels.reshape(72,96,4)[24:48,32:64,:3].reshape(-1,3), image.is_float))
        finally:
            bpy.data.images.remove(image)
    return dict(files=selected, region="center third of each axis", **color_metrics(np.concatenate(values)))


def import_and_check(path, expected_faces, images):
    for atlas in set(images.values()):
        check_atlas_file(atlas)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    result = bpy.ops.wm.obj_import(filepath=str(path), use_split_objects=False, use_split_groups=False)
    require("FINISHED" in result, "Blender OBJ import failed")
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    require(meshes, "No Blender mesh objects")
    counts, atlases, material_opacity, colors = {}, {}, {}, []
    rng = np.random.default_rng(421)
    for obj in meshes:
        mesh = obj.data
        require(mesh.polygons and mesh.uv_layers.active, "Mesh has no polygons or active UV")
        coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        mesh.uv_layers.active.uv.foreach_get("vector", uv)
        require(np.isfinite(coords).all() and np.isfinite(uv).all(), "Invalid imported vertices or UV")
        assigned = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("material_index", assigned)
        for index, count in zip(*np.unique(assigned, return_counts=True)):
            require(0 <= index < len(mesh.materials), "Invalid imported material index")
            mat = mesh.materials[int(index)]
            require(mat and mat.name in images and mat.node_tree, "Unknown imported material")
            counts[mat.name] = counts.get(mat.name, 0) + int(count)
            atlas = images[mat.name]
            nodes = [n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and
                     Path(bpy.path.abspath(n.image.filepath)).resolve() == atlas]
            require(nodes, f"Diffuse atlas was not bound during reimport: {atlas.name}")
            output = next((n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
            require(output and output.inputs["Surface"].links, f"Missing surface on {mat.name}")
            shader = output.inputs["Surface"].links[0].from_node
            require(shader.type == "BSDF_PRINCIPLED", f"Unexpected imported shader on {mat.name}")
            alpha = shader.inputs["Alpha"]
            require(not alpha.is_linked and abs(alpha.default_value - 1) <= 1e-6, f"Nonopaque Blender shader on {mat.name}")
            base = shader.inputs["Base Color"]
            require(base.links and base.links[0].from_node == nodes[0], f"Atlas is not the base color on {mat.name}")
            material_opacity[mat.name] = float(alpha.default_value)
            mat.node_tree.nodes.active = nodes[0]
            image = nodes[0].image
            width, height = image.size[:]
            require(width > 0 and height > 0 and len(image.pixels) >= width * height, f"Cannot decode {atlas.name}")
            samples = [image.pixels[0], image.pixels[len(image.pixels) - 1]]
            require(image.has_data and np.isfinite(samples).all(), f"Unreadable atlas: {atlas.name}")
            atlases[atlas.relative_to(path.parent).as_posix()] = [width, height]
            colors.append(sample_used_texture(mesh, uv, assigned, index, image, rng))
    require(counts == expected_faces, f"Reimport changed face/material assignments: {counts}")
    pooled = np.concatenate([values for values,area in colors])
    weights = np.concatenate([np.full(len(values), area/len(values)) for values,area in colors])
    return meshes, atlases, material_opacity, color_metrics(pooled, weights)


def support_frame(meshes):
    # Work in imported world space. The fitted plane changes only the preview camera.
    rng = np.random.default_rng(281)
    centers, normals, weights, vertices = [], [], [], []
    for obj in meshes:
        mesh = obj.data
        mesh.calc_loop_triangles()
        xyz = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", xyz)
        matrix = np.asarray(obj.matrix_world)
        xyz = xyz.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
        vertices.append(xyz)
        tri = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tri)
        corners = xyz[tri.reshape(-1, 3)]
        cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        area = np.linalg.norm(cross, axis=1)
        valid = area > 0
        centers.append(corners[valid].mean(axis=1))
        normals.append(cross[valid] / area[valid, None])
        weights.append(area[valid])
    area = np.concatenate(weights)
    sample = rng.choice(len(area), 6000, p=area / area.sum())
    points = np.concatenate(centers)[sample]
    face_normals = np.concatenate(normals)[sample]
    diagonal = float(np.linalg.norm(np.ptp(points, axis=0)))
    band = max(diagonal * 0.0075, np.finfo(float).eps)
    candidates = []
    for index in rng.choice(len(points), 180, replace=False):
        axis = face_normals[index]
        height = (points - points[index]) @ axis
        near = np.abs(height) < band
        support = np.mean(near & (np.abs(face_normals @ axis) > 0.92))
        above, below = np.mean(height > band), np.mean(height < -band)
        if support >= 0.10 and min(above, below) < 0.07 and max(above, below) > 0.32:
            candidates.append((support, near, axis if above >= below else -axis))
    neutral = np.array([0., 0., 1.]), {"source": "neutral_blender_z", "support_plane_confirmed": False}
    world_vertices = np.concatenate(vertices)
    if not candidates:
        return *neutral, world_vertices
    support, near, expected = max(candidates, key=lambda candidate: candidate[0])
    if any(fraction > support*0.9 and axis @ expected < 0.90 for fraction,_,axis in candidates):
        return *neutral, world_vertices
    plane = points[near]
    values, axes = np.linalg.eigh(np.cov(plane.T))
    normal = axes[:, 0] * np.sign(axes[:, 0] @ expected)
    if values[1] <= diagonal ** 2 * 0.001:
        return *neutral, world_vertices
    return normal, {"source": "area_sampled_support_plane", "support_plane_confirmed": True,
                    "sample_support_fraction": float(support), "world_up": normal.tolist()}, world_vertices


def render_previews(root, meshes):
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    scene.display.render_aa = "8"
    shading = scene.display.shading
    shading.background_type = "WORLD"
    scene.world = bpy.data.worlds.new("Preview background")
    scene.world.color = (0.035, 0.040, 0.047)
    shading.show_cavity = False
    shading.single_color = (0.72, 0.72, 0.72)
    scene.view_settings.view_transform = "Standard"
    corners = np.array([list(obj.matrix_world @ Vector(p)) for obj in meshes for p in obj.bound_box])
    low, high = corners.min(axis=0), corners.max(axis=0)
    center = Vector((low + high) * 0.5)
    diagonal = float(np.linalg.norm(high - low))
    camera = bpy.data.objects.new("Preview camera", bpy.data.cameras.new("Preview camera"))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 1.1 * diagonal
    camera.data.clip_start = diagonal * 0.001
    camera.data.clip_end = diagonal * 6
    scene.camera = camera
    previews = []
    directory = root / "previews"
    directory.mkdir(exist_ok=True)
    up, orientation, vertices = support_frame(meshes)
    ref = np.array([0., -1., 0.]) if abs(up[1]) < 0.90 else np.array([1., 0., 0.])
    front = ref - up * np.dot(ref, up)
    front /= np.linalg.norm(front)
    right = np.cross(up, front)
    for i, (azimuth, elevation) in enumerate(((182, 12), (237, 18), (18, 17)), 1):
        yaw, pitch = np.deg2rad([azimuth, elevation])
        direction = (np.cos(yaw)*front + np.sin(yaw)*right)*np.cos(pitch) + up*np.sin(pitch)
        offset = Vector(direction) * (2.2 * diagonal)
        x = Vector(up).cross(offset).normalized()
        y = offset.normalized().cross(x).normalized()
        projected = vertices @ np.array([x, y]).T
        low, high = projected.min(axis=0), projected.max(axis=0)
        target = center + x*((low[0]+high[0])/2-x.dot(center)) + y*((low[1]+high[1])/2-y.dot(center))
        camera.data.ortho_scale = float(np.max(high-low)) * 1.12
        camera.location = target + offset
        camera.rotation_euler = Matrix([x, y, offset.normalized()]).transposed().to_euler()
        for mode, color in (("textured", "TEXTURE"), ("solid", "SINGLE")):
            shading.color_type = color
            shading.light = "FLAT" if mode == "textured" else "STUDIO"
            shading.show_shadows = mode == "solid"
            output = directory / f"{mode}-{i}.png"
            scene.render.filepath = str(output)
            bpy.ops.render.render(write_still=True)
            thumbnail = bpy.data.images.load(str(output), check_existing=False)
            thumbnail.scale(48, 48)
            pixels = np.empty(48 * 48 * 4, dtype=np.float32)
            thumbnail.pixels.foreach_get(pixels)
            bpy.data.images.remove(thumbnail)
            rgb = pixels.reshape(-1, 4)[:, :3]
            require(np.isfinite(rgb).all() and rgb.std(axis=0).max() > 0.005, f"Empty preview: {output.name}")
            previews.append({"path": output.relative_to(root).as_posix(), "view": i, "mode": mode,
                             "lighting": shading.light, "view_direction": direction.tolist()})
    return previews, orientation


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    require(len(args) in (1,3) and Path(args[0]).is_absolute(), "Expected an absolute master OBJ path")
    folder = None
    if len(args) == 3:
        require(args[1] == "--buddha-images" and Path(args[2]).is_absolute(), "Invalid Buddha fixture path")
        folder = Path(args[2])
    path = Path(args[0]).resolve()
    require(path.suffix.lower() == ".obj", "Expected an OBJ file")
    report = {"schema_version": 1, "status": "running", "stage": "raw_obj", "obj": path.name, "units": "unknown",
              "blender": bpy.app.version_string, "started_utc": datetime.now(timezone.utc).isoformat()}
    def save():
        temp = path.parent / "validation.json.tmp"
        temp.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        temp.replace(path.parent / "validation.json")

    save()
    try:
        xyz, tris, n_uv, mtls, counts, images = parse_obj(path)
        report.update(geometry=geometry_stats(xyz, tris), uv_coordinates=n_uv,
                      material_libraries=mtls, triangles_per_material=counts, stage="blender_reimport")
        require(all(value > 0 for value in report["geometry"]["extents"]), "Zero 3D extent")
        require(report["geometry"]["degenerate_faces"] < len(tris), "Every triangle is degenerate")
        save()
        del xyz, tris
        meshes, atlases, opacity, colors = import_and_check(path, counts, images)
        report.update(atlas_sizes=atlases, shader_opacity=opacity, occupied_uv_color=colors, stage="previews")
        save()
        previews, orientation = render_previews(path.parent, meshes)
        report.update(previews=previews, preview_orientation=orientation)
        if folder is not None:
            report["stage"] = "buddha_color_check"
            reference = buddha_reference(folder)
            floor = reference["median_srgb_luma"] * 0.55
            report["buddha_color_check"] = {"reference": reference, "min_median_srgb_luma": floor,
                                           "max_near_black_fraction": 0.25}
            require(colors["median_srgb_luma"] >= floor and colors["near_black_fraction_below_0.08"] <= 0.25,
                    "Buddha occupied UVs are too dark relative to its photographs")
        report.update(status="passed", stage="completed")
    except Exception as error:
        report.update(error=f"{type(error).__name__}: {error}", status="failed")
        raise
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
