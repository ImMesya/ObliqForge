"""Supplement thin UV faces using Cycles samples from the same triangles."""

import bpy
import numpy as np

from geometry import arrays, require


def values(image):
    pixels = np.empty(len(image.pixels), np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(-1, 4)


def destinations(uv, valid, size, radius):
    """Nearest auxiliary sample within the existing padding, never over a hit."""
    owner = np.full(size * size, np.inf, np.float64)
    base = np.floor(uv).astype(np.int32)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            x, y = base[:, 0] + dx, base[:, 1] + dy
            distance = (x + .5 - uv[:, 0]) ** 2 + (y + .5 - uv[:, 1]) ** 2
            keep = np.flatnonzero((x >= 0) & (x < size) & (y >= 0) & (y < size)
                                  & (distance <= radius ** 2))
            # Quantize distance to break ties by stable sample order.
            rank = np.rint(distance[keep] * 65536) * len(uv) + keep
            np.minimum.at(owner, y[keep] * size + x[keep], rank)
    targets = np.flatnonzero(np.isfinite(owner) & ~valid)
    return targets, owner[targets].astype(np.int64) % max(1, len(uv))


class SparseTransfer:
    """Use a temporary enlarged UV triangle for each missed center.

    Only empty color and AO texels receive samples. Neither the raw coverage
    mask nor the tangent-space normal map can be modified by this pass.
    """

    def __init__(self, low, path, size, padding):
        mask = bpy.data.images.load(str(path), check_existing=False)
        try:
            mask.colorspace_settings.name = "Non-Color"
            self.valid = values(mask)[:, 0] > .5
        finally:
            bpy.data.images.remove(mask)
        mesh = low.data
        loops = arrays(low)[2]
        self.original = np.empty(len(mesh.loops) * 2, np.float32)
        mesh.uv_layers.active.data.foreach_get("uv", self.original)
        triangle_uv = self.original.reshape(-1, 2)[loops] * size
        x, y = np.clip(triangle_uv.mean(axis=1).astype(int), 0, size - 1).T
        choices = np.flatnonzero(~self.valid[y * size + x])
        self.report = {"method": "same-face-cycles-v1", "missed_centers": len(choices),
                       "filled_centers": 0, "supplemental_texels": 0,
                       "original_mask_preserved": True}
        # Bound work for pathological inputs. A skipped pass cannot improve
        # reported coverage or change the outcome of a quality check.
        self.has_samples = 0 < len(choices) <= 16384 and padding >= 2
        if not self.has_samples:
            self.report["status"] = "skipped_limit" if len(choices) else "not_needed"
            return
        self.size = size
        self.radius = min(3, padding - 1)
        self.centers = (y * size + x)[choices]
        side = int(np.ceil(np.sqrt(len(choices))))
        self.width = side * 8
        row, col = np.divmod(np.arange(len(choices)), side)
        origin = np.stack((col, row), axis=1) * 8
        proxy = np.full_like(self.original.reshape(-1, 2), -1)
        proxy[loops[choices]] = (origin[:, None] + [[0, 0], [8, 0], [0, 8]]) / self.width
        self.proxy = proxy.ravel()
        # Strict interior centers only. Shared diagonal pixels are ambiguous.
        oy, ox = np.tril_indices(7)
        oy = 6 - oy
        self.samples = ((origin[:, 1:2] + oy) * self.width + origin[:, :1] + ox).ravel()
        weights = np.stack((7 - ox - oy, ox + .5, oy + .5), axis=1) / 8
        self.locations = (weights @ triangle_uv[choices]).reshape(-1, 2)

    def project(self, low, node, projection, mask):
        mesh = low.data
        target = node.image
        image = bpy.data.images.new("Same_face", width=self.width, height=self.width, alpha=True)
        try:
            image.colorspace_settings.name = "Non-Color" if mask else target.colorspace_settings.name
            node.image = image
            mesh.uv_layers.active.data.foreach_set("uv", self.proxy)
            mesh.update()
            baked = bpy.ops.object.bake(type="EMIT", use_selected_to_active=True,
                                        max_ray_distance=projection["ray_source_units"],
                                        cage_extrusion=projection["cage_source_units"],
                                        margin=0, use_clear=True, use_cage=False)
            require("FINISHED" in baked, "SPARSE_BAKE_FAILED")
            pixels = values(image)
        finally:
            mesh.uv_layers.active.data.foreach_set("uv", self.original)
            mesh.update()
            node.image = target
            bpy.data.images.remove(image)
        if mask:
            hits = pixels[self.samples, 0] > .5
            self.targets, indices = destinations(self.locations[hits], self.valid, self.size, self.radius)
            self.sources = self.samples[hits][indices]
            self.report.update(status="sampled", auxiliary_hits=int(hits.sum()),
                               filled_centers=int(np.isin(self.centers, self.targets).sum()),
                               supplemental_texels=len(self.targets))
        elif len(self.targets):
            data = values(target)
            data[self.targets] = pixels[self.sources]
            target.pixels.foreach_set(data.ravel())
            target.update()
