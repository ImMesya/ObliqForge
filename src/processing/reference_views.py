"""Reference-sheet modeling. Coordinates use Z up, -Y front and unit height."""

from collections import deque
from copy import copy
from pathlib import Path
import hashlib
import json
import math
import shutil
import sys
import zipfile

import numpy as np
import OpenImageIO as oiio

VIEWS = ("front", "back", "left", "right", "left_front", "right_front", "top", "bottom")
YAWS = {
    "front": 0,
    "right_front": 36,
    "right": 90,
    "back": 180,
    "left": -90,
    "left_front": -36,
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_image(path):
    handle = oiio.ImageInput.open(str(path))
    require(handle is not None, f"Cannot decode {path}")
    try:
        rgb = handle.read_image(format=oiio.UINT8)
        require(
            rgb is not None and rgb.ndim == 3 and rgb.shape[2] in (1, 2, 3, 4),
            f"Cannot decode a grayscale or RGB reference: {path}",
        )
        if rgb.shape[2] < 3:
            color = np.repeat(rgb[:, :, :1], 3, axis=2)
            return np.concatenate((color, rgb[:, :, 1:]), axis=2) if rgb.shape[2] == 2 else color
        return rgb
    finally:
        handle.close()


def save_image(path, data):
    image = oiio.ImageOutput.create(str(path))
    spec = oiio.ImageSpec(data.shape[1], data.shape[0], 3, oiio.UINT8)
    require(image.open(str(path), spec), f"Cannot open {path}")
    try:
        require(
            image.write_image(np.ascontiguousarray(data, dtype=np.uint8)),
            f"Cannot write {path}",
        )
    finally:
        image.close()


def largest_component(mask, require_isolated=True):
    # Scanline flood fill keeps isolated lettering and dust out of the outline.
    remaining = mask.copy()
    best = []
    largest = runner_up = 0
    for start_y in range(mask.shape[0]):
        while remaining[start_y].any():
            queue = deque([(start_y, int(np.argmax(remaining[start_y])))])
            spans, area = [], 0
            while queue:
                y, x = queue.pop()
                if not remaining[y, x]:
                    continue
                lo = hi = x
                while lo and remaining[y, lo - 1]:
                    lo -= 1
                while hi + 1 < mask.shape[1] and remaining[y, hi + 1]:
                    hi += 1
                remaining[y, lo : hi + 1] = False
                spans.append((y, lo, hi))
                area += hi - lo + 1
                for other in (y - 1, y + 1):
                    if 0 <= other < mask.shape[0]:
                        strip = remaining[other, lo : hi + 1]
                        starts = np.flatnonzero(strip & ~np.r_[False, strip[:-1]])
                        queue.extend((other, lo + int(k)) for k in starts)
            if area > largest:
                best, runner_up, largest = spans, largest, area
            else:
                runner_up = max(runner_up, area)
    if require_isolated:
        require(
            largest > mask.size * 0.045 and runner_up < largest * 0.18,
            "Expected one isolated object on a plain background",
        )
    result = np.zeros_like(mask)
    for y, lo, hi in best:
        result[y, lo : hi + 1] = True
    return result


def separate_ground_shadow(rgb, background, mask, noise):
    """Remove smooth floor shading connected to the image background below the object."""
    rows = np.flatnonzero(mask.any(axis=1))
    if len(rows) < 8:
        return mask
    # Only a gradually darkening copy of the local backdrop can be a shadow.
    # Coloured thin parts and pale surfaces with a visible rim retain their edges.
    delta = background - rgb
    shade = delta.mean(axis=2)
    chroma = np.ptp(delta, axis=2)
    plausible = (shade >= -2) & (shade <= 0.56 * background.mean(axis=2))
    plausible &= chroma <= max(9.0, noise * 1.8)
    lower_region = rows[0] + int(0.64 * (rows[-1] - rows[0]))
    plausible[:lower_region] = False
    # A light panel may be connected to a background-coloured hole. Strong
    # object evidence below it on the same column rules out a floor shadow.
    protected = mask & (
        (chroma > max(14.0, noise * 2.5)) | (shade > 0.56 * background.mean(axis=2))
    )
    plausible &= ~np.logical_or.accumulate(protected[::-1], axis=0)[::-1]
    cutoff = np.clip(3.0 + noise * 0.6, 4.0, 9.0)
    horizontal = np.max(np.abs(np.diff(rgb, axis=1)), axis=2) <= cutoff
    vertical = np.max(np.abs(np.diff(rgb, axis=0)), axis=2) <= cutoff
    reached = ~mask
    while True:
        expanded = reached.copy()
        expanded[:, 1:] |= reached[:, :-1] & horizontal
        expanded[:, :-1] |= reached[:, 1:] & horizontal
        expanded[1:] |= reached[:-1] & vertical
        expanded[:-1] |= reached[1:] & vertical
        expanded &= plausible | reached
        if np.array_equal(expanded, reached):
            break
        reached = expanded
    if np.count_nonzero(reached[lower_region] & mask[lower_region]) >= 3:
        return mask
    return mask & ~reached


def recover_interior_highlights(mask, contrast, noise):
    """Bridge short low-contrast runs with measurable colour inside a solid outline."""
    result = mask.copy()
    limit = max(2, round(min(mask.shape) * 0.012))
    supported = contrast > max(7.0, noise * 1.65)
    for axis in (0, 1):
        scan = mask if axis == 0 else mask.T
        valid = supported if axis == 0 else supported.T
        destination = result if axis == 0 else result.T
        for row, allowed, out in zip(scan, valid, destination):
            edges = np.flatnonzero(np.diff(np.r_[False, row, False])).reshape(-1, 2)
            for a, b in zip(edges[:-1, 1], edges[1:, 0]):
                if b - a <= limit and allowed[a:b].all():
                    out[a:b] = True
    return result


class View:
    def __init__(self, path, role, light_surface=False):
        self.role = role
        self.shadow_pixels = 0
        self.initial_outline = None
        raw = read_image(path)
        self.rgb = raw[:, :, :3]
        step = max(1, math.ceil(max(raw.shape[:2]) / 540))
        sample = raw[::step, ::step]
        rgb = sample[:, :, :3].astype(float)
        self.alpha = (
            raw[:, :, 3]
            if raw.shape[2] == 4 and np.mean(sample[:, :, 3] < 16) > 0.04
            else None
        )
        if self.alpha is not None:
            mask = sample[:, :, 3] >= 128
        else:
            rim = np.concatenate((rgb[:, :2], rgb[:, -2:]), axis=1)
            bg = np.median(rim, axis=1, keepdims=True)
            noise = np.percentile(np.abs(rim - bg).max(axis=2), 90)
            require(noise < 32, f"{role}: use an even background or a transparent PNG")
            # Directed partial sets often rely on a single light-painted face.
            # Resolve contrast above the measured background variation, keeping
            # the isolation and complete-frame checks on the resulting mask.
            difference = np.abs(rgb - bg).max(axis=2)
            mask = difference > max(24, noise * 2.8)
            if light_surface:
                light = largest_component(difference > max(12, noise*2.8), require_isolated=False)
                # A soft shadow or gradient that connects to the frame is
                # background ambiguity. Use the normal contrast floor there;
                # a clipped strong silhouette still fails the framing check.
                if not (light[0].any() or light[-1].any() or light[:,0].any() or light[:,-1].any()):
                    mask = difference > max(12, noise*2.8)
            if light_surface and role not in ("top", "bottom"):
                self.initial_outline = largest_component(mask)
                mask = recover_interior_highlights(mask, difference, noise)
                cleaned = separate_ground_shadow(rgb, bg, mask, noise)
                self.shadow_pixels = int(np.count_nonzero(mask & ~cleaned))
                mask = cleaned
            self.noise_floor = max(6.0, 2.8 * noise)
            # Interpolate the sampled rim to native rows for local thin-feature evidence.
            self.row_background = np.column_stack(
                [
                    np.interp(
                        np.arange(raw.shape[0]), np.arange(len(bg)) * step, bg[:, 0, c]
                    )
                    for c in range(3)
                ]
            )
        self.mask = largest_component(mask)
        yy, xx = np.where(self.mask)
        self.neutral = np.median(rgb[self.mask], axis=0)
        self.box = np.array([xx.min(), yy.min(), xx.max(), yy.max()])
        x0, y0, x1, y1 = self.box
        require(
            min(x1 - x0, y1 - y0) >= 8,
            f"{role}: the isolated object is too narrow; use a larger complete view",
        )
        require(
            x0 > 0
            and (y0 > 0 or role in ("left", "right"))
            and x1 + 1 < mask.shape[1]
            and y1 + 1 < mask.shape[0],
            f"{role}: the reference touches the frame; include the whole object",
        )
        self.clipped = y0 == 0
        self.missing = 0
        self.crop = self.mask[y0 : y1 + 1, x0 : x1 + 1]
        self.step = step
        self.aspect = (x1 - x0) / (y1 - y0)
        self.first = self.crop.argmax(axis=1) / (x1 - x0)
        self.last = 1 - self.crop[:, ::-1].argmax(axis=1) / (x1 - x0)

    def pixel(self, uv):
        pos = np.clip(uv, 0, 1)
        px = pos * (self.box[2:] - self.box[:2]) + self.box[:2]
        indices = np.rint(px).astype(int)
        valid = (
            self.mask[
                np.clip(indices[..., 1], 0, self.mask.shape[0] - 1), indices[..., 0]
            ]
            & (indices[..., 1] >= 0)
            & np.all((uv >= 0) & (uv <= 1), axis=-1)
        )
        # Extend the silhouette by its nearest row endpoint to avoid background bleed.
        row = np.clip(indices[..., 1] - self.box[1], 0, len(self.first) - 1)
        xc = np.clip(
            pos[..., 0],
            self.first[row] + 0.003,
            np.maximum(self.first[row] + 0.003, self.last[row] - 0.003),
        )
        px[..., 0] = self.box[0] + xc * (self.box[2] - self.box[0])
        px = np.clip(px * self.step, 0, np.array(self.rgb.shape[1::-1]) - 1.001)
        ip = px.astype(int)
        frac = px - ip
        x, y = ip[..., 0], ip[..., 1]
        a, b = frac[..., 0:1], frac[..., 1:2]
        color = ((1 - a) * self.rgb[y, x] + a * self.rgb[y, x + 1]) * (1 - b) + (
            (1 - a) * self.rgb[y + 1, x] + a * self.rgb[y + 1, x + 1]
        ) * b
        return color, valid

    def matte_evidence(self, uv):
        """Sample native foreground evidence relative to the background noise in the rim."""
        xy = uv * (self.box[2:] - self.box[:2]) * self.step + self.box[:2] * self.step
        valid = np.all((xy >= 0) & (xy <= np.array(self.rgb.shape[1::-1]) - 1), axis=-1)
        px = np.clip(xy, 0, np.array(self.rgb.shape[1::-1]) - 1.001)
        ij = px.astype(int)
        x, y = ij[..., 0], ij[..., 1]
        dx, dy = px[..., 0:1] - x[..., None], px[..., 1:2] - y[..., None]
        if self.alpha is not None:
            pixels = self.alpha[..., None]
        else:
            pixels = self.rgb
        upper = (1 - dx) * pixels[y, x] + dx * pixels[y, x + 1]
        lower = (1 - dx) * pixels[y + 1, x] + dx * pixels[y + 1, x + 1]
        value = (1 - dy) * upper + dy * lower
        if self.alpha is not None:
            return np.where(valid, value[..., 0], 0), 127.5
        bg = (1 - dy) * self.row_background[y] + dy * self.row_background[y + 1]
        return np.where(valid, np.max(np.abs(value - bg), axis=-1), 0), self.noise_floor


def appendage_pigment(rgb, direction):
    chroma = rgb - rgb.mean(axis=-1, keepdims=True)
    return (chroma @ direction > 12) & ((unit(chroma) @ direction) > 0.88)


def appendage_plan(vertices, view, yaw, length, beam, direction, side_mask):
    # Register the longitudinal extent of each visible blade from below. The stern
    # elevation observes its height and omits this component of blade pitch.
    n = len(side_mask)
    cross, longitudinal = np.meshgrid(
        np.linspace(0, 1, n), np.linspace(0, 1, n), indexing="ij"
    )
    points = np.stack(
        ((0.5 - cross) * beam, (longitudinal - 0.5) * length, np.zeros_like(cross)),
        axis=-1,
    )
    camera = Projection(points[[0, 0, -1, -1], [0, -1, 0, -1]], axes("bottom", yaw, 0))
    uv, _ = camera.project(points)
    rgb, fg = view.pixel(uv)
    side = np.where(side_mask)[1] / (n - 1)
    loc = (abs(longitudinal - np.median(side)) < 1.55 * np.ptp(side)) & (
        abs(cross - 0.5) < 1.35 * np.ptp(vertices[:, 0]) / beam
    )
    mask = fg & loc & appendage_pigment(rgb, direction)
    mask = largest_component(~dilate(~dilate(mask)), False)
    low, high, valid = column_limits(mask.T)
    valid &= high - low > 2 / (n - 1)
    known = np.flatnonzero(valid)
    if len(known) < 8:
        return None
    xmin, xmax = (0.5 - known[[-1, 0]] / (n - 1)) * beam
    vmin, vmax = vertices.min(0), vertices.max(0)
    if not 0.55 < (xmax - xmin) / (vmax[0] - vmin[0]) < 1.9:
        return None
    x = (vertices[:, 0] - vmin[0]) / (vmax[0] - vmin[0])
    y = (vertices[:, 1] - vmin[1]) / (vmax[1] - vmin[1])
    cross_sample = (known[-1] - x * (known[-1] - known[0])) / (n - 1)
    # Evaluate a small station table once, then interpolate over vertices.
    grid = np.linspace(known[0], known[-1], 41) / (n - 1)
    left = np.interp(cross_sample, grid, loft_sample(low, valid, grid))
    right = np.interp(cross_sample, grid, loft_sample(high, valid, grid))
    vertices[:, 0] = (vertices[:, 0] + xmin + x * (xmax - xmin)) / 2
    vertices[:, 1] = (vertices[:, 1] + (left + y * (right - left) - 0.5) * length) / 2
    return [uv[mask].min(0).tolist(), uv[mask].max(0).tolist()]


def aft_meshes(
    views,
    length,
    beam,
    station,
    shell_bottom,
    bottom,
    side_flip,
    plan_yaw=None,
    binding=None,
):
    """Trace exposed appendages below the fitted keel from agreeing side and end views."""
    n = 257
    u, down = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    keel = np.interp(u, station, shell_bottom)
    exposed = (
        (u > 0.55)
        & (down > keel + 0.006)
        & (down <= np.interp(u, station, bottom) + 0.012)
    )
    if exposed.sum() < 32:
        return []
    colors, silhouettes = [], []
    for role in ("left", "right"):
        uv = np.stack((1 - u if side_flip[role] else u, down), axis=-1)
        rgb, valid = views[role].pixel(uv)
        colors.append(rgb)
        silhouettes.append(valid)
    side = np.mean(colors, axis=0)
    exposed &= silhouettes[0] & silhouettes[1]
    color, valid = views["back"].pixel(np.stack((u, down), axis=-1))
    # A narrow opaque fin at the end view can hide the centre of a colored part.
    # Its width and its side footprint must be observed independently.
    fin = largest_component(
        exposed & (side.mean(2) < 120) & (np.ptp(side, axis=2) < 22), False
    )
    obj_y, obj_x = np.where(fin)
    if len(obj_x) < 22 or np.ptp(obj_x) >= n * 0.18:
        return []
    rows = np.linspace(np.quantile(obj_y, 0.55), np.quantile(obj_y, 0.94), 10).astype(
        int
    )
    back_dark = valid & (color.mean(2) < 105) & (np.ptp(color, axis=2) < 32)
    spans = []
    for row in rows:
        for lo, hi in run_indices(back_dark[row], 2):
            if lo <= n // 2 + 1 and hi >= n // 2 - 1 and hi - lo < 0.10 * n:
                spans.append((lo, hi - 1))
    if len(spans) < 4:
        return []
    x0, x1 = np.median(spans, axis=0) / (n - 1)
    # The fin meets the shell; only extend its measured longitudinal core across the masked seam.
    core = np.where(fin.sum(0) > 0.60 * fin.sum(0).max())[0]
    if len(core) > 1:
        bridge = (u >= core[0] / (n - 1)) & (u <= core[-1] / (n - 1))
        fin |= (
            bridge
            & (down >= keel - 0.005)
            & (down < np.median(obj_y) / (n - 1))
            & silhouettes[0]
            & silhouettes[1]
        )
    masks = [("Centerline fin", fin, (u >= x0) & (u <= x1))]
    # Use the chromatic direction of the exposed side pixels, independent of paint hue.
    chroma = side - side.mean(2, keepdims=True)
    chromatic = (
        exposed
        & (np.ptp(side, axis=2) > 24)
        & (u < np.median(obj_x) / (n - 1))
        & (u > obj_x.min() / (n - 1) - 0.20)
    )
    if chromatic.sum() >= 16:
        direction = unit(np.median(chroma[chromatic], axis=0))

        def matching(rgb):
            return appendage_pigment(rgb, direction)

        lateral = largest_component(chromatic & matching(side), False)
        yy, xx = np.where(lateral)
        if len(xx) > 12 and np.ptp(xx) < 0.13 * n and np.ptp(yy) > 0.025 * n:
            mid = np.median(yy) / (n - 1)
            radius = (np.ptp(yy) + 3) / (n - 1)
            # The upper part can overlap the shell in profile. Grow only from the
            # detected material, within one local feature span and on both sides.
            side_region = (np.abs(down - mid) < 1.6 * radius) & (
                np.abs(u - np.median(xx) / (n - 1)) < (np.ptp(xx) + 1) / (n - 1)
            )
            joined = largest_component(
                matching(side) & side_region & silhouettes[0] & silhouettes[1], False
            )
            if np.sum(joined & lateral) >= 0.8 * lateral.sum():
                lateral = ~dilate(~dilate(joined))
            end = (
                matching(color)
                & valid
                & (np.abs(down - mid) < 1.7 * radius)
                & (abs(u - 0.5) < min(0.24, 1.5 * radius / beam))
            )
            # Fill only the measured occluder's stripe when both edges continue in that row.
            for row in end:
                left = np.flatnonzero(row[: int(x0 * (n - 1)) + 1])
                right = np.flatnonzero(row[int(x1 * (n - 1)) :]) + int(x1 * (n - 1))
                if (
                    len(left)
                    and len(right)
                    and right[0] - left[-1] < (x1 - x0) * (n - 1) + 5
                ):
                    row[left[-1] : right[0] + 1] = True
            ry, rx = np.where(end)
            if len(rx) > 20 and np.ptp(rx) * beam > np.ptp(xx) * length:
                end = largest_component(~dilate(~dilate(end)), False)
                # Independent elevations place the same feature at slightly different
                # heights. Register its two measured endpoints before intersecting masks.
                sy = np.flatnonzero(lateral.any(axis=1))
                by = np.flatnonzero(end.any(axis=1))
                if len(by) > 4 and 0.55 < np.ptp(sy) / np.ptp(by) < 1.8:
                    rows = np.rint(np.interp(sy, sy[[0, -1]], by[[0, -1]])).astype(int)
                    registered = np.zeros_like(end)
                    registered[sy] = end[rows]
                    end_uv = np.column_stack(np.where(end)[::-1]) / (n - 1)
                    rear_box = [end_uv.min(0).tolist(), end_uv.max(0).tolist()]
                    masks.append(("Transverse appendage", lateral, registered))
    meshes = []
    for label, lateral, end in masks:
        yy, xx = np.where(lateral)
        ey, ex = np.where(end)
        if not len(ex) or not len(xx):
            continue
        # Only allocate the local intersection, including its exterior boundary cells.
        ix = np.arange(max(0, ex.min() - 2), min(n, ex.max() + 3))
        iy = np.arange(max(0, xx.min() - 2), min(n, xx.max() + 3))
        iz = np.arange(
            max(0, max(yy.min(), ey.min()) - 2), min(n, min(yy.max(), ey.max()) + 3)
        )
        if len(iz) < 4:
            continue
        support = (
            end[iz[:, None], ix].T[:, None, :] & lateral[iz[:, None], iy].T[None, :, :]
        )
        if support.sum() < 18:
            continue
        # X is reversed in back view and Z increases upward.
        field = np.pad(np.where(support[::-1, :, ::-1], 1, -1), 1, constant_values=-1)
        spacing = np.array([beam, length, 1]) / (n - 1)
        origin = (
            np.array(
                [
                    (0.5 - ix[-1] / (n - 1)) * beam,
                    (iy[0] / (n - 1) - 0.5) * length,
                    1 - iz[-1] / (n - 1),
                ]
            )
            - spacing
        )
        vertices, faces = isosurface(field, origin, spacing)
        if label == "Transverse appendage" and binding is not None:
            captures = {"back": [180, rear_box]}
            for role in ("left", "right"):
                cols = 1 - xx / (n - 1) if side_flip[role] else xx / (n - 1)
                bounds = [
                    [float(cols.min()), float(yy.min() / (n - 1))],
                    [float(cols.max()), float(yy.max() / (n - 1))],
                ]
                captures[role] = [-90 if side_flip[role] else 90, bounds]
            if plan_yaw is not None:
                plan_box = appendage_plan(
                    vertices,
                    views["bottom"],
                    plan_yaw,
                    length,
                    beam,
                    direction,
                    lateral,
                )
                if plan_box is not None:
                    captures["bottom"] = [plan_yaw, plan_box]
            binding.update(pigment=direction.tolist(), captures=captures)
        meshes.append((label, vertices, faces))
    return meshes


def register_cropped_sides(views):
    # Align the first common strong horizontal color transition to intact views; abstain on ambiguous crops.
    def color_transition(v):
        pixels = v.rgb[:: v.step, :: v.step][
            v.box[1] : v.box[3] + 1, v.box[0] : v.box[2] + 1
        ].astype(float)
        values = []
        for colors, mask in zip(pixels, v.crop):
            colors = colors[mask]
            values.append(np.median(colors, axis=0) if len(colors) > 2 else [0, 0, 0])
        colors = np.array(values)
        chroma = colors - colors.mean(axis=1, keepdims=True)
        h = len(colors)
        d = max(2, round(0.018 * h))
        idx = np.arange(max(d, int(0.055 * h)), min(h - d, int(0.40 * h)))
        if not len(idx):
            return 0.0, 0.0
        energy = np.linalg.norm(chroma[idx + d] - chroma[idx - d], axis=1)
        best = energy.argmax()
        return idx[best] / (h - 1), energy[best]

    for view in views.values():
        if not view.clipped:
            continue
        intact = [
            color_transition(views[r])
            for r in ("front", "back", "left_front", "right_front")
        ]
        landmarks = [y for y, strength in intact if strength > 9]
        y, strength = color_transition(view)
        require(
            len(landmarks) >= 3 and strength > 9 and np.std(landmarks) < 0.09,
            f"{view.role}: cropped top cannot be registered; choose a complete side view",
        )
        delta = (np.median(landmarks) - y) / (1 - y)
        require(
            0.015 < delta < 0.30,
            f"{view.role}: could not bound the missing top; choose a complete side view",
        )
        rows = int(round(view.crop.shape[0] * delta / (1 - delta)))
        view.missing = rows
        view.crop = np.pad(view.crop, ((rows, 0), (0, 0)), mode="edge")
        view.box[1] -= rows
        view.aspect = (view.crop.shape[1] - 1) / (view.crop.shape[0] - 1)
        view.first = np.pad(view.first, (rows, 0), mode="edge")
        view.last = np.pad(view.last, (rows, 0), mode="edge")


def observed_rows(view, size):
    return np.arange(size)[:, None] / (size - 1) >= view.missing / max(
        1, view.crop.shape[0] - 1
    )


def profile(view, z, reverse):
    rows = np.linspace(1, 0, len(view.first))[::-1]
    curve = (
        np.stack([np.interp(z, rows, v[::-1]) for v in (view.first, view.last)], axis=1)
        - 0.5
    )
    if reverse:
        curve = -curve[:, ::-1]
    return curve * view.aspect


def axes(role, yaw, pitch):
    if role in ("top", "bottom"):
        sign = 1 if role == "top" else -1
        angle = math.radians(yaw)
        c, t = round(math.cos(angle), 12), round(math.sin(angle), 12)
        return np.array([[c, t, 0], [sign * t, -sign * c, 0], [0, 0, sign]], float)
    yaw, pitch = np.deg2rad([yaw, pitch])
    r = np.array([np.cos(yaw), np.sin(yaw), 0])
    d = np.array(
        [np.sin(yaw) * np.cos(pitch), -np.cos(yaw) * np.cos(pitch), np.sin(pitch)]
    )
    return np.array([r, -np.cross(d, r), d])


class Projection:
    def __init__(self, points, matrix):
        self.matrix = matrix
        p = points @ matrix.T
        self.lo = p[:, :2].min(axis=0)
        self.span = np.ptp(p[:, :2], axis=0)

    def project(self, p):
        p = p @ self.matrix.T
        return (p[..., :2] - self.lo) / self.span, p[..., 2]


def grid_mask(view, size):
    rows = np.rint(np.linspace(0, view.crop.shape[0] - 1, size)).astype(int)
    cols = np.rint(np.linspace(0, view.crop.shape[1] - 1, size)).astype(int)
    return view.crop[rows[:, None], cols]


def dilate(mask):
    pad = np.pad(mask, 1)
    h, w = mask.shape
    return np.maximum.reduce(
        [pad[i : i + h, j : j + w] for i in range(3) for j in range(3)]
    )


def silhouette_distance(mask):
    # Truncated distances in normalized reference pixels, including interior openings.
    plus, minus = mask.copy(), ~mask
    field = mask.astype(np.float32) - 0.5
    for _ in range(18):
        plus = dilate(plus)
        minus = dilate(minus)
        field += (~minus).astype(np.float32) - (~plus).astype(np.float32)
    return field


def silhouette_samples(points, image, pr):
    uv, _ = pr.project(points)
    v = uv * (image.shape[0] - 1)
    clipped = np.clip(v, 0, image.shape[0] - 1.001)
    ij = clipped.astype(np.int32)
    t = clipped - ij
    x, y = ij[..., 0], ij[..., 1]
    s, t = t[..., 0], t[..., 1]
    value = (1 - t) * ((1 - s) * image[y, x] + s * image[y, x + 1]) + t * (
        (1 - s) * image[y + 1, x] + s * image[y + 1, x + 1]
    )
    outside = np.max(np.abs(v - clipped), axis=-1)
    return np.where(outside > 0.01, np.minimum(value, 0.25 - outside), value)


def partial_patch_mean(image, radius):
    padded = np.pad(image, radius, mode="edge")
    sums = np.pad(padded, ((1, 0), (1, 0))).cumsum(0, dtype=float).cumsum(1)
    side = 2 * radius + 1
    return (
        sums[side:, side:]
        - sums[:-side, side:]
        - sums[side:, :-side]
        + sums[:-side, :-side]
    ) / side**2


def partial_image_features(view):
    """Upright, multiscale gradient descriptors at well-separated foreground corners."""
    height, width = view.crop.shape
    scale = 380 / max(height, width)
    width, height = max(40, round(width * scale)), max(40, round(height * scale))
    uv = np.stack(np.meshgrid(np.linspace(0, 1, width), np.linspace(0, 1, height)), -1)
    rgb, foreground = view.pixel(uv)
    gy, gx = np.gradient(partial_patch_mean(rgb.mean(2), 1))
    xx, xy, yy = [partial_patch_mean(value, 2) for value in (gx * gx, gx * gy, gy * gy)]
    corners = xx * yy - xy * xy - 0.055 * (xx + yy) ** 2
    corners[~foreground] = -1
    corners[:9] = corners[-9:] = corners[:, :9] = corners[:, -9:] = -1
    y, x = np.where(corners > max(1, corners.max() * 0.00008))
    blocked = np.zeros_like(foreground)
    positions = []
    for index in np.argsort(corners[y, x])[::-1]:
        cy, cx = y[index], x[index]
        if not blocked[cy, cx]:
            positions.append((cx, cy))
            blocked[cy - 4 : cy + 5, cx - 4 : cx + 5] = True
            if len(positions) >= 550:
                break
    if not positions:
        return np.empty((0, 2)), []

    points = np.asarray(positions)
    angle = np.arctan2(gy, gx) % (2 * np.pi) * (4 / np.pi)
    magnitude = np.hypot(gx, gy)
    dy, dx = np.mgrid[-8:8, -8:8]
    cells = (4 * ((dy + 8) // 4) + (dx + 8) // 4) * 8
    offsets = np.arange(len(points))[:, None, None] * 128 + cells
    window = np.exp(-(dx * dx + dy * dy) / 120)
    descriptors = []
    for radius in (0.85, 1.35):
        ix = (
            np.rint(points[:, 0, None, None] + radius * dx)
            .astype(int)
            .clip(0, width - 1)
        )
        iy = (
            np.rint(points[:, 1, None, None] + radius * dy)
            .astype(int)
            .clip(0, height - 1)
        )
        phase = angle[iy, ix]
        bin_id = phase.astype(int)
        fraction = phase - bin_id
        weights = magnitude[iy, ix] * window
        hist = np.bincount(
            (offsets + bin_id % 8).ravel(),
            (weights * (1 - fraction)).ravel(),
            minlength=len(points) * 128,
        )
        hist += np.bincount(
            (offsets + (bin_id + 1) % 8).ravel(),
            (weights * fraction).ravel(),
            minlength=len(points) * 128,
        )
        hist = hist.reshape(-1, 128)
        descriptors.append(
            np.sqrt(hist / np.maximum(hist.sum(1, keepdims=True), 1e-8)).astype(
                np.float32
            )
        )
    return points / [width - 1, height - 1], descriptors


def partial_patch_matches(view_a, view_b, features_a, features_b):
    points_a, desc_a = features_a
    points_b, desc_b = features_b
    if min(len(points_a), len(points_b)) < 16:
        return None
    similarity = np.maximum.reduce([a @ b.T for a in desc_a for b in desc_b])
    order = np.argsort(similarity, axis=1)[:, -2:]
    first, second = order[:, -1], order[:, -2]
    ids = np.arange(len(points_a))
    valid = (ids == np.argmax(similarity, axis=0)[first]) & (
        (1 - similarity[ids, first]) < 0.85 * (1 - similarity[ids, second])
    )
    a, b = points_a[valid], points_b[first[valid]]
    if len(a) < 16:
        return None
    # Two orthographic cameras impose an affine epipolar constraint. Detect
    # it before trying any named direction, including a reversed oblique.
    design = np.column_stack(
        (
            a[:, 0] * view_a.aspect,
            a[:, 1],
            b[:, 0] * view_b.aspect,
            b[:, 1],
            np.ones(len(a)),
        )
    )
    rng = np.random.default_rng(3169)
    samples = np.array([rng.choice(len(a), 4, replace=False) for _ in range(200)])
    normals = np.linalg.svd(design[samples], full_matrices=True)[2][:, -1]
    lengths = np.minimum(
        np.linalg.norm(normals[:, :2], axis=1), np.linalg.norm(normals[:, 2:4], axis=1)
    )
    errors = abs(normals @ design.T) / np.maximum(lengths[:, None], 1e-8)
    best = np.maximum(0, 1 - (errors / 0.018) ** 2).sum(1).argmax()
    initial = errors[best] < 0.018
    if initial.sum() < 16:
        return None
    normal = np.linalg.svd(design[initial], full_matrices=False)[2][-1]
    inlier = abs(design @ normal) < 0.018 * min(
        np.linalg.norm(normal[:2]), np.linalg.norm(normal[2:4])
    )
    if inlier.sum() < 16 or any(
        np.min(np.ptp(p[inlier], axis=0)) < 0.18 for p in (a, b)
    ):
        return None
    return a[inlier], b[inlier]


def partial_pixel_ids(uv, size):
    xy = np.rint(uv * (size - 1)).astype(np.int32)
    inside = np.all((xy >= 0) & (xy < size), axis=-1)
    return np.where(inside, xy[..., 1] * size + xy[..., 0], size * size)


def partial_track_errors(camera_a, camera_b, uv_a, uv_b, depth_a, depth_b):
    """Symmetric entry-surface reprojection distances, in units of image height."""
    good = np.isfinite(depth_a) & np.isfinite(depth_b)
    plane_a, plane_b = (
        camera_a.lo + uv_a * camera_a.span,
        camera_b.lo + uv_b * camera_b.span,
    )
    surface_a = (
        plane_a @ camera_a.matrix[:2]
        + np.where(good, depth_a, 0)[:, None] * camera_a.matrix[2]
    )
    surface_b = (
        plane_b @ camera_b.matrix[:2]
        + np.where(good, depth_b, 0)[:, None] * camera_b.matrix[2]
    )
    err_ab = (
        np.linalg.norm(surface_a @ camera_b.matrix[:2].T - plane_b, axis=1)
        / camera_b.span[1]
    )
    err_ba = (
        np.linalg.norm(surface_b @ camera_a.matrix[:2].T - plane_a, axis=1)
        / camera_a.span[1]
    )
    return np.where(good, np.maximum(err_ab, err_ba), np.inf)


def fit_partial_cameras(views):
    """Fit the named poses jointly by reprojecting the intersection of their silhouettes."""
    width = float(np.median([views[r].aspect for r in ("front", "back")]))
    side_depth = [views[r].aspect for r in ("left", "right") if r in views]
    oblique = np.mean([views[r].aspect for r in ("left_front", "right_front")])
    depth = np.median(side_depth) if side_depth else (1.12 * oblique - .82 * width) / .57
    if not side_depth:
        for role in ("top", "bottom"):
            if role in views:
                # A plan fixes the depth-to-width ratio up to a 90 degree turn.
                options = (width / views[role].aspect, width * views[role].aspect)
                depth = min(options,key=lambda value: abs(value-depth))
                break
    bounds = np.array([width, np.clip(depth, .13 * width, max(5 * width, 2)), 1.0])
    line = np.linspace(-.5, .5, 39)
    points = np.stack(np.meshgrid(line, line, line + .5, indexing="ij"), axis=-1).reshape(-1, 3) * bounds
    corners = np.array([[x * bounds[0], y * bounds[1], z] for x in (-.5,.5) for y in (-.5,.5) for z in (0,1)])
    size = 32
    masks = {r: grid_mask(v, size) for r,v in views.items()}
    angles = {r: (YAWS.get(r, 0), 52 if r == "high_angle" else 12 if r.endswith("_front") else 0) for r in views}
    cameras = {r: Projection(corners, axes(r,*angles[r])) for r in views}

    def pixels(camera, cloud):
        xy = np.rint(camera.project(cloud)[0] * (size-1)).astype(np.int32)
        inside = np.all((xy >= 0) & (xy < size), axis=1)
        return np.where(inside, xy[:,1]*size+xy[:,0], size*size)

    targets = {r: np.r_[mask.ravel(),False] for r,mask in masks.items()}
    maps = {r: pixels(cam,points) for r,cam in cameras.items()}
    support = {r: targets[r][indices] for r,indices in maps.items()}
    # Leave each camera out while testing its pose. Its own starting silhouette
    # must not censor the evidence used to correct it.
    for sweep in range(2):
        for role in views:
            other = np.logical_and.reduce([mask for r,mask in support.items() if r != role])
            if not other.any():
                continue
            cloud = points[other]
            other_maps = {r: ids[other] for r,ids in maps.items() if r != role}
            current = angles[role]
            yaw, pitch = current
            if role in ("top","bottom"):
                candidates = [(a, 0) for a in (0,90,180,-90)]
            elif role.endswith("_front"):
                sign = np.sign(YAWS[role])
                candidates = [(sign*a,p) for a in (22,38,55,70) for p in (0,12,25)]
            elif role=="high_angle":
                candidates = [(a,p) for a in (0,30,-30,180) for p in (40,58,75)]
            else:
                candidates = [(YAWS[role],p) for p in (0,5,11,19)]
            if sweep:
                candidates += [(yaw+d,pitch+h) for d in (-5,0,5) for h in (-3,0,3) if role not in ("top","bottom")]
            best = None
            for direction in dict.fromkeys([current,*candidates]):
                matrix = axes(role,*direction)
                tight = Projection(cloud,matrix)
                box = Projection(corners,matrix)
                for mix in (0.0,.5,1.0):
                    camera = Projection(corners,matrix)
                    camera.lo = box.lo*(1-mix)+tight.lo*mix
                    camera.span = np.maximum(box.span*(1-mix)+tight.span*mix,1e-4)
                    ids = pixels(camera,cloud)
                    accepted = targets[role][ids]
                    if not accepted.any():
                        continue
                    def coverage(indices, r):
                        sampled = np.bincount(indices[accepted],minlength=size*size+1)[:size*size]>0
                        return intersection_over_union(sampled,masks[r].ravel())
                    scores = [coverage(ids,role),*(coverage(other_ids,r) for r,other_ids in other_maps.items())]
                    aspect_error = abs(np.log(camera.span[0]/camera.span[1]/views[role].aspect))
                    score = .6*np.mean(scores)+.4*min(scores)-.025*aspect_error
                    if best is None or score > best[0]:
                        best = score,camera,direction
            if best:
                _,cameras[role],direction = best
                angles[role] = tuple(map(float,direction))
                maps[role] = pixels(cameras[role],points)
                support[role] = targets[role][maps[role]]
    return bounds,cameras,angles


def partial_pose_search(views, baseline, tracks, anchors):
    bounds, previous_cameras, previous_angles = baseline
    cameras, angles = previous_cameras.copy(), previous_angles.copy()
    line = np.linspace(-0.5, 0.5, 39)
    grid = (
        np.stack(np.meshgrid(line, line, line + 0.5, indexing="ij"), -1).reshape(-1, 3)
        * bounds
    )
    corners = (
        np.array([[x, y, z] for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (0, 1)])
        * bounds
    )
    size = 32
    masks = {k: np.r_[grid_mask(v, size).ravel(), False] for k, v in views.items()}
    pixels = {
        k: partial_pixel_ids(cam.project(grid)[0], size) for k, cam in cameras.items()
    }
    support = {k: masks[k][ids] for k, ids in pixels.items()}

    for sweep in range(2):
        for role in sorted(views, key=lambda k: 0 if k.endswith("_front") else 1):
            other = np.logical_and.reduce(
                [hit for k, hit in support.items() if k != role]
            )
            if not other.any():
                continue
            cloud = grid[other]
            other_ids = {k: ids[other] for k, ids in pixels.items() if k != role}
            links = []
            for (a, b), (u, v) in tracks.items():
                if role in (a, b):
                    peer, own_uv, peer_uv = (b, u, v) if role == a else (a, v, u)
                    links.append(
                        (
                            peer,
                            own_uv,
                            peer_uv,
                            partial_pixel_ids(own_uv, size),
                            partial_pixel_ids(peer_uv, size),
                        )
                    )
            current = angles[role]
            if role in ("top", "bottom"):
                candidates = [(angle, 0) for angle in (0, 90, -90, 180)]
            elif role == "high_angle":
                candidates = [
                    (yaw, pitch) for yaw in (0, 30, -30, 180) for pitch in (40, 55, 75)
                ]
            elif role.endswith("_front"):
                yaw_center = 180 if anchors[role] == "back" else 0
                candidates = [
                    (yaw_center + yaw, pitch)
                    for yaw in (-65, -48, -34, -20, -10, 10, 20, 34, 48, 65)
                    for pitch in (3, 12, 22)
                ]
            else:
                candidates = [(YAWS[role], pitch) for pitch in (0, 5, 10, 16)]
            if sweep and role not in ("top", "bottom"):
                candidates += [
                    (current[0] + dy, current[1] + dp)
                    for dy in (-6, 0, 6)
                    for dp in (-3, 0, 3)
                ]

            def score(camera):
                ids = partial_pixel_ids(camera.project(cloud)[0], size)
                hit = masks[role][ids]
                if not hit.any():
                    return -np.inf
                ids_per_view = {role: ids, **other_ids}
                ious = []
                for key, projection in ids_per_view.items():
                    visible = (
                        np.bincount(projection[hit], minlength=size * size + 1)[:-1] > 0
                    )
                    ious.append(intersection_over_union(visible, masks[key][:-1]))
                shape = 0.5 * (np.mean(ious) + min(ious))
                stretch = abs(
                    np.log(camera.span[0] / camera.span[1] / views[role].aspect)
                )
                if not links:
                    return shape - 0.06 * stretch
                scene = cloud[hit]
                depth = {}
                for key in (role, *(link[0] for link in links)):
                    cam = camera if key == role else cameras[key]
                    depth[key] = np.full(size * size + 1, -np.inf)
                    np.maximum.at(
                        depth[key], ids_per_view[key][hit], scene @ cam.matrix[2]
                    )
                strengths, matches = [], []
                for peer, uv, peer_uv, own_index, peer_index in links:
                    # Both ray entries must see the same recorded feature.
                    # Opposite-facing cameras cannot explain a common surface.
                    if camera.matrix[2] @ cameras[peer].matrix[2] < -0.15:
                        matches.append(0.0)
                    else:
                        errors = partial_track_errors(
                            camera,
                            cameras[peer],
                            uv,
                            peer_uv,
                            depth[role][own_index],
                            depth[peer][peer_index],
                        )
                        matches.append(np.maximum(0, 1 - errors / 0.17).mean())
                    strengths.append(min(1, len(uv) / 45))
                return (
                    shape
                    + 0.35 * np.average(matches, weights=strengths)
                    - 0.06 * stretch
                )

            winner, best_camera, best_angle = (
                score(cameras[role]),
                cameras[role],
                current,
            )
            for direction in dict.fromkeys([current, *candidates]):
                matrix = axes(role, *direction)
                tight, box = Projection(cloud, matrix), Projection(corners, matrix)
                for mix in (0.0, 0.65, 1.0):
                    center = (1 - mix) * (box.lo + 0.5 * box.span) + mix * (
                        tight.lo + 0.5 * tight.span
                    )
                    raw = np.maximum((1 - mix) * box.span + mix * tight.span, 1e-4)
                    ratio = views[role].aspect
                    for span in (
                        raw,
                        np.array([ratio, 1]) * np.sqrt(raw[0] * raw[1] / ratio),
                    ):
                        cam = object.__new__(Projection)
                        cam.matrix, cam.span, cam.lo = matrix, span, center - span / 2
                        merit = score(cam)
                        if merit > winner:
                            winner, best_camera, best_angle = merit, cam, direction
            cameras[role], angles[role] = best_camera, tuple(map(float, best_angle))
            pixels[role] = partial_pixel_ids(best_camera.project(grid)[0], size)
            support[role] = masks[role][pixels[role]]
    return bounds, cameras, angles


def partial_pose_step(baseline, target, fraction):
    """Damp a joint solve in camera coordinates while preserving its image anchor."""
    if fraction == 1:
        return target
    bounds, old_cameras, old_angles = baseline
    _, new_cameras, new_angles = target
    center = np.array([0.0, 0.0, 0.5])
    cameras, angles = {}, {}
    for key, new in new_cameras.items():
        old = old_cameras[key]
        previous = np.asarray(old_angles[key])
        change = (np.asarray(new_angles[key]) - previous + 180) % 360 - 180
        angles[key] = tuple((previous + fraction * change).tolist())
        cam = object.__new__(Projection)
        cam.matrix = axes(key, *angles[key])
        cam.span = np.exp(
            (1 - fraction) * np.log(old.span) + fraction * np.log(new.span)
        )
        uv = (1 - fraction) * old.project(center)[0] + fraction * new.project(center)[0]
        cam.lo = cam.matrix[:2] @ center - uv * cam.span
        cameras[key] = cam
    return bounds, cameras, angles


def partial_depth_candidate(setup, factor):
    """Change physical depth and transport the cameras without introducing image shear."""
    bounds, cameras, angles = setup
    new_bounds = bounds.copy()
    new_bounds[1] *= factor
    center = np.array([0.0, 0.0, 0.5])
    fitted, directions = {}, {}
    for role, cam in cameras.items():
        yaw, pitch = np.deg2rad(angles[role])
        horizontal = np.hypot(np.cos(yaw), np.sin(yaw) / factor)
        depth_pitch = np.sin(pitch) / (factor * horizontal)
        new_yaw = np.arctan2(np.sin(yaw) / factor, np.cos(yaw))
        new_pitch = np.arctan2(depth_pitch, np.cos(pitch))
        directions[role] = tuple(np.rad2deg([new_yaw, new_pitch]).tolist())
        trial = object.__new__(Projection)
        trial.matrix = axes(role, *directions[role])
        trial.span = cam.span / [horizontal, np.hypot(depth_pitch, np.cos(pitch))]
        trial.lo = trial.matrix[:2] @ center - cam.project(center)[0] * trial.span
        fitted[role] = trial
    return new_bounds, fitted, directions


def partial_fit_evidence(views, setup, tracks, distances, held_out=False):
    """Render an independent denser signed-distance hull at all measured camera poses."""
    bounds, cameras, _ = setup
    size = 68
    line = np.linspace(-0.5, 0.5, 81)
    planes = np.stack(np.meshgrid(line, line + 0.5, indexing="ij"), -1).reshape(-1, 2)
    samples = []
    for x in np.array_split(line, 12):
        slab = np.empty((len(x), len(planes), 3))
        slab[:, :, 0] = x[:, None]
        slab[:, :, 1:] = planes
        slab = slab.reshape(-1, 3) * bounds
        support = np.stack(
            [silhouette_samples(slab, distances[k], cam) for k, cam in cameras.items()]
        )
        worst, second = np.partition(support, 1, axis=0)[:2]
        samples.append(slab[(worst + 2.2 > 0) & (0.42 * worst + 0.58 * second > 0)])
    hull = np.concatenate(samples)
    depth, ious = {}, {}
    for k, camera in cameras.items():
        uv, z = camera.project(hull)
        depth[k] = np.full(size * size + 1, -np.inf)
        np.maximum.at(depth[k], partial_pixel_ids(uv, size), z)
        ious[k] = intersection_over_union(
            np.isfinite(depth[k][:-1]), grid_mask(views[k], size).ravel()
        )

    distances_by_link = []
    for (a, b), pair in tracks.items():
        if pair is None:
            continue
        ua, ub = pair
        error = partial_track_errors(
            cameras[a],
            cameras[b],
            ua,
            ub,
            depth[a][partial_pixel_ids(ua, size)],
            depth[b][partial_pixel_ids(ub, size)],
        )
        distances_by_link.append(np.minimum(error, 0.35))
    errors = np.concatenate(distances_by_link) if distances_by_link else []
    # Independently project unlabelled RGB pixels from one actual view into
    # another, with a foreground and visibility check in both images.
    rgba_errors, coverages = [], []
    uv = np.stack(
        np.meshgrid(np.linspace(0, 1, size), np.linspace(0, 1, size)), -1
    ).reshape(-1, 2)
    row, col = np.indices((size, size))
    color_subset = ((row + 2 * col) % 3 == 0).ravel() == held_out
    for role in sorted(set(k for link in tracks for k in link)):
        cam = cameras[role]
        rgb, fg = views[role].pixel(uv)
        valid = fg & np.isfinite(depth[role][:-1]) & color_subset
        xy = uv[valid]
        points = (cam.lo + xy * cam.span) @ cam.matrix[:2] + depth[role][:-1][
            valid, None
        ] * cam.matrix[2]
        weight, color = np.zeros(len(points)), np.zeros((len(points), 3))
        for link in tracks:
            if role not in link:
                continue
            peer = link[1] if role == link[0] else link[0]
            other = cameras[peer]
            alignment = cam.matrix[2] @ other.matrix[2]
            if alignment <= 0.15:
                continue
            projected, z = other.project(points)
            texel, foreground = views[peer].pixel(projected)
            entry = depth[peer][partial_pixel_ids(projected, size)]
            visible = foreground & np.isfinite(entry) & ((entry - z) < 0.06)
            weight += visible * alignment**2
            color += texel * (visible * alignment**2)[:, None]
        take = weight > 0.05
        coverages.append(take.sum() / max(len(take), 1))
        rgba_errors.extend(
            np.abs(rgb[valid][take] - color[take] / weight[take, None]).mean(1)
        )
    return {
        "silhouette_iou": ious,
        "median_track_error_height": float(np.median(errors)) if len(errors) else None,
        "p80_track_error_height": float(np.quantile(errors, 0.8))
        if len(errors)
        else None,
        "mean_rgb_error": float(np.mean(rgba_errors)) if rgba_errors else 255.0,
        "mean_visible_fraction": float(np.mean(coverages)),
        "mean_camera_stretch": float(
            np.mean(
                [
                    abs(np.log(cam.span[0] / cam.span[1] / views[k].aspect))
                    for k, cam in cameras.items()
                ]
            )
        ),
    }


def partial_reprojection_samples(views, size=128):
    """Sample source colour evidence independent of the coarse pose-fit score."""
    gy, gx = np.indices((size, size)) / (size - 1)
    uv = np.stack([gx, gy], axis=-1)
    samples = {}
    distances = {}
    for role, view in views.items():
        fg = grid_mask(view, size)
        xy = (view.box[:2] + uv * (view.box[2:] - view.box[:2])) * view.step
        ix, iy = np.rint(xy).astype(int).transpose(2, 0, 1)
        ix = np.clip(ix, 0, view.rgb.shape[1] - 1)
        iy = np.clip(iy, 0, view.rgb.shape[0] - 1)
        if view.alpha is not None:
            reliable = fg.copy()
            background = ~fg
        else:
            rgb = view.rgb[iy, ix].astype(float)
            bg = view.row_background[iy]
            delta = bg - rgb
            reliable = fg & (
                (delta.mean(axis=2) > 0.55 * bg.mean(axis=2))
                | (np.ptp(delta, axis=2) > 20)
            )
            background = (np.abs(delta).max(axis=2) < max(8.0, view.noise_floor)) & ~fg
        # Give slender supports their own observation group, so recovering a
        # large face cannot compensate for losing a handle across that view.
        local = partial_patch_mean(fg.astype(float), 4)
        strata = [
            reliable & (gy < 0.35),
            reliable & (gy >= 0.35) & (gy < 0.72),
            reliable & (gy >= 0.72),
            reliable & (local < 0.54),
            background & (local > 0.12),
        ]
        rows = []
        for region in strata:
            indices = np.flatnonzero(region)
            if len(indices) < 15:
                rows.append(None)
                continue
            pos = indices[
                np.linspace(0, len(indices) - 1, min(256, len(indices))).astype(int)
            ]
            rows.append(uv.reshape(-1, 2)[pos])
        samples[role] = rows
        distances[role] = silhouette_distance(grid_mask(view, 180))
    return samples, distances


def partial_shape_retention(setup, samples, distances):
    """Measure if rays through reliable photographed pixels meet the carved solid."""
    bounds, cameras, _ = setup
    low = np.array([-bounds[0] * 0.5, -bounds[1] * 0.5, 0.0])
    high = low + bounds
    out = {}
    for role, cam in cameras.items():
        groups = samples[role]
        if not any(s is not None for s in groups):
            continue
        uv = np.vstack([s for s in groups if s is not None])
        xy = (cam.lo + uv * cam.span) @ cam.matrix[:2]
        ray = cam.matrix[2]
        low_z = np.full(len(uv), -1.0e8)
        high_z = -low_z
        admissible = np.ones(len(uv), bool)
        for axis in range(3):
            if abs(ray[axis]) < 1.0e-8:
                admissible &= (xy[:, axis] >= low[axis]) & (xy[:, axis] <= high[axis])
            else:
                ta = (low[axis] - xy[:, axis]) / ray[axis]
                tb = (high[axis] - xy[:, axis]) / ray[axis]
                low_z = np.maximum(low_z, np.minimum(ta, tb))
                high_z = np.minimum(high_z, np.maximum(ta, tb))
        admissible &= high_z >= low_z
        depths = low_z[:, None] + (high_z - low_z)[:, None] * np.linspace(0, 1, 65)
        points = xy[:, None, :] + depths[:, :, None] * ray
        support = np.stack(
            [
                silhouette_samples(points, distances[k], other)
                for k, other in cameras.items()
            ]
        )
        first, second = np.partition(support, 1, axis=0)[:2]
        hit = ((first + 2.2 > 0) & (0.42 * first + 0.58 * second > 0)).any(
            axis=1
        ) & admissible
        scores = []
        off = 0
        for group in groups:
            if group is None:
                scores.append(None)
                continue
            scores.append(float(hit[off : off + len(group)].mean()))
            off += len(group)
        out[role] = scores
    return out


def partial_protect_silhouettes(views, baseline, candidate, evidence):
    """Damp pose updates which lose thin photo evidence outside matched keypoints."""
    samples, distances = partial_reprojection_samples(views)
    if sum(groups[3] is not None for groups in samples.values()) < 2:
        return candidate

    def evaluate(setup):
        per_role = partial_shape_retention(setup, samples, distances)
        values = []
        for group in range(5):
            scores = [row[group] for row in per_role.values() if row[group] is not None]
            if not scores:
                return None
            # A lower quartile accounts for disagreement between captures.
            # Reporting a mean alone can hide loss on the back or far side.
            avg = np.mean(scores)
            values.append(
                float(
                    0.7 * avg
                    + 0.3
                    * (
                        np.quantile(scores, 0.25)
                        if group != 4
                        else np.quantile(scores, 0.75)
                    )
                )
            )
        return np.array(values)

    first = evaluate(baseline)
    proposed = evaluate(candidate)
    if first is None or proposed is None:
        return candidate
    # Each stratum samples at most 256 image locations. Avoid reacting to
    # small differences or to a single isolated feature in one photograph.
    dropped = first - proposed
    measurements = dict(
        metrics=[
            "upper_recall",
            "middle_recall",
            "lower_recall",
            "narrow_recall",
            "nearby_clear_background_filled",
        ],
        seed=first.tolist(),
        proposed=proposed.tolist(),
        retained_fraction=1.0,
    )
    evidence["photographic_retention"] = measurements
    if dropped[3] < 0.045 and max(dropped[:3]) < 0.055:
        return candidate
    weights = np.array([0.23, 0.13, 0.19, 0.45, -0.46])
    selected_score = float(proposed @ weights)
    best = candidate
    for factor in (0.65, 0.35, 0.0):
        trial = (
            baseline if factor == 0 else partial_pose_step(baseline, candidate, factor)
        )
        # Partial camera fits may change the physical depth. A damped pose
        # needs the corresponding interpolated lattice bounds.
        if factor:
            low = np.asarray(baseline[0])
            high = np.asarray(candidate[0])
            trial = (
                np.exp((1 - factor) * np.log(low) + factor * np.log(high)),
                *trial[1:],
            )
        row = first if factor == 0 else evaluate(trial)
        if row is None or row[4] > proposed[4] + 0.04:
            continue
        if np.min(row[:3] - proposed[:3]) < -0.04:
            continue
        score = float(row @ weights)
        if score > selected_score + 0.012:
            best = trial
            selected_score = score
            measurements.update(retained_fraction=factor, retained=row.tolist())
    return best


def partial_directional_seed(views, baseline, evidence):
    """Check the initial descent's order sensitivity on incomplete sets with a side view."""
    if not {"left", "right"}.intersection(views):
        return baseline
    samples, distances = partial_reprojection_samples(views)

    def coverage(setup):
        values = partial_shape_retention(setup, samples, distances)
        groups = [
            [row[i] for row in values.values() if row[i] is not None] for i in range(5)
        ]
        if any(len(group) < 2 for group in groups):
            return None
        return np.array([np.mean(group) for group in groups])

    initial = coverage(baseline)
    # All three thresholds are fractions of observed source pixels. A
    # well-supported side/elevation fit does not need a second descent.
    if initial is None or initial[3] >= 0.70 or min(initial[:3]) >= 0.86:
        return baseline
    order = (
        "front",
        "left_front",
        "right_front",
        "back",
        "left",
        "right",
        "top",
        "bottom",
        "high_angle",
    )
    canonical_order = tuple(views)
    alternate_order = tuple(k for k in order if k in views)
    if canonical_order == alternate_order:
        return baseline
    alternate = fit_partial_cameras({k: views[k] for k in alternate_order})
    compare = coverage(alternate)
    if compare is None:
        return baseline
    delta = compare - initial
    info = {
        "selection": "baseline",
        "alternate_order": list(alternate_order),
        "baseline_ray_support": initial.tolist(),
        "alternate_ray_support": compare.tolist(),
        "ray_metrics": [
            "upper",
            "middle",
            "lower",
            "narrow",
            "nearby_clear_background_filled",
        ],
    }
    evidence["directional_seed_check"] = info
    if (
        delta[3] < 0.045
        or max(delta[:3]) < 0.045
        or min(delta[:3]) < -0.025
        or delta[4] > 0.03
    ):
        return baseline
    pairs = {
        ("front", "left_front"): None,
        ("front", "right_front"): None,
        ("left_front", "right_front"): None,
    }

    def appearance(setup):
        obs = partial_fit_evidence(views, setup, pairs, distances, held_out=True)
        return {
            "rgb": obs["mean_rgb_error"],
            "worst_iou": min(obs["silhouette_iou"].values()),
            "visible": obs["mean_visible_fraction"],
        }

    old = appearance(baseline)
    new = appearance(alternate)
    info["baseline_cross_view"] = old
    info["alternate_cross_view"] = new
    if (
        new["rgb"] > old["rgb"] + 1
        or new["worst_iou"] < old["worst_iou"] - 0.012
        or new["visible"] < old["visible"] - 0.025
    ):
        return baseline
    info["selection"] = "paired_obliques_first"
    return alternate


def refine_partial_cameras(views, baseline, evidence):
    roles = ("front", "back", "left_front", "right_front")
    features = {k: partial_image_features(views[k]) for k in roles}
    matches = {}
    for oblique in roles[2:]:
        for anchor in roles[:2]:
            pair = partial_patch_matches(
                views[anchor], views[oblique], features[anchor], features[oblique]
            )
            if pair is not None:
                matches[anchor, oblique] = pair
    # Opposite faces of a symmetric object can match. Prefer the named
    # hemisphere unless the rear face supplies distinctly stronger support.
    anchors, tracks = {}, {}
    for oblique in roles[2:]:
        front = matches.get(("front", oblique))
        back = matches.get(("back", oblique))
        anchor = (
            "back"
            if back is not None
            and len(back[0]) > 1.35 * (len(front[0]) if front else 0)
            else "front"
        )
        anchors[oblique] = anchor
        if (anchor, oblique) in matches:
            tracks[anchor, oblique] = matches[anchor, oblique]
    evidence.update(
        method="held_out_patch_and_visible_color_v1",
        selected="silhouette_baseline",
        anchors=anchors,
        matched_keypoints={a + "_" + b: len(v[0]) for (a, b), v in matches.items()},
    )
    if len(tracks) < 2:
        evidence["reason"] = (
            "Insufficient independent front or rear matches to both oblique views"
        )
        return baseline
    a, b = roles[2:]
    if anchors[a] == anchors[b]:
        pair = partial_patch_matches(views[a], views[b], features[a], features[b])
        if pair is not None:
            tracks[a, b] = pair
    train, held = {}, {}
    for link, (a, b) in tracks.items():
        # Split deterministic mutual matches before pose fitting. No held-out
        # coordinates are consulted by the discrete pose or depth search.
        mask = np.arange(len(a)) % 3 != 0
        train[link], held[link] = (a[mask], b[mask]), (a[~mask], b[~mask])
    distances = {
        k: silhouette_distance(grid_mask(view, 180)) for k, view in views.items()
    }
    target = partial_pose_search(views, baseline, train, anchors)
    # Repeated features on one broad face can pull the whole fit away from
    # smaller parts. Backtrack the update and check its error tail on training
    # tracks before evaluating the selected solution on untouched evidence.
    trained_baseline = partial_fit_evidence(views, baseline, train, distances)
    measured_depth = {"left", "right", "top", "bottom"}.intersection(views)
    factors = (1.0,) if measured_depth else (1.0, 0.78, 1.28)
    best = None
    for fraction in (1.0, 2 / 3, 1 / 3):
        step = partial_pose_step(baseline, target, fraction)
        for factor in factors:
            trial = step if factor == 1 else partial_depth_candidate(step, factor)
            observations = partial_fit_evidence(views, trial, train, distances)
            tail = observations["p80_track_error_height"]
            if tail > trained_baseline["p80_track_error_height"] + 0.035:
                continue
            loss = (
                observations["median_track_error_height"]
                + 0.3 * tail
                + observations["mean_rgb_error"] / 700
                + 0.14 * observations["mean_camera_stretch"]
                + 0.016 * abs(np.log(factor))
            )
            if best is None or loss < best[0]:
                best = loss, trial, fraction, factor
    if best is None:
        evidence["reason"] = "No bounded update preserved the training error tail"
        return baseline
    _, candidate, fraction, depth_scale = best
    candidate = partial_protect_silhouettes(views, baseline, candidate, evidence)
    before = partial_fit_evidence(views, baseline, held, distances, held_out=True)
    after = partial_fit_evidence(views, candidate, held, distances, held_out=True)
    evidence.update(
        held_out_points=sum(len(v[0]) for v in held.values()),
        baseline=before,
        candidate=after,
        candidate_depth_multiplier=depth_scale,
        candidate_pose_step=fraction,
        candidate_angles=candidate[2],
    )
    old, new = before["median_track_error_height"], after["median_track_error_height"]
    color_gain = before["mean_rgb_error"] - after["mean_rgb_error"]
    shape = min(after["silhouette_iou"].values())
    visibility_ok = (
        after["mean_visible_fraction"] >= before["mean_visible_fraction"] - 0.06
    )
    shape_ok = shape >= max(0.62, min(before["silhouette_iou"].values()) - 0.085)
    geometry_ok = (
        new < old - 0.004
        and after["p80_track_error_height"] <= before["p80_track_error_height"] + 0.035
    )
    if (
        shape_ok
        and visibility_ok
        and geometry_ok
        and color_gain >= max(1.0, 0.035 * before["mean_rgb_error"])
    ):
        evidence["selected"] = "photo_registered"
        return candidate
    evidence["reason"] = (
        "Candidate lacked independent improvement with adequate silhouette and visible-surface coverage"
    )
    return baseline


def partial_pose_seed(views, evidence):
    """Consider both initial and cleaned framing, then measure on the same cleaned photographs."""
    clean = fit_partial_cameras(views)
    if any(v.clipped for v in views.values()) or not any(
        v.shadow_pixels for v in views.values()
    ):
        return clean
    original = {}
    for r, v in views.items():
        if v.initial_outline is None:
            original[r] = v
            continue
        old = copy(v)
        y, x = np.where(v.initial_outline)
        old.box = np.array([x.min(), y.min(), x.max(), y.max()])
        old.crop = v.initial_outline[y.min() : y.max() + 1, x.min() : x.max() + 1]
        old.aspect = (x.max() - x.min()) / (y.max() - y.min())
        original[r] = old
    bounds, cameras, angles = fit_partial_cameras(original)
    for r, cam in cameras.items():
        old = original[r].box
        new = views[r].box
        extent = old[2:] - old[:2]
        cam.lo = cam.lo + cam.span * (new[:2] - old[:2]) / extent
        cam.span = cam.span * (new[2:] - new[:2]) / extent
    alternate = (bounds, cameras, angles)
    links = {
        ("front", "left_front"): None,
        ("front", "right_front"): None,
        ("left_front", "right_front"): None,
    }
    distances = {r: silhouette_distance(grid_mask(v, 180)) for r, v in views.items()}

    def evaluate(solution):
        stats = partial_fit_evidence(views, solution, links, distances, held_out=True)
        fits = list(stats["silhouette_iou"].values())
        return (
            0.55 * np.mean(fits)
            + 0.45 * min(fits)
            - stats["mean_rgb_error"] / 410
            + 0.04 * stats["mean_visible_fraction"]
        )

    a, b = evaluate(clean), evaluate(alternate)
    evidence.update(
        clean_score=float(a),
        initial_frame_score=float(b),
        selected="initial_frame" if b > a + 0.003 else "clean_frame",
    )
    return alternate if b > a + 0.003 else clean


def horizontal_capture(view, size):
    gy, gx = np.indices((size, size)) / (size - 1)
    coords = np.stack([gx, gy], axis=-1)
    rgb, _ = view.pixel(coords)
    return grid_mask(view, size), rgb


def horizontal_median(values, width):
    windows = np.lib.stride_tricks.sliding_window_view(
        np.pad(values, width // 2, mode="edge"), width
    )
    return np.median(windows, axis=1)


def horizontal_elevation(mask, rgb):
    n = len(mask)
    intensity = rgb.mean(axis=2)
    # The upper lip of a supporting bed appears as a long straight change in
    # intensity in both broadside photographs, below the horizontal spindle.
    gradient = np.abs(intensity[4:] - intensity[:-4])
    energy = np.quantile(gradient[:, n // 8 : -n // 8], 0.35, axis=1)
    footprint = mask[:, n // 8 : -n // 8].mean(axis=1)
    rows = np.arange(round(0.60 * n), round(0.87 * n))
    possibles = rows[(footprint[rows] > 0.84) & (energy[rows - 2] > 4.0)]
    if not len(possibles):
        return None
    # Locate the near rim within the lower broad face. The narrower, distant
    # rim is displaced upwards whenever the broadside view looks down.
    prominent = possibles[
        energy[possibles - 2] >= max(6.0, 0.49 * np.max(energy[possibles - 2]))
    ]
    if not len(prominent):
        return None
    bed = int(prominent[np.argmax(energy[prominent - 2])])
    roof = np.argmax(mask, axis=0)
    floor = np.full(n, np.nan)
    body_roof = roof.astype(float).copy()
    boss = np.zeros(n, bool)
    for x in range(n):
        top = roof[x]
        if not mask[top, x] or top > bed - 8:
            continue
        gaps = run_indices(~mask[top + 3 : bed, x], 3)
        if gaps and gaps[0][0] > 2:
            floor[x] = top + 3 + gaps[0][0]
        # A raised cap can be distinguished from the housing by comparing
        # its top rows to the rows below it. Keep it as its own planar part.
        low = min(bed - 2, int((top + bed) * 0.5) + 3)
        first = np.median(rgb[top + 1 : top + 4, x], axis=0)
        core = np.median(rgb[low - 3 : low + 2, x], axis=0)
        if first.mean() > core.mean() + 44 and first.mean() > 145:
            similar = np.linalg.norm(rgb[top:low, x] - first, axis=1) < 66
            intervals = run_indices(~similar, 3)
            if intervals and intervals[0][0] >= 4:
                body_roof[x] = top + intervals[0][0]
                boss[x] = True
    return bed, horizontal_median(roof, 3), horizontal_median(body_roof, 5), floor, boss


def measured_horizontal_assembly(views, evidence):
    if not {"front", "back", "top", "left_front", "right_front"} <= views.keys():
        return None
    if min(views[r].aspect for r in ("front", "back", "top")) < 1.35:
        return None
    n = 192
    observations = {
        r: horizontal_capture(views[r], n) for r in ("front", "back", "top")
    }
    front, front_color = observations["front"]
    rear, rear_color = observations["back"]
    rear, rear_color = rear[:, ::-1], rear_color[:, ::-1]
    plan, plan_color = observations["top"]
    a, b = (
        horizontal_elevation(front, front_color),
        horizontal_elevation(rear, rear_color),
    )
    if a is None or b is None or abs(a[0] - b[0]) > 0.13 * n:
        return None

    # Compare the chromatic ordering of parts to determine the end of the axis
    # seen at image left in the plan; object names do not enter this fit.
    def signature(rgb, mask):
        m = mask.copy()
        high = m.argmax(axis=0)
        low = n - 1 - m[::-1].argmax(axis=0)
        for xi in range(n):
            m[: round(0.7 * high[xi] + 0.3 * low[xi]), xi] = False
            m[round(0.34 * high[xi] + 0.66 * low[xi]) :, xi] = False
        return np.stack(
            [
                np.median(rgb[m[:, i], i], axis=0) if m[:, i].any() else np.zeros(3)
                for i in range(n)
            ]
        )

    f = signature(front_color, front)
    p = signature(plan_color, plan)
    flip = np.abs(f[5:-5] - p[::-1][5:-5]).mean() + 2 < np.abs(f[5:-5] - p[5:-5]).mean()
    if flip:
        plan, plan_color = plan[::-1, ::-1], plan_color[::-1, ::-1]
    # Sample sections seen to have clear air between shaft and bed. Their
    # midpoint locates the shaft centre even when other stations have feet.
    roof_all = []
    centres = []
    for bed, roof, core, bottom, boss in (a, b):
        valid = (
            np.isfinite(bottom)
            & (bottom - core > 0.08 * n)
            & (bottom - core < 0.80 * n)
        )
        roof_all.append(core)
        centres.extend(((bottom[valid] + core[valid]) * 0.5).tolist())
    if len(centres) < 0.11 * n:
        return None
    centre = float(np.median(centres))
    if not 0.22 * n < centre < 0.63 * n:
        return None
    if np.percentile(np.abs(np.array(centres) - centre), 65) > 0.10 * n:
        return None
    roof = horizontal_median(np.mean([a[1], b[1]], axis=0), 3)
    core = horizontal_median(np.mean(roof_all, axis=0), 5)
    base = (a[0] + b[0]) * 0.5
    # Isolated pipes, fittings and clamps above a through-shaft must not
    # turn into a complete disc at a single axial station.
    for i in range(n):
        attached = []
        for mask in (front, rear):
            runs = run_indices(mask[:, i], 3)
            through = [lo for lo, hi in runs if lo - 2 <= centre <= hi + 2]
            if through:
                attached.append(max(through))
        if attached:
            core[i] = max(core[i], np.mean(attached))
    core = horizontal_median(core, 7)
    # Front / back agree on the axial profile and show separated mounts.
    if (
        np.median(np.abs(a[2] - b[2])) > 0.10 * n
        or np.quantile(centre - core, 0.75) < 0.12 * n
    ):
        return None
    bounds = np.array(
        [np.median([views["front"].aspect, views["back"].aspect]), 0.0, 1.0]
    )
    bounds[1] = bounds[0] / views["top"].aspect
    grid, origin, step = lattice(bounds, 146)
    X, Y, Z = np.moveaxis(grid, -1, 0)
    u = (X / bounds[0] + 0.5) * (n - 1)
    k = np.rint(u).astype(int).clip(0, n - 1)
    v = (0.5 - Y / bounds[1]) * (n - 1)
    iy = np.rint(v).astype(int).clip(0, n - 1)
    h = (1 - Z) * (n - 1)
    iz = np.rint(h).astype(int).clip(0, n - 1)
    xinside = np.minimum(u, n - 1 - u)
    yinside = np.minimum(v, n - 1 - v)
    # Plan support and cylinder diameters bound the radial sweep.
    top_row = horizontal_median(plan.argmax(axis=0), 5)
    bot_row = horizontal_median(n - 1 - plan[::-1].argmax(axis=0), 5)
    shaft_y = float(np.median((top_row + bot_row) * 0.5))
    radius = np.clip(centre - core, 1.0, max(2.0, base - centre - 2))
    transverse = np.minimum(
        radius / bounds[1], np.minimum(shaft_y - top_row, bot_row - shaft_y)
    )
    transverse = np.maximum(transverse, 1.0)
    axial = (
        1 - np.hypot((v - shaft_y) / transverse[k], (h - centre) / radius[k])
    ) * radius[k]
    # Matching elevations limit both radius and any local axis extension.
    front_dist = silhouette_distance(front)
    rear_dist = silhouette_distance(rear)
    body_limit = 0.55 * front_dist[iz, k] + 0.45 * rear_dist[iz, k]
    axial = np.minimum(axial, body_limit + 0.8)
    field = axial
    # Use the photographed plan to locate the outer rails at each cross
    # section. Keep a recessed lower bed below the occluded middle. The
    # underside of the photographed machine is unobserved.
    base_limit = silhouette_distance(plan)[iy, k]
    beam_height = max(3.0, (n - 1 - base))
    rgb_lum = plan_color.mean(axis=2)
    step_edge = np.abs(rgb_lum[4:] - rgb_lum[:-4])
    edge_profile = np.quantile(step_edge[:, n // 8 : -n // 8], 0.44, axis=1)
    pad_start = max(2, int(np.quantile(top_row, 0.55)))
    pad_end = min(n - 4, int(np.quantile(bot_row, 0.45)))
    widths = []
    for outline, sign in ((pad_start, 1), (pad_end, -1)):
        offsets = np.arange(max(3, round(0.045 * n)), max(5, round(0.20 * n)))
        indices = np.clip(outline + sign * offsets - 2, 0, len(edge_profile) - 1)
        widths.append(offsets[np.argmax(edge_profile[indices])])
    rail = float(np.mean(widths))
    outer_y = np.minimum(v - top_row[k], bot_row[k] - v) * bounds[1]
    # The opposite elevation differentiates a raised mounting-foot from a
    # beam visible through a gap. Connect the two rails only at confirmed
    # supports and at the short end returns.
    x_distance = np.minimum(u, n - 1 - u) * bounds[0]
    near_rail = np.maximum(
        rail * bounds[1] - outer_y, 0.85 * rail * bounds[1] - x_distance
    )
    inset_height = min(0.68 * beam_height, 0.85 * rail * bounds[1])
    bed = np.minimum.reduce([h - base, body_limit, base_limit * bounds[1], Z * (n - 1)])
    bed = np.minimum(bed, np.maximum(near_rail, h - base - inset_height))
    last_row = 0.5 * (
        (n - 1 - front[::-1].argmax(axis=0)) + (n - 1 - rear[::-1].argmax(axis=0))
    )
    ordinary_bottom = np.median(last_row[n // 7 : -n // 7])
    low_feet = horizontal_median(last_row, 5) > ordinary_bottom + 1.2
    if low_feet.any() and 0.03 < low_feet.mean() < 0.45:
        beam_bottom = np.where(low_feet[k], last_row[k], ordinary_bottom)
        bed = np.minimum(bed, beam_bottom - h)
    field = np.maximum(field, bed)
    # Housing feet require foreground below the circular shell in both views.
    rfoot = np.clip(transverse * 0.65, 1.0, n * 0.29)
    feet = np.minimum.reduce(
        [
            np.minimum(front_dist[iz, k], rear_dist[iz, k]) - 0.75,
            h - centre,
            base + 1 - h,
            rfoot[k] - np.abs(v - shaft_y),
        ]
    )
    field = np.maximum(field, feet)
    # Coloured or pale raised forms have their own depth where their pixels
    # also occur on the plan at the corresponding axial station.
    topcols = np.arange(n)
    capcolor = (
        front_color[np.minimum(n - 1, a[1].astype(int) + 3), topcols]
        + rear_color[np.minimum(n - 1, b[1].astype(int) + 3), topcols]
    ) * 0.5
    cap_begin = np.full(n, shaft_y)
    cap_end = cap_begin.copy()
    for i in range(n):
        if core[i] - roof[i] < 3:
            continue
        matched = plan[:, i] & (
            np.linalg.norm(plan_color[:, i] - capcolor[i], axis=1) < 69
        )
        runs = run_indices(matched, 3)
        if not runs:
            continue
        lo, hi = max(runs, key=lambda pair: pair[1] - pair[0])
        cap_begin[i] = lo
        cap_end[i] = hi - 1
    cap_begin = horizontal_median(cap_begin, 3)
    cap_end = horizontal_median(cap_end, 3)
    cap = np.minimum.reduce(
        [
            v - cap_begin[k],
            cap_end[k] - v,
            h - roof[k],
            centre - h,
            body_limit,
            cap_end[k] - cap_begin[k] - 2,
        ]
    )
    pale = (
        (capcolor.mean(axis=1) > 156)
        & (core - roof > 4)
        & (cap_end - cap_begin > 0.095 * n)
    )
    caps = []
    for begin, end in run_indices(horizontal_median(pale.astype(float), 5) > 0.5, 8):
        # A bright face may blend into a similarly light studio background.
        # Parallel outer edges in the plan and both elevations close the
        # inside of the cap even where the contrast matte has a hole.
        sl = slice(begin, end)
        near, far = np.median(cap_begin[sl]), np.median(cap_end[sl])
        if (
            far - near < 0.09 * n
            or np.quantile(np.abs(roof[sl] - np.median(roof[sl])), 0.7) > 3.5
        ):
            continue
        if np.quantile(np.abs(a[1][sl] - b[1][sl]), 0.66) > 0.10 * n:
            continue
        addon = np.minimum.reduce(
            [
                u - begin + 0.5,
                end - 0.5 - u,
                v - near,
                far - v,
                h - np.median(roof[sl]),
                np.minimum(centre + 2, core[k] + 0.13 * n) - h,
            ]
        )
        cap = np.maximum(cap, addon)
        caps.append([int(begin), int(end)])
    field = np.maximum(field, cap)
    colour_evidence = []

    # Coated housings may have broad faces and off-axis lugs. Recover their
    # non-circular sections only where the same pigment defines an outline in
    # the plan and both opposing elevations. This leaves a neutral round drum
    # on the radial fit and retains independently coloured motor casings.
    def chroma(rgb):
        red, green, blue = np.moveaxis(rgb, -1, 0)
        angle = np.arctan2(np.sqrt(3) * (green - blue), 2 * red - green - blue)
        return angle, (np.ptp(rgb, axis=2) > np.maximum(10.0, rgb.max(axis=2) * 0.105))

    pigments = [chroma(c) for c in (front_color, rear_color, plan_color)]
    marked = np.zeros(n, bool)
    for angle in np.linspace(-np.pi, np.pi, 12, endpoint=False):
        masks = [
            m & sat & (np.cos(theta - angle) > 0.89)
            for (theta, sat), m in zip(pigments, (front, rear, plan))
        ]
        masks[0][int(base) :] = False
        masks[1][int(base) :] = False
        qualifying = np.minimum.reduce([m.sum(axis=0) for m in masks]) > 0.12 * n
        for start, stop in run_indices(qualifying & ~marked, 8):
            rise = []
            fall = []
            for m in masks:
                lo = np.zeros(stop - start)
                hi = np.zeros(stop - start)
                for j, x in enumerate(range(start, stop)):
                    lo[j], hi[j] = np.quantile(np.flatnonzero(m[:, x]), (0.025, 0.975))
                rise.append(horizontal_median(lo, 5))
                fall.append(horizontal_median(hi, 5))
            lo = (rise[0] + rise[1]) * 0.5
            hi = (fall[0] + fall[1]) * 0.5
            top_lo = rise[2]
            top_hi = fall[2]
            if np.median(hi - lo) < 0.17 * n or np.median(top_hi - top_lo) < 0.17 * n:
                continue
            xlocal = (k - start).clip(0, stop - start - 1)
            mid_h = (lo + hi) * 0.5
            mid_v = (top_lo + top_hi) * 0.5
            rh = np.maximum(1, (hi - lo) * 0.5)
            rv = np.maximum(1, (top_hi - top_lo) * 0.5)
            dh = np.abs(h - mid_h[xlocal]) / rh[xlocal]
            dv = np.abs(v - mid_v[xlocal]) / rv[xlocal]
            housing = (1 - (dh**4 + dv**4) ** 0.25) * rh[xlocal]
            ends = np.minimum(u - start + 0.5, stop - 0.5 - u) * bounds[0]
            outer = np.minimum.reduce(
                [
                    h - lo[xlocal] + 2.5,
                    v - top_lo[xlocal] + 2.5,
                    top_hi[xlocal] - v + 2.5,
                ]
            )
            # The chromatic outlines, measured in both directions, select
            # the housing in place of a spuriously swept fitting.
            limit = np.maximum.reduce([outer, -ends, h - base, cap])
            field = np.maximum(
                np.minimum(field, limit), np.minimum.reduce([ends, housing, body_limit])
            )
            marked[start:stop] = True
            colour_evidence.append([int(start), int(stop)])
    field = np.minimum.reduce([field, xinside, yinside])
    field[[0, -1], :, :] = field[:, [0, -1], :] = field[:, :, [0, -1]] = -4
    vertices, faces = isosurface(field, origin, step, evidence)
    angles = {}
    cameras = {}
    for role, view in views.items():
        if role == "top":
            angles[role] = (180 if flip else 0, 0)
            cameras[role] = Projection(vertices, axes(role, *angles[role]))
        else:
            _, cameras[role], angles[role] = fit_view(vertices, view, YAWS.get(role, 0))
    refine_cameras(
        vertices,
        faces,
        {r: views[r] for r in views if r != "top"},
        cameras,
        angles,
        coupled=True,
    )
    registration = horizontal_oblique_fit(vertices, faces, views, cameras, angles)
    fit_iou = {}
    for role, view in views.items():
        model = np.isfinite(raster(vertices, faces, cameras[role], (100, 100))[0])
        fit_iou[role] = float(intersection_over_union(model, grid_mask(view, 100)))
    if min(fit_iou.values()) < 0.66:
        return None
    evidence["horizontal_assembly"] = {
        "method": "bilateral_axis_plan_bed_v1",
        "shaft_samples": len(centres),
        "shaft_height_fraction": 1 - centre / (n - 1),
        "base_height_fraction": 1 - base / (n - 1),
        "top_turn_degrees": 180 if flip else 0,
        "cap_columns": int(np.count_nonzero(cap_end - cap_begin > 2)),
        "circular_shaft_assumption": True,
        "coating_station_ranges": colour_evidence,
        "plan_bounded_caps": caps,
        "sample_columns": n,
        "frame_rail_plan_widths_px": list(map(int, widths)),
        "frame_inset_assumption": True,
        "named_iou": fit_iou,
        "oblique_fit": registration,
    }
    return vertices, faces, cameras, angles


def horizontal_oblique_fit(vertices, faces, views, cameras, angles):
    """Localize oblique sheets from relief-bearing feature tracks on the actual shell."""
    roles = ("front", "back", "left_front", "right_front")
    features = {r: partial_image_features(views[r]) for r in roles}
    depths = {r: raster(vertices, faces, cameras[r], (196, 196))[0] for r in roles[:2]}
    report = {}
    for role in roles[2:]:
        anchors = []
        for other in roles[:2]:
            match = partial_patch_matches(
                views[other], views[role], features[other], features[role]
            )
            if match is None:
                continue
            xy, target = match
            px = np.rint(xy * 195).astype(int).clip(0, 195)
            z = depths[other][px[:, 1], px[:, 0]]
            keep = np.isfinite(z)
            if keep.sum() < 16:
                continue
            src = cameras[other]
            xyz = np.column_stack([xy[keep] * src.span + src.lo, z[keep]]) @ src.matrix
            anchors.append((other, xyz, target[keep]))
        if not anchors:
            continue
        name, xyz, target = max(anchors, key=lambda group: len(group[1]))
        holdout = np.arange(len(xyz)) % 3 == 0

        def reprojection(cam, subset):
            error = (cam.project(xyz[subset])[0] - target[subset]) * np.array(
                [views[role].aspect, 1]
            )
            error = np.linalg.norm(error, axis=1)
            return float(np.median(error) + 0.25 * np.percentile(error, 70))

        original = cameras[role]
        silhouette = grid_mask(views[role], 72)

        def iou(cam):
            return intersection_over_union(
                np.isfinite(raster(vertices, faces, cam, (72, 72))[0]), silhouette
            )

        baseline = iou(original)
        initial = reprojection(original, ~holdout)
        pool = [(initial, angles[role], original)]
        direction = 1 if name == "front" else -1
        seed = 0 if name == "front" else 180
        for offset in range(15, 66, 4):
            yaw = seed + direction * np.sign(YAWS[role]) * offset
            for pitch in range(5, 34, 4):
                cam = Projection(vertices, axes(role, yaw, pitch))
                bias = np.median(
                    cam.project(xyz[~holdout])[0] - target[~holdout], axis=0
                )
                cam.lo += np.clip(bias, -0.025, 0.025) * cam.span
                loss = reprojection(cam, ~holdout)
                pool.append((loss, (float(yaw), float(pitch)), cam))
        shortlisted = sorted(pool, key=lambda x: x[0])[:12]
        best = (initial, angles[role], original)
        for loss, pose, cam in shortlisted:
            sil = iou(cam)
            if (
                sil >= max(0.67, baseline - 0.045)
                and loss + 0.30 * max(0.0, baseline - sil) < best[0]
            ):
                best = loss + 0.30 * max(0.0, baseline - sil), pose, cam
        old_error = reprojection(original, holdout)
        new_error = reprojection(best[2], holdout)
        if new_error < old_error - 0.002:
            angles[role], cameras[role] = best[1:]
        else:
            new_error = old_error
        report[role] = {
            "anchor": name,
            "held_out_matches": int(holdout.sum()),
            "baseline_feature_error": old_error,
            "retained_feature_error": new_error,
        }
    return report


def partial_reference_hull(views, constraints):
    required = {"front", "back", "left_front", "right_front"}
    require(
        required <= views.keys(),
        "Named front, back and both front obliques are required",
    )
    assembly = measured_horizontal_assembly(views, constraints)
    if assembly is not None:
        constraints["observed_roles"] = sorted(views)
        constraints["missing_roles"] = sorted(set(VIEWS) - views.keys())
        return assembly
    registration = {}
    constraints["camera_framing"] = {}
    seed = partial_pose_seed(views, constraints["camera_framing"])
    seed = partial_directional_seed(views, seed, constraints["camera_framing"])
    bounds, cameras, angles = refine_partial_cameras(views, seed, registration)
    constraints["camera_registration"] = registration
    grid, origin, spacing = lattice(bounds, 135)
    bar = fit_isolated_upper_bar(views, cameras)
    if bar:
        endpoints = np.asarray(bar["ends"])
        margin = bar["radius"] + 3 * spacing
        extra_lo = np.maximum(
            0, np.ceil((origin - endpoints.min(axis=0) + margin) / spacing)
        ).astype(int)
        extra_hi = np.maximum(
            0, np.ceil((endpoints.max(axis=0) + margin - grid[-1, -1, -1]) / spacing)
        ).astype(int)
        if np.any(extra_lo + extra_hi > np.array(grid.shape[:3]) * 0.5):
            bar = None
        elif np.any(extra_lo + extra_hi):
            origin = origin - extra_lo * spacing
            shape = np.array(grid.shape[:3]) + extra_lo + extra_hi
            grid = np.moveaxis(np.indices(shape), 0, -1) * spacing + origin
    distances = {
        r: silhouette_distance(grid_mask(view, 180)) for r, view in views.items()
    }
    field = np.empty(grid.shape[:3], np.float32)
    for x in range(0, len(grid), 6):
        cloud = grid[x : x + 6]
        samples = np.stack(
            [silhouette_samples(cloud, distances[r], cam) for r, cam in cameras.items()]
        )
        # Two independent silhouettes must support each boundary. Cap the
        # correction of a single disagreeing view at a few reference pixels.
        worst, next_worst = np.partition(samples, 1, axis=0)[:2]
        field[x : x + 6] = np.minimum(worst + 2.2, 0.42 * worst + 0.58 * next_worst)
    constraints["supported_bars"] = recover_supported_bars(field, grid, views, cameras)
    if bar and include_upper_bar(field, grid, bar, spacing):
        constraints["upper_bar"] = bar
    constraints["connecting_bars"] = [
        part
        for part in fit_connecting_bars(views, cameras)
        if include_upper_bar(field, grid, part, spacing, neck_cameras=cameras)
    ]
    constraints["thin_attachments"] = attachment_subvolume(field, grid, views, cameras)
    continued = positive_partial_top(grid[:, :, -1] + [0, 0, spacing[2]], distances, cameras)
    constraints["upper_lattice_boundary"] = {
        "supported_on_boundary": int(np.count_nonzero(field[:, :, -1] > 0)),
        "strictly_supported_one_cell_beyond": int(np.count_nonzero(continued)),
        "spacing": float(spacing[2]),
    }
    field[[0, -1], :, :] = field[:, [0, -1], :] = field[:, :, [0, -1]] = -5
    vs, fs = isosurface(field, origin, spacing, constraints)
    constraints["observed_roles"] = sorted(views)
    constraints["missing_roles"] = sorted(set(VIEWS) - views.keys())
    constraints["dimensions_before_carving"] = bounds.tolist()
    return vs, fs, cameras, angles


def positive_partial_top(points, distances, cameras):
    return np.logical_and.reduce([
        silhouette_samples(points, distances[role], cam) > 0
        for role, cam in cameras.items()
    ])


def calibrated_reference_frame(calibration):
    fields = ("width_mm", "depth_mm", "height_mm", "frame_width_mm")
    require(isinstance(calibration, dict) and set(calibration) == set(fields),
            "Calibrated reference views require width, depth, height and frame width in millimeters.")
    values = [calibration[key] for key in fields]
    require(all(type(value) in (int, float) and math.isfinite(value) and value > 0 for value in values),
            "Calibrated reference dimensions and frame width must be finite positive numbers.")
    w, d, h, frame = map(float, values)
    require(0.05 <= min(w, d, h) / max(w, d, h) and max(w, d, h) < 1e8,
            "Calibration dimensions are outside the supported range.")
    require(frame > math.hypot(w, d), "The shared orthographic frame must be wider than the object diagonal.")
    return np.array([w / h, d / h, 1.]), frame / h


def calibrated_reference_hull(views, calibration, evidence):
    """Use one declared, centered orthographic rig and validate the original framing."""
    require(set(views) == set(VIEWS),
            "Calibrated mode requires exactly eight named views, with no extra high-angle image.")
    require(len({view.rgb.shape[:2] for view in views.values()}) == 1,
            "Calibrated images must have identical canvas sizes.")
    bounds, frame_width = calibrated_reference_frame(calibration)
    angles = {role: ({"left_front": -45, "right_front": 45}.get(role, YAWS.get(role, 0)), 0)
              for role in views}
    cameras = {}
    framing = {}
    for role, view in views.items():
        # World frame is centered on the declared bounding box. The image crop
        # remains in full-canvas coordinates, so its offset cannot rescale a view.
        height, width = view.rgb.shape[:2]
        step = frame_width / width
        image_center = (np.array([width, height]) - 1) * 0.5
        lo, hi = (view.box * view.step).reshape(2, 2)
        cam = object.__new__(Projection)
        cam.matrix = axes(role, *angles[role])
        center = cam.matrix[:2, 2] * 0.5
        cam.lo = center + (lo - image_center) * step
        cam.span = (hi - lo) * step
        cameras[role] = cam
        if role in ("left_front", "right_front"):
            continue
        expected_half_span = np.abs(cam.matrix[:2]) @ bounds * 0.5
        extent_error = np.maximum(np.abs(cam.lo - center + expected_half_span),
                                  np.abs(cam.lo + cam.span - center - expected_half_span))
        tolerance = 3.0 * view.step * step + expected_half_span * 0.04
        require(np.all(extent_error <= tolerance),
                f"{role}: the silhouette disagrees with the declared dimensions or common frame. "
                "Check the camera direction, canvas center, dimensions and orthographic width.")
        framing[role] = {
            "max_endpoint_error_mm": float(extent_error.max() * calibration["height_mm"]),
            "max_allowed_endpoint_error_mm": float(tolerance.max() * calibration["height_mm"]),
        }

    grid, origin, spacing = lattice(bounds, 165)
    distances = {role: silhouette_distance(grid_mask(view, 320)) for role, view in views.items()}
    field = np.empty(grid.shape[:3], np.float32)
    for start in range(0, len(grid), 4):
        points = grid[start:start + 4]
        fields = [silhouette_samples(points, distances[role], cam) for role, cam in cameras.items()]
        field[start:start + 4] = np.minimum.reduce(fields) + 0.25
    # A surface reaching the outer sample is a framing error. Forcing these
    # samples negative would convert a dimensional mismatch into a flat cut.
    for axis in range(3):
        require(np.take(field, [0, -1], axis=axis).max() < 0,
                "The calibrated object exceeds the reconstruction frame. Check the declared measurements.")
    vertices, faces = isosurface(field, origin, spacing, evidence)
    evidence["calibration"] = {
        "type": "centered_orthographic_v1", "parameters": calibration,
        "axial_frame_checks": framing,
        "nominal_mm_per_model_unit": calibration["height_mm"],
        "reconstructed_bounds_mm": (np.ptp(vertices, axis=0) * calibration["height_mm"]).tolist(),
    }
    evidence["observed_roles"] = list(views)
    evidence["missing_roles"] = []
    return vertices, faces, cameras, angles


def reference_quality_notes(views, cameras, constraints):
    warnings = []
    boundary = constraints.get("upper_lattice_boundary", {})
    if boundary.get("supported_on_boundary", 0) >= 16 and boundary.get("strictly_supported_one_cell_beyond", 0) >= 16:
        warnings.append("upper_hull_truncation")
    if constraints.get("missing_roles") and {"left_front", "right_front"} <= cameras.keys():
        cosine = cameras["left_front"].matrix[2] @ cameras["right_front"].matrix[2]
        separation = math.degrees(math.acos(float(np.clip(cosine, -1, 1))))
        if separation < 12.0:
            warnings.append("close_oblique_poses")
    else:
        separation = None
    return {"used_view_count": len(views), "oblique_separation_degrees": separation,
            "warnings": warnings}


def attachment_candidates(view):
    """Find terminal branches bounded by a narrow neck, including an enclosed handle."""
    mask = view.crop
    h, w = mask.shape
    rows, intervals, links = [], [], []
    for y, row in enumerate(mask):
        edges = np.flatnonzero(np.diff(np.r_[False, row, False])).reshape(-1, 2)
        current = []
        for lo, hi in edges:
            i = len(intervals)
            intervals.append((y, int(lo), int(hi)))
            links.append([])
            current.append(i)
            for j in rows[-1] if rows else []:
                _, l, r = intervals[j]
                if l <= hi and r >= lo:
                    links[i].append(j)
                    links[j].append(i)
        rows.append(current)
    found = []
    for direction in (-1, 1):
        for cut in range(2, h - 2, max(2, h // 120)):
            for start in rows[cut]:
                _, left, right = intervals[start]
                cut_width = right - left
                if cut_width > 0.085 * h:
                    continue
                todo = [start]
                seen = {start}
                lo, hi = left, right
                while todo:
                    node = todo.pop()
                    y, x0, x1 = intervals[node]
                    lo = min(lo, x0)
                    hi = max(hi, x1)
                    if hi - lo > 0.40 * h or abs(cut - y) > 0.30 * h:
                        break
                    for j in links[node]:
                        if j not in seen and direction * (intervals[j][0] - cut) >= 0:
                            todo.append(j)
                            seen.add(j)
                else:
                    records = np.array([intervals[j] for j in seen])
                    ys, lefts, rights = records.T
                    near = ys == cut
                    if near.sum() != 1:
                        continue
                    length = int(np.ptp(ys)) + 1
                    if length < 0.075 * h or (
                        direction == 1 and ((hi - lo) > 0.58 * length or cut > 0.79 * h)
                    ):
                        continue
                    widths = np.bincount(
                        ys - ys.min(), weights=rights - lefts, minlength=length
                    )
                    run_count = np.bincount(ys - ys.min(), minlength=length)
                    yy = ys[np.argmax(direction * ys)]
                    end = ys == yy
                    center = (left + right - 1) / 2
                    tip = np.average(
                        (lefts[end] + rights[end] - 1) / 2,
                        weights=(rights - lefts)[end],
                    )
                    if (
                        abs(tip - center) > 0.22 * length
                        or np.median(widths) > 0.46 * length
                    ):
                        continue
                    if direction == -1 and (
                        ys.min() > 0.1 * h
                        or cut_width > 0.36 * (hi - lo)
                        or np.count_nonzero(run_count > 1) < 0.20 * length
                    ):
                        continue
                    if direction == 1 and (
                        (hi - lo) > 0.15 * h or np.median(widths) < 1
                    ):
                        continue
                    # The crop must actually join existing material on its root side.
                    thickness = max(3, round(0.045 * h))
                    exit_rows = rows[max(0, min(h - 1, cut - direction * thickness))]
                    if not any(
                        intervals[j][1] - 0.15 * length
                        <= center
                        <= intervals[j][2] + 0.15 * length
                        for j in exit_rows
                    ):
                        continue
                    uv = np.array([[center, cut], [tip, yy]]) / [w - 1, h - 1]
                    found.append(
                        dict(
                            direction=direction,
                            uv=uv,
                            records=records,
                            length=length / h,
                            width=(hi - lo) / h,
                            score=length / h,
                            box=(lo, int(ys.min()), hi, int(ys.max()) + 1),
                        )
                    )
    # Remove nested instances of the same terminal branch and shaft.
    chosen = []
    for item in sorted(found, key=lambda c: -c["score"]):
        if any(
            item["direction"] == peer["direction"]
            and np.linalg.norm((item["uv"][1] - peer["uv"][1]) * [view.aspect, 1])
            < 0.035
            for peer in chosen
        ):
            continue
        chosen.append(item)
    return chosen


def attachment_holes(mask):
    # Enclosed background components at the physical sampling resolution.
    # Flood fill is confined to the small, local feature box.
    remaining = np.pad(~mask, 1, constant_values=True)
    cavities = []
    while remaining.any():
        y, x = np.argwhere(remaining)[0]
        queue = deque([(y, x)])
        remaining[y, x] = False
        component = []
        while queue:
            yy, xx = queue.popleft()
            component.append((yy - 1, xx - 1))
            for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                a, b = yy + dy, xx + dx
                if (
                    0 <= a < remaining.shape[0]
                    and 0 <= b < remaining.shape[1]
                    and remaining[a, b]
                ):
                    remaining[a, b] = False
                    queue.append((a, b))
        if y or x:
            cavities.append(np.asarray(component))
    return cavities


def attachment_subvolume(field, grid, views, cameras):
    """Locally register terminal cutout silhouettes and keep only an observed, attached volume."""
    roles = [k for k in views if k not in ("top", "bottom", "high_angle")]
    candidates = {k: attachment_candidates(views[k]) for k in roles}
    result = []
    step = grid[1, 1, 1] - grid[0, 0, 0]
    origin = grid[0, 0, 0]
    for direction in (1, -1):
        observations = {}
        for k, items in candidates.items():
            selected = [c for c in items if c["direction"] == direction]
            if len(selected) == 1:
                observations[k] = selected[0]
        if len(observations) < max(3, len(roles) - 1):
            continue
        lengths = [o["length"] for o in observations.values()]
        if max(lengths) > 1.65 * min(lengths):
            continue
        proj = np.vstack([cameras[k].matrix[:2] for k in observations])
        target = np.vstack(
            [
                (cameras[k].lo + o["uv"] * cameras[k].span).T
                for k, o in observations.items()
            ]
        )
        if np.linalg.cond(proj) > 3.8:
            continue
        root, tip = np.linalg.lstsq(proj, target, rcond=None)[0].T
        span = tip - root
        length = np.linalg.norm(span)
        if length < 0.065 or length > 0.47 or abs(span[2]) < 0.85 * length:
            continue
        # Locate a measured root on existing material within bounds on both the
        # observed length and the camera registration residual.
        positive = np.argwhere(field > 0)
        if not len(positive):
            continue
        occupied = origin + positive * step
        distance = np.linalg.norm(occupied - root, axis=1)
        snap = occupied[distance.argmin()] - root
        if np.linalg.norm(snap) > min(0.065, 0.30 * length):
            continue
        root = root + snap
        tip = tip + snap
        ends = np.stack((root, tip))
        measured_errors = []
        for k, obs in observations.items():
            uv, _ = cameras[k].project(ends)
            measured_errors.append(
                np.max(np.linalg.norm((uv - obs["uv"]) * [views[k].aspect, 1], axis=1))
            )
        observed_width = np.median([o["width"] for o in observations.values()])
        if np.median(measured_errors) > 0.078 or max(measured_errors) > min(
            0.13, max(0.04, 0.72 * observed_width)
        ):
            continue
        # Use measured crop widths to bound the local volume and forbid any
        # component that extends beyond the measured terminal height.
        width = np.median(
            [o["width"] * cameras[k].span[1] for k, o in observations.items()]
        )
        pad = np.array([width * 0.88, width * 0.88, step[2] * 4]) + 2 * step
        low = np.maximum(0, np.floor((ends.min(0) - pad - origin) / step).astype(int))
        high = np.minimum(
            field.shape, np.ceil((ends.max(0) + pad - origin) / step).astype(int) + 1
        )
        if (high <= low).any():
            continue
        slices = tuple(slice(a, b) for a, b in zip(low, high))
        world = grid[slices]
        local = field[slices]
        t = ((world - root) @ span) / (length * length)
        values = []
        captured = {}
        for k, obs in observations.items():
            view, cam = views[k], cameras[k]
            residual = obs["uv"] - cam.project(ends)[0]
            uv = (
                cam.project(world)[0]
                + residual[0]
                + np.clip(t, 0, 1)[..., None] * (residual[1] - residual[0])
            )
            ix = np.rint(uv * (np.array(view.crop.shape[1::-1]) - 1)).astype(int)
            feature = np.zeros_like(view.crop)
            for y, l, h in obs["records"]:
                feature[y, l:h] = True
            # The surface is sampled on a finite grid: at most half a voxel of
            # coverage accounts for the triangular footprint of each sample.
            sdf = silhouette_distance(feature)
            yy = ix[..., 1].clip(0, feature.shape[0] - 1)
            xx = ix[..., 0].clip(0, feature.shape[1] - 1)
            pix_to_world = cam.span[1] / (feature.shape[0] - 1)
            value = sdf[yy, xx] * pix_to_world
            value[~np.all((uv >= 0) & (uv <= 1), axis=-1)] = -1.0
            values.append(value)
            captured[k] = dict(
                root_uv=obs["uv"][0].tolist(),
                tip_uv=obs["uv"][1].tolist(),
                uv_corrections=residual.tolist(),
            )
        values = np.sort(np.stack(values), axis=0)
        # Three independent foreground silhouettes are required. Strong
        # disagreement in the other image(s) vetoes the candidate surface.
        voxel = float(step.max())
        confirmed = (
            np.minimum(values[-3] + 0.45 * voxel, values[0] + 1.4 * voxel) / voxel
        )
        confirmed[(t < -0.04) | (t > 1.04)] = -3
        inside = confirmed > 0
        seed = inside & (local >= 0)
        if not seed.any():
            continue
        reached = seed.copy()
        while True:
            old = reached.copy()
            for ax in range(3):
                lo = [slice(None)] * 3
                hi = lo.copy()
                lo[ax] = slice(None, -1)
                hi[ax] = slice(1, None)
                reached[tuple(lo)] |= old[tuple(hi)]
                reached[tuple(hi)] |= old[tuple(lo)]
            reached &= inside
            if np.array_equal(old, reached):
                break
        extension = reached & (local < 0)
        if extension.sum() < 8 or t[reached].max() < 0.80 or t[reached].min() > 0.12:
            continue
        # An observed loop must remain open in independent registered views.
        # An unmatched hole larger than the volume sampling footprint vetoes
        # the addition, even if all of its outer silhouettes appear plausible.
        supported_shapes = 0
        closed_shapes = 0
        hole_views = set()
        for k, obs in observations.items():
            view, cam = views[k], cameras[k]
            mesh = world[reached]
            phases = np.clip((mesh - root) @ span / (length * length), 0, 1)
            offset = np.asarray(captured[k]["uv_corrections"])
            image_uv = (
                cam.project(mesh)[0]
                + offset[0]
                + phases[:, None] * (offset[1] - offset[0])
            )
            height, width_px = view.crop.shape
            unit = cam.span[1] / (height - 1)
            scale = max(1.0, 0.65 * voxel / unit)
            xmin, ymin, xmax, ymax = obs["box"]
            shape = (
                int(np.ceil((ymax - ymin) / scale)) + 5,
                int(np.ceil((xmax - xmin) / scale)) + 5,
            )
            if min(shape) < 5:
                continue
            yy, xx = np.indices(shape)
            iy = np.rint(ymin + (yy - 2) * scale).astype(int)
            ix = np.rint(xmin + (xx - 2) * scale).astype(int)
            feature = np.zeros(view.crop.shape, bool)
            for y, l, h in obs["records"]:
                feature[y, l:h] = True
            observed = (
                feature[iy.clip(0, height - 1), ix.clip(0, width_px - 1)]
                & (iy >= 0)
                & (iy < height)
                & (ix >= 0)
                & (ix < width_px)
            )
            pix = np.rint(
                (image_uv * [width_px - 1, height - 1] - [xmin, ymin]) / scale + 2
            ).astype(int)
            valid = (
                (pix[:, 0] >= 0)
                & (pix[:, 0] < shape[1])
                & (pix[:, 1] >= 0)
                & (pix[:, 1] < shape[0])
            )
            predicted = np.zeros(shape, bool)
            predicted[pix[valid, 1], pix[valid, 0]] = True
            predicted = dilate(predicted)
            pred_holes = attachment_holes(predicted)
            for hole in attachment_holes(observed):
                if len(hole) < max(7, 0.035 * observed.sum()):
                    continue
                closed_shapes += 1
                hole_views.add(k)
                witness = np.zeros(shape, bool)
                witness[tuple(hole.T)] = True
                if any(
                    np.count_nonzero(witness[tuple(opening.T)]) >= 0.35 * len(hole)
                    for opening in pred_holes
                ):
                    supported_shapes += 1
        if len(hole_views) >= 2 and supported_shapes < max(1, 0.67 * closed_shapes):
            continue
        # Retain positive voxels only for the component touching the mesh.
        # Preserve its signed exterior band for smooth isosurface interpolation.
        border = np.pad(reached, 1)
        neighbourhood = np.maximum.reduce(
            [
                border[
                    i : i + inside.shape[0],
                    j : j + inside.shape[1],
                    k : k + inside.shape[2],
                ]
                for i in range(3)
                for j in range(3)
                for k in range(3)
            ]
        )
        use = neighbourhood & (reached | (confirmed < 0))
        local[use] = np.maximum(local[use], confirmed[use])
        result.append(
            dict(
                direction=direction,
                ends=ends.tolist(),
                root_snap=float(np.linalg.norm(snap)),
                added_voxels=int(extension.sum()),
                max_height_fraction=float(t[reached].max()),
                root_and_tip_residuals=measured_errors,
                enclosed_source_shapes=closed_shapes,
                preserved_shapes=supported_shapes,
                hole_views=sorted(hole_views),
                observations=captured,
                texture_binding=dict(
                    ends=ends[::-1].tolist(),
                    radius=float(width * 0.5),
                    observations={
                        k: [c["tip_uv"], c["root_uv"]] for k, c in captured.items()
                    },
                ),
            )
        )
    return result


def narrow_silhouette_tracks(view, camera):
    """Track thin, approximately straight bars between silhouette junctions."""
    crop = view.crop
    height, width = crop.shape
    tracks = []
    active = []
    for y, row in enumerate(crop):
        edges = np.flatnonzero(np.diff(np.r_[False, row, False]))
        intervals = [
            (float((a + b - 1) / 2), b - a)
            for a, b in edges.reshape(-1, 2)
            if 1 <= b - a <= 0.12 * min(height, width)
        ]
        current = []
        for x, diameter in intervals:
            choices = [
                (abs(x - track[-1][1]), i)
                for i, track in enumerate(active)
                if abs(x - track[-1][1]) <= max(2.5, min(diameter, track[-1][2]) * 0.55)
                and max(diameter, track[-1][2]) <= 2.2 * min(diameter, track[-1][2])
            ]
            track = active.pop(min(choices)[1]) if choices else []
            track.append((y, x, diameter))
            current.append(track)
        tracks.extend(active)
        active = current
    tracks.extend(active)
    result = []
    for track in tracks:
        if len(track) < max(10, 0.075 * height):
            continue
        y, x, diam = np.array(track).T
        if len(track) < 3.2 * np.median(diam):
            continue
        slope, intercept = np.polyfit(y, x, 1)
        if np.quantile(np.abs(x - slope * y - intercept), 0.9) > max(
            1.5, 0.23 * np.median(diam)
        ):
            continue
        slope *= (height - 1) / (width - 1)
        normal = (
            camera.matrix[0] / camera.span[0]
            - slope * camera.matrix[1] / camera.span[1]
        )
        rhs = (
            intercept / (width - 1)
            + camera.lo[0] / camera.span[0]
            - slope * camera.lo[1] / camera.span[1]
        )
        length = np.linalg.norm(normal)
        result.append(
            (
                normal / length,
                rhs / length,
                0.5 * np.median(diam) / ((width - 1) * length),
                np.array([y[0], y[-1]]) / (height - 1),
            )
        )
    return result


def fit_isolated_upper_bar(views, cameras):
    """Triangulate an isolated straight extension seen above the rest of the object."""
    planes, pixels, radii, captures = [], [], [], {}
    for role, view in views.items():
        if role in ("top", "bottom", "high_angle"):
            continue
        cam = cameras[role]
        tracks = [
            t
            for t in narrow_silhouette_tracks(view, cam)
            if t[3][0] < 0.06 and np.ptp(t[3]) > 0.23
        ]
        if len(tracks) != 1:
            continue
        n, b, r, limits = tracks[0]
        rows = view.crop[
            round(limits[0] * (len(view.crop) - 1)) : round(
                limits[1] * (len(view.crop) - 1)
            )
        ]
        # A second upright or frame is not an isolated shaft.
        if (
            not len(rows)
            or np.mean(
                np.count_nonzero(
                    np.diff(np.pad(rows, ((0, 0), (1, 1))), axis=1), axis=1
                )
                == 2
            )
            < 0.90
        ):
            continue
        yw = cam.lo[1] + limits * cam.span[1]
        xw = (b - yw * (n @ cam.matrix[1])) / (n @ cam.matrix[0])
        uv = (np.column_stack((xw, yw)) - cam.lo) / cam.span
        captures[role] = uv.tolist()
        planes.extend(cam.matrix[:2])
        pixels.extend((xw, yw))
        radii.append(r)
    if len(captures) < 3 or max(radii) > 2.0 * min(radii):
        return None
    a = np.asarray(planes)
    if np.linalg.cond(a) > 5:
        return None
    target = np.asarray(pixels)
    solution = np.linalg.lstsq(a, target, rcond=None)[0]
    radius = float(np.median(radii))
    error = np.linalg.norm((a @ solution - target).reshape(-1, 2, 2), axis=1)
    if error.max() > max(0.10, 5 * radius) or solution[2, 0] - solution[2, 1] < 0.19:
        return None
    return {
        "ends": solution.T.tolist(),
        "radius": radius,
        "observations": captures,
        "max_endpoint_residual": float(error.max()),
    }


def narrow_necks(view):
    """Find one slender support between broad silhouettes above and below it."""
    mask = view.crop
    h, w = mask.shape
    left = np.argmax(mask, axis=1)
    right = w - 1 - np.argmax(mask[:, ::-1], axis=1)
    width = right - left + 1
    narrow = mask.any(axis=1) & (width <= min(0.33 * w, 0.15 * h)) & (width >= 2)
    segments = []
    for start, stop in run_indices(narrow, min_size=max(8, round(0.065 * h))):
        if start < 0.1 * h or stop > 0.94 * h:
            continue
        pad = max(2, round(0.055 * h))
        span = width[start:stop]
        diameter = np.median(span)
        if (
            min(
                width[max(0, start - pad) : start].max(),
                width[stop : min(h, stop + pad)].max(),
            )
            < diameter * 1.65
        ):
            continue
        if stop - start < 1.2 * diameter or np.quantile(span, 0.85) > 1.5 * diameter:
            continue
        y = np.arange(start, stop)
        center = (left[y] + right[y]) * 0.5
        line = np.polyfit(y, center, 1)
        if np.quantile(np.abs(center - np.polyval(line, y)), 0.85) > max(
            1.5, 0.16 * diameter
        ):
            continue
        ys = np.array([start, stop - 1])
        segments.append(
            (
                np.column_stack((np.polyval(line, ys) / (w - 1), ys / (h - 1))),
                diameter / (w - 1),
            )
        )
    return segments


def fit_connecting_bars(views, cameras):
    tracks = {
        r: narrow_necks(v)
        for r, v in views.items()
        if r not in ("top", "bottom", "high_angle")
    }
    results = []
    for front_uv, front_diam in tracks["front"]:
        captured = {"front": front_uv}
        widths = [front_diam * cameras["front"].span[0]]
        for role, segments in tracks.items():
            if role == "front":
                continue
            choices = []
            for uv, diam in segments:
                difference = float(np.max(np.abs(uv[:, 1] - front_uv[:, 1])))
                ratio = diam * cameras[role].span[0] / widths[0]
                if difference < 0.145 and 0.55 < ratio < 1.85:
                    choices.append((difference, uv, diam))
            if choices:
                _, uv, diam = min(choices, key=lambda entry: entry[0])
                captured[role] = uv
                widths.append(diam * cameras[role].span[0])
        if len(captured) < 3 or all(r in ("front", "back") for r in captured):
            continue
        axes = np.vstack([cameras[r].matrix[:2] for r in captured])
        targets = np.vstack(
            [(uv * cameras[r].span + cameras[r].lo).T for r, uv in captured.items()]
        )
        if np.linalg.cond(axes) > 6:
            continue
        ends = np.linalg.lstsq(axes, targets, rcond=None)[0]
        err = np.linalg.norm((axes @ ends - targets).reshape(-1, 2, 2), axis=1)
        radius = 0.48 * float(np.median(widths))
        if (
            np.median(err) > 0.065
            or err.max() > max(0.10, 3.0 * radius)
            or ends[2, 0] - ends[2, 1] < 0.06
        ):
            continue
        results.append(
            {
                "ends": ends.T.tolist(),
                "radius": radius,
                "observations": {r: uv.tolist() for r, uv in captured.items()},
                "max_endpoint_residual": float(err.max()),
            }
        )
    return results


def include_upper_bar(field, grid, bar, spacing, neck_cameras=None):
    """Join the measured shaft to existing material only within its observed root neighbourhood."""
    tip, root = np.asarray(bar["ends"])
    radius = bar["radius"]
    direction = unit(tip - root)
    delta = grid - root
    along = delta @ direction
    radial = np.linalg.norm(delta - along[..., None] * direction, axis=-1)
    at_root = (
        (field > 0)
        & (np.abs(along) < max(0.10, 3 * radius))
        & (radial < max(0.065, 3 * radius))
    )
    if not np.any(at_root):
        return False
    # Place the centre of the socket inside existing material. The photographed tip stays fixed.
    near = grid[at_root]
    cost = np.linalg.norm(near - root, axis=1) - 0.25 * np.minimum(
        field[at_root] * spacing.min(), radius
    )
    root = near[np.argmin(cost)]
    if neck_cameras:
        other = grid[
            (field > 0)
            & (np.abs((grid - tip) @ direction) < max(0.08, 2 * radius))
            & (
                np.linalg.norm(
                    (grid - tip) - ((grid - tip) @ direction)[..., None] * direction,
                    axis=-1,
                )
                < max(0.06, 2 * radius)
            )
        ]
        if not len(other):
            return False
        tip = other[np.argmin(np.linalg.norm(other - tip, axis=1))]
        if np.linalg.norm(tip - root) < 2.25 * radius:
            return False
    axis = tip - root
    from_root = grid - root
    t = np.clip((from_root @ axis) / (axis @ axis), 0, 1)
    tube = (
        radius - np.linalg.norm(from_root - t[..., None] * axis, axis=-1)
    ) / spacing.max()
    if not np.any((tube > 0.25) & (field < 0)):
        return False
    if neck_cameras:
        # The matched image bands contain one narrow support. Replace duplicate
        # material locally only where multiple cameras see the isolated span;
        # keep both junctions and geometry outside the photographed neck.
        votes = np.zeros(field.shape, np.uint8)
        for role, uv in bar["observations"].items():
            cam = neck_cameras[role]
            limits = np.asarray(uv)[:, 1]
            y = (grid @ cam.matrix[1] - cam.lo[1]) / cam.span[1]
            votes += (y > limits[0]) & (y < limits[1])
        distance = np.linalg.norm(from_root - t[..., None] * axis, axis=-1)
        middle = (t > 0.13) & (t < 0.87) & (distance < 3.2 * radius) & (votes >= 3)
        field[middle] = np.minimum(
            field[middle], tube[middle] + 0.14 * radius / spacing.max()
        )
    np.maximum(field, tube, out=field)
    bar["ends"] = [tip.tolist(), root.tolist()]
    return True


def recover_supported_bars(field, grid, views, cameras):
    """Backproject matching line segments. One silhouette alone never supplies depth."""
    roles = [r for r in views if r not in ("top", "bottom", "high_angle")]
    tracks = {r: narrow_silhouette_tracks(views[r], cameras[r]) for r in roles}
    z = grid[0, 0, :, 2]
    step = np.array(
        [
            grid[1, 0, 0, 0] - grid[0, 0, 0, 0],
            grid[0, 1, 0, 1] - grid[0, 0, 0, 1],
            z[1] - z[0],
        ]
    )
    accepted = []
    for i, first in enumerate(roles):
        for second in roles[i + 1 :]:
            for n1, b1, r1, y1 in tracks[first]:
                for n2, b2, r2, y2 in tracks[second]:
                    equations = np.stack([n1, n2])
                    if abs(np.linalg.det(equations[:, :2])) < 0.36 or max(
                        r1, r2
                    ) > 1.7 * min(r1, r2):
                        continue
                    xy = np.linalg.solve(
                        equations[:, :2],
                        np.array([[b1], [b2]]) - equations[:, 2, None] * z,
                    )
                    axis = np.column_stack((xy.T, z))
                    shared = np.ones(len(z), bool)
                    for r, limits in ((first, y1), (second, y2)):
                        v = cameras[r].project(axis)[0][:, 1]
                        shared &= (v >= limits[0]) & (v <= limits[1])
                    if shared.sum() < max(5, 0.065 / step[2]):
                        continue
                    radius = min(r1, r2)
                    # Verify a third photographic outline with compatible width and projected length.
                    votes = np.zeros(len(z), int)
                    for r in roles:
                        if r in (first, second):
                            continue
                        yy = cameras[r].project(axis)[0][:, 1]
                        supports = np.zeros(len(z), bool)
                        for normal, b, rr, limits in tracks[r]:
                            if 0.55 * radius <= rr <= 1.8 * radius:
                                supports |= (
                                    (np.abs(axis @ normal - b) <= max(rr, step.max()))
                                    & (yy >= limits[0])
                                    & (yy <= limits[1])
                                )
                        votes += supports
                    confirmed = shared & (votes > 0)
                    if confirmed.sum() < max(5, 0.055 / step[2], 0.4 * shared.sum()):
                        continue
                    # Extend only through a visible foreground in each additional view.
                    for r in roles:
                        if r in (first, second):
                            continue
                        uv, _ = cameras[r].project(axis)
                        ij = np.rint(
                            uv * (np.array(views[r].crop.shape[1::-1]) - 1)
                        ).astype(int)
                        ix, iy = np.clip(
                            ij, (0, 0), np.array(views[r].crop.shape[1::-1]) - 1
                        ).T
                        shared &= views[r].crop[iy, ix] & np.all(
                            (uv >= 0) & (uv <= 1), axis=1
                        )
                    for start, stop in run_indices(
                        shared, min_size=max(4, round(0.04 / step[2]))
                    ):
                        if not confirmed[start:stop].any():
                            continue
                        endpoints = axis[[start, stop - 1]]
                        lo = np.maximum(
                            0,
                            np.floor(
                                (endpoints.min(0) - radius - grid[0, 0, 0]) / step
                            ).astype(int),
                        )
                        hi = np.minimum(
                            field.shape,
                            np.ceil(
                                (endpoints.max(0) + radius - grid[0, 0, 0]) / step
                            ).astype(int)
                            + 1,
                        )
                        if np.any(hi <= lo):
                            continue
                        slices = tuple(slice(a, b) for a, b in zip(lo, hi))
                        local = grid[slices] - endpoints[0]
                        vector = endpoints[1] - endpoints[0]
                        t = np.clip((local @ vector) / (vector @ vector), 0, 1)
                        tube = (
                            radius
                            - np.linalg.norm(local - t[..., None] * vector, axis=-1)
                        ) / step.max()
                        if np.count_nonzero((tube > 0.15) & (field[slices] < 0)) >= 3:
                            field[slices] = np.maximum(field[slices], tube)
                            accepted.append(
                                {
                                    "roles": [first, second],
                                    "ends": endpoints.tolist(),
                                    "radius": float(radius),
                                }
                            )
    return accepted


def lattice(bounds, resolution):
    step = float(max(bounds) / resolution)
    counts = np.maximum(12, np.ceil(bounds / step).astype(int))
    spacing = bounds / counts
    origin = np.array([-bounds[0] / 2, -bounds[1] / 2, 0]) - 2 * spacing
    grid = np.stack(
        np.meshgrid(*(np.arange(n + 5) for n in counts), indexing="ij"), axis=-1
    )
    return grid * spacing + origin, origin, spacing


def projected_mask(points, pr, size):
    xy = np.rint(pr.project(points)[0] * (size - 1)).astype(int)
    keep = np.all((xy >= 0) & (xy < size), axis=1)
    xy = xy[keep]
    canvas = np.zeros((size, size), bool)
    canvas[xy[:, 1], xy[:, 0]] = True
    return dilate(canvas)


def intersection_over_union(a, b):
    return float(np.sum(a & b) / max(1, np.sum(a | b)))


def fit_view(points, view, center_yaw, coarse=False):
    target = grid_mask(view, 56)
    if view.role in ("top", "bottom"):
        candidates = [(turn, 0) for turn in (0, 90, -90, 180)]
    elif view.role.endswith("_front"):
        turns = [18, 30, 42, 55, 69] if coarse else [16, 24, 32, 40, 48, 56, 64, 72]
        signs = [np.sign(center_yaw), -np.sign(center_yaw)]
        candidates = [
            (sign * t, p) for sign in signs for t in turns for p in (5, 13, 21, 29)
        ]
    else:
        candidates = [(center_yaw, p) for p in (0, 3, 6, 10, 15, 20)]
    best = None
    for yaw, pitch in candidates:
        pr = Projection(points, axes(view.role, yaw, pitch))
        score = intersection_over_union(projected_mask(points, pr, 56), target)
        # Prefer the declared orientation when two views are visually indistinguishable.
        score -= 0.15 * abs(np.log(pr.span[0] / pr.span[1] / view.aspect))
        score -= 0.01 * (view.role.endswith("_front") and yaw * center_yaw < 0)
        if best is None or score > best[0]:
            best = score, pr, (float(yaw), float(pitch))
    return best


def carve(points, views, cameras, details):
    ds = {
        k: silhouette_samples(points, views[k].distance, p) for k, p in cameras.items()
    }
    groups = []
    for a, b in [("front", "back"), ("left", "right")]:
        x, y = ds[a], ds[b]
        # One elevation is an intact anchor. The opposing view can carve
        # conflicting foreground only within its measured registration uncertainty.
        middle = np.clip(y - x, -8.0, 8.0)
        groups.append(x + 0.32 * middle + 0.35)
    if details:
        groups.append(np.maximum(ds["top"], ds["bottom"]) + 1.0)
        oblique = np.maximum(ds["left_front"], ds["right_front"])
        groups.append(oblique + 2.5)
    return np.minimum.reduce(groups)


def run_indices(values, min_size=2):
    edges = np.diff(np.r_[False, values, False].astype(np.int8))
    return [
        (lo, hi)
        for lo, hi in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))
        if hi - lo >= min_size
    ]


def resolve_cross_sections(field, grid, views, cameras):
    """Resolve the multiple rods produced by crossing every X run with every Y run."""
    forbidden = np.zeros(field.shape, bool)
    xs, ys, zs = grid[:, 0, 0, 0], grid[0, :, 0, 1], grid[0, 0, :, 2]
    step = np.max(grid[1, 1, 1] - grid[0, 0, 0])
    for iz, z in enumerate(zs):
        sides = []
        for k, coords, axis in [("front", xs, 0), ("left", ys, 1)]:
            xyz = np.zeros((len(coords), 3))
            xyz[:, axis] = coords
            xyz[:, 2] = z
            profile = silhouette_samples(xyz, views[k].distance, cameras[k]) > -0.6
            profile[1:-1] |= profile[:-2] & profile[2:]
            sides.append(run_indices(profile))
        X, Y = sides
        if len(X) < 2 or len(Y) < 2:
            continue
        wx = np.array([xs[b - 1] - xs[a] + step for a, b in X])
        wy = np.array([ys[b - 1] - ys[a] + step for a, b in Y])
        cx = np.array([(xs[a] + xs[b - 1]) / 2 for a, b in X])
        cy = np.array([(ys[a] + ys[b - 1]) / 2 for a, b in Y])
        xx, yy = np.meshgrid(cx, cy, indexing="ij")
        centers = np.stack((xx, yy, np.full_like(xx, z)), axis=-1)
        width = wx[:, None]
        depth = wy[None, :]
        cost = 0.68 * np.abs(np.log(width / depth))
        samples = centers[None, ...] + np.array(
            [[0, 0, 0], [0.32, 0, 0], [-0.32, 0, 0], [0, 0.32, 0], [0, -0.32, 0]]
        )[:, None, None, :] * np.stack(
            np.broadcast_arrays(width, depth, np.ones_like(xx)), axis=-1
        )
        for k in ("left_front", "right_front"):
            dist = silhouette_samples(samples, views[k].distance, cameras[k])
            cost += 0.75 * np.minimum(1.5, np.maximum(0, -dist) / 8).mean(axis=0)
        colors = []
        for k in ("front", "left"):
            rgb, _ = views[k].pixel(cameras[k].project(centers)[0])
            colors.append(rgb)
        cost += 0.45 * np.minimum(
            1, np.linalg.norm(colors[0] - colors[1], axis=-1) / 90
        )
        row = cost.min(axis=1, keepdims=True)
        col = cost.min(axis=0, keepdims=True)
        reject = (
            (cost > row + 0.38)
            & (cost > col + 0.38)
            & (np.minimum(width, depth) < 0.19 * min(np.ptp(xs), np.ptp(ys)))
        )
        for i, j in zip(*np.nonzero(reject)):
            a, b = X[i]
            c, e = Y[j]
            forbidden[max(a - 1, 0) : b + 1, max(c - 1, 0) : e + 1, iz] = True
    # Require agreement across adjacent slices before removing an unsupported branch.
    votes = np.zeros(field.shape, np.uint8)
    pad = np.pad(forbidden, ((0, 0), (0, 0), (3, 3)))
    for offset in range(7):
        votes += pad[:, :, offset : offset + len(zs)]
    cut = votes >= 4
    field[cut] = np.minimum(field[cut], -1.4)
    return int(np.count_nonzero(cut))


def oblique_tip_offset(ys, outlines, heights, distal_at_start, views, cameras, side_offset):
    """Locate isolated strip edges across the projected tip, in both oblique views."""
    if not side_offset or not all(k in cameras for k in ("left_front", "right_front")):
        return side_offset
    length = len(ys)
    samples = np.arange(1, max(2, round(0.30 * length)))
    if not distal_at_start:
        samples = length - 1 - samples
    y, widths, z = ys[samples], outlines[samples], heights[samples]
    estimates = []
    offsets = np.linspace(-3.5, 3.5, 113)
    for role in ("left_front", "right_front"):
        camera, view = cameras[role], views[role]
        aspect = np.array([view.aspect, 1.0])
        projection = camera.matrix[:2] / camera.span[:, None] * aspect[:, None]
        along = projection[:, 1]
        if np.linalg.norm(along) < 1e-8:
            continue
        normal = np.array([-along[1], along[0]]) / np.linalg.norm(along)
        vertical = normal @ projection[:, 2]
        if abs(vertical) < 0.25:
            continue
        for strip in range(2):
            interval = widths[:, strip]
            half = (np.ptp(interval, axis=1) * abs(normal @ projection[:, 0])
                    + np.ptp(z, axis=1) * abs(vertical)) / 2
            centers = np.column_stack((interval.mean(axis=1), y, z.mean(axis=1)))
            uv = camera.project(centers)[0]
            profiles, floor = view.matte_evidence(
                uv[:, None, :] + (half[:, None] * offsets)[..., None] * normal / aspect
            )
            observed = []
            for row, radius in zip(profiles, half):
                threshold = max(floor, 0.54 * np.percentile(row, 95))
                bands = [
                    (a, b) for a, b in run_indices(row > threshold, 3)
                    if a > 0 and b < len(row) and 0.85 <= offsets[b - 1] - offsets[a] <= 3.4
                    and abs((offsets[b - 1] + offsets[a]) / 2) <= 1.9
                ]
                if len(bands) == 1:
                    a, b = bands[0]
                    observed.append((offsets[b - 1] + offsets[a]) * radius / (2 * vertical))
            if len(observed) >= 3:
                estimates.append(np.median(observed))
    # The two elevations bracket the admissible height. Never extrapolate
    # outside them to accommodate a poorly registered training-free view.
    if len(estimates) >= 3:
        return np.clip(np.median(estimates), 0.0, side_offset)
    return side_offset / 2


def recover_parallel_tips(field, grid, views, cameras, bindings=None):
    # Two long separate strips in both horizontal views constrain thin projecting
    # members even when frontal views superimpose them on the main body.
    xs, ys, zs = grid[:, 0, 0, 0], grid[0, :, 0, 1], grid[0, 0, :, 2]
    step = np.ptp(ys) / (len(ys) - 1)
    hits = []
    plan_rows = []
    sample_x = np.linspace(xs[0], xs[-1], 4 * (len(xs) - 1) + 1)
    for y in ys:
        points = np.column_stack((sample_x, np.full_like(sample_x, y), np.zeros_like(sample_x)))
        segments = []
        for k in ("top", "bottom"):
            distance = silhouette_samples(points, views[k].distance, cameras[k])
            runs = run_indices(distance > 0, 4)
            if len(runs) != 2:
                break
            seg = np.array([(sample_x[a], sample_x[b - 1]) for a, b in runs])
            widths = np.diff(seg)[:, 0]
            if (
                max(widths) > 0.23 * np.ptp(xs)
                or min(widths) < 0.025 * np.ptp(xs)
                or max(widths) > 2 * min(widths)
            ):
                break
            if seg[1, 0] - seg[0, 1] < 0.06 * np.ptp(xs):
                break
            segments.append(seg)
        if len(segments) != 2 or np.max(
            np.abs(segments[0] - segments[1])
        ) > 0.13 * np.ptp(xs):
            hits.append(None)
            plan_rows.append(None)
        else:
            hits.append((segments[0] + segments[1]) / 2)
            plan_rows.append(segments)
    count = 0
    for a, b in run_indices([h is not None for h in hits]):
        if b - a < 0.1 * len(ys) or min(a, len(ys) - b) > 0.10 * len(ys):
            continue
        distal_at_start = a < len(ys) - b
        end = a if distal_at_start else b - 1
        direction = -1 if distal_at_start else 1
        # The distance image has a padded boundary. Direct evidence from both
        # native plans can support the last one or two tip sections beyond it.
        for _ in range(2):
            i = end + direction
            if not 0 < i < len(ys) - 1:
                break
            points = np.column_stack((sample_x, np.full_like(sample_x, ys[i]), np.zeros_like(sample_x)))
            bands = []
            for role in ("top", "bottom"):
                contrast, floor = views[role].matte_evidence(cameras[role].project(points)[0])
                runs = run_indices(contrast > max(floor, 0.50 * contrast.max()), 4)
                if len(runs) != 2:
                    break
                edges = np.array([(sample_x[l], sample_x[h - 1]) for l, h in runs])
                if np.max(np.abs(edges - hits[end])) > 2 * step:
                    break
                bands.append(edges)
            if len(bands) != 2:
                break
            hits[i], plan_rows[i] = np.mean(bands, axis=0), bands
            end = i
        if distal_at_start:
            a = end
        else:
            b = end + 1
        # Track one material band per elevation. A soft ground shadow and the
        # far member's parallax must not add a second height to the near one.
        sample_z = np.linspace(zs[0], zs[-1], (len(zs) - 1) * 8 + 1)
        samples = []
        side_rows = {"left": [], "right": []}
        band_offsets = {"left": [], "right": []}
        for iy in range(a, b):
            pts = np.column_stack(
                (np.zeros_like(sample_z), np.full_like(sample_z, ys[iy]), sample_z)
            )
            side = []
            for k in ("left", "right"):
                camera, view = cameras[k], views[k]
                contrast, floor = view.matte_evidence(camera.project(pts)[0])
                # Relative contrast permits light objects on dark backdrops.
                profile = contrast > max(floor, 0.54 * contrast.max())
                runs = run_indices(profile, 2)
                if not 1 <= len(runs) <= 2:
                    continue
                if sample_z[runs[-1][1] - 1] - sample_z[runs[0][0]] >= 0.095 * np.ptp(
                    zs
                ):
                    continue
                low, high = runs[0]
                bounds = np.array([sample_z[low], sample_z[high - 1]])
                side.append(bounds)
                side_rows[k].append((iy, bounds))
                if len(runs) == 2:
                    far_lo, far_hi = runs[1]
                    far = sample_z[[far_lo, far_hi - 1]]
                    # Separate images of the two strips must be comparably thick.
                    ratio = np.ptp(far) / max(np.ptp(bounds), 1e-9)
                    if 0.5 <= ratio <= 2.0:
                        band_offsets[k].append((far.mean() - bounds.mean()) / 2)
            if side:
                bounds = np.median(side, axis=0)
                if bounds.mean() < zs[0] + 0.29 * np.ptp(zs):
                    samples.append((iy, bounds))
        if len(samples) < 0.70 * (b - a):
            continue
        # Side views with a slight elevation show both members. The lower band
        # is the near member projected below the common plane. For matching
        # offsets in opposing views use their mid-plane for geometry, while
        # retaining the original visible band coordinates for color transfer.
        plane_offset = 0.0
        if all(len(rows) >= max(4, 0.22 * (b - a)) for rows in band_offsets.values()):
            offsets = np.array([np.median(rows) for rows in band_offsets.values()])
            if np.ptp(offsets) < step and all(
                np.median(np.abs(rows - center)) < step
                for rows, center in zip(band_offsets.values(), offsets)
            ):
                plane_offset = np.mean(offsets)
        # A tapered member has continuous longitudinal faces. Robustly fit
        # both faces across the measured length so a local merge of projection
        # bands cannot introduce a ledge or an almost detached end cap.
        indices = np.array([i for i, _ in samples])
        measured = np.array([v for _, v in samples])
        t = (indices - a) / max(1, b - a - 1)
        design = np.column_stack((np.ones_like(t), t))
        weights = np.ones_like(t)
        for _ in range(4):
            line = np.linalg.lstsq(
                design * weights[:, None], measured * weights[:, None], rcond=None
            )[0]
            residual = np.max(np.abs(design @ line - measured), axis=1)
            weights = np.minimum(
                1,
                max(0.55 * step, 1.5 * np.median(residual))
                / np.maximum(residual, 1e-10),
            )
        if np.quantile(residual, 0.75) > max(2 * step, 0.02 * np.ptp(zs)):
            continue
        fitted_heights = []
        for iy in range(a, b):
            lo, hi = line[0] + (iy - a) / max(1, b - a - 1) * line[1]
            # Resolve the local bevel instead of inflating the entire nose
            # to fit the deeper shank. The global fit spans occluded sections.
            near = (np.abs(indices - iy) <= 4) & (residual <= max(2 * step, 0.02 * np.ptp(zs)))
            if near.sum() >= 4:
                local = np.column_stack((np.ones(near.sum()), indices[near] - iy))
                lo, hi = np.linalg.lstsq(local, measured[near], rcond=None)[0][0]
            mid = (lo + hi) / 2
            half = max(0.7 * step, (hi - lo) / 2 + 0.12 * step)
            fitted_heights.append([mid - half, mid + half])
        fitted_heights = np.array(fitted_heights)
        plane_offset = oblique_tip_offset(
            ys[a:b], np.array(hits[a:b]), fitted_heights, distal_at_start, views, cameras, plane_offset
        )
        fitted_heights += plane_offset
        for iy, (lo, hi) in enumerate(fitted_heights, a):
            zdist = np.minimum(zs - lo, hi - zs)
            # Keep the measured width of the end cap. A one-sided median at
            # the nose replaces its narrow outline with a wider interior row.
            radius = min(2, iy - a, b - 1 - iy)
            xr = np.median(hits[iy - radius : iy + radius + 1], axis=0)
            xdist = np.maximum.reduce(
                [np.minimum(xs - start, end - xs) for start, end in xr]
            )
            field[:, iy, :] = np.minimum(xdist[:, None], zdist[None, :]) / step
            count += 1
        if bindings is not None:
            plans = np.asarray(plan_rows[a:b])
            sides = {}
            for role, rows in side_rows.items():
                if len(rows) < (b - a) * 0.5:
                    continue
                row_ids, values = zip(*rows)
                sides[role] = np.column_stack(
                    [
                        np.interp(np.arange(a, b), row_ids, band)
                        for band in np.array(values).T
                    ]
                )
            bindings.setdefault("tips", []).append(
                (
                    ys[a:b].copy(),
                    np.asarray(hits[a:b]),
                    np.asarray(fitted_heights),
                    {"top": plans[:, 0], "bottom": plans[:, 1]},
                    sides,
                )
            )
    return count


def measured_axial_layer(
    side_color,
    side,
    face_color,
    face,
    rails,
    end,
    direction,
    start_height,
    outline=None,
):
    """Find a contrasting distal material in both side and axial projections."""
    height, depth = side.shape
    width = face.shape[1]
    z, y = np.ogrid[:height, :depth]
    distal = (y - end) * direction
    domain = (z < min(start_height, height * 0.48)) & (z > 0.09 * height)
    out = side & domain & (distal > 0.035 * depth) & (distal < 0.23 * depth)
    core = side & domain & (distal < -0.025 * depth) & (distal > -0.18 * depth)
    if min(out.sum(), core.sum()) < 12:
        return None

    def chroma(colors):
        return colors - colors.mean(axis=-1, keepdims=True)

    cs, cf = chroma(side_color), chroma(face_color)
    distal_color, main_color = np.median(cs[out], axis=0), np.median(cs[core], axis=0)
    delta = distal_color - main_color
    if np.linalg.norm(delta) < 3.0:
        return None

    def similar(colors):
        return (colors - main_color) @ delta > 0.45 * (delta @ delta)

    side_hits = out & similar(cs)
    runs = run_indices(side_hits.sum(axis=1) >= 2, 3)
    if not runs:
        return None
    lo, hi = max(runs, key=lambda row: row[1] - row[0])
    if not 0.075 * height < hi - lo < 0.32 * height:
        return None
    # The axial image gives the outline including holes. Only its position
    # along the viewing axis comes from the side image.
    xx = np.arange(width)
    central = (xx > rails[0, 1] + 0.08 * width) & (xx < rails[1, 0] - 0.08 * width)
    mask = (
        face
        & central[None, :]
        & (z > lo - 0.13 * height)
        & (z < hi + 0.08 * height)
        & similar(cf)
    )
    mask &= ~dilate(~face) | ((cf - main_color) @ delta > 0.67 * (delta @ delta))
    if outline is not None:
        # A highlight can lose the material hue and approach the matte color.
        # Grow from identified material along a measured foreground span only;
        # preserve gaps open to the background and avoid extending into the shaft.
        contrast, noise = outline
        supported = (contrast > noise) & central[None, :]
        for iz in np.flatnonzero(mask.any(axis=1)):
            for first, last in run_indices(supported[iz], 2):
                seed = mask[iz, first:last]
                if seed.mean() >= 0.38:
                    pale = contrast[iz, first:last] < max(72, 4 * noise)
                    mask[iz, first:last] |= pale
    has = run_indices(mask.sum(axis=1) >= 2, 3)
    if not has:
        return None
    a, b = max(has, key=lambda row: np.sum(mask[row[0] : row[1]]))
    if not 0.07 * height < b - a < 0.33 * height:
        return None
    mask[:a] = False
    mask[b:] = False
    if outline is not None:
        # Follow the converging contour past the last chromatic seed. A thin
        # pin or the frame beneath it must not be absorbed into the blade.
        core = np.flatnonzero(mask[a])
        if len(core):
            tip_width = core[-1] - core[0] + 1
            for row in range(a - 1, max(-1, a - 1 - max(2, round(0.12 * (b - a)))), -1):
                spans = [
                    (i, j)
                    for i, j in run_indices(supported[row], 2)
                    if i <= core[-1]
                    and j > core[0]
                    and 0.25 * tip_width <= j - i <= len(core) + 2
                ]
                if len(spans) != 1:
                    break
                i, j = spans[0]
                mask[row, i:j] = True
                core = np.arange(i, j)
                a = row
    # Keep connected material near the shared axis; image noise on the frame
    # must not become free-floating triangles. Fill only subpixel pinholes.
    mask = ~dilate(~dilate(mask))
    mask = largest_component(mask, require_isolated=False)
    if mask.sum() < 30 or mask.sum() > 0.13 * height * width:
        return None
    extent = np.flatnonzero(side_hits[lo:hi].any(axis=0))
    if len(extent) < 2:
        return None
    # Surface depth varies with the measured section. Map axial and side
    # row ranges by their extrema; independently framed sources differ in elevation.
    bounds = []
    for iz in range(a, b):
        other = int(round(lo + (iz - a) / (b - a) * (hi - lo - 1)))
        selected = np.nonzero(side_hits[max(lo, other - 1) : min(hi, other + 2)])[1]
        if not len(selected):
            selected = extent
        bounds.append(np.quantile(selected, [0.15, 0.85]))
    bounds = np.array(bounds)
    # Sample noise in a thin side profile becomes ridges across the whole axial
    # face. Smooth only the observed depth tracks, leaving the axial contour intact.
    radius = max(1, min(3, round(0.05 * len(bounds))))
    kernel = np.arange(1, radius + 2, dtype=float)
    kernel = np.r_[kernel, kernel[-2::-1]]
    bounds = np.column_stack(
        [
            np.convolve(
                np.pad(track, radius, mode="edge"), kernel / kernel.sum(), mode="valid"
            )
            for track in bounds.T
        ]
    )
    return a, b, silhouette_distance(mask), bounds


def attach_observed_axial_layer(
    field, grid, layer, side, opposite, main, axis_center, direction
):
    """Connect the hub only where the gap is actually occupied in both side images."""
    low, high, material, depths = layer
    xs, ys, zs = grid[:, 0, 0, 0], grid[0, :, 0, 1], grid[0, 0, :, 2]
    step = np.max(grid[1, 1, 1] - grid[0, 0, 0])
    edge = int(round(main[1] if direction > 0 else main[0]))
    radial_span = np.flatnonzero((material > 0).any(axis=0))
    if len(radial_span) < 5:
        return
    diameter = xs[radial_span[-1]] - xs[radial_span[0]]
    candidates = []
    for iz in range(low + (high - low) // 4, high - (high - low) // 5):
        depth = int(round(depths[iz - low].mean()))
        left, right = sorted((edge, depth))
        if (
            left == right
            or not (material[iz, max(0, axis_center - 2) : axis_center + 3] > 0).any()
        ):
            continue
        occupied = side[:, left : right + 1].mean(axis=1) >= 0.93
        # The other side need only support the connector within its measured
        # row uncertainty; both elevations can see a different part of the hub.
        uncertainty = max(1, int(round(0.018 * len(zs))))
        visible = opposite[:, left : right + 1].mean(axis=1) > 0.85
        corroborated = (
            np.convolve(visible.astype(int), np.ones(2 * uncertainty + 1), mode="same")
            > 0
        )
        runs = [
            (start, h)
            for start, h in run_indices(occupied & corroborated, 2)
            if start <= iz < h
        ]
        if not runs:
            continue
        start, stop = runs[0]
        radius = min(
            0.12 * diameter, max(0, min(zs[iz] - zs[start], zs[stop - 1] - zs[iz]))
        )
        if radius >= 1.25 * step:
            candidates.append(
                (
                    radius - 0.15 * abs(zs[iz] - (zs[low] + zs[high - 1]) * 0.5),
                    radius,
                    iz,
                    depth,
                )
            )
    if not candidates:
        return
    _, radius, iz, depth = max(candidates)
    # Overlap the two observed solids by one radius so the mesh has continuous
    # topology through the bearing after voxelization and adaptive triangulation.
    start_y, end_y = sorted(
        (ys[edge] - direction * radius * 1.6, ys[depth] + direction * radius * 0.55)
    )
    radial = (
        radius - np.hypot(xs[:, None] - xs[axis_center], zs[None, :] - zs[iz])
    ) / step
    for iy in np.flatnonzero((ys >= start_y - step) & (ys <= end_y + step)):
        axial = min(ys[iy] - start_y, end_y - ys[iy]) / step
        field[:, iy, :] = np.maximum(field[:, iy, :], np.minimum(radial, axial))


def refine_axial_tip(layer, view, camera, xs, zs):
    """Resolve a taper using the native axial matte where the material loses its hue."""
    low, high, material, depths = layer
    anchor = min(high - 1, low + max(3, round(0.16 * (high - low))))
    runs = run_indices(material[anchor] > 0)
    if len(runs) != 1:
        return layer
    left, right = runs[0]
    width = right - left
    base_width = np.count_nonzero(material[low] > 0)
    if width < 5 or not 0 < base_width < 0.8 * width:
        return layer

    # Supersample only the cap. Use real pixels and preserve negative space around it.
    scale = 4
    pad = max(3, width // 3)
    first_x, last_x = max(0, left - pad), min(len(xs) - 1, right + pad)
    bottom = max(0, low - max(4, round(0.16 * (high - low))))
    x = np.linspace(xs[first_x], xs[last_x], (last_x - first_x) * scale + 1)
    z = np.linspace(zs[bottom], zs[anchor], (anchor - bottom) * scale + 1)
    points = np.zeros((len(z), len(x), 3))
    points[..., 0], points[..., 2] = x[None, :], z[:, None]
    contrast, noise = view.matte_evidence(camera.project(points)[0])
    supported = contrast > (noise if view.alpha is not None else 2 * noise)
    # A specular highlight can contain an actual background-colored region. Only
    # its previously measured interior can bridge two spans on the same blade.
    zi = bottom + np.rint(np.arange(len(z)) / scale).astype(int)
    xi = first_x + np.rint(np.arange(len(x)) / scale).astype(int)
    supported |= material[zi[:, None], xi] > 1.5
    section = np.zeros_like(supported)
    a, b = (left - first_x) * scale, (right - first_x) * scale
    narrow_start = None
    for row in range(len(z) - 1, -1, -1):
        spans = [(i, j) for i, j in run_indices(supported[row], 2)
                 if j > a - scale and i < b + scale]
        if not spans:
            break
        first, last = spans[0][0], spans[-1][1]
        if first < a - 2 * scale or last > b + 2 * scale:
            break
        for (_, end), (start, _) in zip(spans, spans[1:]):
            if start - end > scale and not np.all(material[zi[row], xi[end:start]] > 0):
                # Do not bridge a background gap that is also open in the coarse mask.
                return layer
        if last - first <= 0.18 * width * scale:
            if narrow_start is None:
                narrow_start = row
            elif narrow_start - row >= scale:
                # A sustained slender continuation is a separate feature (e.g. a
                # support pin), not evidence for extending the edge of this cap.
                section[row:narrow_start + 1] = False
                break
        else:
            narrow_start = None
        section[row, first:last] = True
        a, b = first, last
    rows = np.flatnonzero(section.any(axis=1))
    if not len(rows) or bottom + rows[0] / scale >= low:
        return layer
    # Give the mesher the exterior distance too, so interpolation below the last
    # observed row locates the surface instead of truncating it at a voxel centre.
    result = material.copy()
    distance = silhouette_distance(section)[::scale, ::scale] / scale
    result[bottom:anchor, first_x:last_x + 1] = distance[:-1]
    new_low = max(bottom, bottom + int(rows[0]) // scale - 1)
    extended = np.pad(depths, ((low - new_low, 0), (0, 0)), mode="edge")
    return new_low, high, result, extended


def constrain_framed_body(field, grid, views, cameras, bindings=None, *, resolve_tip=True):
    """Separate a suspended central body from two persistent slender outer posts."""
    xs, ys, zs = grid[:, 0, 0, 0], grid[0, :, 0, 1], grid[0, 0, :, 2]
    spacing = np.max(grid[1, 1, 1] - grid[0, 0, 0])

    def profiles(role, coords, axis):
        points = np.zeros((len(zs), len(coords), 3))
        points[..., axis] = coords
        points[..., 2] = zs[:, None]
        return views[role].pixel(cameras[role].project(points)[0])

    front_color, front = profiles("front", xs, 0)
    back_color, back = profiles("back", xs, 0)
    side_color, side = profiles("left", ys, 1)
    rows = []
    for face, reverse, elevation in zip(front, back, side):
        runs = run_indices(face)
        opposing = run_indices(reverse)
        depth = run_indices(elevation)
        if len(runs) != 3 or len(opposing) != 3 or len(depth) != 2:
            rows.append(None)
            continue
        outer = np.array([runs[0], runs[-1]])
        widths = np.diff(outer)[:, 0]
        lengths = np.diff(depth)[:, 0]
        j = lengths.argmin()
        if (
            widths.max() > 0.12 * len(xs)
            or widths.min() < 0.025 * len(xs)
            or outer[1, 0] - outer[0, 1] < 0.48 * len(xs)
            or np.abs(outer - np.array([opposing[0], opposing[-1]])).max()
            > 0.06 * len(xs)
            or lengths[j] > 0.14 * len(ys)
            or lengths[1 - j] < lengths[j] * 1.6
        ):
            rows.append(None)
            continue
        rows.append((outer, depth[j], depth[1 - j]))
    runs = run_indices([r is not None for r in rows])
    if not runs:
        return
    a, b = max(runs, key=lambda pair: pair[1] - pair[0])
    if b - a < 0.10 * len(zs):
        return
    samples = rows[a:b]
    rails = np.array([r[0] for r in samples])
    posts = np.array([r[1] for r in samples])
    if np.ptp(rails, axis=0).max() > 0.04 * len(xs) or np.ptp(
        posts, axis=0
    ).max() > 0.045 * len(ys):
        return
    rails = np.rint(np.median(rails, axis=0)).astype(int)
    post = np.rint(np.median(posts, axis=0)).astype(int)
    main = np.median([r[2] for r in samples], axis=0)
    direction = int(np.sign(main.mean() - post.mean()))
    if not direction:
        return

    # Within the isolated opening, remove false cross products of the frame
    # and body. A thin member beyond the main body uses the unobstructed axial
    # silhouette and its measured depth, rather than the full body thickness.
    def interval(coords, lo, hi):
        return np.minimum(
            coords - coords[lo] + 0.45 * spacing,
            coords[hi - 1] - coords + 0.45 * spacing,
        )

    rail_x = np.maximum.reduce([interval(xs, start, h) for start, h in rails])
    mid = (rails[0, 1] + rails[1, 0]) // 2
    end = main[1] if direction > 0 else main[0]
    axial = back if direction > 0 else front
    axial_role = "back" if direction > 0 else "front"
    axial_points = np.zeros((len(zs), len(xs), 3))
    axial_points[..., 0] = xs
    axial_points[..., 2] = zs[:, None]
    outline = views[axial_role].matte_evidence(
        cameras[axial_role].project(axial_points)[0]
    )
    layer = measured_axial_layer(
        side_color,
        side,
        back_color if direction > 0 else front_color,
        axial,
        rails,
        end,
        direction,
        a,
        outline,
    )
    tip_rows = range(0)
    if layer is not None and resolve_tip:
        original_low, high = layer[:2]
        refined = refine_axial_tip(layer, views[axial_role], cameras[axial_role], xs, zs)
        if refined is not layer:
            tip_rows = range(refined[0], original_low + max(3, round(0.16 * (high - original_low))))
            layer = refined
    if layer is not None and bindings is not None:
        low, high, mask, depths = layer
        bindings["axial"] = (
            axial_role,
            xs.copy(),
            zs[low:high].copy(),
            mask[low:high],
            np.interp(depths, np.arange(len(ys)), ys),
        )
    constrained = 0
    def measured_slice(iz):
        low, _, silhouette, depths = layer
        lower, upper = np.rint(depths[iz - low]).astype(int)
        yd = interval(ys, lower, min(len(ys), max(lower + 1, upper + 1))) / spacing
        return np.minimum(silhouette[iz, :, None], yd[None, :])

    for iz in range(len(zs)):
        x_runs = run_indices(front[iz])
        y_runs = run_indices(side[iz])
        if len(x_runs) < 2 or not y_runs:
            continue
        outer = np.array([x_runs[0], x_runs[-1]])
        if np.max(np.abs(outer - rails)) > 0.04 * len(xs):
            continue
        post_run = min(y_runs, key=lambda r: abs(np.mean(r) - post.mean()))
        if not (post_run[0] <= post.mean() < post_run[1]) or post_run[1] - post_run[
            0
        ] > 0.26 * len(ys):
            continue
        center_runs = [(start, h) for start, h in x_runs[1:-1] if start <= mid < h]
        interior = [
            r for r in y_runs if (np.mean(r) - post.mean()) * direction > 0.08 * len(ys)
        ]
        joined = np.minimum(rail_x[:, None], interval(ys, *post_run)[None, :]) / spacing
        if layer is not None and layer[0] <= iz < layer[1]:
            joined = np.maximum(joined, measured_slice(iz))
        constrained += 1
        if not interior or not center_runs:
            field[:, :, iz] = joined
            continue
        y0 = min(r[0] for r in interior)
        y1 = max(r[1] for r in interior)
        # A recurring main depth and an isolated extension distinguish the
        # blade plane from the central rounded section at this height.
        beyond = (y1 - end if direction > 0 else end - y0) > 0.045 * len(ys) and iz < a
        if beyond:
            rear = back[iz].copy()
            rear[: rails[0, 1] + 1] = False
            rear[rails[1, 0] - 1 :] = False
            cutoff = int(round(end))
            blade_lo, blade_hi = (cutoff, y1) if direction > 0 else (y0, cutoff)
            rx = np.full(len(xs), -1e3)
            for start, h in run_indices(rear, 1):
                rx = np.maximum(rx, interval(xs, start, h))
            if layer is None and blade_hi > blade_lo:
                blade = (
                    np.minimum(rx[:, None], interval(ys, blade_lo, blade_hi)[None, :])
                    / spacing
                )
                joined = np.maximum(joined, blade)
            if direction > 0:
                y1 = min(y1, cutoff + 1)
            else:
                y0 = max(y0, cutoff - 1)
        x0, x1 = center_runs[0]
        if y1 > y0:
            # Limit the core width to the solid seen in both axial views;
            # detached lobes remain confined to their measured depth.
            back_mid = [r for r in run_indices(back[iz], 1) if r[0] <= mid < r[1]]
            if beyond and back_mid:
                wa = min(
                    x1 - x0, back_mid[0][1] - back_mid[0][0], max(2, 0.52 * (y1 - y0))
                )
                x0 = max(x0, round(mid - wa / 2))
                x1 = min(x1, round(mid + wa / 2) + 1)
            xc = (xs[x0] + xs[x1 - 1]) / 2
            yc = (ys[y0] + ys[y1 - 1]) / 2
            xr = max(spacing, (xs[x1 - 1] - xs[x0] + spacing) / 2)
            yr = max(spacing, (ys[y1 - 1] - ys[y0] + spacing) / 2)
            radial = (
                (
                    1
                    - np.sqrt(
                        ((xs[:, None] - xc) / xr) ** 2 + ((ys[None, :] - yc) / yr) ** 2
                    )
                )
                * min(xr, yr)
                / spacing
            )
            joined = np.maximum(joined, radial)
        field[:, :, iz] = joined
    if layer is not None:
        # Some rows near a tapered tip no longer contain three distinct frontal
        # runs. The unobstructed axial view still observes material at these depths.
        for iz in tip_rows:
            field[:, :, iz] = np.maximum(field[:, :, iz], measured_slice(iz))
        _, opposite = profiles("right", ys, 1)
        attach_observed_axial_layer(
            field, grid, layer, side, opposite, main, mid, direction
        )
    return constrained


def resolve_leading_frame(field, grid, views, cameras):
    """Trace a perforated plate at the measured root of parallel cantilevers."""
    xs, ys, zs = grid[:, 0, 0, 0], grid[0, :, 0, 1], grid[0, 0, :, 2]
    nx, ny, nz = field.shape
    # The fork ends, the front edge of the perforated plate and the taller mast
    # form successively deeper contours in a lateral elevation.
    occ = field > 0
    slim = occ.any(axis=(0, 2)) & ~occ[:, :, int(0.115 * nz) :].any(axis=(0, 2))
    runs = run_indices(slim)
    if not runs:
        return 0
    start, stop = max(runs, key=lambda v: v[1] - v[0])
    if stop - start < 0.09 * ny:
        return 0
    toward = 1 if start < ny - stop else -1
    order = np.arange(ny) if toward == 1 else np.arange(ny - 1, -1, -1)
    y = ys[order]
    pts = np.zeros((nz, ny, 3))
    pts[..., 1] = y
    pts[..., 2] = zs[:, None]
    _, side = views["left"].pixel(cameras["left"].project(pts)[0])
    lead = np.argmax(side, axis=1)
    lower = lead[int(0.14 * nz) : int(0.40 * nz)]
    upper = lead[int(0.60 * nz) : int(0.87 * nz)]
    if np.ptp(lower) > 0.035 * ny or np.ptp(upper) > 0.055 * ny:
        return 0
    lo = int(round(np.median(lower)))
    behind = int(round(np.median(upper)))
    if not 0.015 * ny < behind - lo < 0.115 * ny:
        return 0
    near = (np.abs(lead - lo) <= max(2, 0.02 * ny)) & side.any(axis=1)
    bands = run_indices(near)
    if not bands:
        return 0
    base, roof = max(bands, key=lambda v: v[1] - v[0])
    if roof - base < 0.22 * nz:
        return 0
    role = "front" if toward == 1 else "back"
    pts = np.zeros((nz, nx, 3))
    pts[..., 0] = xs
    pts[..., 2] = zs[:, None]
    rgb, fg = views[role].pixel(cameras[role].project(pts)[0])
    interior = slice(round(0.14 * nx), round(0.86 * nx))
    color = np.median(rgb[:, interior], axis=1)
    delta = np.max(np.abs(rgb - color[:, None, :]), axis=2)
    stable = ((delta[:, interior] < 17) & fg[:, interior]).mean(axis=1) > 0.72
    stable[: max(0, base - 1)] = False
    stable[min(nz, roof + int(nz * 0.035)) :] = False
    horizontal = [(a, b) for a, b in run_indices(stable, 1) if b - a <= 0.095 * nz]
    if len(horizontal) < 2:
        return 0
    metal = np.median(np.concatenate([color[a:b] for a, b in horizontal]), axis=0)
    match = (np.max(np.abs(rgb - metal), axis=2) < 24) & fg
    horiz = []
    plate = np.zeros((nz, nx), bool)
    for a, b in horizontal:
        if np.max(np.abs(np.median(color[a:b], axis=0) - metal)) > 25:
            continue
        r = np.flatnonzero(match[a:b].mean(axis=0) > 0.5)
        if len(r) < 0.55 * nx:
            continue
        left, right = np.quantile(r, [0.02, 0.98]).astype(int)
        plate[a:b, left : right + 1] = True
        horiz.append((a, b))
    if len(horiz) < 2:
        return 0
    bottom, top = horiz[0][0], horiz[-1][1]
    if top - bottom < 0.2 * nz:
        return 0
    vertical = match[bottom:top].mean(axis=0) > 0.77
    for a, b in run_indices(vertical, 1):
        if b - a <= 0.13 * nx:
            plate[base:top, a:b] = True
    # Foot-to-upright contact belongs to the two measured tip intervals.
    tip_idx = (start + stop) // 2
    feet = run_indices(occ[:, tip_idx, :].any(axis=1))
    if len(feet) != 2:
        return 0
    for a, b in feet:
        connected = match[:, a:b].mean(axis=1) > 0.68
        runs = [
            r for r in run_indices(connected) if r[0] < base + 0.07 * nz and r[1] > base
        ]
        hi = max([r[1] for r in runs], default=bottom)
        plate[base : min(hi, top), a:b] = True
    mask = silhouette_distance(plate).T
    # Signed distance in grid cells keeps edges sharp on triangulation. Retain
    # the genuine upper mast and the two cantilevers below the side-view step.
    near_id = max(1, lo - 1)
    for j in range(near_id, behind):
        signed_depth = min(j - near_id + 0.5, behind - j - 0.5)
        field[:, order[j], base:top] = np.minimum(mask[:, base:top], signed_depth)
    return len(horiz)


def loft_image(view):
    """Return native working pixels in the same crop as the geometry matte."""
    xy = np.rint(np.linspace(view.box[1], view.box[3], view.crop.shape[0])).astype(int)
    sample = view.rgb[:: view.step, :: view.step, :3]
    return sample[
        np.clip(xy, 0, len(sample) - 1), view.box[0] : view.box[2] + 1
    ].astype(float)


def loft_pigment(view, hue):
    color = loft_image(view)
    chroma = color - color.mean(axis=2, keepdims=True)
    projection = chroma @ hue
    return (
        view.crop
        & (projection > 8)
        & (projection > 0.68 * np.linalg.norm(chroma, axis=2))
    )


def column_limits(mask):
    valid = mask.any(axis=0)
    denom = max(1, mask.shape[0] - 1)
    first = mask.argmax(axis=0) / denom
    last = 1 - mask[::-1].argmax(axis=0) / denom
    return first, last, valid


def loft_sample(values, valid, at, radius=0.012):
    # Reject independent one-pixel markings and interpolate only between supported columns.
    samples = np.arange(len(values)) / (len(values) - 1)
    known = np.flatnonzero(valid)
    if not len(known):
        raise ValueError("Missing observed section")
    med = [
        np.median(values[valid & (np.abs(samples - x) <= radius)])
        if np.any(valid & (np.abs(samples - x) <= radius))
        else np.nan
        for x in at
    ]
    return np.where(np.isfinite(med), med, np.interp(at, samples[known], values[known]))


def raised_outline(view):
    rgb = loft_image(view)
    h, w = view.crop.shape
    wide = np.where(view.crop.mean(axis=1) > 0.17)[0]
    if not len(wide) or not 0.06 * h < wide[0] < 0.42 * h:
        return None
    roof = wide[0]
    if np.quantile(view.crop[: max(1, roof - 2)].mean(axis=1), 0.9) > 0.05:
        return None
    lum = rgb.mean(axis=2)
    roof_color = np.median(
        lum[roof : roof + max(2, round(0.035 * h))][
            view.crop[roof : roof + max(2, round(0.035 * h))]
        ]
    )
    rows = np.arange(roof + 2, min(h, roof + int(0.14 * h)))
    light = np.sum((lum[rows] > roof_color + 28) & view.crop[rows], axis=1)
    light = light / np.maximum(view.crop[rows].sum(axis=1), 1)
    transition = rows[(light > 0.22) & (rows - roof >= 0.018 * h)]
    if not len(transition) or transition[0] - roof < 0.016 * h:
        return None
    return roof / (h - 1), transition[0] / (h - 1), float(roof_color)


def observed_deck_posts(
    views, length, beam, station, rail, rail_depth, cabin, orientations, plan_flip
):
    """Confirm a small raised side feature with a compact, aligned mark in the plan."""
    n = 301
    u, d = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    upper = np.interp(u, station, rail)
    outside = (u < cabin[0] - 0.02) | (u > cabin[1] + 0.02)
    sides = []
    for k in ("left", "right"):
        rgb, fg = views[k].pixel(
            np.stack((1 - u if orientations[k] else u, d), axis=-1)
        )
        sides.append(
            fg
            & (rgb.mean(axis=-1) < 140)
            & (d > upper - 0.13)
            & (d < upper + 0.02)
            & outside
        )
    # Allow front/back parallax between the two side elevations without merging unrelated stations.
    step = n - 1
    spans = []
    for side in sides:
        height = np.where(side, d, np.inf).min(axis=0)
        projection = np.interp(u[0], station, rail) - height
        spans.append(
            [
                (lo, hi)
                for lo, hi in run_indices(projection > 0.014, 2)
                if 0.014 < (hi - lo) / step < 0.08
            ]
        )
    if not spans[0] or not spans[1]:
        return []
    top = views["top"]
    top_rgb = loft_image(top)
    vertical, flip = plan_flip["top"]
    if vertical:
        top_rgb = top_rgb.transpose(1, 0, 2)
    if flip:
        top_rgb = top_rgb[:, ::-1]
    grey = top_rgb.mean(axis=2)
    h, w = grey.shape
    t = np.linspace(0, 1, w)
    cross = np.linspace(-0.5, 0.5, h)
    if (not vertical and flip) or (vertical and not flip):
        # Top image row increases toward -X at yaw -90.
        cross = -cross
    # Search for a compact cap with consistent local contrast around its perimeter.
    # A straight line or a specular edge fails the radial contrast criterion.
    rings = []
    accepted = []
    for lo, hi in spans[0]:
        mid = (lo + hi - 1) / 2 / step
        matches = [
            (a, b) for a, b in spans[1] if abs((a + b - 1) / 2 / step - mid) < 0.045
        ]
        if not matches:
            continue
        a, b = min(matches, key=lambda p: abs((p[0] + p[1] - 1) / 2 / step - mid))
        mid = (mid + (a + b - 1) / 2 / step) / 2
        radius = ((hi - lo) + (b - a)) / 4 / step * length
        if radius <= 0:
            continue
        col = np.flatnonzero(abs(t - mid) < 0.047)
        if not len(col):
            continue
        scores = np.zeros_like(grey)
        for factor in (0.66, 1.0, 1.5, 1.9):
            r = max(2, round(radius * factor * w / length))
            base = (
                grey
                + np.roll(grey, 1, axis=1)
                + np.roll(grey, -1, axis=1)
                + np.roll(grey, 1, axis=0)
                + np.roll(grey, -1, axis=0)
            ) / 5
            outer = np.stack(
                [
                    np.roll(
                        base,
                        (
                            round(1.5 * r * np.sin(theta)),
                            round(1.5 * r * np.cos(theta)),
                        ),
                        axis=(0, 1),
                    )
                    for theta in np.linspace(0, 2 * np.pi, 12, endpoint=False)
                ]
            )
            delta = base[None] - outer
            scores = np.maximum(
                scores,
                np.maximum(
                    np.quantile(delta, 0.22, axis=0), np.quantile(-delta, 0.22, axis=0)
                ),
            )
        plan = top.crop.T if vertical else top.crop
        if flip:
            plan = plan[:, ::-1]
        yl, yr, ok = column_limits(plan)
        yy = np.arange(h)[:, None] / (h - 1)
        supported = (
            ok
            & (yy > yl + radius / beam * 1.8)
            & (yy < yr - radius / beam * 1.8)
            & (abs(t - mid) < 0.047)
        )
        scores = np.where(supported, scores, 0)
        # Require the side cap to be present in both directions in a compatible height range.
        depths = []
        for m, ab in zip(sides, [(lo, hi), (a, b)]):
            rows = np.where(m[:, ab[0] : ab[1]])[0]
            depths.append(np.quantile(rows, 0.03) / step)
        if abs(depths[0] - depths[1]) > 0.038:
            continue
        top_depth = np.mean(depths)
        found = []
        peak = scores.max()
        for _ in range(3):
            iy, ix = np.unravel_index(np.argmax(scores), scores.shape)
            if scores[iy, ix] < max(22, peak * 0.70):
                break
            wx = cross[iy] * beam
            wy = (t[ix] - 0.5) * length
            if any(
                np.hypot(wx - x, wy - y) < 2.5 * max(radius, r) for x, y, r in accepted
            ):
                scores[
                    (cross[:, None] - cross[iy]) ** 2 * beam**2
                    + (t - t[ix]) ** 2 * length**2
                    < (3 * radius) ** 2
                ] = 0
                continue
            if any(abs(wx - v) < radius * 2.8 for v in found):
                scores[iy, ix] = 0
                continue
            found.append(wx)
            wy = (t[ix] - 0.5) * length
            base_z = 1 - (np.interp(t[ix], station, rail) + rail_depth + 0.001)
            cap_z = 1 - top_depth
            if cap_z <= base_z:
                continue
            # Measure the local cap radius against the side silhouette. Use the photo's
            # repeated cap/stem section when there are enough distinct source rows.
            depths_used = np.linspace(
                top_depth, min(np.interp(mid, station, rail), top_depth + 0.085), 8
            )
            radii = []
            for dep in depths_used:
                observed = []
                row = np.clip(round(dep * step), 0, step)
                for m, ab in zip(sides, [(lo, hi), (a, b)]):
                    xs = np.where(m[row, max(0, ab[0] - 1) : min(n, ab[1] + 1)])[0]
                    if len(xs) > 1:
                        observed.append((np.ptp(xs) + 1) / step * length * 0.5)
                radii.append(np.mean(observed) if observed else np.nan)
            known = np.flatnonzero(np.isfinite(radii))
            if len(known) < 3:
                continue
            radii = np.clip(
                np.interp(np.arange(len(radii)), known, np.array(radii)[known]),
                0.25 * radius,
                1.15 * radius,
            )
            theta = np.linspace(0, 2 * np.pi, 20, endpoint=False)
            ring = [
                np.c_[
                    wx + r * np.cos(theta),
                    wy + r * np.sin(theta),
                    np.full(len(theta), 1 - dep),
                ]
                for r, dep in zip(radii, depths_used)
            ]
            ring.append(
                np.c_[
                    wx + radii[-1] * np.cos(theta),
                    wy + radii[-1] * np.sin(theta),
                    np.full(len(theta), base_z),
                ]
            )
            accepted.append((wx, wy, radius))
            rings.append(ring)
            scores[
                (cross[:, None] - cross[iy]) ** 2 * beam**2
                + (t - t[ix]) ** 2 * length**2
                < (3 * radius) ** 2
            ] = 0
    return rings


def tapered_plan_sections(views, length, beam, station):
    """Measure each end independently, requiring a solid taper in both plans."""
    plans, plan_yaw, plan_flip = [], {}, {}
    for k in ("top", "bottom"):
        # A plan can be stored in either page orientation.
        v = views[k]
        vertical = v.crop.shape[0] > v.crop.shape[1]
        m = v.crop.T if vertical else v.crop
        if abs(np.log((m.shape[1] / m.shape[0]) / (length / beam))) > 0.2:
            return None
        lo, hi, valid = column_limits(m)
        width = hi - lo
        if (
            min(
                np.mean(valid),
                np.sum(m) / np.sum((1 + width * (m.shape[0] - 1))[valid]),
            )
            < 0.92
        ):
            return None
        left, right = [
            np.median(width[(station0 * m.shape[1]).astype(int)])
            for station0 in (np.linspace(0.04, 0.14, 9), np.linspace(0.86, 0.96, 9))
        ]
        if min(left, right) > 0.72 * max(left, right):
            return None
        flip = right < left
        plan_flip[k] = (vertical, flip)
        if vertical:
            # Top image rows advance towards -Y, bottom rows advance towards +Y.
            plan_yaw[k] = (0 if flip else 180) if k == "top" else (180 if flip else 0)
        else:
            plan_yaw[k] = -90 if flip else 90
        measured = loft_sample(
            width, valid, 1 - station if flip else station, radius=0.003
        )
        plans.append(measured)
    if np.mean(np.abs(plans[0] - plans[1])) > 0.065:
        return None
    return plans, plan_yaw, plan_flip


def loft_elevations(views, raised, hue, roof_center, station):
    """Measure deck edge, paint and keel height with corresponding longitudinal stations."""
    orientations, profiles = {}, []
    for k in ("left", "right"):
        v = views[k]
        roof0, roof1, _ = raised[k]
        center_rows = slice(int(roof0 * len(v.crop)) + 1, int(roof1 * len(v.crop)))
        xroof = np.where(v.crop[center_rows])[1].mean() / (v.crop.shape[1] - 1)
        flip_side = (xroof - 0.5) * (roof_center - 0.5) < 0
        if abs((1 - xroof if flip_side else xroof) - roof_center) > 0.12:
            return None
        orientations[k] = flip_side
        pigment = loft_pigment(v, hue)
        pigment[: len(pigment) // 2] = False
        rgb = loft_image(v)
        matte = (
            v.crop & (rgb.mean(axis=2) < np.median(rgb[~v.crop]) - 31)
            if (~v.crop).any()
            else v.crop
        )
        if flip_side:
            pigment, matte = pigment[:, ::-1], matte[:, ::-1]
        paint, _, available = column_limits(pigment)
        upper, lower, seen = column_limits(matte)
        if available.mean() < 0.82:
            return None
        upper_paint = loft_sample(paint, available, station, 0.016)
        # Where the deck is exposed, its upper edge lies immediately above the long pigment band.
        gap = paint - upper
        exposed = available & seen & (gap > 0.015) & (gap < 0.15)
        if exposed.mean() < 0.27:
            return None
        column = np.linspace(0, 1, len(gap))
        # Measure local gunwale height where clear deck is visible. Its painted
        # stripe is shallower at the pointed end; a single global offset flattens it.
        offsets = []
        for t in station:
            values = gap[exposed & (abs(column - t) <= 0.06)]
            offsets.append(np.quantile(values, 0.25) if len(values) >= 5 else np.nan)
        known = np.isfinite(offsets)
        if not known.any():
            return None
        raised_edge = upper_paint - np.interp(
            station, station[known], np.array(offsets)[known]
        )
        bottom = loft_sample(lower, seen, station, 0.007)
        profiles.append((raised_edge, upper_paint, bottom))
    if orientations["left"] == orientations["right"]:
        return None
    profiles = np.asarray(profiles)
    if np.mean(np.abs(profiles[0] - profiles[1])) > 0.04:
        return None
    return orientations, profiles


def observed_center_ridge(plan, vertical):
    """Measure a continuous transverse contrast transition near a tapered plan's centerline."""
    rgb = loft_image(plan)
    mask = plan.crop
    if vertical:
        rgb, mask = rgb.transpose(1, 0, 2), mask.T
    widths, offsets = [], []
    for t in np.linspace(0.18, 0.77, 21):
        col = round(t * (mask.shape[1] - 1))
        rows = np.flatnonzero(mask[:, col])
        if len(rows) < 40:
            continue
        center = (rows[0] + rows[-1]) // 2
        half = max(8, int(0.11 * len(rows)))
        strip = np.median(
            rgb[center - half : center + half + 1, col - 2 : col + 3], axis=1
        )
        grad = np.linalg.norm(np.diff(strip, axis=0), axis=1)
        flank = np.r_[grad[: half // 2], grad[-half // 2 :]]
        strong = np.where(grad > max(12, 3 * np.median(flank)))[0]
        near = strong[np.abs(strong - half) <= 0.5 * half]
        if len(near) < 2:
            continue
        measured = (np.ptp(near) + 1) / len(rows)
        if 0.008 < measured < 0.10:
            widths.append(measured)
            offsets.append((np.mean(near) - half) / len(rows))
    if len(widths) < 15 or np.ptp(np.quantile(offsets, [0.1, 0.9])) > 0.035:
        return None
    return float(np.median(widths))


def loft_end_sections(views, hue):
    """Extract the pointed and blunt transverse body profiles below the pigment boundary."""
    levels = np.linspace(0, 1, 16)
    sections = []
    for k in ("front", "back"):
        v = views[k]
        m = loft_pigment(v, hue)
        widths = m.mean(axis=1)
        wide = np.where(widths > 0.32)[0]
        if len(wide) < len(m) * 0.10:
            return None
        # Keep the V apex from the frontal elevation; exclude detached running gear at the stern.
        lum = loft_image(v).mean(axis=2)
        strong = v.crop & (lum < np.median(lum[~v.crop]) - 60)
        left, right, rows = column_limits(strong.T)
        outline = right - left
        broad = np.where(
            rows
            & (np.arange(len(rows)) > wide[-1])
            & (outline > (0.07 if k == "front" else 0.38))
        )[0]
        z_bottom = (broad[-1] if len(broad) else wide[-1]) / (len(m) - 1)
        z_top = wide[0] / (len(m) - 1)
        shape = loft_sample(
            outline, rows, np.linspace(z_bottom, z_top, len(levels)), 0.004
        )
        sections.append(
            np.maximum.accumulate(np.clip(shape / max(shape.max(), 1e-6), 0, 1))
        )
    if sections[0][2] > 0.70 or sections[1][2] < sections[0][2] + 0.10:
        return None
    return sections


def joined_loft_deck(rings, rail, rail_depth, thickness):
    """Share actual indices at the shell, raised rim and recessed floor boundaries."""
    rings = np.asarray(rings)
    stations, n, _ = rings.shape
    half = n // 2
    vertices, shell = closed_rings(rings)
    # closed_rings has two strips per adjacent ring and two cap fans.
    # Remove only the old top deck, keeping its perimeter as the lower rim.
    side_count = (stations - 1) * n
    # Mirror the diagonal on the opposite side so paired frame vertices have
    # matching one-ring topology before a symmetric game-mesh collapse.
    index = np.arange(stations * n).reshape(stations, n)
    near = index[:-1]
    across = np.roll(near, -1, axis=1)
    reverse = np.arange(n)[None, :] >= half
    shell[:side_count] = np.where(
        reverse[:, :, None],
        np.stack((near, across, near + n), axis=-1),
        np.stack((near, across, across + n), axis=-1),
    ).reshape(-1, 3)
    shell[side_count : 2 * side_count] = np.where(
        reverse[:, :, None],
        np.stack((across, across + n, near + n), axis=-1),
        np.stack((near, across + n, near + n), axis=-1),
    ).reshape(-1, 3)
    keep = np.ones(len(shell), bool)
    keep[half - 1 : 2 * side_count : n] = False
    shell = shell[keep, ::-1]
    perimeter = np.r_[index[:, half - 1], index[::-1, half]]
    lower = vertices[perimeter]
    upper = lower.copy()
    upper[:, 2] = 1 - np.r_[rail, rail[::-1]]
    tangents = np.roll(upper[:, :2], -1, axis=0) - np.roll(upper[:, :2], 1, axis=0)
    inward = unit(np.c_[-tangents[:, 1], tangents[:, 0]])
    inner = upper.copy()
    inner[:, :2] += inward * np.minimum(thickness, 0.30 * np.abs(upper[:, 0]))[:, None]
    floor = inner.copy()
    floor[:, 2] -= rail_depth
    wall = []
    previous = perimeter
    for row in (upper, inner, floor):
        current = len(vertices) + np.arange(len(row))
        vertices = np.vstack((vertices, row))
        next_previous, next_current = np.roll(previous, -1), np.roll(current, -1)
        wall.extend(
            (
                np.stack((previous, next_previous, next_current), axis=1),
                np.stack((previous, next_current, current), axis=1),
            )
        )
        previous = current
    starboard, port = current[:stations], current[stations:][::-1]
    for strip in (
        (starboard[:-1], starboard[1:], port[1:]),
        (starboard[:-1], port[1:], port[:-1]),
    ):
        shell = np.vstack((shell, np.stack(strip, axis=1)))
    wall = np.vstack(wall)
    return (
        vertices,
        np.vstack((shell, wall)),
        [("Hull", len(shell)), ("Deck rim", len(wall))],
    )


def evidence_loft(views):
    """Reconstruct a banded, tapered body only when paired outlines and surface layers agree."""
    roles = ("left", "right", "front", "back")
    if any(views[k].clipped for k in roles):
        return None
    length = np.mean([views[k].aspect for k in roles[:2]])
    beam = np.mean([views[k].aspect for k in roles[2:]])
    if not 1.6 < length / beam < 5:
        return None
    raised = {k: raised_outline(views[k]) for k in roles}
    if any(data is None for data in raised.values()):
        return None
    station = np.linspace(0, 1, 81)
    plan = tapered_plan_sections(views, length, beam, station)
    if plan is None:
        return None
    plans, plan_yaw, plan_flip = plan
    half = np.mean(plans, axis=0) * beam / 2
    # Determine the surface pigment from the two lower side panels, not a specified color.
    hues = []
    for k in roles[:2]:
        v = views[k]
        rgb = loft_image(v)
        region = v.crop.copy()
        region[: int(0.67 * len(region))] = region[int(0.84 * len(region)) :] = False
        pixels = rgb[region]
        if len(pixels) < 5:
            return None
        vector = np.median(pixels - pixels.mean(axis=1, keepdims=True), axis=0)
        if np.linalg.norm(vector) < 11:
            return None
        hues.append(unit(vector))
    if np.dot(*hues) < 0.91:
        return None
    hue = unit(np.mean(hues, axis=0))
    top = views["top"]
    top_rgb = loft_image(top)
    roof_luma = np.mean([raised[k][2] for k in roles[:2]])
    dark = largest_component((top_rgb.mean(axis=2) < roof_luma + 12) & top.crop, False)
    vertical, flip = plan_flip["top"]
    if vertical:
        dark = dark.T
    if flip:
        dark = dark[:, ::-1]
    lo, hi, valid = column_limits(dark)
    width = hi - lo
    good = valid & (width > 0.38) & (width < 0.99)
    if np.sum(dark) / dark.size < 0.09 or not good.any():
        return None
    xs = np.flatnonzero(good) / (dark.shape[1] - 1)
    if not 0.17 < xs[-1] - xs[0] < 0.69 or 0.43 < xs.mean() < 0.57:
        return None
    # The longitudinal roof position identifies which way each elevation faces.
    elevations = loft_elevations(views, raised, hue, xs.mean(), station)
    if elevations is None:
        return None
    orientations, profiles = elevations
    rail, height_band, bottom = profiles.mean(axis=0)
    # The broad shell continues behind narrow hanging details at the blunt end.
    # Extrapolate its observed slope and keep depressions for separate aft fittings.
    mid = (station > 0.4) & (station < 0.76)
    continuation = np.polyval(np.polyfit(station[mid], bottom[mid], 1), station)
    aft = station > 0.77
    shell_bottom = np.where(aft, np.minimum(bottom, continuation), bottom)
    shell_bottom = np.maximum(shell_bottom, rail + 0.008)
    # Each end elevation supplies an independent transverse section at its end of the loft.
    sections = loft_end_sections(views, hue)
    if sections is None:
        return None
    ridge = observed_center_ridge(views["bottom"], plan_flip["bottom"][0])
    if ridge is not None:
        # A narrow stripe alone gives no depth. Require the frontal section
        # to open into a V before letting it constrain the width of the keel.
        front = sections[0]
        slope, intercept = np.polyfit(np.arange(3, 8), front[3:8], 1)
        if slope > 0.045 and intercept < 0.13 and ridge < front[0]:
            front[:4] = np.linspace(ridge, front[3], 4)
        else:
            ridge = None
    vertices, faces, groups = [], [], []

    def add(name, rings):
        vv, ff = closed_rings(rings)
        a, b, c = vv[ff].transpose(1, 0, 2)
        if np.einsum("ij,ij->", a - vv.mean(0), np.cross(b - a, c - a)) < 0:
            ff = ff[:, ::-1]
        faces.append(ff + sum(len(chunk) for chunk in vertices))
        vertices.append(vv)
        groups.append((name, len(ff)))

    y = (station - 0.5) * length
    # Loft the full shell without using the disconnected boundary of a cast shadow.
    # Both width and keel height are sampled in physical longitudinal order.
    rings = []
    rail_depth = np.clip(np.median(height_band - rail) * 0.38, 0.004, 0.04)
    half = np.maximum(half, 0.001 * beam)
    for i, s in enumerate(station):
        w = half[i]
        fraction = np.clip((s - 0.18) / 0.70, 0, 1)
        shape = sections[0] * (1 - fraction) + sections[1] * fraction
        z_base = 1 - shell_bottom[i]
        z_paint = 1 - height_band[i]
        z_deck = 1 - rail[i] - rail_depth
        z = np.linspace(
            z_base, max(z_base + 0.002, min(z_deck - 0.001, z_paint)), len(shape)
        )
        z_deck = max(z_deck, z[-1] + 0.001)
        # The keel edge can be narrow; a finite center plate avoids collapsed end triangles.
        width = np.maximum(shape, 0.007) * w
        edge = np.c_[width, np.full(len(shape), y[i]), z]
        rim_z = z_deck
        edge = np.vstack((edge, [w, y[i], rim_z]))
        rings.append(np.vstack((edge, edge[::-1] * [-1, 1, 1])))
    vv, ff, shell_groups = joined_loft_deck(
        rings, rail, rail_depth, min(rail_depth * 0.48, beam * 0.022)
    )
    vertices.append(vv)
    faces.append(ff)
    groups.extend(shell_groups)
    # Use the measured roof footprint for rounded corners and plan asymmetry.
    col = np.flatnonzero(good)
    samples = np.linspace(col[0], col[-1], 29) / (dark.shape[1] - 1)
    top_lo = loft_sample(lo, good, samples, 0.007)
    top_hi = loft_sample(hi, good, samples, 0.007)
    loop = np.vstack((np.c_[top_hi - 0.5, samples], np.c_[top_lo - 0.5, samples][::-1]))
    xmin, ymin = loop.min(axis=0)
    xmax, ymax = loop.max(axis=0)
    unit_loop = (loop - [xmin, ymin]) / [xmax - xmin, ymax - ymin]

    def footprint(x0, x1, y0, y1, z):
        return np.column_stack(
            (
                (x0 + unit_loop[:, 0] * (x1 - x0) - 0.5) * beam,
                (y0 + unit_loop[:, 1] * (y1 - y0) - 0.5) * length,
                np.full(len(loop), z),
            )
        )

    roof0, roof1 = np.mean([raised[k][:2] for k in roles[:2]], axis=0)

    def body_box(k, depth):
        v = views[k]
        mask = v.crop
        row = int(round((len(mask) - 1) * depth))
        inds = np.where(mask[max(0, row - 1) : row + 2])[1]
        if not len(inds):
            return np.array([np.nan, np.nan])
        bounds = np.quantile(inds, [0.005, 0.995]) / (mask.shape[1] - 1)
        if orientations.get(k, k == "back"):
            bounds = 1 - bounds[::-1]
        return bounds

    base_depth = float(np.interp(xs.mean(), station, rail) + rail_depth)
    upper_depth = roof1 + 0.035
    lower_depth = base_depth - 0.085
    bboxes = []
    for depth in [base_depth + 0.005, roof1]:
        dims = []
        for pair in (roles[2:], roles[:2]):
            obs = []
            for k in pair:
                v = views[k]
                if k in roles[2:]:
                    off = raised[k][1] - roof1
                    # Some elevated end views already show the far deck at this height.
                    use_lower = min(lower_depth + off, raised[k][1] + 0.14)
                else:
                    off = 0
                    use_lower = min(lower_depth, roof1 + 0.175)
                lo_depth = upper_depth + off
                b0 = body_box(k, lo_depth)
                b1 = body_box(k, use_lower)
                obs.append(
                    b0
                    + (b1 - b0)
                    * (depth - upper_depth)
                    / max(0.025, use_lower - lo_depth)
                )
            dims.extend(np.mean(obs, axis=0))
        bboxes.append(dims)
    if not np.all(np.isfinite(bboxes)) or any(
        v[1] - v[0] < 0.20 or v[3] - v[2] < 0.12 for v in bboxes
    ):
        return None
    # A plan view of a roof can overstate its overhang relative to a separately
    # drawn elevation. Measure roof-to-wall overhang in both end views.
    roof_bounds = np.mean(
        [body_box(k, (raised[k][0] + raised[k][1]) / 2) for k in roles[2:]], axis=0
    )
    roof_bounds = (2 * roof_bounds + np.array([xmin + 0.5, xmax + 0.5])) / 3
    end_overhang = np.mean(
        [
            np.ptp(body_box(k, (raised[k][0] + raised[k][1]) / 2))
            / np.ptp(body_box(k, raised[k][1] + 0.035))
            for k in roles[2:]
        ]
    )
    if not 0.9 < end_overhang < 1.35:
        return None
    width_scale = np.ptp(roof_bounds) / (end_overhang * np.ptp(bboxes[1][:2]))
    for box in bboxes:
        middle = (box[0] + box[1]) / 2
        box[:2] = middle + (np.array(box[:2]) - middle) * width_scale
    add(
        "Cabin",
        [footprint(*box, 1 - d) for box, d in zip(bboxes, [base_depth + 0.005, roof1])],
    )
    roof_box = [*roof_bounds, ymin, ymax]
    mid_roof = roof0 + (roof1 - roof0) * 0.48
    top_box = np.array(roof_box)
    # Measure the bevel from the narrowing outer rows of the roof.
    side_boxes = [body_box(k, roof0 + 0.012) for k in roles[:2]]
    taper = np.maximum(
        0,
        np.array(
            [
                np.mean([x[0] for x in side_boxes]) - ymin,
                ymax - np.mean([x[1] for x in side_boxes]),
            ]
        ),
    )
    radius = np.clip(taper.mean() * length, 0.002, (roof1 - roof0) * 0.45)
    top_box += [radius / beam, -radius / beam, radius / length, -radius / length]
    add(
        "Roof",
        [
            footprint(*roof_box, 1 - roof1 - 0.001),
            footprint(*roof_box, 1 - mid_roof),
            footprint(*top_box, 1 - roof0),
        ],
    )
    for post in observed_deck_posts(
        views,
        length,
        beam,
        station,
        rail,
        rail_depth,
        bboxes[0][2:],
        orientations,
        plan_flip,
    ):
        add("Deck fitting", post)
    # A thin upright must be present in all the elevations. Its diameter and flared base
    # come from the paired widths above the roof; the hull intersection cannot erase it.
    theta = np.linspace(0, 2 * np.pi, 12, endpoint=False)
    mast = []
    for d in [
        roof0 + 0.001,
        roof0 * 0.91,
        roof0 * 0.85,
        roof0 * 0.75,
        roof0 * 0.40,
        0.003,
        0,
    ]:
        ranges = []
        for i, pair in enumerate((roles[2:], roles[:2])):
            data = []
            for k in pair:
                v = views[k]
                row = max(
                    0,
                    min(
                        round(d / roof0 * (raised[k][0] - 0.006) * (len(v.crop) - 1)),
                        len(v.crop) - 1,
                    ),
                )
                ids = np.flatnonzero(v.crop[row])
                if not len(ids):
                    return None
                # Reject the first pixels of the roof itself at the mast joint.
                # A thin upright has a narrow foot contiguous with its shaft.
                while row > 0 and np.ptp(ids) > 0.055 * v.crop.shape[1]:
                    row -= 1
                    ids = np.flatnonzero(v.crop[row])
                    if not len(ids):
                        return None
                bounds = (ids[[0, -1]] + [-0.45, 0.45]) / (v.crop.shape[1] - 1)
                if orientations.get(k, k == "back"):
                    bounds = 1 - bounds[::-1]
                data.append(bounds)
            ranges.append(np.mean(data, axis=0))
        (xa, xb), (ya, yb) = ranges
        mast.append(
            np.c_[
                ((xa + xb - 1) / 2 + (xb - xa) * np.cos(theta) / 2) * beam,
                ((ya + yb - 1) / 2 + (yb - ya) * np.sin(theta) / 2) * length,
                np.full(len(theta), 1 - d),
            ]
        )
    add("Mast", mast)
    aft_binding = {}
    for name, vv, ff in aft_meshes(
        views,
        length,
        beam,
        station,
        shell_bottom,
        bottom,
        orientations,
        plan_yaw["bottom"],
        aft_binding,
    ):
        faces.append(ff + sum(len(chunk) for chunk in vertices))
        vertices.append(vv)
        groups.append((name, len(ff)))
    vs, fs = np.vstack(vertices), np.vstack(faces)
    angles = {
        "front": (0, 0),
        "back": (180, 0),
        **{k: (-90 if orientations[k] else 90, 0) for k in roles[:2]},
        **{k: (v, 0) for k, v in plan_yaw.items()},
    }
    cameras = {k: Projection(vs, axes(k, *v)) for k, v in angles.items()}
    # Orthographic reference sheets can include elevated end views; register those independently.
    refine_cameras(vs, fs, {k: views[k] for k in roles[2:]}, cameras, angles)
    for k in ("left_front", "right_front"):
        v = views[k]
        target = grid_mask(v, 72)
        # The centroid of the isolated roof mast resolves left/right and discourages
        # aligning the high deck at the wrong end of a similar silhouette.
        y0 = raised_outline(v)
        if y0 is None:
            return None
        ys = np.where(v.crop[: max(1, int(y0[0] * len(v.crop) * 0.7))])[1]
        xm = ys.mean() / (v.crop.shape[1] - 1)
        mast_points = np.array(mast[-1]).mean(0)
        best = None
        for yaw in [-72, -58, -44, -30, 30, 44, 58, 72]:
            for pitch in [3, 9, 15, 21]:
                pr = Projection(vs, axes(k, yaw, pitch))
                mask = np.isfinite(raster(vs, fs, pr, target.shape)[0])
                mast_x = float(pr.project(mast_points)[0][0])
                score = (
                    intersection_over_union(mask, target)
                    - 0.65 * abs(mast_x - xm)
                    - 0.17 * abs(np.log(pr.span[0] / pr.span[1] / v.aspect))
                )
                if best is None or score > best[0]:
                    best = (score, pr, (yaw, pitch))
        _, cameras[k], angles[k] = best
    if angles["left_front"][0] * angles["right_front"][0] >= 0:
        return None
    parts = {
        "kind": "layered_loft",
        "groups": groups,
        "hull_hue": hue.tolist(),
        "aft_material_registration": aft_binding,
        "plan_sections": len(station),
        "measured_keel_width_fraction": ridge,
        "opposing_plan_width_mean_difference": float(
            np.mean(np.abs(plans[0] - plans[1]))
        ),
        "opposing_elevation_mean_difference": float(
            np.mean(np.abs(profiles[0] - profiles[1]))
        ),
    }
    return vs, fs, cameras, angles, parts


def registered_hull(views, evidence=None, bindings=None):
    # Anchor the four elevations before consulting the obliques. Reframing
    # each camera on a partially carved volume can erase extremities recursively.
    bounds = np.array(
        [
            np.mean([views[k].aspect for k in ("front", "back")]),
            np.mean([views[k].aspect for k in ("left", "right")]),
            1.0,
        ]
    )
    resolution = 320
    for v in views.values():
        v.distance = silhouette_distance(grid_mask(v, resolution))
        v.distance = np.where(observed_rows(v, resolution), v.distance, v.distance + 2)
    corners = np.array(
        [
            [x, y, z]
            for x in (-bounds[0] / 2, bounds[0] / 2)
            for y in (-bounds[1] / 2, bounds[1] / 2)
            for z in (0, 1)
        ]
    )
    coarse, origin, spacing = lattice(bounds, 87)
    roles = ("front", "back", "left", "right")

    best = None
    for side_sign in (1, -1):
        angles = {
            k: (YAWS[k] * (side_sign if k in ("left", "right") else 1), 0)
            for k in roles
        }
        cameras = {k: Projection(corners, axes(k, *angles[k])) for k in roles}
        field = carve(coarse, views, cameras, False)
        # Native tip contours belong to the final surface; small downstream
        # features must not displace the global registration of the reference set.
        constrain_framed_body(field, coarse, views, cameras, resolve_tip=False)
        field[[0, -1], :, :] = -2
        field[:, [0, -1], :] = -2
        field[:, :, [0, -1]] = -2
        vs, fs = isosurface(field, origin, spacing)
        # Surface samples retain the relationship between a source color and
        # its location. Losing that relationship flips forks and asymmetric clamps.
        tri = vs[fs]
        centers = tri.mean(axis=1)
        normal = unit(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]))
        sampled = []
        weight = []
        for k in roles:
            pr = cameras[k]
            uv, z = pr.project(centers)
            rgb, fg = views[k].pixel(uv)
            dep = raster(vs, fs, pr, (128, 128))[0]
            ij = np.clip(np.rint(uv * 127).astype(int), 0, 127)
            w = (
                np.maximum(0, normal @ pr.matrix[2]) ** 3
                * fg
                * (z >= dep[ij[:, 1], ij[:, 0]] - 0.025)
            )
            sampled.append(rgb)
            weight.append(w)
        weight = np.stack(weight, axis=1)
        confidence = weight.max(axis=1)
        ref_color = np.stack(sampled, axis=1)[np.arange(len(fs)), weight.argmax(axis=1)]
        take = np.arange(0, len(vs), max(1, len(vs) // 14000))
        selected = np.arange(0, len(fs), max(1, len(fs) // 11000))
        fits = {}
        mirrored = (
            intersection_over_union(
                grid_mask(views["left_front"], 96),
                grid_mask(views["right_front"], 96)[:, ::-1],
            )
            > 0.86
        )
        obliques = {}
        for k in ("left_front", "right_front", "top", "bottom"):
            size = 80
            target = grid_mask(views[k], size)
            if k in ("top", "bottom"):
                candidates = [(a, 0) for a in (0, 90, -90, 180)]
            else:
                candidates = [
                    (a, p)
                    for a in list(range(-75, -14, 5)) + list(range(15, 76, 5))
                    for p in (0, 5, 10, 15, 20, 25, 30)
                ]
            yy, xx = np.mgrid[:size, :size] / (size - 1)
            color, valid = views[k].pixel(np.stack((xx, yy), axis=-1))
            values = {}
            candidates_by_angle = []
            for a, p in candidates:
                pr = Projection(vs[take], axes(k, a, p))
                uv, z = pr.project(centers[selected])
                ij = np.clip(np.rint(uv * (size - 1)).astype(int), 0, size - 1)
                pixel = ij[:, 1] * size + ij[:, 0]
                dep = np.full(size * size, -np.inf)
                np.maximum.at(dep, pixel, z)
                valid_sample = (
                    (z > dep[pixel] - 0.017)
                    & (confidence[selected] > 0.1)
                    & (normal[selected] @ pr.matrix[2] > 0.22)
                    & valid[ij[:, 1], ij[:, 0]]
                )
                loss = (
                    np.mean(
                        np.minimum(
                            80,
                            np.abs(
                                ref_color[selected][valid_sample]
                                - color[ij[valid_sample, 1], ij[valid_sample, 0]]
                            ),
                        )
                    )
                    / 80
                    if valid_sample.any()
                    else 1
                )
                shape = projected_mask(vs[take], pr, size)
                s = (
                    intersection_over_union(shape, target)
                    - 0.19 * abs(np.log(pr.span[0] / pr.span[1] / views[k].aspect))
                    - 0.42 * loss
                )
                sign = int(np.sign(a)) if k.endswith("_front") else 0
                if sign and mirrored:
                    candidates_by_angle.append((s, pr, (a, p)))
                if sign not in values or s > values[sign][0]:
                    values[sign] = (s, pr, (a, p))
            fits[k] = values
            if candidates_by_angle:
                obliques[k] = candidates_by_angle
        if obliques:
            # Estimate paired azimuth and pitch jointly only if the reference silhouettes
            # support a mirrored pair. The actual photographs can still be asymmetric.
            for sg in (-1, 1):
                left_options = [v for v in obliques["left_front"] if v[2][0] * sg > 0]
                right_options = [v for v in obliques["right_front"] if v[2][0] * sg < 0]
                left, right = max(
                    ((x, y) for x in left_options for y in right_options),
                    key=lambda pair: (
                        pair[0][0]
                        + pair[1][0]
                        - 0.0045 * abs(pair[0][2][0] + pair[1][2][0])
                        - 0.003 * abs(pair[0][2][1] - pair[1][2][1])
                    ),
                )
                fits["left_front"][sg] = left
                fits["right_front"][-sg] = right
        # Two named three-quarter views must be on opposite sides.
        sign = max(
            (-1, 1),
            key=lambda s: (
                fits["left_front"][s][0] + fits["right_front"][-s][0] + 0.004 * (s < 0)
            ),
        )
        pick = {
            k: fits[k][sg]
            for k, sg in [
                ("left_front", sign),
                ("right_front", -sign),
                ("top", 0),
                ("bottom", 0),
            ]
        }
        score = sum(x[0] for x in pick.values()) + 0.003 * (side_sign == 1)
        if best is None or score > best[0]:
            best = (
                score,
                cameras | {k: x[1] for k, x in pick.items()},
                angles | {k: x[2] for k, x in pick.items()},
            )
    _, cameras, angles = best
    grid, origin, spacing = lattice(bounds, 245)
    field = np.empty(grid.shape[:3], np.float32)
    for x in range(0, len(grid), 12):
        field[x : x + 12] = carve(grid[x : x + 12], views, cameras, True)
    rejected = resolve_cross_sections(field, grid, views, cameras)
    tips = recover_parallel_tips(field, grid, views, cameras, bindings)
    leading_bars = resolve_leading_frame(field, grid, views, cameras) if tips else 0
    framed_slices = constrain_framed_body(field, grid, views, cameras, bindings) or 0
    if evidence is not None:
        evidence.update(
            rejected_cross_section_samples=rejected,
            paired_tip_sections=tips,
            measured_leading_bars=leading_bars,
            supported_body_sections=framed_slices,
        )
    field[[0, -1], :, :] = -4
    field[:, [0, -1], :] = -4
    field[:, :, [0, -1]] = -4
    vs, fs = isosurface(field, origin, spacing, evidence)
    # Preserve the cardinal registration, including geometry outside the
    # dense part of the hull. Refine only cameras with ambiguous oblique poses.
    chosen = {r: views[r] for r in ("left_front", "right_front")}
    refine_cameras(vs, fs, chosen, cameras, angles, coupled=mirrored)
    return vs, fs, cameras, angles


def collapse_level_set_edge(vertices, faces, face, spacing):
    """Contract a sub-grid sliver only when its vertex links and surviving triangles allow it."""
    edges = np.column_stack((face, np.roll(face, -1)))
    distances = np.linalg.norm((vertices[edges[:, 0]] - vertices[edges[:, 1]]) / spacing, axis=1)
    for k in np.argsort(distances):
        if distances[k] > .02: break
        a,b = edges[k]
        at_a = np.any(faces==a, axis=1)
        at_b = np.any(faces==b, axis=1)
        seam = at_a & at_b
        if np.count_nonzero(seam)!=2: continue
        common = np.intersect1d(faces[at_a], faces[at_b])
        if not np.array_equal(common, np.unique(faces[seam])) or len(common)!=4: continue
        for source,target,incident,destination in ((a,b,at_a,at_b),(b,a,at_b,at_a)):
            indices = np.flatnonzero(incident & ~seam)
            old = faces[indices]
            new = np.where(old==source,target,old)
            neighbors = {tuple(t) for t in np.sort(faces[destination & ~seam],axis=1)}
            if any(tuple(t) in neighbors for t in np.sort(new,axis=1)): continue
            def normals(tris):
                p,q,r=vertices[tris].transpose(1,0,2)
                return np.cross(q-p,r-p)
            before,after=normals(old),normals(new)
            if np.any(np.linalg.norm(after,axis=1)<=1e-12): continue
            if np.any(np.einsum("ij,ij->i",before,after)<=0): continue
            repaired = faces.copy()
            repaired[indices] = new
            return repaired[~seam], float(distances[k])
    return None


def discard_invalid_subvoxel_shells(vertices, faces, invalid, spacing, evidence=None):
    """Remove unresolved debris and preserve the topology of larger components."""
    keep = np.ones(len(faces), dtype=bool)
    removed = []
    for component in mesh_components(faces, len(vertices)):
        if not invalid[component].any():
            continue
        triangles = faces[component]
        span = np.ptp(vertices[np.unique(triangles)], axis=0)
        edges = np.sort(triangles[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
        counts = np.unique(edges, axis=0, return_counts=True)[1]
        require(np.all(counts == 2), "Degenerate faces on a resolved reference surface")
        if np.linalg.norm(span / spacing) >= 1: continue
        keep[component] = False
        removed.append({"faces": len(component), "extent_in_cells": (span / spacing).tolist()})
    require(keep.any(), "No resolved reference surface")
    faces = faces[keep]
    invalid = invalid[keep]
    contractions = []
    while np.any(invalid):
        for face in faces[invalid]:
            result = collapse_level_set_edge(vertices,faces,face,spacing)
            if result is not None: break
        else:
            raise ValueError("Degenerate faces on a resolved reference surface")
        faces,distance = result
        contractions.append(distance)
        a,b,c = vertices[faces].transpose(1,0,2)
        invalid = np.linalg.norm(np.cross(b-a,c-a),axis=1)<=1e-12
    if evidence is not None:
        evidence["discarded_invalid_subvoxel_shells"] = removed
        evidence["contracted_level_set_edges_in_cells"] = contractions
    used, remap = np.unique(faces, return_inverse=True)
    return vertices[used], remap.reshape(-1, 3).astype(np.int32)


def isosurface(field, origin, spacing, evidence=None):
    import openvdb

    # Sub-voxel filtering resolves exactly flat zero crossings at mask intersections.
    padded = np.pad(field, 1, mode="edge")
    field = field * 0.64
    for axis in range(3):
        for shift in (slice(None, -2), slice(2, None)):
            section = [slice(1, -1)] * 3
            section[axis] = shift
            field += 0.06 * padded[tuple(section)]
    sdf = openvdb.FloatGrid(background=20.0)
    sdf.copyFromArray(np.ascontiguousarray(np.clip(-field, -20, 20), dtype=np.float32))
    for adaptivity in (0.10, 0.0):
        vs, tri, quad = sdf.convertToPolygons(isovalue=0.013, adaptivity=adaptivity)
        vs = (
            (np.asarray(vs, dtype=float) * spacing + origin)
            .astype(np.float32)
            .astype(float)
        )
        # Choose the diagonal with the larger minimum area on each adaptive quad.
        a, b, c, d = vs[quad].transpose(1, 0, 2)

        def area(x, y, z):
            return np.linalg.norm(np.cross(y - x, z - x), axis=1)

        flip = np.minimum(area(a, b, c), area(a, c, d)) < np.minimum(
            area(b, c, d), area(b, d, a)
        )
        ordered = quad.copy()
        ordered[flip] = np.roll(quad[flip], -1, axis=1)
        faces = np.vstack((tri, ordered[:, [0, 1, 2]], ordered[:, [0, 2, 3]])).astype(
            np.int32
        )
        require(len(faces) > 0, "Empty reference hull")
        invalid = area(*vs[faces].transpose(1, 0, 2)) <= 1e-12
        if not invalid.any():
            break
    else:
        vs, faces = discard_invalid_subvoxel_shells(vs, faces, invalid, spacing, evidence)
    # OpenVDB's level-set mesher and OBJ/Blender use opposite winding.
    a, b, c = vs[faces].transpose(1, 0, 2)
    if np.sum(a * np.cross(b, c)) < 0:
        faces = faces[:, ::-1].copy()
    require(len(faces) > 32, "Empty reference hull")
    return vs, faces


def triangle_samples(points, faces, size):
    """Raster samples at integer pixel centers, bounded memory even for overlapping UV charts."""
    h, w = size
    tri = points[faces]
    lo = np.maximum(0, np.ceil(tri.min(axis=1)).astype(int))
    hi = np.minimum([w - 1, h - 1], np.floor(tri.max(axis=1)).astype(int))
    dims = np.maximum(hi - lo + 1, 0)
    counts = dims[:, 0] * dims[:, 1]
    ends = np.cumsum(counts, dtype=np.int64)
    starts = ends - counts
    total = int(ends[-1]) if len(ends) else 0
    # Bound candidate pixels even when a single face spans most of a 4K atlas.
    batch_size = 600000
    for offset in range(0, total, batch_size):
        stop = min(total, offset + batch_size)
        begin, end = ends.searchsorted([offset, stop - 1], side="right")
        faces_in_batch = slice(begin, end + 1)
        lengths = np.minimum(ends[faces_in_batch], stop) - np.maximum(starts[faces_in_batch], offset)
        idx = np.repeat(np.arange(begin, end + 1), lengths)
        local = np.arange(offset, stop, dtype=np.int64) - starts[idx]
        x = lo[idx, 0] + local % dims[idx, 0]
        y = lo[idx, 1] + local // dims[idx, 0]
        a, b, c = tri[idx].transpose(1, 0, 2)
        v1, v2 = b - a, c - a
        det = v1[:, 0] * v2[:, 1] - v1[:, 1] * v2[:, 0]
        inv = np.divide(
            1.0, det, out=np.zeros_like(det), where=np.abs(det) > 1.0e-10
        )
        dx, dy = x - a[:, 0], y - a[:, 1]
        t = (dx * v2[:, 1] - dy * v2[:, 0]) * inv
        u = (v1[:, 0] * dy - v1[:, 1] * dx) * inv
        v = 1 - t - u
        keep = (inv != 0) & (u >= -1.0e-7) & (v >= -1.0e-7) & (t >= -1.0e-7)
        yield (
            idx[keep],
            y[keep] * w + x[keep],
            np.stack((v[keep], t[keep], u[keep]), axis=1),
        )


def intervals(mask, fraction=0.015):
    pad = np.r_[False, mask, False].astype(np.int8)
    a, b = np.flatnonzero(np.diff(pad) == 1), np.flatnonzero(np.diff(pad) == -1)
    return [
        (x / len(mask), y / len(mask))
        for x, y in zip(a, b)
        if y - x >= fraction * len(mask)
    ]


def slab_pixels(view, hue):
    pixels = view.rgb[:: view.step, :: view.step][
        view.box[1] : view.box[3] + 1, view.box[0] : view.box[2] + 1
    ].astype(float)
    chroma = pixels - pixels.mean(axis=2, keepdims=True)
    norm = np.linalg.norm(chroma, axis=2)
    return view.crop & (norm > 16) & ((chroma @ hue) > 0.93 * norm)


def fit_slab_camera(role, mask, view, dims, top_height, thickness):
    # Fit the support lines of the material patch. The silhouette of the entire
    # assembly need not be rectangular and may extend beyond the top panel.
    y, x = np.nonzero(mask)
    pixels = np.stack((x / (mask.shape[1] - 1), y / (mask.shape[0] - 1)), axis=1)
    directions = np.stack(
        (np.cos(np.arange(24) * np.pi / 24), np.sin(np.arange(24) * np.pi / 24)), axis=1
    )
    samples = pixels[:: max(1, len(pixels) // 6000)] @ directions.T
    low, high = np.quantile(samples, [0.002, 0.998], axis=0)
    span = np.maximum([high[0] - low[0], high[12] - low[12]], 0.001)
    center = np.array([high[0] + low[0], high[12] + low[12]]) * 0.5
    support = (high - low) / 2
    candidates = [YAWS.get(role, 0)]
    if role.endswith("_front"):
        candidates = np.arange(12, 76, 2) * np.sign(YAWS[role])
    best = None
    for yaw in candidates:
        pitches = (0,) if role in ("top", "bottom") else range(3, 36, 2)
        for pitch in pitches:
            mat = axes(role, yaw, pitch)
            lengths = np.r_[dims, thickness]
            full = np.abs(mat[:2]) @ lengths
            rows = mat[:2] * (span / full)[:, None]
            predicted = 0.5 * (np.abs(directions @ rows) @ lengths)
            err = np.mean(np.abs(predicted - support) / np.maximum(support, 0.02))
            err += 0.11 * abs(
                np.log(full[0] / full[1] / (span[0] * view.aspect / span[1]))
            )
            if best is None or err < best[0]:
                best = err, yaw, pitch, rows, mat
    _, yaw, pitch, rows, mat = best
    if role not in ("top", "bottom"):
        # Use the lowest visible foot as a second height landmark. This keeps
        # the slab registration while allowing independently framed elevations.
        vertical_span = span[1]
        dz = (1 - center[1] - 0.46 * vertical_span) / (top_height - 0.96 * thickness)
        horizontal = np.abs(rows[1, :2]) @ dims
        rows[1, :2] *= max(0.001, vertical_span - dz * thickness) / max(
            horizontal, 1e-8
        )
        rows[1, 2] = -dz
    pr = Projection(np.array([[0, 0, 0], [1, 1, 1]], float), mat)
    pr.span = 1 / np.linalg.norm(rows, axis=1)
    pr.matrix[:2] = rows * pr.span[:, None]
    pr.matrix[2] = unit(np.cross(rows[1], rows[0]))
    pr.lo = pr.matrix[:2, 2] * (top_height - thickness / 2) - center * pr.span
    return pr, (float(yaw), float(pitch))


def projected_blocks(blocks, pr, size):
    # An orthographic box projects to the intersection of three pairs of parallel support lines.
    directions = (pr.matrix[:2] / pr.span[:, None]).T
    normals = unit(directions[:, [1, 0]] * np.array([-1, 1]))
    boxes = np.asarray([b for _, b in blocks])
    centers = pr.project(boxes.mean(axis=2))[0]
    support = (np.ptp(boxes, axis=2) / 2) @ np.abs(directions @ normals.T)
    yy, xx = np.mgrid[:size, :size] / (size - 1)
    pixels = xx[..., None] * normals[:, 0] + yy[..., None] * normals[:, 1]
    masks = []
    for c, s in zip(centers @ normals.T, support):
        masks.append(np.all(np.abs(pixels - c) <= s + 1e-9, axis=2))
    return np.array(masks)


def refine_frame(blocks, cameras, angles, views, dims, height, thickness):
    size = 100
    anchor = np.array([0, 0, height - thickness / 2])
    targets = {k: grid_mask(v, size) for k, v in views.items()}

    def compare(pred, target, domain):
        return intersection_over_union(pred & domain, target & domain)

    for name in ("left_front", "right_front", "front", "back", "left", "right"):
        initial = cameras[name]
        center = initial.project(anchor)[0]
        rows = initial.matrix[:2] / initial.span[:, None]
        yaw = math.radians(angles[name][0])
        horiz = np.abs(rows[0]) @ np.r_[dims, 0]
        domain = np.arange(size)[:, None] / (size - 1) > center[1] + 0.035

        def trial(values):
            a, sx, sy, vertical, du, dv = values
            h = np.array([np.cos(a), np.sin(a), 0.0])
            matrix = rows.copy()
            matrix[0] = h * horiz / (np.abs(h[:2]) @ dims)
            matrix[1, :2] += [sx / dims[0], sy / dims[1]]
            matrix[1, 2] *= vertical
            pr = Projection.__new__(Projection)
            pr.span = 1 / np.linalg.norm(matrix, axis=1)
            pr.matrix = np.vstack(
                (matrix * pr.span[:, None], unit(np.cross(matrix[1], matrix[0])))
            )
            pr.lo = pr.matrix[:2] @ anchor - (center + [du, dv]) * pr.span
            mask = projected_blocks(blocks, pr, size).any(axis=0)
            score = compare(mask, targets[name], domain) - 0.07 * (abs(du) + abs(dv))
            return score, pr

        values = np.array([yaw, 0.0, 0.0, 1.0, 0.0, 0.0])
        best, pr = trial(values)
        for step in (1.0, 0.45, 0.20):
            for i, scale in enumerate(
                [
                    math.radians(9) if name.endswith("_front") else 0,
                    0.044,
                    0.050,
                    0.055,
                    0.012,
                    0.015,
                ]
            ):
                if not scale:
                    continue
                chosen = values
                for delta in (-2, -1, 1, 2):
                    other = values.copy()
                    other[i] += scale * delta * step
                    s, camera = trial(other)
                    if s > best:
                        best, pr, chosen = s, camera, other
                values = chosen
        cameras[name] = pr
        direction = pr.matrix[2]
        angles[name] = (
            float(np.rad2deg(np.arctan2(direction[0], -direction[1]))),
            float(np.rad2deg(np.arcsin(direction[2]))),
        )
    # Fit the depth and height of ambiguous cross-bars against the oblique openings as well.
    roles = ("front", "back", "left", "right", "left_front", "right_front")
    for i, (name, b) in enumerate(blocks):
        if name != "Horizontal support":
            continue
        other = [row for j, row in enumerate(blocks) if i != j]
        static = {
            r: projected_blocks(other, cameras[r], size).any(axis=0) for r in roles
        }

        def score_box(box):
            return sum(
                compare(
                    static[r] | projected_blocks([("", box)], cameras[r], size)[0],
                    targets[r],
                    np.arange(size)[:, None] / (size - 1) > 0.35,
                )
                for r in roles
            )

        best = score_box(b)
        for factor in (1.0, 0.4):
            for axis, delta in [(1, 0.09 * dims[1]), (2, 0.034)]:
                chosen = b
                for shift in (-2, -1, 1, 2):
                    trial = b.copy()
                    trial[axis] += shift * delta * factor
                    if axis == 1 and np.max(np.abs(trial[1])) > dims[1] * 0.51:
                        continue
                    s = score_box(trial)
                    if s > best:
                        best, chosen = s, trial
                b = chosen
        blocks[i] = (name, b)


def frame_boundary(blocks):
    """Triangulate the exterior of joined rectilinear parts on one conforming grid."""
    bounds = np.round(np.array([box for _, box in blocks]), 7)
    planes = [np.unique(bounds[:, axis]) for axis in range(3)]
    shape = tuple(len(p) - 1 for p in planes)
    owner = np.full(shape, -1, dtype=int)
    # Earlier members have precedence when an exterior face has multiple materials.
    for i in reversed(range(len(blocks))):
        cells = tuple(
            slice(*np.searchsorted(planes[a], bounds[i, a])) for a in range(3)
        )
        owner[cells] = i
    vertices = {}
    faces = [[] for _ in blocks]
    for cell in zip(*np.nonzero(owner >= 0)):
        group = faces[owner[cell]]
        for axis in range(3):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            for sign in (-1, 1):
                neighbor = list(cell)
                neighbor[axis] += sign
                if 0 <= neighbor[axis] < shape[axis] and owner[tuple(neighbor)] >= 0:
                    continue
                q = np.tile(cell, (4, 1))
                q[:, axis] += int(sign > 0)
                q[[1, 2], u] += 1
                q[[2, 3], v] += 1
                ids = [
                    vertices.setdefault(tuple(c), len(vertices))
                    for c in (q if sign > 0 else q[::-1])
                ]
                group.extend([(ids[0], ids[1], ids[2]), (ids[0], ids[2], ids[3])])
    xyz = np.array([[planes[a][c[a]] for a in range(3)] for c in vertices])
    return (
        xyz,
        np.vstack([f for f in faces if f]),
        [(name, len(f)) for (name, _), f in zip(blocks, faces)],
    )


def measured_frame(views):
    # A colored, rectangular horizontal panel with paired legs in both
    # elevations gives much better constraints than a single silhouette hull.
    if any(v.clipped for v in views.values()):
        return None
    top = views["top"]
    sample = top.rgb[:: top.step, :: top.step][top.mask].astype(float)
    chroma = np.median(sample - sample.mean(axis=1, keepdims=True), axis=0)
    if np.linalg.norm(chroma) < 22:
        return None
    boards = {k: slab_pixels(v, unit(chroma)) for k, v in views.items()}
    for role, mask in boards.items():
        if role in ("top", "bottom"):
            continue
        # Isolate the dominant panel band from similarly colored screws, feet and highlights.
        density = mask.mean(axis=1)
        segments = intervals(density > 0.025, 0.01)
        if not segments:
            return None
        lo, hi = max(
            segments,
            key=lambda r: np.sum(
                density[int(r[0] * len(mask)) : round(r[1] * len(mask))]
            ),
        )
        margin = max(1, round(0.012 * len(mask)))
        mask[: max(0, int(lo * len(mask)) - margin)] = False
        mask[min(len(mask), round(hi * len(mask)) + margin) :] = False
    if boards["top"].sum() < 0.72 * top.crop.size:
        return None
    for role in ("front", "back", "left", "right"):
        coverage = boards[role].mean(axis=1)
        y = np.flatnonzero(coverage > 0.46)
        if (
            len(y) < 3
            or y[-1] > 0.43 * len(coverage)
            or y[-1] - y[0] > 0.35 * len(coverage)
        ):
            return None
    feet = {}
    for role in ("front", "back", "left", "right"):
        v = views[role]
        runs = intervals(
            v.crop[int(0.94 * len(v.crop)) : int(0.976 * len(v.crop))].mean(axis=0)
            > 0.65
        )
        if len(runs) != 2 or max(b - a for a, b in runs) > 0.16:
            return None
        feet[role] = runs
    width = np.mean([views[k].aspect for k in ("front", "back")])
    yy, xx = np.where(boards["top"])
    depth = width * np.ptp(yy) / np.ptp(xx)
    dims = np.array([width, depth])
    height = 0.80
    thickness = 0.035
    cameras, angles = {}, {}
    for role in views:
        if role == "bottom":
            v = views[role]
            mat = axes(role, 0, 0)
            pr = Projection(
                np.array([[-width / 2, -depth / 2, 0], [width / 2, depth / 2, height]]),
                mat,
            )
            cameras[role], angles[role] = pr, (0, 0)
        else:
            cameras[role], angles[role] = fit_slab_camera(
                role, boards[role], views[role], dims, height, thickness
            )

    def world_x(role, t):
        p = cameras[role]
        axis = 0 if role in ("front", "back") else 1
        return (np.asarray(t) * p.span[0] + p.lo[0]) / p.matrix[0, axis]

    def vrow(role, y, z):
        return cameras[role].project(np.array([0, y, z]))[0][1]

    def solve_height(role, row, y):
        p = cameras[role]
        return (row * p.span[1] + p.lo[1] - p.matrix[1, 1] * y) / p.matrix[1, 2]

    def paired_legs(a, b):
        value = [np.sort(world_x(r, feet[r]).ravel()).reshape(2, 2) for r in (a, b)]
        return np.mean(value, axis=0)

    xs, ys = paired_legs("front", "back"), paired_legs("left", "right")
    blocks = []

    def block(label, x, y, z):
        if min(np.ptp(x), np.ptp(y), z[1] - z[0]) > 1e-4:
            blocks.append((label, np.array([sorted(x), sorted(y), sorted(z)])))

    block(
        "Panel",
        [-width / 2, width / 2],
        [-depth / 2, depth / 2],
        [height - thickness, height],
    )
    for x in xs:
        for y in ys:
            block("Post", x, y, [0, height - thickness])
    # Span profiles at the central opening separate a narrow beam from a deep shelf.
    spans = {}
    for role in ("front", "back"):
        v = views[role]
        w = v.crop.shape[1]
        runs = intervals(v.crop[:, int(0.4 * w) : int(0.6 * w)].mean(axis=1) > 0.65)
        bands = []
        for a, b in runs:
            if a <= 0.28 or b >= 0.97:
                continue
            if bands and a - bands[-1][1] < 0.014:
                bands[-1] = (bands[-1][0], b)
            else:
                bands.append((a, b))
        spans[role] = bands
    if not spans["front"] or len(spans["front"]) != len(spans["back"]):
        return None
    for (a, b), (c, e) in zip(spans["front"], spans["back"]):
        M = []
        rhs = []
        for role, row in [("front", (a + b) / 2), ("back", (c + e) / 2)]:
            pr = cameras[role]
            M.append(pr.matrix[1, 1:])
            rhs.append(row * pr.span[1] + pr.lo[1])
        if abs(np.linalg.det(M)) < 1e-5:
            return None
        yc, zc = np.linalg.solve(M, rhs)
        thick = min(0.04, (b - a) * 0.63)
        depths = []
        for r, delta in [("front", b - a), ("back", e - c)]:
            p = cameras[r]
            depths.append(
                (delta * p.span[1] - abs(p.matrix[1, 2]) * thick)
                / max(abs(p.matrix[1, 1]), 0.01)
            )
        extent = np.clip(np.mean(depths), 0.05 * depth, ys[1, 1] - ys[0, 0])
        yc = np.clip(yc, ys[0, 0] + extent / 2, ys[1, 1] - extent / 2)
        block(
            "Horizontal support",
            [xs[0, 0], xs[1, 1]],
            [yc - extent / 2, yc + extent / 2],
            [zc - thick / 2, zc + thick / 2],
        )
    # A full-height strip just below the panel bounds the perimeter apron.
    role = "front"
    v = views[role]
    h, w = v.crop.shape
    upper = intervals(v.crop[:, int(0.4 * w) : int(0.6 * w)].mean(axis=1) > 0.65)[0]
    z = solve_height(role, upper[1], ys[0, 0])
    bottom = np.clip(z, height - 0.14, height - thickness - 0.012)
    for y in ys:
        block("Apron", [xs[0, 0], xs[1, 1]], y, [bottom, height - thickness])
    for x in xs:
        block("Apron", x, [ys[0, 1], ys[1, 0]], [bottom, height - thickness])
    # Recover asymmetric under-panel boxes only if opposite views agree on
    # their location and show a gap underneath.
    box = []
    for role in ["front", "back"]:
        v = views[role]
        h, w = v.crop.shape
        runs = intervals(v.crop[int(0.36 * h) : int(0.48 * h)].mean(axis=0) > 0.70)
        runs = [(a, b) for a, b in runs if 0.17 < b - a < 0.66]
        if len(runs) != 1:
            break
        a, b = runs[0]
        strip = v.crop[:, int((a * 0.35 + b * 0.65) * w)]
        broad = [
            (start, end)
            for start, end in intervals(strip)
            if start < 0.41 and 0.40 < end < 0.76
        ]
        if not broad:
            break
        z = solve_height(role, broad[0][1], ys[0, 0] if role == "front" else ys[1, 1])
        box.append((np.sort(world_x(role, [a, b])), z))
    if len(box) == 2 and np.max(np.abs(box[0][0] - box[1][0])) < width * 0.08:
        sides = np.mean([p[0] for p in box], axis=0)
        block(
            "Enclosure",
            sides,
            [ys[0, 0] + 0.003, ys[1, 1] - 0.003],
            [np.mean([p[1] for p in box]), bottom],
        )
    refine_frame(blocks, cameras, angles, views, dims, height, thickness)
    # Tie cross members to the nearest observed pair of posts when silhouette
    # fitting alone leaves the entire member suspended inside the frame.
    for name, bounds in blocks:
        if name != "Horizontal support":
            continue
        y0, y1 = bounds[1]
        if not np.any((ys[:, 0] < y1) & (ys[:, 1] > y0)):
            center = ys.mean(axis=1)
            bounds[1] += (
                center[np.argmin(np.abs(center - bounds[1].mean()))] - bounds[1].mean()
            )
    v, fs, groups = frame_boundary(blocks)
    verts = [v]
    faces = [fs]
    # Carve protrusions using their material contrast to the supporting plane.
    # The top image resolves where a protrusion actually sits on the panel.
    resolution = 240
    cell = width / resolution
    sizes = np.ceil(np.array([width * 1.065, depth * 1.40, 0.40]) / cell).astype(int)
    origin = np.array([-width * 0.5325, -depth * 0.70, height - 0.01])
    grid = (
        np.stack(np.meshgrid(*(np.arange(n) for n in sizes), indexing="ij"), axis=-1)
        * cell
        + origin
    )
    fields = {}
    for role in ("top", "front", "back", "left", "right", "left_front", "right_front"):
        mask = views[role].crop & ~boards[role]
        rows = np.rint(np.linspace(0, mask.shape[0] - 1, 320)).astype(int)
        cols = np.rint(np.linspace(0, mask.shape[1] - 1, 320)).astype(int)
        fields[role] = silhouette_samples(
            grid, silhouette_distance(mask[rows[:, None], cols]), cameras[role]
        )
    field = np.minimum.reduce(
        [
            fields["top"] + 0.8,
            np.maximum(fields["front"], fields["back"]) + 0.5,
            np.maximum(fields["left"], fields["right"]) + 0.5,
            np.maximum(fields["left_front"], fields["right_front"]) + 1.0,
        ]
    )
    field[[0, -1], :, :] = -2
    field[:, [0, -1], :] = -2
    field[:, :, [0, -1]] = -2
    if np.count_nonzero(field > 0) > 30:
        v, fs = isosurface(field, origin, np.full(3, cell))
        offset = sum(map(len, verts))
        verts.append(v)
        faces.append(fs + offset)
        groups.append(("Raised detail", len(fs)))
    parts = {
        "kind": "measured_frame",
        "groups": groups,
        "panel_hue": unit(chroma).tolist(),
        "panel_height": height,
        "panel_thickness": thickness,
    }
    return np.vstack(verts), np.vstack(faces), cameras, angles, parts


def standing_insert(views):
    # Require a broad solid footprint AND a stable raised, narrower rectangular column in both elevations.
    if min(views[r].crop.mean() for r in ("top", "bottom")) < 0.89:
        return None
    z = np.linspace(0.02, 0.98, 97)
    ranges = np.stack(
        [
            (profile(views[a], z, False) + profile(views[b], z, True)) * 0.5
            for a, b in (("front", "back"), ("right", "left"))
        ],
        axis=1,
    )
    upper = ranges[(z > 0.48) & (z < 0.8)]
    base = np.median(ranges[(z > 0.065) & (z < 0.13)], axis=0)
    width = np.diff(upper, axis=2)[:, :, 0]
    ratio = np.median(width, axis=0) / np.diff(base)[:, 0]
    if not (
        0.5 < ratio[0] < 0.88
        and 0.2 < ratio[1] < 0.6
        and np.all(np.ptp(width, axis=0) < 0.14 * np.median(width, axis=0))
    ):
        return None
    return z, ranges, base


def rim_profile(view, flip):
    # Trace the real material edge across the interval where the upright occludes the outer silhouette.
    x = np.linspace(0.05, 0.95, 101)
    heights = np.linspace(0.10, 0.5, 83)
    xx, zz = np.meshgrid(x, heights)
    uv = np.stack((1 - xx if flip else xx, 1 - zz), axis=-1)
    delta = np.array([0, 0.007])
    edge = np.linalg.norm(
        view.pixel(uv + delta)[0] - view.pixel(uv - delta)[0], axis=-1
    )
    cols = np.rint(uv[0, :, 0] * (view.crop.shape[1] - 1)).astype(int)
    outer = 1 - view.crop[:, cols].argmax(axis=0) / (view.crop.shape[0] - 1)
    anchor = (outer < 0.55) & (outer > 0.11)
    if np.sum(anchor[:50]) < 4 or np.sum(anchor[50:]) < 4:
        return None
    guide = np.interp(x, x[anchor], outer[anchor])
    unary = np.abs(heights[:, None] - guide) * 6 - np.minimum(edge / 50, 1.0)
    unary[:, anchor] = np.abs(heights[:, None] - outer[anchor]) * 100
    transition = np.abs(heights[:, None] - heights[None, :])
    penalty = 20 * transition + 300 * np.maximum(0, transition - 0.018)
    parent = np.zeros_like(unary, dtype=int)
    cost = unary[:, 0]
    for i in range(1, len(x)):
        candidates = cost[:, None] + penalty
        parent[:, i] = np.argmin(candidates, axis=0)
        cost = unary[:, i] + candidates.min(axis=0)
    idx = int(cost.argmin())
    path = np.empty(len(x))
    for i in reversed(range(len(x))):
        path[i] = heights[idx]
        idx = parent[idx, i]
    path = np.convolve(
        np.pad(path, 2, mode="edge"), [0.1, 0.2, 0.4, 0.2, 0.1], mode="valid"
    )
    return x, path


def closed_rings(rings):
    rings = np.asarray(rings)
    count, n, _ = rings.shape
    vs = np.vstack(
        (rings.reshape(-1, 3), rings[0].mean(axis=0), rings[-1].mean(axis=0))
    )
    idx = np.arange(count * n).reshape(count, n)
    i, j = idx[:-1], np.roll(idx[:-1], -1, axis=1)
    fs = np.vstack(
        (
            np.stack((i, j, j + n), axis=-1).reshape(-1, 3),
            np.stack((i, j + n, i + n), axis=-1).reshape(-1, 3),
            np.stack((idx[0], np.full(n, len(vs) - 2), np.roll(idx[0], -1)), axis=1),
            np.stack((idx[-1], np.roll(idx[-1], -1), np.full(n, len(vs) - 1)), axis=1),
        )
    )
    return vs, fs


def build_socket(views, fit):
    z, limits, base = fit
    angle = np.arange(80) * 2 * np.pi / 80
    radial = np.stack((np.cos(angle), np.sin(angle)), axis=1)

    def rounded(box, power):
        unit_xy = radial / np.sum(np.abs(radial) ** power, axis=1)[:, None] ** (
            1 / power
        )
        return box.mean(axis=1) + unit_xy * np.diff(box, axis=1)[:, 0] / 2

    def row(box, height, power):
        xy = rounded(box, power)
        return np.column_stack((xy, np.broadcast_to(height, len(xy))))

    def shrink(box, scale):
        return (
            box.mean(axis=1, keepdims=True)
            + (box - box.mean(axis=1, keepdims=True)) * scale
        )

    upper = np.median(limits[(z > 0.51) & (z < 0.73)], axis=0)
    right_profile = rim_profile(views["right"], False)
    left_profile = rim_profile(views["left"], True)
    if right_profile is None or left_profile is None:
        return None
    u, right = right_profile
    _, left = left_profile
    rim = (right + left) * 0.5
    low = float(np.quantile(rim, 0.08)) - 0.05
    rings = []
    for height in np.r_[
        low + 0.005, low + 0.017, np.linspace(low + 0.04, 0.972, 83), 0.986, 0.995, 1.0
    ]:
        box = upper.copy()
        if height > 0.48:
            for coord in range(2):
                for k in range(2):
                    box[coord, k] = np.interp(height, z, limits[:, coord, k])
        if height < low + 0.04:
            box = shrink(box, 0.94 if height < low + 0.012 else 0.97)
        if height > 0.985:
            box = shrink(box, 1 - (height - 0.985) * 3)
        rings.append(row(box, height, 6))
    handset, fh = closed_rings(rings)
    outer = shrink(base, 0.93)
    shell_xy = rounded(outer, 8)
    t = (shell_xy[:, 1] - base[1, 0]) / np.ptp(base[1])
    height = np.interp(t, u, rim)
    floor = low
    # Separate lip and vertical inner wall bound a real open socket. The two solids never share vertices.
    dock = [
        row(shrink(base, 0.94), 0, 8),
        row(base, 0.018, 8),
        row(base, 0.082, 8),
        row(outer, height - 0.012, 8),
        row(shrink(outer, 0.985), height, 8),
        row(shrink(outer, 0.915), height, 8),
        row(shrink(outer, 0.89), height - 0.009, 8),
        row(shrink(outer, 0.89), floor + 0.008, 8),
        row(shrink(outer, 0.87), floor, 8),
    ]
    base_verts, base_faces = closed_rings(dock)
    return (
        np.vstack((handset, base_verts)),
        np.vstack((fh, base_faces + len(handset))),
        {
            "kind": "socket",
            "handset_faces": len(fh),
            "handset_vertices": len(handset),
            "socket_floor": floor,
            "rim_range": [float(height.min()), float(height.max())],
            "wall_thickness_min": float(
                np.min(np.linalg.norm(dock[4][:, :2] - dock[5][:, :2], axis=1))
            ),
            "insert_bounds_xy": upper.tolist(),
            "separate_closed_parts": 2,
        },
    )


def top_registration(view, camera, vertices, pixels):
    # Locate the boundary of the raised part in the top reference rather than stretching the complete top over a cap.
    ring = vertices[vertices[:, 2] > 0.91]
    uv, _ = camera.project(ring)
    lo = uv.min(axis=0)
    hi = uv.max(axis=0)
    result = []
    confidence = []
    for axis in range(2):
        image = pixels if axis == 0 else pixels.transpose(1, 0, 2)
        other = 1 - axis
        band = slice(
            int(255 * (lo[other] + 0.2 * (hi[other] - lo[other]))),
            int(255 * (hi[other] - 0.2 * (hi[other] - lo[other]))),
        )
        gradient = np.linalg.norm(image[band, 4:] - image[band, :-4], axis=2)
        energy = np.minimum(gradient, 100).mean(axis=0)
        edge = []
        for direction, expected in ((1, lo[axis]), (-1, hi[axis])):
            pos = np.arange(2, 254) / 255
            shift = (pos - expected) * direction
            # The elevated cap may be narrower than the footprint observed from the sides.
            sigma = np.where(shift > 0, 0.12, 0.045)
            strength = energy * np.exp(-0.5 * (shift / sigma) ** 2)
            strength[(np.abs(shift) > 0.21) | (pos < 0.055) | (pos > 0.945)] = 0
            peak = strength.argmax()
            edge.append(float(pos[peak]))
            confidence.append(float(strength[peak]))
        result.append(edge)
    return np.stack((lo, hi)), np.asarray(result).T, min(confidence)


def fit_insert_top(view, vertices, parts):
    # The dock's almost rectangular outline alone cannot disambiguate a quarter turn.
    yy, xx = np.mgrid[:256, :256] / 255
    pixels = view.pixel(np.stack((xx, yy), axis=-1))[0]
    best = None
    for yaw in (0, 90, -90, 180):
        camera = Projection(vertices, axes("top", yaw, 0))
        expected, actual, score = top_registration(
            view, camera, vertices[: parts["handset_vertices"]], pixels
        )
        if np.all(actual[1] - actual[0] > (expected[1] - expected[0]) * 0.5):
            if best is None or score > best[0]:
                best = score, yaw, camera, expected, actual
    require(
        best is not None, "Top reference has no consistent boundary for the raised part"
    )
    _, yaw, camera, expected, actual = best
    parts["top_projected_box"] = expected.tolist()
    parts["top_reference_box"] = actual.tolist()
    return camera, (yaw, 0)


def raster(
    vertices, faces, projection, size, texcoords=None, texture=None, frame=False
):
    h, w = size
    uv, z = projection.project(vertices)
    points = uv * np.array([w - 1, h - 1])
    if frame:
        scale = min((w - 26) / projection.span[0], (h - 26) / projection.span[1])
        points = (uv - 0.5) * projection.span * scale + np.array([w, h]) * 0.5
    depth = np.full(h * w, -np.inf)
    canvas = np.full((h * w, 3), [214, 219, 221], np.uint8) if frame else None
    face_z = z[faces]
    for i, p, bary in triangle_samples(points, faces, size):
        zz = np.einsum("ij,ij->i", face_z[i], bary)
        np.maximum.at(depth, p, zz)
        if frame:
            keep = depth[p] == zz
            xy = np.einsum("ij,ijk->ik", bary[keep], texcoords[i[keep]])
            at = np.clip(
                np.rint(xy * (np.array(texture.shape[1::-1]) - 1)).astype(int),
                0,
                np.array(texture.shape[1::-1]) - 1,
            )
            canvas[p[keep]] = texture[at[:, 1], at[:, 0], :3]
    return depth.reshape(h, w), canvas.reshape(h, w, 3) if frame else None


def refine_cameras(vertices, faces, views, cameras, angles, coupled=False):
    for r, v in views.items():
        previous = cameras[r]
        size = 84
        target = grid_mask(v, size)

        def score(pr):
            mask = np.isfinite(raster(vertices, faces, pr, (size, size))[0])
            return intersection_over_union(mask, target) - 0.06 * abs(
                np.log(pr.span[0] / pr.span[1] / v.aspect)
            )

        best = score(previous), previous, angles[r]
        yaw, pitch = angles[r]
        if r in ("top", "bottom"):
            candidates = [(k, 0) for k in (0, 90, -90, 180)]
        elif r.endswith("_front"):
            candidates = [
                (a, p)
                for a in np.arange(yaw - 12, yaw + 13, 4)
                for p in np.arange(max(0, pitch - 8), pitch + 9, 3)
            ]
        else:
            candidates = [(yaw, p) for p in (0, 3, 6, 10, 14)]
        for a, p in candidates:
            pr = Projection(vertices, axes(r, a, p))
            value = score(pr) - (
                0.004 * abs(a - yaw) + 0.002 * abs(p - pitch) if coupled else 0.0
            )
            if value > best[0]:
                best = value, pr, (float(a), float(p))
        cameras[r], angles[r] = best[1:]


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1.0e-12)


# Relative distance limits are fractions of the source bounding-box diagonal.
# Angles and material labels constrain a separate exact planar pass.
MESH_PRESETS = {
    "quality": (4096, 0.00035, 0.005),
    "balanced": (2048, 0.00085, 0.012),
    "game": (1024, 0.002, 0.030),
}


def reference_options(options):
    require(isinstance(options, dict), "Expected mesh settings")
    require(
        not (set(options) - {"mesh_profile", "texture_size", "triangle_limit"}),
        "Unknown mesh setting",
    )
    profile = options.get("mesh_profile", "balanced")
    require(
        isinstance(profile, str) and profile in MESH_PRESETS, "Unknown mesh profile"
    )
    size = options.get("texture_size", MESH_PRESETS[profile][0])
    require(
        type(size) is int and size in (1024, 2048, 4096),
        "Texture size must be 1024, 2048 or 4096",
    )
    limit = options.get("triangle_limit")
    require(
        "triangle_limit" not in options
        or type(limit) is int
        and 500 <= limit <= 1000000,
        "Triangle limit must be an integer from 500 to 1000000",
    )
    return profile, size, limit


def mesh_components(faces, count):
    """Connected components without welding coincident positions across separate solids."""
    parent = np.arange(count)
    a, b = faces[:, [0, 1, 2]].ravel(), faces[:, [1, 2, 0]].ravel()
    while True:
        left, right = parent[a], parent[b]
        changed = left != right
        if not np.any(changed):
            break
        left, right = left[changed], right[changed]
        np.minimum.at(parent, np.maximum(left, right), np.minimum(left, right))
        while not np.array_equal(parent, parent[parent]):
            parent = parent[parent]
    labels = parent[faces[:, 0]]
    order = np.argsort(labels, kind="stable")
    return np.split(order, np.flatnonzero(np.diff(labels[order])) + 1)


def planar_component(vs, fs, tags, angle_degrees=0.1):
    import bmesh

    bm = bmesh.new()
    try:
        verts = [bm.verts.new(tuple(p)) for p in vs]
        for f, tag in zip(fs, tags):
            bm.faces.new(tuple(verts[i] for i in f)).material_index = int(tag)
        bm.normal_update()
        bmesh.ops.dissolve_limit(
            bm,
            angle_limit=math.radians(angle_degrees),
            verts=list(bm.verts),
            edges=list(bm.edges),
            delimit={"MATERIAL"},
            use_dissolve_boundaries=False,
        )
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.verts.index_update()
        return (
            np.asarray([tuple(v.co) for v in bm.verts]),
            np.asarray(
                [tuple(v.index for v in f.verts) for f in bm.faces], dtype=np.int32
            ),
            np.asarray([f.material_index for f in bm.faces], dtype=np.int32),
        )
    finally:
        bm.free()


def collapse_component(vs, fs, target):
    import bpy

    mesh = bpy.data.meshes.new("Mesh reduction input")
    obj = bpy.data.objects.new("Candidate surface", mesh)
    try:
        mesh.from_pydata(vs.tolist(), [], fs.tolist())
        mesh.update()
        bpy.context.collection.objects.link(obj)
        dec = obj.modifiers.new("Quadric error reduction", "DECIMATE")
        dec.ratio = min(target / len(fs), 1.0)
        dec.use_collapse_triangulate = True
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        vertices = np.empty(len(evaluated.vertices) * 3, np.float32)
        evaluated.vertices.foreach_get("co", vertices)
        indices = np.empty(len(evaluated.loops), np.int32)
        evaluated.loops.foreach_get("vertex_index", indices)
        return vertices.reshape(-1, 3).astype(float), indices.reshape(-1, 3)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def surface_signature(vs, fs):
    if not len(fs):
        return None
    edges = np.sort(fs[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    unique_edges, counts = np.unique(edges, axis=0, return_counts=True)
    a, b, c = vs[fs].transpose(1, 0, 2)
    cross = np.cross(b - a, c - a)
    areas = np.linalg.norm(cross, axis=1)
    if not np.all(counts == 2) or np.min(areas) <= 1e-12:
        return None
    volume = float(np.einsum("ij,ij->", a - vs.mean(axis=0), cross) / 6)
    return (
        len(np.unique(fs)) - len(unique_edges) + len(fs),
        float(areas.sum() / 2),
        volume,
    )


def surface_samples(vs, fs):
    # Vertices and interior samples on both surfaces catch removed tips as well
    # as new chords across recesses. Bound the cost on very large source hulls.
    def sample(a, n):
        return a if len(a) <= n else a[np.linspace(0, len(a) - 1, n, dtype=int)]

    tri = vs[sample(fs, 6000)]
    return np.vstack(
        [
            sample(vs, 10000),
            tri.mean(axis=1),
            (tri[:, 0] + tri[:, 1]) / 2,
            (tri[:, 1] + tri[:, 2]) / 2,
            (tri[:, 2] + tri[:, 0]) / 2,
        ]
    )


def triangle_candidates(count, total, profile, limit):
    # Adding a ceiling may introduce a coarser trial. It must never discard
    # the candidates that made the automatic profile feasible on the same mesh.
    if profile == "quality":
        start = min(0.99, limit / total)
    else:
        start = 0.09 if profile == "balanced" else 0.025
    ratios = {start, *(r for r in (0.06, 0.14, 0.29, 0.51, 0.75, 0.91) if r >= start)}
    if limit is not None and profile != "quality":
        ratios.add(min(start, max(0.008, limit / total / 2)))
    return sorted({min(count - 1, max(16, int(count * ratio))) for ratio in ratios})


def optimize_reference_mesh(vs, fs, parts, profile, limit):
    from mathutils.bvhtree import BVHTree

    whole = float(np.linalg.norm(np.ptp(vs, axis=0)))
    _, error_fraction, measure_change = MESH_PRESETS[profile]
    socket = parts.get("kind") == "socket"
    frame = parts.get("kind") == "measured_frame"
    if socket:
        groups = [
            ("Handset", parts["handset_faces"]),
            ("Cradle", len(fs) - parts["handset_faces"]),
        ]
    else:
        groups = parts.get("groups", [("Surface", len(fs))])
    tags = np.repeat(np.arange(len(groups)), [n for _, n in groups])
    assert len(tags) == len(fs)
    raw = len(fs)
    record = {
        "source_triangles": raw,
        "triangle_limit": limit,
        "mesh_profile": profile,
        "surface_error_fraction_of_diagonal": error_fraction,
        "area_and_volume_relative_tolerance": measure_change,
        "components": [],
    }
    if profile == "quality" and (limit is None or raw <= limit):
        record.update(output_triangles=raw, strategy="original reconstructed surface")
        return vs, fs, record
    chunks = mesh_components(fs, len(vs))
    out_v, out_f, out_t = [], [], []
    offset = 0
    for which in chunks:
        used, local = np.unique(fs[which], return_inverse=True)
        v, f, t = vs[used], local.reshape(-1, 3), tags[which]
        vv, ff, tt = v, f, t
        part = groups[t[0]][0]
        diagonal = float(np.linalg.norm(np.ptp(v, axis=0)))
        tol = min(
            error_fraction * whole, diagonal * (0.008 if profile == "game" else 0.004)
        )
        method, max_error = "original", 0.0
        # A mixed component carries real projection boundaries. Centroid-based
        # reclassification after collapse can assign a long triangle to a thin stripe.
        # Dissolve within surface classes and retain the input if validation fails.
        shared_band = parts.get("kind") == "layered_loft" and len(np.unique(t)) > 1
        planar = (frame and part != "Raised detail") or shared_band
        if planar or len(f) >= 80:
            src_signature = surface_signature(v, f)
            require(
                src_signature is not None,
                "Reconstructed component has invalid triangles or edge incidence",
            )
            source_tree = BVHTree.FromPolygons(v, f, all_triangles=True)
            src_points = surface_samples(v, f)
            if shared_band:
                attempts = {"game": [4.0, 2.0, 1.0, 0.1], "balanced": [2.0, 1.0, 0.1], "quality": [0.5, 0.1]}[profile]
            elif planar:
                attempts = [0.1]
            else:
                attempts = triangle_candidates(len(f), raw, profile, limit)
            for target in attempts:
                if planar:
                    cv, cf, ct = planar_component(v, f, t, angle_degrees=target)
                else:
                    cv, cf = collapse_component(v, f, target)
                    ct = np.full(len(cf), t[0], dtype=t.dtype)
                sig = surface_signature(cv, cf)
                if sig is None or sig[0] != src_signature[0] or len(cf) >= len(f):
                    continue
                if (
                    abs(sig[1] - src_signature[1]) > measure_change * src_signature[1]
                    or abs(sig[2] - src_signature[2])
                    > measure_change * max(abs(src_signature[2]), 1e-15)
                    or len(mesh_components(cf, len(cv))) != 1
                    or (planar and set(ct) != set(t))
                ):
                    continue
                dest_tree = BVHTree.FromPolygons(cv, cf, all_triangles=True)
                distances = np.fromiter(
                    (
                        tree.find_nearest(p)[3]
                        for tree, points in (
                            (dest_tree, src_points),
                            (source_tree, surface_samples(cv, cf)),
                        )
                        for p in points
                    ),
                    dtype=float,
                )
                if np.quantile(distances, 0.99) > tol or distances.max() > 3 * tol:
                    continue
                vv, ff, tt = cv, cf, ct
                if shared_band:
                    method = f"material boundary constrained dissolve ({target:g} degrees)"
                else:
                    method = "coplanar dissolve" if planar else "quadric collapse"
                max_error = float(distances.max() / whole)
                break
        out_v.append(vv)
        out_f.append(ff + offset)
        out_t.append(tt)
        offset += len(vv)
        record["components"].append(
            {
                "part": part,
                "source_triangles": len(f),
                "output_triangles": len(ff),
                "strategy": method,
                "max_sampled_error_fraction_of_diagonal": max_error,
            }
        )
    vs, fs, tags = np.vstack(out_v), np.vstack(out_f), np.concatenate(out_t)
    fs = fs[np.argsort(tags, kind="stable")]
    counts = np.bincount(tags, minlength=len(groups))
    if parts.get("groups"):
        parts["groups"] = [(label, int(n)) for (label, _), n in zip(groups, counts)]
    if socket:
        split = int(counts[0])
        handset, cradle = np.unique(fs[:split]), np.unique(fs[split:])
        order = np.r_[handset, cradle]
        vs, fs = vs[order], np.argsort(order)[fs]
        parts.update(handset_faces=split, handset_vertices=len(handset))
    record.update(
        strategy="component topology and bidirectional sampled distance",
        output_triangles=len(fs),
    )
    if limit is not None and len(fs) > limit:
        suggestion = (
            "Increase the limit."
            if profile == "game"
            else "Increase the limit or choose Game ready."
        )
        raise ValueError(
            f"Triangle limit {limit} could not be met within {profile} shape tolerances "
            f"({len(fs)} triangles). {suggestion}"
        )
    return vs, fs, record


def atlas_overlap(uv, size):
    # Match the atlas writer's sample positions. Shared edges are not overlapping interiors.
    points = uv.reshape(-1, 2) * (size - 1)
    faces = np.arange(len(points)).reshape(-1, 3)
    counts = np.zeros(size * size, np.uint32)
    for _, pixels, bary in triangle_samples(points, faces, (size, size)):
        np.add.at(counts, pixels[bary.min(axis=1) > 1e-7], 1)
    covered = int(np.count_nonzero(counts))
    require(covered > 0, "UV atlas has no interior samples")
    overlaps = int(np.count_nonzero(counts > 1))
    return {"resolution": size, "covered_pixels": covered, "overlap_pixels": overlaps,
            "overlap_fraction": overlaps / covered, "coverage_fraction": covered / (size * size)}


def prepare_surface(vs, fs, parts, size, chart_uv=None):
    import bpy

    mesh = bpy.data.meshes.new("Reference surface")
    mesh.from_pydata(vs.tolist(), [], fs.tolist())
    mesh.update()
    obj = bpy.data.objects.new("Reference model", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    socket = parts.get("kind") == "socket"
    if socket:
        cut = parts["handset_vertices"]
        for name, indices in (("Handset", range(cut)), ("Cradle", range(cut, len(vs)))):
            obj.vertex_groups.new(name=name).add(list(indices), 1.0, "REPLACE")
    mesh = obj.data
    flat_count = sum(
        n for label, n in parts.get("groups", []) if label != "Raised detail"
    )
    for p in mesh.polygons:
        p.use_smooth = p.index >= flat_count
    mesh.set_sharp_from_angle(angle=math.radians(38))
    attempts = []
    if chart_uv is not None:
        chart_uv = np.asarray(chart_uv, dtype=float)
        require(chart_uv.shape == (len(fs), 3, 2) and np.isfinite(chart_uv).all()
                and np.all((chart_uv >= 0) & (chart_uv <= 1)), "Invalid detail chart")
        measured = atlas_overlap(chart_uv, size)
        require(measured["overlap_fraction"] <= .001, "Observed detail UV chart overlaps")
        layer = mesh.uv_layers.new(name="UVMap")
        blender_uv = chart_uv.copy()
        blender_uv[:, :, 1] = 1 - blender_uv[:, :, 1]
        layer.data.foreach_set("uv", blender_uv.astype(np.float32).ravel())
        normals = np.array([tuple(n.vector) for n in mesh.corner_normals]).reshape(-1, 3, 3)
        return obj, np.asarray(vs, np.float32), fs, chart_uv, normals, [measured]
    # Keep the existing layout whenever it passes the project's 0.1% overlap criterion.
    for angle in (62, 42, 30, 18):
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(
                angle_limit=math.radians(angle), island_margin=0.0025,
                margin_method="FRACTION", area_weight=0.15, scale_to_bounds=True,
            )
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        uv = np.asarray([tuple(item.uv) for item in mesh.uv_layers.active.data]).reshape(-1, 3, 2)
        uv[:, :, 1] = 1 - uv[:, :, 1]
        measured = atlas_overlap(uv, size)
        attempts.append({"chart_angle_degrees": angle, **measured})
        if measured["overlap_fraction"] <= 0.001:
            break
    else:
        raise ValueError(f"UV overlap exceeds 0.1% at {size}px: {attempts}")
    vs = np.asarray([tuple(v.co) for v in mesh.vertices])
    fs = np.asarray([tuple(p.vertices) for p in mesh.polygons])
    normals = np.asarray([tuple(n.vector) for n in mesh.corner_normals]).reshape(
        -1, 3, 3
    )
    return obj, vs, fs, uv, normals, attempts


def spindle_photographic_profiles(view):
    """Find a free, narrow shaft below a wider support at native sampling."""
    h, w = view.rgb.shape[:2]
    x0, y0, x1, y1 = view.box * view.step
    if getattr(view, "clipped", False):
        return []
    photo = view.rgb[y0 : y1 + 1, x0 : x1 + 1].astype(np.int16)
    height, width = photo.shape[:2]
    if view.alpha is None:
        # Difference against the local background retains a dark bit only a
        # few native pixels wide without attaching a floor halo to its tip.
        bg = view.row_background[y0 : y1 + 1, None]
        fg = np.abs(photo - bg).max(2) > max(13.0, view.noise_floor)
    else:
        fg = view.alpha[y0 : y1 + 1, x0 : x1 + 1] >= 112
    # Specular rows on polished metal split the observed width into short
    # dark runs. Bridge highlights confined between two nearby edges on
    # the same native row while retaining the full external silhouette.
    holes = max(1, int(round(0.0045 * height)))
    for row in fg:
        starts, ends = (
            np.flatnonzero(np.diff(np.r_[False, row, False])).reshape(-1, 2).T
        )
        for a, b in zip(ends[:-1], starts[1:]):
            if b - a <= holes:
                row[a:b] = True
    min_height = max(12, int(0.035 * height))
    max_width = max(5.0, 0.024 * height)
    chains = []
    active = []
    for y, row in enumerate(fg):
        intervals = run_indices(row, 1)
        starts = []
        for lo, hi in intervals:
            mid = (lo + hi - 1) * 0.5
            if hi - lo > max_width:
                continue
            compatible = [
                (abs(mid - t[-1][1]), i)
                for i, t in enumerate(active)
                if abs(mid - t[-1][1]) <= max(1.5, 0.25 * (t[-1][2] + hi - lo))
            ]
            track = active.pop(min(compatible)[1]) if compatible else []
            track.append((y, mid, hi - lo))
            starts.append(track)
        chains.extend(track for track in active if len(track) >= min_height)
        active = starts
    chains.extend(track for track in active if len(track) >= min_height)
    results = []
    for chain in chains:
        rows, centers, widths = np.array(chain).T
        if widths.mean() < 1.2 or len(chain) < 4 * np.median(widths):
            continue
        slope, intercept = np.polyfit(rows, centers, 1)
        if abs(slope) > 0.34:
            continue
        if np.quantile(abs(centers - (intercept + slope * rows)), 0.88) > max(
            2.0, np.median(widths) * 0.68
        ):
            continue
        end = int(rows[-1])
        start = int(rows[0])
        radius = max(1.0, np.median(widths) / 2)
        axis_x = lambda y: int(np.clip(round(intercept + slope * y), 0, width - 1))
        # A free end has a clear gap beneath it in the range where another
        # solid support would otherwise make this a bridge.
        gap = 0
        for y in range(end + 1, min(height, end + int(0.25 * height))):
            x = axis_x(y)
            band = fg[y, max(0, x - int(radius)) : x + int(radius) + 1]
            if band.any():
                break
            gap += 1
        if gap < max(3 * radius, min_height * 0.46) or end > height - 0.025 * height:
            continue
        # Walk the broader profile above the bit: shoulder/chuck and its
        # mounting neck. At a branch or housing-wide row stop inferring a
        # radial surface; those pixels may represent unrelated material.
        attachment = []
        for y in range(start - 1, max(-1, start - int(0.24 * height)), -1):
            x = axis_x(y)
            if not fg[y, x]:
                break
            left = np.flatnonzero(~fg[y, :x])
            right = np.flatnonzero(~fg[y, x:])
            lo = int(left[-1]) + 1 if len(left) else 0
            hi = x + int(right[0]) if len(right) else width
            wid = hi - lo
            center = (lo + hi - 1) / 2
            if (
                wid > max(8.5 * radius * 2, 0.13 * height)
                or abs(center - x) > 0.34 * wid + 2
            ):
                break
            attachment.append((y, center, wid))
        if len(attachment) < max(6, min_height * 0.21):
            continue
        upper = np.array(attachment)
        if np.quantile(upper[:, 2], 0.72) < 2.1 * np.median(widths):
            continue
        if np.mean(np.abs(upper[:, 1] - (intercept + slope * upper[:, 0]))) > max(
            3.0, np.median(upper[:, 2]) * 0.23
        ):
            continue
        # Separate the narrow shank from the shoulder at its visible diameter
        # change. A slightly tapered collet may start inside the track's
        # permissive search width.
        common_width = float(np.median(widths[len(widths) // 3 :]))
        broad = run_indices(widths > max(common_width * 1.60, common_width + 3), 3)
        if broad and broad[0][0] <= 2:
            start += broad[0][1]
        # Keep the measured stations. Coordinates are native pixels in the
        # original image and stay independent of the downsampled hull grid.
        samples = np.vstack((upper[::-1], np.array(chain)))
        samples[:, 0] += y0
        samples[:, 1] += x0
        results.append(
            {
                "rows": samples,
                "root_row": int(start + y0),
                "end_row": int(end + y0),
                "tip_x": float(intercept + slope * end + x0),
                "tip_y": float(end + y0),
                "slope": float(slope),
                "intercept": float(intercept + x0 - slope * y0),
                "gap_px": int(gap),
                "diameter_px": common_width,
                "observed_bit_px": int(end - start + 1),
                "support_px": int(len(attachment)),
            }
        )
    return results


def spindle_mesh_crossings(vertices, faces, position):
    """Heights where a vertical line intersects the triangles of the existing mesh."""
    p = vertices[faces]
    a = p[:, 0, :2]
    b = p[:, 1, :2] - a
    c = p[:, 2, :2] - a
    d = np.asarray(position) - a
    determinant = b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0]
    valid = np.abs(determinant) > 1.0e-12
    ids = np.flatnonzero(valid)
    s = (d[ids, 0] * c[ids, 1] - d[ids, 1] * c[ids, 0]) / determinant[ids]
    t = (b[ids, 0] * d[ids, 1] - b[ids, 1] * d[ids, 0]) / determinant[ids]
    inside = (s >= 0) & (t >= 0) & (s + t <= 1)
    ids = ids[inside]
    zs = (
        p[ids, 0, 2]
        + s[inside] * (p[ids, 1, 2] - p[ids, 0, 2])
        + t[inside] * (p[ids, 2, 2] - p[ids, 0, 2])
    )
    zs.sort()
    return zs[np.r_[True, np.diff(zs) > 1.0e-7]] if len(zs) else zs


def spindle_station_data(observations, views, cameras):
    """Use bounded foreground-distance fitting in native pixels for a terminal axis."""
    scales = {}
    offsets = {}
    stations = {}
    for role, obs in observations.items():
        v = views[role]
        cam = cameras[role]
        span = v.step * (v.box[2:] - v.box[:2])
        scales[role] = span / cam.span
        offsets[role] = v.step * v.box[:2] - scales[role] * cam.lo
        stations[role] = scales[role][:, None] * cam.matrix[:2]
    matrix = np.concatenate(list(stations.values()))
    if np.linalg.svd(matrix, compute_uv=False)[-1] / np.linalg.norm(matrix) < 0.055:
        return None
    if (
        max(
            np.linalg.norm(cameras[a].matrix[2] - cameras[b].matrix[2])
            for a in observations
            for b in observations
        )
        < 0.23
    ):
        return None
    physical_lengths = []
    radii = []
    for r, obs in observations.items():
        projected_z = -stations[r][1, 2]
        if projected_z <= 0:
            return None
        physical_lengths.append((obs["tip_y"] - obs["root_row"]) / projected_z)
        radii.append(obs["diameter_px"] / (2 * scales[r][0]))
    length = float(np.median(physical_lengths))
    radius = float(np.median(radii))
    if (
        min(physical_lengths) < 0.66 * max(physical_lengths)
        or min(radii) < 0.59 * max(radii)
        or length < 5 * radius
    ):
        return None

    def station(height_fraction):
        target = {}
        edges = {}
        for role, obs in observations.items():
            y = obs["tip_y"] + height_fraction * length * stations[role][1, 2]
            rr = obs["rows"]
            x = float(np.interp(y, rr[:, 0], rr[:, 1]))
            half = float(np.interp(y, rr[:, 0], rr[:, 2]) * 0.5)
            target[role] = np.array([x, y])
            edges[role] = max(0.65, half)
        rhs = np.concatenate([target[r] - offsets[r] for r in observations])
        seed = np.linalg.lstsq(matrix, rhs, rcond=None)[0]

        def residual(point):
            delta = (matrix @ point - rhs).reshape(-1, 2)
            radii_px = np.array(list(edges.values()))
            # Distance to the observed native shaft edges. At the free tip
            # both coordinates constrain the fit; inside the shaft only the
            # transverse excursion is a violation of the silhouette.
            exterior = np.maximum(0.0, np.abs(delta[:, 0]) - radii_px)
            above_tip = np.maximum(0.0, np.abs(delta[:, 1]) - 1.0)
            if height_fraction < 0.1:
                error = np.hypot(exterior, above_tip)
            else:
                error = np.hypot(exterior, 0.35 * above_tip)
            return (
                error.max()
                + 0.16 * np.sqrt(np.mean(error * error))
                + 0.03 * np.linalg.norm(delta, axis=1).mean()
            )

        # An iteratively reweighted least-squares minimax start avoids a
        # single view driving the position in a foreshortened camera setup.
        best = seed.copy()
        loss = residual(seed)
        weight = np.ones(len(observations))
        for _ in range(38):
            w = np.repeat(np.sqrt(weight), 2)
            point = np.linalg.lstsq(w[:, None] * matrix, w * rhs, rcond=None)[0]
            v = residual(point)
            if v < loss:
                loss, best = v, point
            norms = np.linalg.norm((matrix @ point - rhs).reshape(-1, 2), axis=1)
            weight *= np.clip(norms / max(norms.mean(), 1.0e-6), 0.82, 1.18)
            weight = np.clip(weight, 0.06, 16)
        for step in radius * np.array([1.0, 0.5, 0.25, 0.12, 0.055]):
            for _ in range(3):
                around = best + step * np.array(
                    [
                        [x, y, z]
                        for x in (-1, 0, 1)
                        for y in (-1, 0, 1)
                        for z in (-1, 0, 1)
                    ]
                )
                scores = [residual(p) for p in around]
                i = int(np.argmin(scores))
                if scores[i] >= loss - 1.0e-5:
                    break
                best = around[i]
                loss = scores[i]
        return best, seed

    tip, unrefined = station(0)
    mid, _ = station(0.90)
    tilt = (mid[:2] - tip[:2]) / max(0.60 * length, mid[2] - tip[2])
    if np.linalg.norm(tilt) > 0.20:
        tilt *= 0.20 / np.linalg.norm(tilt)
    # A stationary vertical line remains a valid candidate. A tilt is used
    # only when all measured native centreline slopes are better explained.
    observed = np.array([c["slope"] for c in observations.values()])

    def slope_error(t):
        direction = np.r_[t, 1.0]
        slopes = np.array(
            [(s @ direction)[0] / (s @ direction)[1] for s in stations.values()]
        )
        return float(np.mean((slopes - observed) ** 2))

    tilts = [tilt * f for f in (0.0, 0.25, 0.5, 0.75, 1.0)]
    tilt = min(tilts, key=slope_error)
    minimax = tip.copy()
    axis = np.r_[tilt, 1.0]
    roles = list(observations)
    target = np.stack(
        [[observations[r]["tip_x"], observations[r]["tip_y"]] for r in roles]
    )
    ratio = np.array([observations[r]["diameter_px"] for r in roles])

    def interval_agreement(point):
        overlaps = []
        errors = []
        precision = []
        for j, r in enumerate(roles):
            obs = observations[r]
            st = stations[r]
            projected = st @ point + offsets[r]
            e = projected - target[j]
            errors.append(float(np.linalg.norm(e)))
            # Overlap of two measured-width intervals is computed in native
            # source rows. Below the true tip and outside the observed edges
            # the source explicitly contributes zero intersection.
            heights = np.linspace(0, length, 35)
            xy = projected + (st @ axis)[None, :] * heights[:, None]
            rr = obs["rows"]
            measured_x = np.interp(xy[:, 1], rr[:, 0], rr[:, 1])
            wh = np.interp(xy[:, 1], rr[:, 0], rr[:, 2]) * 0.5
            rh = radius * scales[r][0]
            join = np.minimum(measured_x + wh, xy[:, 0] + rh) - np.maximum(
                measured_x - wh, xy[:, 0] - rh
            )
            join = np.maximum(0.0, join) * (
                (xy[:, 1] <= obs["tip_y"]) & (xy[:, 1] >= obs["root_row"])
            )
            area = float(join.mean())
            union = 2 * rh + obs["diameter_px"] - area
            overlaps.append(area / max(union, 1.0))
            precision.append(area / (2 * rh))
        return np.array(overlaps), np.array(errors), np.array(precision)

    min_overlap, min_error, _ = interval_agreement(minimax)
    # A point reducing the maximum Euclidean distance can miss every narrow
    # shaft. Permit a consensus update only when two distinct source profiles
    # gain actual overlap, while bounding the worst tip residual in diameters
    # and in source frame height. Every photograph remains in the evaluation.
    limits = np.minimum(
        np.array([(views[r].box[3] - views[r].box[1]) * views[r].step for r in roles])
        * 0.024,
        np.maximum(2.02 * ratio, min_error + 1),
    )

    def quality(point):
        overlap, errors, precision = interval_agreement(point)
        return float(
            np.mean(overlap)
            + 0.24 * np.sort(overlap)[-2]
            + 0.06 * np.mean(precision)
            - 0.025 * np.mean(errors / ratio)
            - 0.014 * np.max(errors / ratio)
            - 3.0 * np.max(np.maximum(0.0, errors - limits) / ratio)
        )

    candidates = [minimax, unrefined]
    for i in range(len(roles)):
        for j in range(i):
            pair = [roles[i], roles[j]]
            lhs = np.concatenate([stations[r] for r in pair])
            rhs = np.concatenate([target[roles.index(r)] - offsets[r] for r in pair])
            point = np.linalg.lstsq(lhs, rhs, rcond=None)[0]
            candidates.extend(
                minimax + f * (point - minimax) for f in np.linspace(0.05, 1, 20)
            )
    best = max(candidates, key=quality)
    best_score = quality(best)
    for step in radius * np.array([0.65, 0.24, 0.10, 0.045]):
        for _ in range(2):
            points = best + step * np.array(
                [[x, y, z] for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]
            )
            scores = [quality(p) for p in points]
            k = int(np.argmax(scores))
            if scores[k] <= best_score + 1.0e-5:
                break
            best, best_score = points[k], scores[k]
    votes, err, precision = interval_agreement(best)
    if (
        np.count_nonzero(votes > 0.12) >= 2
        and votes.mean() > min_overlap.mean() + 0.07
        and np.all(err <= limits + 0.02)
    ):
        tip = best
    else:
        votes, err, precision = interval_agreement(minimax)
    evidence = {}
    worst = 0.0
    for role, obs in observations.items():
        p = stations[role] @ tip + offsets[role]
        measured = np.array([obs["tip_x"], obs["tip_y"]])
        dz = p - measured
        raw = stations[role] @ unrefined + offsets[role] - measured
        height = (views[role].box[3] - views[role].box[1]) * views[role].step
        worst = max(worst, np.linalg.norm(dz) / height)
        evidence[role] = {
            "observed_tip_px": measured.tolist(),
            "projected_tip_px": p.tolist(),
            "tip_error_px": float(np.linalg.norm(dz)),
            "initial_tip_error_px": float(np.linalg.norm(raw)),
            "measured_diameter_px": obs["diameter_px"],
            "measured_gap_px": obs["gap_px"],
            "shank_length_px": obs["observed_bit_px"],
            "native_root_row": obs["root_row"],
            "minimax_tip_error_px": float(min_error[roles.index(role)]),
            "minimax_row_overlap_iou": float(min_overlap[roles.index(role)]),
            "retained_row_overlap_iou": float(votes[roles.index(role)]),
            "predicted_shank_on_source_fraction": float(precision[roles.index(role)]),
        }
    if worst > 0.024:
        return None
    return dict(
        tip=tip,
        tilt=tilt,
        length=length,
        radius=radius,
        scales=scales,
        stations=stations,
        evidence=evidence,
        worst=worst,
    )


def spindle_flute_trace(rgb, observation):
    """Sample original image rows across a measured free shaft, excluding both ends."""
    diameter = observation["diameter_px"]
    y = np.arange(observation["root_row"] + 2, observation["tip_y"] - 3, dtype=int)
    if len(y) < 32 or diameter < 8:
        return None
    center = observation["intercept"] + y * observation["slope"]
    offset = np.linspace(-1.24, 1.24, 125) * diameter
    x = center[:, None] + offset
    ix = np.floor(x).astype(int)
    if ix.min() < 0 or ix.max() >= rgb.shape[1] - 1:
        return None
    fraction = x - ix
    yy = y[:, None]
    gray = (
        rgb[yy, ix] * (1 - fraction[:, :, None])
        + rgb[yy, ix + 1] * fraction[:, :, None]
    ).mean(axis=2)
    background = np.median(np.column_stack((gray[:, :8], gray[:, -8:])), axis=1)
    dark = np.percentile(gray[:, 47:78], 15, axis=1)
    contrast = background - dark
    if np.percentile(contrast, 10) < 35:
        return None
    difference = (background[:, None] - gray) / contrast[:, None]
    row = np.arange(len(y))
    widths = []
    edges = []
    for level in (0.08, 0.14, 0.22, 0.31, 0.40):
        inside = difference > level
        left = np.argmax(inside, axis=1)
        right = len(offset) - 1 - np.argmax(inside[:, ::-1], axis=1)
        if (
            (left < 1).any()
            or (right >= len(offset) - 1).any()
            or (left + 1 >= right).any()
        ):
            return None

        def crossing(a, b):
            lo, hi = difference[row, a], difference[row, b]
            return offset[a] + (level - lo) / (hi - lo) * (offset[b] - offset[a])

        lo, hi = crossing(left - 1, left), crossing(right + 1, right)
        widths.append(hi - lo)
        edges.append(np.column_stack((-lo, hi)))
    station = (observation["tip_y"] - y) / (
        observation["tip_y"] - observation["root_row"]
    )
    return station, np.asarray(widths).T, np.asarray(edges)[2], gray[:, 47:78]


def spindle_flute_sine(station, signal, cycles):
    phase = 2 * np.pi * cycles * station
    linear = np.column_stack((np.ones_like(station), station))
    design = np.column_stack((np.cos(phase), np.sin(phase), linear))
    coef = np.linalg.lstsq(design, signal, rcond=None)[0]
    residual = signal - design @ coef
    baseline = signal - linear @ np.linalg.lstsq(linear, signal, rcond=None)[0]
    explained = 1 - np.sum(residual**2, axis=0) / np.maximum(
        1e-8, np.sum(baseline**2, axis=0)
    )
    return np.hypot(coef[0], coef[1]), np.arctan2(-coef[1], coef[0]), explained


def spindle_measured_flute(views, observations, cameras):
    """Return a shallow observed relief only when native width and diagonal bands agree."""
    if len(observations) < 3:
        return None
    traces = {
        role: spindle_flute_trace(views[role].rgb, obs)
        for role, obs in observations.items()
    }
    if any(trace is None for trace in traces.values()):
        return None
    cycles = np.linspace(1.8, min(8.0, min(len(t[0]) / 9 for t in traces.values())), 99)
    if cycles[-1] <= cycles[0]:
        return None
    independent = []
    for t, width, _, _ in traces.values():
        powers = np.array([np.mean(spindle_flute_sine(t, width, f)[2]) for f in cycles])
        independent.append(cycles[np.argmax(powers)])
    frequency = float(np.median(independent))
    if np.max(np.abs(np.asarray(independent) - frequency)) > 0.22 * frequency:
        return None
    phases = []
    amplitudes = []
    outer_diameters = []
    signed_slopes = []
    yaws = []
    per_role = {}
    for role, (station, width, sides, luma) in traces.items():
        amplitude, phase, score = spindle_flute_sine(station, width, frequency)
        edge_amp, edge_phase, edge_score = spindle_flute_sine(station, sides, frequency)
        if (
            np.min(amplitude) < 0.35
            or np.min(score) < 0.37
            or np.min(edge_amp) < 0.12
            or np.min(edge_score) < 0.17
            or np.cos(edge_phase[0] - edge_phase[1]) < 0.50
            or abs(np.mean(np.exp(1j * phase))) < 0.94
        ):
            return None
        # A directionless train of rings can change the width. The azimuthal
        # sense must also be visible in coherent native, high-contrast bands.
        linear = np.column_stack((np.ones_like(station), station))
        luma = luma - linear @ np.linalg.lstsq(linear, luma, rcond=None)[0]
        lateral = np.linspace(-0.8, 0.8, luma.shape[1])
        slopes = np.linspace(-1.5, 1.5, 101)
        phase_grid = np.exp(2j * np.pi * lateral[:, None] * slopes)
        bands = []
        for harmonic in (1, 2):
            spectrum = np.exp(2j * np.pi * frequency * harmonic * station) @ luma
            strength = np.abs(spectrum @ phase_grid)
            k = int(strength.argmax())
            coherent = strength[k] / max(1e-9, np.abs(spectrum).sum())
            if (
                abs(slopes[k]) < 0.16
                or strength[k] < 1.65 * strength[len(slopes) // 2]
                or strength[k] < 1.65 * strength[-1 - k]
                or coherent < 0.68
            ):
                continue
            bands.append((strength[k], slopes[k]))
        if not bands or np.std(luma) < 8:
            return None
        slope = float(max(bands)[1])
        yaws.append(
            float(np.arctan2(cameras[role].matrix[0, 1], cameras[role].matrix[0, 0]))
        )
        phases.append(float(np.angle(np.mean(np.exp(1j * phase)))))
        diameter = float(np.mean(np.median(width, axis=0)))
        amplitudes.append(float(np.median(amplitude)) / diameter)
        outer_diameters.append(
            float(np.percentile(width[:, 0], 90)) / observations[role]["diameter_px"]
        )
        signed_slopes.append(slope)
        per_role[role] = {
            "width_amplitude_px": float(np.median(amplitude)),
            "mean_native_width_px": diameter,
            "width_explained": float(np.median(score)),
            "signed_image_band_slope": slope,
            "both_edge_amplitudes_px": edge_amp.tolist(),
            "width_phase": phases[-1],
        }
    if np.any(np.sign(signed_slopes) != np.sign(signed_slopes[0])):
        return None
    # Both opposing silhouette sides showed a synchronous width oscillation.
    # A twofold angular mode is the lowest mode explaining this observation.
    direction = -int(np.sign(signed_slopes[0]))
    corrected = np.array(phases) + direction * 2 * np.array(yaws)
    mean_phase = float(np.angle(np.mean(np.exp(1j * corrected))))
    errors = []
    for i in range(len(corrected)):
        heldout = np.delete(corrected, i)
        estimate = np.angle(np.mean(np.exp(1j * heldout)))
        errors.append(abs(float(np.angle(np.exp(1j * (corrected[i] - estimate))))))
    if max(errors) > 0.72:
        return None
    return {
        "cycles_along_visible_shaft": frequency,
        "angular_order": 2,
        "direction": direction,
        "phase": mean_phase,
        "camera_right_angles": yaws,
        "outer_radius_relative_to_detection": float(np.median(outer_diameters)),
        "roles": per_role,
        "heldout_width_phase_errors_rad": errors,
        "max_fractional_radial_cut": min(0.18, 2 * float(np.median(amplitudes))),
    }


def spindle_flute_radii(measurement, station, theta, radius, shank_radius):
    """Cut inward from the source envelope, blending into the untouched rear and ends."""
    if measurement is None:
        return radius
    station, theta = np.broadcast_arrays(station, theta)
    phase = (
        2 * np.pi * measurement["cycles_along_visible_shaft"] * station
        + measurement["phase"]
        - measurement["direction"] * measurement["angular_order"] * theta
    )
    facing = np.max(
        np.stack(
            [
                np.cos(theta - (angle - np.pi / 2))
                for angle in measurement["camera_right_angles"]
            ]
        ),
        axis=0,
    )
    visible = np.clip((facing + 0.30) / 0.30, 0, 1)
    visible *= visible * (3 - 2 * visible)
    window = np.clip((station - 0.025) / 0.07, 0, 1) * np.clip(
        (0.975 - station) / 0.08, 0, 1
    )
    envelope = shank_radius * measurement["outer_radius_relative_to_detection"]
    # Replace axisymmetric width oscillations over the measured arc. Otherwise
    # each axial ring would count the same source undulation a second time.
    radius = radius + (envelope - radius) * window * visible
    return radius * (
        1
        - 0.5
        * measurement["max_fractional_radial_cut"]
        * (1 - np.cos(phase))
        * window
        * visible
    )


def spindle_geometry(vertices, faces, observations, fit, views, cameras):
    tip = fit["tip"]
    tilt = fit["tilt"]
    length = fit["length"]
    r_bit = fit["radius"]
    dz_min = min(
        (obs["tip_y"] - obs["rows"][0, 0]) / (-fit["stations"][r][1, 2])
        for r, obs in observations.items()
    )
    zroot = tip[2] + length

    def center(z):
        return np.r_[tip[:2] + tilt * (z - tip[2]), z]

    contacts = spindle_mesh_crossings(vertices, faces, center(zroot)[:2])
    below = contacts[contacts < tip[2]]
    higher = contacts[(contacts > zroot - 0.03 * length) & (contacts < tip[2] + dz_min)]
    if len(below) % 2 or not len(higher):
        return None
    if len(below) and tip[2] - below[-1] < 0.75 * r_bit:
        return None
    if np.any((contacts > tip[2]) & (contacts < zroot - 0.1 * length)):
        return None
    contact = float(higher[0])
    for _ in range(2):
        actual = spindle_mesh_crossings(vertices, faces, center(contact)[:2])
        upper = actual[(actual > zroot - 0.03 * length) & (actual < tip[2] + dz_min)]
        if not len(upper):
            return None
        contact = float(upper[0])
    top = contact + min(2 * r_bit, 0.085 * length)
    if top > tip[2] + dz_min:
        return None

    def source_row(r, z):
        obs = observations[r]
        d = center(z) - tip
        return obs["tip_y"] + fit["stations"][r][1] @ d

    def profile_radius(z):
        diam = []
        for role, obs in observations.items():
            rows = obs["rows"]
            wid = np.interp(source_row(role, z), rows[:, 0], rows[:, 2])
            diam.append(wid / fit["scales"][role][0])
        return float(np.median(diam) * 0.5)

    # Derive a piecewise circular profile from measured shoulder changes. A
    # cylinder with captured photographic detail is appropriate for flutes
    # narrower than the recoverable geometric sampling.
    sequence = np.linspace(tip[2] + min(0.17 * r_bit, 0.025 * length), top, 100)
    profile = np.array([profile_radius(z) for z in sequence])
    if (
        np.max(profile) > 13 * r_bit
        or np.quantile(profile[sequence < zroot], 0.85) > 1.6 * r_bit
    ):
        return None
    selected = {0, len(sequence) - 1}

    def simplify(i, j):
        if j - i < 2:
            return
        predicted = np.interp(
            sequence[i : j + 1], [sequence[i], sequence[j]], [profile[i], profile[j]]
        )
        errors = np.abs(profile[i : j + 1] - predicted)
        worst = int(np.argmax(errors))
        if errors[worst] < max(0.16 * r_bit, 0.0005) and j - i < 19:
            return
        if worst in (0, j - i):
            worst = (j - i) // 2
        pos = i + worst
        selected.add(pos)
        simplify(i, pos)
        simplify(pos, j)

    simplify(0, len(sequence) - 1)
    flute = spindle_measured_flute(views, observations, cameras)
    if flute:
        selected.update(np.flatnonzero(sequence < zroot))
    angles = np.arange(16) * 2 * np.pi / 16
    basis = np.column_stack((np.cos(angles), np.sin(angles)))
    places = [tip]
    triangles = []
    texcoords = []
    # The cylinder carries a seam in an unobserved direction. Its cap gets a
    # separate small circular chart, with margins inside the transfer swatch.
    u0, u1, v0, v1 = 0.02, 0.86, 0.02, 0.98
    tex_w = 192
    tex_h = 256
    cap_u, cap_v, cap_rx = 0.934, 0.79, 0.049
    cap_ry = cap_rx * tex_w / tex_h
    map_v = lambda z: v0 + (v1 - v0) * (z - tip[2]) / (top - tip[2])
    last_v = v0
    for n, k in enumerate(sorted(selected)):
        z = sequence[k]
        rad = profile[k]
        c = center(z)
        ring_radii = spindle_flute_radii(
            flute, (z - tip[2]) / length, angles, rad, r_bit
        )
        offsets = basis * np.broadcast_to(ring_radii, len(angles))[:, None]
        places.extend(c + np.column_stack((offsets, np.zeros(len(angles)))))
        a = 1 + n * len(basis)
        for j in range(len(basis)):
            b = (j + 1) % len(basis)
            ua = u0 + (u1 - u0) * j / len(basis)
            ub = u0 + (u1 - u0) * (j + 1) / len(basis)
            if n == 0:
                triangles.append([0, a + b, a + j])
                texcoords.append(
                    [[(ua + ub) * 0.5, v0], [ub, map_v(z)], [ua, map_v(z)]]
                )
            else:
                low = a - len(basis)
                triangles.extend([[low + j, low + b, a + b], [low + j, a + b, a + j]])
                texcoords.extend(
                    [
                        [[ua, last_v], [ub, last_v], [ub, map_v(z)]],
                        [[ua, last_v], [ub, map_v(z)], [ua, map_v(z)]],
                    ]
                )
        last_v = map_v(z)
    cap = len(places)
    places.append(center(top))
    a = cap - len(basis)
    for j in range(len(basis)):
        b = (j + 1) % len(basis)
        triangles.append([a + j, a + b, cap])
        texcoords.append(
            [
                [cap_u + cap_rx * basis[j, 0], cap_v + cap_ry * basis[j, 1]],
                [cap_u + cap_rx * basis[b, 0], cap_v + cap_ry * basis[b, 1]],
                [cap_u, cap_v],
            ]
        )
    vv = np.array(places)
    ff = np.array(triangles, np.int32)
    # Positive overlap at the axis is required; the lower tip must remain
    # separated from every substantial surface below it.
    high_hits = spindle_mesh_crossings(vertices, faces, center(top)[:2])
    if (np.count_nonzero(high_hits <= top) % 2) != 1:
        return None
    triangles_world = vv[ff]
    normals = np.cross(
        triangles_world[:, 1] - triangles_world[:, 0],
        triangles_world[:, 2] - triangles_world[:, 0],
    )
    normals /= np.maximum(1e-12, np.linalg.norm(normals, axis=1)[:, None])
    directions = np.asarray([cameras[role].matrix[2] for role in observations])
    borrowed = np.count_nonzero((normals @ directions.T).max(axis=1) < 0.1)
    # Preserve the photographed longitudinal pattern in a dedicated chart.
    sy, sx = np.indices((tex_h, tex_w))
    uu = (sx + 0.5) / tex_w
    vv_tex = 1 - (sy + 0.5) / tex_h
    zz = tip[2] + np.clip((vv_tex - v0) / (v1 - v0), 0, 1) * (top - tip[2])
    theta = np.clip((uu - u0) / (u1 - u0), 0, 1) * 2 * np.pi
    radii = np.interp(zz, sequence, profile)
    radii = spindle_flute_radii(flute, (zz - tip[2]) / length, theta, radii, r_bit)
    dx = radii * np.cos(theta)
    dy = radii * np.sin(theta)
    cap_zone = uu > (u1 + cap_u - cap_rx) * 0.5
    zz[cap_zone] = top
    dx[cap_zone] = np.clip((uu[cap_zone] - cap_u) / cap_rx, -1, 1) * profile[-1]
    dy[cap_zone] = np.clip((vv_tex[cap_zone] - cap_v) / cap_ry, -1, 1) * profile[-1]
    physical_offset = np.stack(
        [tilt[0] * (zz - tip[2]) + dx, tilt[1] * (zz - tip[2]) + dy, zz - tip[2]],
        axis=-1,
    )
    radius_offset = np.stack([dx, dy, np.zeros_like(zz)], axis=-1)
    tex_rgb = []
    faces_camera = []
    for r, obs in observations.items():
        yy = obs["tip_y"] + physical_offset @ fit["stations"][r][1]
        rr = obs["rows"]
        yy = yy.clip(rr[0, 0], rr[-1, 0])
        cx = np.interp(yy, rr[:, 0], rr[:, 1])
        ww = np.interp(yy, rr[:, 0], rr[:, 2])
        xx = cx + np.clip(radius_offset @ fit["stations"][r][0], -0.43 * ww, 0.43 * ww)
        tex_rgb.append(
            sample_pixels(
                views[r].rgb, np.column_stack([xx.ravel(), yy.ravel()])
            ).reshape(tex_h, tex_w, 3)
        )
        faces_camera.append(
            np.cos(theta) * cameras[r].matrix[2, 0]
            + np.sin(theta) * cameras[r].matrix[2, 1]
        )
    visible_weight = np.stack(faces_camera)
    # Select the most frontal native photograph for the high-frequency
    # swatch. Averaging phase-shifted stripes across all photos erases them.
    refs = np.argmax(visible_weight, axis=0)
    rgb = np.uint8(np.rint(np.stack(tex_rgb)[refs, sy, sx]).clip(0, 255))
    uv_chart = np.asarray(texcoords)
    info = {
        "method": "three_view_native_hanging_spindle_v1",
        "roles": list(observations),
        "source_measurements": fit["evidence"],
        "tip_world": tip.tolist(),
        "axis_tilt_xy_per_z": tilt.tolist(),
        "measured_shank_length": length,
        "measured_shank_radius": r_bit,
        "head_contact_z": contact,
        "cap_overlap_at_axis": top - contact,
        "axis_gap_to_lower_mesh": float(tip[2] - below[-1]) if len(below) else None,
        "tip_intersects_lower_mesh": False,
        "vertices": len(vv),
        "triangles": len(ff),
        "radius_stations": len(selected),
        "unobserved_facing_color_faces": int(borrowed),
        "swatch_size": [tex_w, tex_h],
        "swatch_policy": "Source-projected native rows; no synthetic flute normals.",
        "observed_flute": flute,
        "geometry_policy": "Measured radial envelope. Relief requires repeatable native width changes and matching diagonal bands in three views. Hidden back color is borrowed from observed directions.",
    }
    return dict(
        vertices=vv,
        faces=ff,
        texture_rgb=rgb,
        local_uv=uv_chart,
        chart_uv=uv_chart * [1.0, -1.0] + [0.0, 1.0],
        evidence=info,
    )


def captured_hanging_spindle(vertices, faces, views, cameras):
    """Resolve a calibrated free shaft only when several photographs and mesh contact agree."""
    from itertools import combinations, product

    available = {}
    for role, v in views.items():
        if role in ("top", "bottom", "high_angle"):
            continue
        obs = spindle_photographic_profiles(v)
        if obs:
            available[role] = sorted(obs, key=lambda o: -o["observed_bit_px"])[:4]
    if len(available) < 3:
        return None
    options = []
    for names in combinations(available, 3):
        for detected in product(*(available[n] for n in names)):
            observations = dict(zip(names, detected))
            fit = spindle_station_data(observations, views, cameras)
            if fit is not None:
                options.append((fit["worst"], fit, observations))
    for _, fit, observations in sorted(options, key=lambda x: x[0]):
        addition = spindle_geometry(vertices, faces, observations, fit, views, cameras)
        if addition is not None:
            return addition
    return None


def grille_hub_proposals(view, projected_center):
    """Propose smooth, bounded, dark central discs in the predicted end neighbourhood."""
    box = view.box * view.step
    native = view.rgb[box[1] : box[3] + 1, box[0] : box[2] + 1]
    step = max(1, round(max(native.shape[:2]) / 640))
    rgb = native[::step, ::step]
    gray = rgb.mean(2)
    gy, gx = np.gradient(partial_patch_mean(gray, 1))
    grad = np.hypot(gx, gy)
    height, width = gray.shape
    center = np.asarray(projected_center) * [
        (native.shape[1] - 1) / step,
        (native.shape[0] - 1) / step,
    ]
    lo = np.maximum(np.floor(center - [0.32 * height, 0.23 * height]).astype(int), 0)
    hi = np.minimum(
        np.ceil(center + [0.32 * height, 0.23 * height]).astype(int), [width, height]
    )
    if np.any(hi - lo < 10):
        return []
    crop = np.s_[lo[1] : hi[1], lo[0] : hi[0]]
    proposals = []
    for threshold in (1.6, 3.3):
        smooth = ((grad < threshold) & (gray > 12) & (gray < 140))[crop]
        previous = []
        segments = []
        parent = []

        def root(i):
            while i != parent[i]:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for y, row in enumerate(smooth):
            current = []
            for x0, x1 in np.flatnonzero(np.diff(np.r_[False, row, False])).reshape(
                -1, 2
            ):
                idx = len(parent)
                parent.append(idx)
                segments.append((y, int(x0), int(x1)))
                for j in previous:
                    _, left, right = segments[j]
                    if x0 < right and left < x1:
                        parent[root(j)] = root(idx)
                current.append(idx)
            previous = current
        groups = {}
        for i, seg in enumerate(segments):
            groups.setdefault(root(i), []).append(seg)
        for spans in groups.values():
            yy, xx, end = np.asarray(spans).T
            counts = end - xx
            n = counts.sum()
            width_px = end.max() - xx.min()
            height_px = yy.max() - yy.min() + 1
            if (
                min(width_px, height_px) < 5
                or max(width_px, height_px) > 0.18 * height
                or n < 0.00020 * height**2
                or n < 0.52 * width_px * height_px
            ):
                continue
            xy = (
                np.concatenate(
                    [
                        np.column_stack((np.arange(x, e), np.full(e - x, y)))
                        for y, x, e in spans
                    ]
                )
                + lo
            )
            avg = xy.mean(0)
            eig, axes2 = np.linalg.eigh(np.cov(xy.T))
            if eig[0] < 4 or eig[1] / eig[0] > 18:
                continue
            # Keep each observed component at both thresholds only if its
            # centre or fitted aspect contributed a different hypothesis.
            if any(
                np.linalg.norm(avg - v[0]) < 2.0
                and abs(np.sqrt(eig[0] / eig[1]) - v[2]) < 0.09
                for v in proposals
            ):
                continue
            proposals.append(
                (avg, 2 * axes2 * np.sqrt(eig), np.sqrt(eig[0] / eig[1]), n)
            )
    proposals = sorted(proposals, key=lambda p: -p[3])[:32]
    return [(p[0] * step, p[1] * step) for p in proposals]


def grille_polar_pixels(gray, center, basis, nr=64, nt=120):
    radial = np.linspace(0, 1, nr)
    angle = np.arange(nt) * 2 * np.pi / nt
    xy = (
        center
        + (radial[:, None, None] * np.stack((np.cos(angle), np.sin(angle)), 1))
        @ basis.T
    )
    inside = np.all((xy >= 0) & (xy < np.array(gray.shape[::-1]) - 1), axis=-1)
    if inside.mean() < 0.976:
        return None
    px = xy[..., 0].clip(0, gray.shape[1] - 1.001)
    py = xy[..., 1].clip(0, gray.shape[0] - 1.001)
    x = px.astype(int)
    y = py.astype(int)
    sx = px - x
    sy = py - y
    polar = (1 - sy) * ((1 - sx) * gray[y, x] + sx * gray[y, x + 1]) + sy * (
        (1 - sx) * gray[y + 1, x] + sx * gray[y + 1, x + 1]
    )
    return polar


def grille_pattern_score(polar):
    nr, nt = polar.shape
    # Suppress broad housing illumination and retain repeating spokes. A true
    # spoke stays at the same polar angle across multiple independent radii.
    active = polar[round(0.40 * nr) : round(0.92 * nr)]
    signal = active - sum(np.roll(active, i, axis=1) for i in range(-6, 7)) / 13
    profile = np.mean(signal, axis=0)
    sig = np.maximum(np.sqrt(np.mean(signal**2, axis=1)), 1.0)
    spectrum = np.fft.rfft(profile)
    band = np.abs(spectrum[8:36])
    count = int(8 + np.argmax(band))
    amplitude = 2 * band.max() / nt
    coherence = amplitude / np.mean(sig)
    # Circular ribs give repeated intensity ridges even away from the radial
    # bars. A linear fan/motor fin pattern cannot satisfy both measurements.
    radial = np.quantile(polar, 0.45, axis=1)
    smooth = np.convolve(
        np.pad(radial, (3, 3), mode="edge"), np.ones(7) / 7, mode="valid"
    )
    high = radial - smooth
    idx = np.arange(nr)
    peaks = np.where(
        (high >= np.roll(high, 1))
        & (high > np.roll(high, -1))
        & (high > 1.4)
        & (idx > 0.29 * nr)
        & (idx < nr - 2)
    )[0]
    if len(peaks) < 3:
        return None
    strength = float(np.median(high[peaks]))
    angular_contrast = float(np.mean(sig))
    phase = float(-np.angle(spectrum[count]) / count)
    score = (
        amplitude
        * np.clip(coherence, 0, 1.5)
        * np.sqrt(strength)
        * min(1, len(peaks) / 5)
    )
    return score, dict(
        spokes=count,
        phase=phase,
        rings=(peaks / (nr - 1)).tolist(),
        angular_amplitude=float(amplitude),
        angular_coherence=float(coherence),
        ring_contrast=strength,
        angular_contrast=angular_contrast,
    )


def grille_photo_pattern(view, projected_center):
    box = view.box * view.step
    gray = view.rgb[box[1] : box[3] + 1, box[0] : box[2] + 1].astype(np.float32).mean(2)
    best = None
    for center, hub in grille_hub_proposals(view, projected_center):
        for scale in (2.6, 3.0, 3.35, 3.7, 4.1):
            basis = hub * scale
            if (
                not 0.065 * gray.shape[0]
                < np.linalg.norm(basis, axis=0).max()
                < 0.27 * gray.shape[0]
            ):
                continue
            polar = grille_polar_pixels(gray, center, basis)
            scored = grille_pattern_score(polar) if polar is not None else None
            if scored and (best is None or scored[0] > best[0]):
                best = scored[0], center, basis, scored[1]
    if best is None:
        return None
    # Refine the projected ellipse using the repeatability of the actual bars.
    # Hub moments seed the fit; a small projected ellipse may be sheared.
    for sweep in range(2):
        initial = best
        for dx, dy in ((0, 0), (-3, 0), (3, 0), (0, -3), (0, 3)):
            center = initial[1] + np.array([dx, dy]) / (sweep + 1)
            for ratio in (0.93, 1.0, 1.07):
                for shear in (-0.07, 0, 0.07):
                    basis = initial[2] @ np.array([[ratio, shear], [0, 1.0]])
                    polar = grille_polar_pixels(gray, center, basis)
                    scored = grille_pattern_score(polar) if polar is not None else None
                    if scored and scored[0] > best[0]:
                        best = scored[0], center, basis, scored[1]
    score, center, basis, pattern = best
    # Expose the fitted radial response to an independent angular half: rings
    # must peak in both halves and spokes must stay phased on alternating radii.
    polar = grille_polar_pixels(gray, center, basis, nr=96, nt=192)
    if polar is None:
        return None
    result = grille_pattern_score(polar)
    if result is None:
        return None
    _, pattern = result
    pattern.update(
        score=float(score),
        center_native=center.tolist(),
        basis_native=basis.tolist(),
        native_dimensions=gray.shape[::-1],
        role=view.role,
    )
    return pattern


def grille_rib_measurements(view, pattern):
    if pattern["angular_coherence"] < 0.48 or pattern["angular_amplitude"] < 7:
        return None
    box = view.box * view.step
    gray = view.rgb[box[1] : box[3] + 1, box[0] : box[2] + 1].astype(np.float32).mean(2)
    center = np.asarray(pattern["center_native"])
    basis = np.asarray(pattern["basis_native"])
    polar = grille_polar_pixels(gray, center, 1.40 * basis, nr=176, nt=192)
    if polar is None:
        return None
    count = pattern["spokes"]
    phase = pattern["phase"]
    freq = np.fft.rfft(polar, axis=1)
    # Reconstruct the signed phase-locked Fourier component independently
    # in three disjoint bands, without re-estimating a frequency per spoke.
    band_results = []
    for lo, hi in ((0.42, 0.61), (0.64, 0.82), (0.85, 1.01)):
        subset = freq[round(lo / 1.4 * 175) : round(hi / 1.4 * 175)].mean(0)
        dominant = int(np.argmax(abs(subset[8:36])) + 8)
        amplitude = 2 * abs(subset[count]) / 192
        phase_difference = float(np.angle(subset[count] * np.exp(1j * count * phase)))
        if dominant != count or amplitude < 5 or abs(phase_difference) > 0.80:
            return None
        band_results.append([dominant, float(amplitude), phase_difference])
    amplitude = 2 * np.real(freq[:, count] * np.exp(1j * count * phase)) / 192
    response = np.convolve(amplitude, np.ones(7) / 7, mode="same")
    runs = run_indices(
        response > max(2.5, 0.19 * np.quantile(response, 0.90)), min_size=24
    )
    if not runs:
        return None
    start, stop = max(runs, key=lambda ab: ab[1] - ab[0])
    radius_scale = 1.40 / 175
    hub, outer = start * radius_scale, stop * radius_scale
    if not 0.18 < hub / outer < 0.55:
        return None
    # Locate circular wires on rays midway between the observed radial
    # spokes, with local prominence and minimum separation in normalized radius.
    sectors = []
    for i in range(count):
        theta = phase + 2 * np.pi * (i + 0.5) / count
        j = round(theta / (2 * np.pi) * 192)
        ray = np.median(polar[:, np.array([j - 1, j, j + 1]) % 192], axis=1)
        ray = np.convolve(
            np.pad(ray, 2, mode="edge"), [0.07, 0.24, 0.38, 0.24, 0.07], mode="valid"
        )
        candidates = []
        for k in range(max(5, start - 10), min(170, stop + 9)):
            prominence = min(
                ray[k] - ray[k - 5 : k].min(), ray[k] - ray[k + 1 : k + 6].min()
            )
            if ray[k] >= ray[k - 1] and ray[k] > ray[k + 1] and prominence >= 5:
                candidates.append((float(prominence), k))
        chosen = []
        for strength, k in sorted(candidates, reverse=True):
            if all(abs(k - n) >= 7 for n in chosen):
                chosen.append(k)
        sectors.append(
            sorted(
                k * radius_scale
                for k in chosen
                if hub + 0.065 < k * radius_scale < outer - 0.045
            )
        )
    # One true circumferential bar must be visible in separated sectors.
    domain = np.linspace(hub + 0.065, outer - 0.048, 160)
    votes = np.array(
        [
            sum(any(abs(value - r) < 0.035 for value in ray) for ray in sectors)
            for r in domain
        ]
    )
    indices = np.where(
        (votes >= np.roll(votes, 1))
        & (votes >= np.roll(votes, -1))
        & (votes >= max(5, np.ceil(0.48 * count)))
    )[0]
    rings = []
    for k in sorted(indices, key=lambda j: -int(votes[j])):
        if all(abs(domain[k] - v) > 0.075 for v in rings):
            rings.append(domain[k])
    rings = np.array(sorted(rings))
    if not 3 <= len(rings) <= 9:
        return None
    observed = [
        int(sum(any(abs(r - v) < 0.046 for r in ray) for ray in sectors)) for v in rings
    ]
    if any(n < 0.50 * count for n in observed):
        return None
    return dict(
        spokes=count,
        phase=phase,
        hub=float(hub / outer),
        outer=float(outer),
        rings=(rings / outer).tolist(),
        ring_sector_counts=observed,
        disjoint_angular_bands=band_results,
    )


def grille_end_depth(vertices, faces, sign, center_yz, locations):
    tri = vertices[faces]
    yz = tri[:, :, 1:]
    a = yz[:, 0]
    u = yz[:, 1] - a
    v = yz[:, 2] - a
    det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    good = abs(det) > 1e-10
    # Predicted disk neighbourhood on the outward side of the assembly.
    max_radius = float(np.linalg.norm(locations - center_yz, axis=1).max()) + 0.003
    good &= np.all(yz.min(1) <= center_yz + max_radius, axis=1) & np.all(
        yz.max(1) >= center_yz - max_radius, axis=1
    )
    good &= np.max(tri[:, :, 0] * sign, axis=1) > np.quantile(
        vertices[:, 0] * sign, 0.58
    )
    a, u, v, det, xt = a[good], u[good], v[good], det[good], tri[good, :, 0] * sign
    if not len(xt):
        return np.full(len(locations), -np.inf)
    result = []
    for offset in range(0, len(locations), 64):
        p = locations[offset : offset + 64, None, :] - a
        b = (p[..., 0] * v[:, 1] - p[..., 1] * v[:, 0]) / det
        c = (p[..., 1] * u[:, 0] - p[..., 0] * u[:, 1]) / det
        inside = (b >= -1e-6) & (c >= -1e-6) & (b + c <= 1.000001)
        z = xt[:, 0] + b * (xt[:, 1] - xt[:, 0]) + c * (xt[:, 2] - xt[:, 0])
        result.extend(np.max(np.where(inside, z, -np.inf), axis=1))
    return np.array(result)


def grille_shell_patch(vertices, faces, views, cameras, fitted, pattern):
    role = pattern["role"]
    cam = cameras[role]
    sign = 1 if cam.matrix[2, 0] > 0 else -1
    source = views[role]
    dims = np.array(source.crop.shape[1::-1]) - 1
    photo_pixels = dims * source.step
    bbox = views["front"].aspect
    height = float(fitted["shaft_height_fraction"])
    # Reacquire the transverse axis from the observed shaft's own outer slab.
    x = vertices[:, 0] * sign
    centre_slab = vertices[
        (x > x.max() - 0.12 * bbox) & (abs(vertices[:, 2] - height) < 0.085)
    ]
    if len(centre_slab) < 8:
        return None
    center = np.array([np.mean(np.quantile(centre_slab[:, 1], [0.06, 0.94])), height])
    photo_basis = np.asarray(pattern["basis_native"]) * pattern["outer"]
    physical_image = (np.asarray(cam.span) / photo_pixels)[:, None] * photo_basis
    observed_radius = float(np.linalg.svd(physical_image, compute_uv=False)[0])
    if not 0.06 < observed_radius < 0.34:
        return None
    # Use only a disk that the real mesh supports to its rim. A contracting
    # hull near the tip limits its physical extent even if the photograph
    # appears larger in one direction.
    count = pattern["spokes"]
    phase = pattern["phase"]
    probe_angles = np.arange(40) * 2 * np.pi / 40
    quantum = np.stack((np.cos(probe_angles), np.sin(probe_angles)), axis=1)
    origin_depth = grille_end_depth(vertices, faces, sign, center, center[None])[0]
    if not np.isfinite(origin_depth):
        return None
    for size in (1.0, 0.94, 0.88, 0.82):
        radius = observed_radius * size
        supports = grille_end_depth(
            vertices, faces, sign, center, center + radius * quantum
        )
        if (
            np.isfinite(supports).all()
            and np.quantile(supports, 0.08) > origin_depth - 0.17 * radius
        ):
            break
    else:
        return None
    # Use the camera's projected Y/Z basis to orient the photograph. Polar
    # reconstruction uses each measured wire on a real, closed relief surface.
    metric = np.linalg.solve(cam.matrix[:2, 1:], physical_image)
    uu, _, vv = np.linalg.svd(metric)
    axes_yz = uu @ vv
    angle_offsets = np.array([-0.12, 0, 0.12]) * 2 * np.pi / count
    theta = (
        phase + np.arange(count)[:, None] * (2 * np.pi / count) + angle_offsets
    ).ravel()
    ns = len(theta)
    unit_disk = np.column_stack((np.cos(theta), np.sin(theta)))
    spoke_rise = np.tile([0.0, 1.0, 0.0], count)
    hub = pattern["hub"]
    wire_width = min(0.022, min(np.diff([hub, *pattern["rings"], 1.0])) * 0.27)
    knots = [(max(0.1, hub - 0.025), 0.60), (hub, 0.75), (hub + 0.025, 0.0)]
    for ring in pattern["rings"]:
        knots.extend([(ring - wire_width, 0.0), (ring, 1.0), (ring + wire_width, 0.0)])
    knots.extend([(0.965, 0.0), (0.982, 1.0), (1.0, 0.65)])
    knots = sorted(set(knots))
    rr = np.array([a for a, _ in knots])
    if np.min(np.diff(rr)) < 0.001:
        return None
    yz = center + radius * rr[:, None, None] * (unit_disk @ axes_yz.T)
    # Bound the base by the maximum sampled exterior around each ring.
    rings_depth = grille_end_depth(
        vertices, faces, sign, center, yz.reshape(-1, 2)
    ).reshape(len(rr), ns)
    if not np.isfinite(rings_depth).all():
        return None
    # Inset the observed panel under the present end envelope. Ribs have
    # measured positions and widths; relief depth is an explicit estimate.
    rise = min(0.004, 0.024 * radius)
    heights = np.stack(
        [
            np.maximum(a, spoke_rise) if hub < r < 0.98 else np.full(ns, a)
            for r, a in knots
        ]
    )
    surface_yz = np.concatenate((center[None], yz.reshape(-1, 2)), axis=0)
    upper = np.r_[origin_depth, rings_depth.ravel()]
    surface_x = upper.copy()
    measured_roles = ("front", "back", "top")
    # Search inward along the physical shaft. Every point of the cap must be
    # inside all three photographed outer outlines. Never extend the end to
    # force agreement with the isolated oblique feature.
    for iteration in range(35):
        probe = np.column_stack((sign * surface_x, surface_yz))
        accept = np.ones(len(probe), bool)
        for key in measured_roles:
            uv, _ = cameras[key].project(probe)
            view = views[key]
            ij = np.rint(uv * (np.array(view.crop.shape[1::-1]) - 1)).astype(int)
            valid = np.all((uv >= 0) & (uv <= 1), axis=1)
            pixel = view.crop[
                ij[:, 1].clip(0, view.crop.shape[0] - 1),
                ij[:, 0].clip(0, view.crop.shape[1] - 1),
            ]
            accept &= valid & pixel
        if accept.all():
            break
        surface_x[~accept] -= 0.001
    else:
        return None
    # Keep the fall of the shells smooth across isolated boundary pixels.
    upper_rings = surface_x[1:].reshape(len(rr), ns)
    front_x = upper_rings - rise * (1 - heights)
    hub_x = surface_x[0] - 0.28 * rise
    back_x = front_x[-1] - 0.012
    points = [np.r_[sign * hub_x, center]]
    points.extend(
        np.concatenate((sign * front_x[:, :, None], yz), axis=2).reshape(-1, 3)
    )
    points.extend(np.concatenate((sign * back_x[:, None], yz[-1]), axis=1))
    points.append(np.r_[sign * float(back_x.min()), center])
    points = np.asarray(points)
    support = {}
    for key in measured_roles:
        uv, _ = cameras[key].project(points)
        _, fg = views[key].pixel(uv)
        support[key] = float(fg.mean())
    if min(support.values()) < 0.975:
        return None

    # Seat the patch by recessing only the small portion of the existing end
    # face immediately below it. Preserve shell sides beyond the bevel.
    local_radius = np.linalg.norm(vertices[:, 1:] - center, axis=1) / radius
    prior_x = vertices[:, 0] * sign
    # Lower vertices toward the actual underside. The blend is zero outside
    # the bevel, not a translation of the motor casing.
    subsurface_r = np.r_[0.0, rr]
    envelope = np.r_[hub_x, front_x.min(1)]
    target = np.interp(local_radius, subsurface_r, envelope) - 0.008
    weight = np.clip((1.15 - local_radius) / 0.13, 0, 1)
    selected = (local_radius < 1.15) & (prior_x > target) & (weight > 0.001)
    parent_ids = np.flatnonzero(selected)
    positions = vertices[parent_ids].copy()
    displacement = (prior_x[parent_ids] - target[parent_ids]) * weight[parent_ids]
    if not len(parent_ids) or float(displacement.max()) > 0.042:
        return None
    positions[:, 0] -= sign * displacement
    front_uv = np.concatenate(
        (
            np.zeros((1, 2)),
            (rr[:, None, None] * unit_disk).reshape(-1, 2),
            unit_disk,
            np.zeros((1, 2)),
        )
    )
    capture = (
        np.asarray(pattern["center_native"]) + front_uv @ photo_basis.T
    ) / photo_pixels
    shape = []
    chart = []

    def face(ids, coord):
        shape.append(ids)
        chart.append(coord)

    def chart_front(ids):
        return np.array([0.445, 0.495]) + 0.42 * front_uv[np.array(ids)]

    for j in range(ns):
        ids = [0, 1 + j, 1 + (j + 1) % ns]
        face(ids, chart_front(ids))
    for i in range(len(rr) - 1):
        start = 1 + i * ns
        for j in range(ns):
            a, b = start + j, start + (j + 1) % ns
            c, d = a + ns, b + ns
            for ids in ([a, c, d], [a, d, b]):
                face(ids, chart_front(ids))
    last = 1 + (len(rr) - 1) * ns
    back = last + ns
    for j in range(ns):
        k = (j + 1) % ns
        s, t = j / ns, (j + 1) / ns
        for ids, coord in (
            (
                [last + j, back + j, back + k],
                [
                    [0.895, 0.26 + s * 0.70],
                    [0.970, 0.26 + s * 0.70],
                    [0.970, 0.26 + t * 0.70],
                ],
            ),
            (
                [last + j, back + k, last + k],
                [
                    [0.895, 0.26 + s * 0.70],
                    [0.970, 0.26 + t * 0.70],
                    [0.895, 0.26 + t * 0.70],
                ],
            ),
        ):
            face(ids, coord)
        ids = [len(points) - 1, back + k, back + j]
        face(ids, np.array([0.935, 0.115]) + 0.045 * front_uv[np.array(ids)])
    shape = np.asarray(shape)
    chart = np.asarray(chart)
    if np.linalg.det(axes_yz) * sign < 0:
        shape = shape[:, [0, 2, 1]]
        chart = chart[:, [0, 2, 1]]
    return dict(
        vertices=points,
        faces=shape,
        capture_uv=capture,
        chart_uv=chart,
        role=role,
        base_vertex_ids=parent_ids,
        base_vertex_positions=positions,
        evidence=dict(
            kind="observed_radial_grille",
            observed_role=role,
            sign=sign,
            shaft_center_yz=center.tolist(),
            radius=radius,
            photo_radius_estimate=observed_radius,
            relief_source_units=rise,
            relief_depth_policy="bounded estimate from apparent rib width",
            backing_policy="opaque backing, captured patterned surface; cavity depth unmeasured",
            origin_depth=float(origin_depth),
            rim_depth_range=np.quantile(supports, [0, 1]).tolist(),
            silhouette_support=support,
            inset_parent_vertices=len(parent_ids),
            max_inset_source_units=float(displacement.max()),
            photo_pattern=pattern,
        ),
    )


def observed_radial_grille(vs, fs, views, cameras, constraints):
    fitted = constraints.get("horizontal_assembly")
    if not fitted or not {"front", "back", "top"}.issubset(views):
        return None
    width = float(np.ptp(vs[:, 0]))
    candidates = []
    for role in ("left_front", "right_front"):
        if role not in views or abs(cameras[role].matrix[2, 0]) < 0.22:
            continue
        sign = np.sign(cameras[role].matrix[2, 0])
        predicted = np.array([sign * 0.48 * width, 0, fitted["shaft_height_fraction"]])
        center = cameras[role].project(predicted)[0]
        pattern = grille_photo_pattern(views[role], center)
        if pattern:
            ribs = grille_rib_measurements(views[role], pattern)
            if ribs:
                pattern.update(ribs)
                patch = grille_shell_patch(vs, fs, views, cameras, fitted, pattern)
                if patch is not None:
                    candidates.append(patch)
    return (
        max(candidates, key=lambda p: p["evidence"]["photo_pattern"]["score"])
        if candidates
        else None
    )


def assembly_capture_projection(role, parameters, aspect):
    yaw, pitch, roll, log_scale, stretch, offset_x, offset_y = parameters
    cam = object.__new__(Projection)
    cam.matrix = axes(role, yaw, pitch)
    c, s = np.cos(np.deg2rad(roll)), np.sin(np.deg2rad(roll))
    cam.matrix[:2] = np.array([[c, -s], [s, c]]) @ cam.matrix[:2]
    cam.span = np.array([aspect / np.exp(log_scale + stretch), 1 / np.exp(log_scale)])
    cam.lo = (
        0.50 * cam.matrix[:2, 2] - np.array([offset_x / aspect, offset_y]) * cam.span
    )
    return cam


def assembly_capture_parameters(role, initial, xyz, photo_xy, aspect):
    """Bounded Huber-like fit of pose and crop-frame scale to measured 3D surface features."""
    p = np.asarray(initial, float).copy()
    start = p.copy()
    lo = np.array(
        [
            p[0] - 35,
            min(-8, p[1]),
            -10,
            min(-0.9, p[3]),
            min(-0.18, p[4]),
            min(0.15, p[5]),
            min(0.1, p[6]),
        ]
    )
    hi = np.array(
        [
            p[0] + 35,
            max(48, p[1]),
            10,
            max(0.8, p[3]),
            max(0.18, p[4]),
            max(aspect - 0.06, p[5]),
            max(0.88, p[6]),
        ]
    )
    delta = np.array([0.01, 0.01, 0.01, 0.0001, 0.0001, 0.0001, 0.0001])

    def errors(parameters):
        uv = assembly_capture_projection(role, parameters, aspect).project(xyz)[0]
        residual = ((uv - photo_xy) * [aspect, 1]).ravel()
        return np.r_[residual, 0.004 * parameters[2], 0.10 * parameters[4]]

    def loss(residual):
        return np.sum(np.sqrt(1 + (residual / 0.018) ** 2) - 1)

    damping = 0.0001
    for _ in range(36):
        residual = errors(p)
        jac = np.column_stack(
            [(errors(p + delta * np.eye(7)[k]) - residual) / delta[k] for k in range(7)]
        )
        weights = 1 / np.sqrt(1 + (residual / 0.018) ** 2)
        lhs = jac.T @ (weights[:, None] * jac)
        rhs = jac.T @ (weights * residual)
        try:
            step = np.linalg.solve(
                lhs + damping * np.diag(np.maximum(np.diag(lhs), 1e-7)), -rhs
            )
        except np.linalg.LinAlgError:
            return start
        if np.linalg.norm(step) < 1.0e-6:
            break
        changed = False
        for fraction in (1.0, 0.5, 0.25, 0.1):
            trial = np.clip(p + fraction * step, lo, hi)
            if loss(errors(trial)) < loss(residual) - 1e-7:
                p = trial
                damping = max(1.0e-7, 0.6 * damping)
                changed = True
                break
        if not changed:
            damping *= 8
            if damping > 5:
                break
    return p


def assembly_reprojection_evidence(
    vertices, faces, views, cameras, source_depths, role, cam, size
):
    """Predict this photo using only the other actual images on mutually visible mesh faces."""
    depth = raster(vertices, faces, cam, (size, size))[0]
    y, x = np.where(np.isfinite(depth))
    ids = y * size + x
    uv = np.column_stack((x, y)) / (size - 1)
    points = np.column_stack((cam.lo + uv * cam.span, depth[y, x])) @ cam.matrix
    screen, z = cam.project(vertices)
    normals = unit(
        np.cross(
            vertices[faces[:, 1]] - vertices[faces[:, 0]],
            vertices[faces[:, 2]] - vertices[faces[:, 0]],
        )
    )
    facing = np.zeros((size * size, 3))
    for tri, pix, bary in triangle_samples(screen * (size - 1), faces, (size, size)):
        nearest = (
            np.abs(np.sum(z[faces[tri]] * bary, axis=1) - depth.ravel()[pix]) < 1e-7
        )
        facing[pix[nearest]] = normals[tri[nearest]]
    normal = facing[ids]
    observed, foreground = views[role].pixel(uv)
    weights = np.zeros(len(uv))
    colors = np.zeros((len(uv), 3))
    for donor, other in cameras.items():
        if donor == role or other.matrix[2] @ cam.matrix[2] < 0.10:
            continue
        xy, d = other.project(points)
        color, valid = views[donor].pixel(xy)
        ij = np.rint(xy * (size - 1)).astype(int).clip(0, size - 1)
        entry = source_depths[donor][ij[:, 1], ij[:, 0]]
        weight = (valid & np.isfinite(entry) & ((entry - d) < 0.027)) * np.maximum(
            0, normal @ other.matrix[2]
        ) ** 2
        colors += color * weight[:, None]
        weights += weight
    good = foreground & (weights > 0.09)
    error = np.full(size * size, np.nan)
    error[ids[good]] = np.abs(colors[good] / weights[good, None] - observed[good]).mean(
        1
    )
    return error, intersection_over_union(
        np.isfinite(depth), grid_mask(views[role], size)
    )


def calibrate_observed_assembly_cameras(
    vertices, faces, views, cameras, angles, roles, excluded_patterns=None
):
    """Refine only requested assembly cameras; preserve the original on any unsupported update."""
    if not roles:
        return {}
    saved = cameras.copy()
    pending = {}
    report = {}
    features = {k: partial_image_features(v) for k, v in views.items()}
    fit_size, eval_size = 230, 142
    fit_depth = {}
    eval_depth = {
        k: raster(vertices, faces, cam, (eval_size, eval_size))[0]
        for k, cam in saved.items()
    }
    row, col = np.indices((eval_size, eval_size))
    holdout_photos = ((row + 2 * col) % 3 == 0).ravel()
    for role in roles:
        if role not in saved or role not in ("left_front", "right_front"):
            continue
        original = saved[role]
        aspect = views[role].aspect
        groups = []
        for donor, source in saved.items():
            if donor == role or source.matrix[2] @ original.matrix[2] < 0.10:
                continue
            matches = partial_patch_matches(
                views[donor], views[role], features[donor], features[role]
            )
            if not matches:
                continue
            a, b = matches
            ij = np.rint(a * (fit_size - 1)).astype(int).clip(0, fit_size - 1)
            if donor not in fit_depth:
                fit_depth[donor] = raster(
                    vertices, faces, source, (fit_size, fit_size)
                )[0]
            entry = fit_depth[donor][ij[:, 1], ij[:, 0]]
            keep = np.isfinite(entry)
            if excluded_patterns and role in excluded_patterns:
                info = excluded_patterns[role]
                delta = (
                    b * (np.asarray(info["native_dimensions"]) - 1)
                    - info["center_native"]
                ) @ np.linalg.inv(info["basis_native"]).T
                keep &= np.linalg.norm(delta, axis=1) > 1.55
            if keep.sum() < 10:
                continue
            groups.append(
                (
                    donor,
                    np.column_stack((source.lo + a[keep] * source.span, entry[keep]))
                    @ source.matrix,
                    b[keep],
                )
            )
        entry = dict(
            selected="baseline", landmark_sources={k: len(p) for k, p, _ in groups}
        )
        report[role] = entry
        if len(groups) < 2:
            entry["reason"] = (
                "Fewer than two independently photographed landmark sources"
            )
            continue
        xyz = np.concatenate([p for _, p, _ in groups])
        target = np.concatenate([t for _, _, t in groups])
        train = (np.floor(target[:, 0] * 17) + 2 * np.floor(target[:, 1] * 13)).astype(
            int
        ) % 3 != 0
        if (
            train.sum() < 22
            or (~train).sum() < 12
            or np.min(np.ptp(target[~train], axis=0)) < 0.22
        ):
            entry["reason"] = "Insufficient spatially distributed held-out features"
            continue
        center = original.project(np.array([0.0, 0.0, 0.5]))[0] * [aspect, 1.0]
        initial = np.array(
            [
                *angles[role],
                0.0,
                np.log(1 / original.span[1]),
                np.log(aspect * original.span[1] / original.span[0]),
                *center,
            ]
        )
        optimum = assembly_capture_parameters(
            role, initial, xyz[train], target[train], aspect
        )
        original_error, old_iou = assembly_reprojection_evidence(
            vertices, faces, views, saved, eval_depth, role, original, eval_size
        )
        photo_hold = holdout_photos.copy()
        if excluded_patterns and role in excluded_patterns:
            p = excluded_patterns[role]
            all_uv = np.column_stack((col.ravel(), row.ravel())) / (eval_size - 1)
            local = (
                all_uv * (np.asarray(p["native_dimensions"]) - 1) - p["center_native"]
            ) @ np.linalg.inv(p["basis_native"]).T
            allowed = np.linalg.norm(local, axis=1) > 1.55
        else:
            allowed = np.ones(eval_size * eval_size, bool)

        def landmark_error(cam, subset):
            return np.linalg.norm(
                (cam.project(xyz[subset])[0] - target[subset]) * [aspect, 1], axis=1
            )

        base_train = float(np.median(landmark_error(original, train)))
        best = None
        for fraction in (0.20, 0.35, 0.50, 0.65, 1.0):
            params = initial + fraction * (optimum - initial)
            trial = assembly_capture_projection(role, params, aspect)
            err, sil = assembly_reprojection_evidence(
                vertices, faces, views, saved, eval_depth, role, trial, eval_size
            )
            common = (
                allowed & ~photo_hold & np.isfinite(err) & np.isfinite(original_error)
            )
            overlap = np.count_nonzero(common) / max(
                1, np.count_nonzero(allowed & ~photo_hold & np.isfinite(original_error))
            )
            if common.sum() < 256 or overlap < 0.77 or sil < old_iou + 0.003:
                continue
            gain = float((original_error[common] - err[common]).mean())
            land = base_train - np.median(landmark_error(trial, train))
            if gain > max(1., .05 * original_error[common].mean()) and land > .002:
                # Select the smallest independently supported correction to an existing pose.
                best = params, trial, err, sil, fraction
                break
        if best is None:
            entry["reason"] = (
                "No update improved training photometry, outlines and training landmarks"
            )
            continue
        params, trial, err, new_iou, fraction = best
        thin = allowed & photo_hold & np.isfinite(err) & np.isfinite(original_error)
        b = landmark_error(original, ~train)
        a = landmark_error(trial, ~train)
        support = np.count_nonzero(thin) / max(
            1, np.count_nonzero(allowed & photo_hold & np.isfinite(original_error))
        )
        if thin.sum() < 150:
            entry["reason"] = "Insufficient common photo pixels held out from selection"
            continue
        before = float(original_error[thin].mean())
        after = float(err[thin].mean())
        entry.update(
            held_landmarks=len(a),
            held_photo_common_pixels=int(thin.sum()),
            held_photo_common_fraction=float(support),
            held_photo_rgb_before=before,
            held_photo_rgb_after=after,
            median_landmark_before=float(np.median(b)),
            median_landmark_after=float(np.median(a)),
            p80_landmark_before=float(np.quantile(b, 0.80)),
            p80_landmark_after=float(np.quantile(a, 0.80)),
            silhouette_before=float(old_iou),
            silhouette_after=float(new_iou),
            candidate_fraction=fraction,
        )
        if (
            support >= 0.77
            and after < before - max(0.75, 0.025 * before)
            and np.median(a) < np.median(b) - 0.003
            and np.quantile(a, 0.80) <= np.quantile(b, 0.80) + 0.005
        ):
            pending[role] = (trial, (float(params[0]), float(params[1])))
            entry.update(
                selected="multi_photo_registered",
                roll_degrees=float(params[2]),
                parameters=params.tolist(),
            )
        else:
            entry["reason"] = (
                "Independent held-out observations did not confirm all three gains"
            )
    for k, (cam, angle) in pending.items():
        cameras[k] = cam
        angles[k] = angle
    return report


def unused_chart_rectangle(uv, size, aspect=1.0):
    """Reserve a chart clear of every existing UV triangle and its filtering margin."""
    cell = max(1, size // 256)
    bins = size // cell
    points = uv * (size - 1)
    lo = np.floor((points.min(axis=1) - 8) / cell).astype(int).clip(0, bins - 1)
    hi = np.floor((points.max(axis=1) + 8) / cell).astype(int).clip(0, bins - 1) + 1
    changes = np.zeros((bins + 1, bins + 1), np.int32)
    for x, y, sign in (
        (lo[:, 0], lo[:, 1], 1),
        (hi[:, 0], lo[:, 1], -1),
        (lo[:, 0], hi[:, 1], -1),
        (hi[:, 0], hi[:, 1], 1),
    ):
        np.add.at(changes, (y, x), sign)
    occupied = changes.cumsum(0).cumsum(1)[:-1, :-1] > 0
    prefix = np.pad(occupied, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    for edge in range(min(256, size // 4) // cell, (24 - 1) // cell, -1):
        width = max(1, round(edge * min(1, aspect)))
        height = max(1, round(edge * min(1, 1 / aspect)))
        if min(width, height) * cell < 24:
            break
        sums = (
            prefix[height:, width:]
            - prefix[:-height, width:]
            - prefix[height:, :-width]
            + prefix[:-height, :-width]
        )
        fits = np.argwhere(sums == 0)
        if len(fits):
            y, x = fits[0] * cell
            return int(x), int(y), width * cell, height * cell
    return None


def fit_detail_seat(vs, fs, ids, positions):
    """Limit a local displacement wherever it would reverse an incident face."""
    affected = fs[np.isin(fs, ids).any(axis=1)]

    def area_vectors(points):
        a, b, c = points[affected].transpose(1, 0, 2)
        return np.cross(b - a, c - a)

    initial = area_vectors(vs)
    lengths = np.einsum("ij,ij->i", initial, initial)
    weights = np.ones(len(ids))
    moved = vs.copy()
    for _ in range(24):
        moved[ids] = vs[ids] + weights[:, None] * (positions - vs[ids])
        dot = np.einsum("ij,ij->i", initial, area_vectors(moved))
        folded = dot <= 1e-5 * lengths
        if not np.any(folded):
            return moved
        weights[np.isin(ids, affected[folded])] *= 0.5
    return None


def append_captured_detail(
    obj, vs, fs, uv, normals, atlas, views, detail, limit, cameras=None
):
    """Add a closed detail with a separate photographed chart in the existing atlas."""
    import bpy

    dv = np.asarray(detail["vertices"], dtype=float)
    df = np.asarray(detail["faces"], dtype=int)
    log = detail["evidence"]
    if limit is not None and len(fs) + len(df) > limit:
        log["publication"] = "omitted_triangle_limit"
        return vs, fs, uv, normals
    size = len(atlas)
    swatch = detail.get("texture_rgb")
    aspect = swatch.shape[1] / swatch.shape[0] if swatch is not None else 1.0
    region = unused_chart_rectangle(uv, size, aspect)
    if region is None:
        log["publication"] = "omitted_no_clear_uv_space"
        return vs, fs, uv, normals
    ids = np.asarray(detail.get("base_vertex_ids", []), dtype=int)
    if ids.size:
        positions = np.asarray(detail["base_vertex_positions"], dtype=np.float32)
        require(
            positions.shape == (len(ids), 3)
            and np.isfinite(positions).all()
            and ids.min() >= 0
            and ids.max() < len(vs)
            and len(np.unique(ids)) == len(ids),
            "Invalid local detail seat",
        )
        moved = fit_detail_seat(vs, fs, ids, positions)
        if moved is None:
            log["publication"] = "omitted_folded_seat"
            return vs, fs, uv, normals
        if cameras is not None and "role" in detail:
            camera = cameras[detail["role"]]
            parent_depth = raster(moved, fs, camera, (540, 540))[0]
            detail_depth = raster(dv, df, camera, (540, 540))[0]
            mask = np.isfinite(detail_depth)
            visible = mask & (
                ~np.isfinite(parent_depth) | (detail_depth >= parent_depth - 1e-6)
            )
            log["visible_detail_fraction"] = float(visible.sum() / max(1, mask.sum()))
            if log["visible_detail_fraction"] < 0.90:
                log["publication"] = "omitted_occluded_detail"
                return vs, fs, uv, normals
        log["seat_vertices"] = len(ids)
        log["maximum_seat_displacement"] = float(
            np.linalg.norm(moved[ids] - vs[ids], axis=1).max()
        )
        vs = moved
        obj.data.vertices.foreach_set("co", vs.astype(np.float32).ravel())
        obj.data.update()
        normals = np.array([tuple(n.vector) for n in obj.data.corner_normals]).reshape(
            -1, 3, 3
        )
    require(
        surface_signature(dv, df) is not None,
        "Observed detail must have a closed, nondegenerate surface",
    )
    x, y, width, height = region
    obj.select_set(False)
    extra, dv, df, chart, dn, _ = prepare_surface(
        dv, df, {}, min(width, height) - 8, detail.get("chart_uv")
    )
    chart_pixels = chart * (np.array([width, height]) - 9) + 4
    flat_faces = np.arange(len(df) * 3).reshape(-1, 3)
    tile = np.zeros((height, width, 3), np.uint8)
    filled = np.zeros((height, width), bool)
    for ids, pixels, bary in triangle_samples(
        chart_pixels.reshape(-1, 2), flat_faces, (height, width)
    ):
        if "capture_uv" in detail:
            source_uv = np.einsum("ij,ijk->ik", bary, detail["capture_uv"][df[ids]])
            color, _ = views[detail["role"]].pixel(source_uv)
        elif swatch is not None:
            sample_uv = np.einsum("ij,ijk->ik", bary, detail["local_uv"][ids])
            sample_uv[:, 1] = 1 - sample_uv[:, 1]
            color = sample_pixels(
                swatch, sample_uv * (np.array(swatch.shape[1::-1]) - 1)
            )
        else:
            color = detail["face_colors"][ids]
        tile.reshape(-1, 3)[pixels] = np.clip(color, 0, 255).astype(np.uint8)
        filled.flat[pixels] = True
    require(filled.any(), "Captured detail has no visible UV samples")
    for _ in range(4):
        previous = filled.copy()
        for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            take = np.roll(previous, (dy, dx), axis=(0, 1)) & ~filled
            tile[take] = np.roll(tile, (dy, dx), axis=(0, 1))[take]
            filled |= take
    atlas[y : y + height, x : x + width][filled] = tile[filled]
    patch_uv = (chart_pixels + [x, y]) / (size - 1)
    blender_uv = patch_uv.copy()
    blender_uv[:, :, 1] = 1 - blender_uv[:, :, 1]
    extra.data.uv_layers.active.data.foreach_set(
        "uv", blender_uv.astype(np.float32).ravel()
    )
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.join()
    vs = np.vstack((vs, dv))
    fs = np.vstack((fs, df + len(vs) - len(dv)))
    uv = np.concatenate((uv, patch_uv))
    normals = np.concatenate((normals, dn))
    log.update(
        publication="added",
        triangles=len(df),
        atlas_region=list(region),
        source_color="registered photograph",
        base_triangles=len(fs) - len(df),
    )
    return vs, fs, uv, normals


def tip_color_samples(points, role, camera, view, binding):
    """Transfer texture coordinates along the independently observed narrow strips."""
    ys, outline, heights, plans, sides = binding
    step = ys[1] - ys[0]
    iy = np.clip(np.rint((points[:, 1] - ys[0]) / step).astype(int), 0, len(ys) - 1)
    pair = outline[iy]
    member = np.argmin(np.abs(points[:, 0, None] - pair.mean(axis=-1)), axis=1)
    width = pair[np.arange(len(iy)), member]
    z = heights[iy]
    here = (
        (points[:, 1] >= ys[0] - 0.7 * step)
        & (points[:, 1] <= ys[-1] + 0.7 * step)
        & (points[:, 0] >= width[:, 0] - step)
        & (points[:, 0] <= width[:, 1] + step)
        & (points[:, 2] >= z[:, 0] - 1.2 * step)
        & (points[:, 2] <= z[:, 1] + 1.2 * step)
    )
    if not here.any():
        return here, None, None
    pos = points[here].copy()
    pos[:, 1] = np.clip(pos[:, 1], ys[1], ys[-2])
    if role in plans:
        fraction = (pos[:, 0] - width[here, 0]) / np.maximum(
            step, width[here, 1] - width[here, 0]
        )
        row = plans[role][iy[here], member[here]]
        pos[:, 0] = row[:, 0] + np.clip(fraction, 0.16, 0.84) * (row[:, 1] - row[:, 0])
    elif role in sides:
        fraction = (pos[:, 2] - z[here, 0]) / np.maximum(step, z[here, 1] - z[here, 0])
        row = sides[role][iy[here]]
        pos[:, 2] = row[:, 0] + np.clip(fraction, 0.18, 0.82) * (row[:, 1] - row[:, 0])
    else:
        return here, None, None
    color, valid = view.pixel(camera.project(pos)[0])
    return here, color, valid


def reference_color_weights(weights):
    """Continuous view ownership for the base color and the high-frequency residual."""
    total = weights.sum(axis=1, keepdims=True)
    relative = weights / np.maximum(total, 1e-20)
    base = relative**1.7
    base /= np.maximum(base.sum(axis=1, keepdims=True), 1e-20)
    # Separate the two frequency bands. Fine details come predominantly from the
    # better aligned surface normal, without a discontinuity when two views tie.
    detail = relative**3
    detail /= np.maximum(detail.sum(axis=1, keepdims=True), 1e-20)
    return base, detail, total[:, 0] >= 1e-8


def foreground_lowpass(view):
    """Foreground-normalized mean RGB and local luminance contrast."""
    image = view.rgb[:: view.step, :: view.step].astype(np.float32)
    support = view.mask.astype(np.float32)
    radius = max(2, round(max(np.ptp(view.box.reshape(2, 2), axis=0)) * 0.012))
    luma = image.mean(axis=2)
    data = np.dstack((image * support[:, :, None], luma**2 * support, support))
    # Two normalized box convolutions approximate a Gaussian on the mask grid.
    for _ in range(2):
        for axis in (0, 1):
            pad = [(0, 0)] * 3
            pad[axis] = (radius + 1, radius)
            integral = np.pad(data, pad, mode="edge").cumsum(
                axis=axis, dtype=np.float64
            )
            data = (
                np.take(
                    integral, np.arange(data.shape[axis]) + 2 * radius + 1, axis=axis
                )
                - np.take(integral, np.arange(data.shape[axis]), axis=axis)
            ) / (2 * radius + 1)
    moments = data[:, :, :4] / np.maximum(data[:, :, 4:], 1e-12)
    mean = moments[:, :, :3]
    contrast = np.sqrt(np.maximum(0, moments[:, :, 3] - mean.mean(axis=2)**2))
    return np.dstack((mean, contrast)).astype(np.float32)


def sample_pixels(image, pos):
    pos = np.clip(pos, 0, np.array(image.shape[1::-1]) - 1.001)
    ix, iy = pos.astype(int).T
    dx, dy = (pos - np.column_stack((ix, iy))).T[:, :, None]
    return (1 - dy) * ((1 - dx) * image[iy, ix] + dx * image[iy, ix + 1]) + dy * (
        (1 - dx) * image[iy + 1, ix] + dx * image[iy + 1, ix + 1]
    )


def sample_lowpass(image, view, projection):
    pos = np.clip(projection, 0, 1) * (view.box[2:] - view.box[:2]) + view.box[:2]
    return sample_pixels(image, pos)


def depth_visibility(depth, projection, z):
    """Filter four binary depth tests; interpolating depth itself leaks across occluders."""
    h, w = depth.shape
    pos = np.clip(projection, 0, 1) * (w - 1, h - 1)
    x, y = pos.astype(int).T
    dx, dy = (pos - np.column_stack((x, y))).T
    visibility = np.zeros(len(z))
    for ix, wx in ((x, 1 - dx), (np.minimum(x + 1, w - 1), dx)):
        for iy, wy in ((y, 1 - dy), (np.minimum(y + 1, h - 1), dy)):
            d = depth[iy, ix]
            visibility += wx * wy * (np.isfinite(d) & (z >= d - 0.009))
    return visibility


def match_reference_patches(guide, source, owners, foreground, depth, stride=8):
    """Estimate small source-image offsets where the same textured surface is visible."""
    height, width = owners.shape
    patch = np.arange(-6, 7, 2)
    py, px = (a.ravel() for a in np.meshgrid(patch, patch, indexing="ij"))
    offsets = np.arange(-10, 11, 2)
    oy, ox = (a.ravel() for a in np.meshgrid(offsets, offsets, indexing="ij"))
    offsets = np.column_stack((ox, oy))
    nodes = np.zeros(
        ((height - 1) // stride + 2, (width - 1) // stride + 2, 2), np.float32
    )
    node_owner = np.full(nodes.shape[:2], -1, int)
    for j, y in enumerate(range(0, height, stride)):
        for i, x in enumerate(range(0, width, stride)):
            owner = owners[y, x]
            if owner < 0 or min(x, y, width - 1 - x, height - 1 - y) < 16:
                continue
            yy, xx = y + py, x + px
            same = (
                (owners[yy, xx] == owner)
                & foreground[yy, xx]
                & (np.abs(depth[yy, xx] - depth[y, x]) < 0.07)
            )
            if same.sum() < 28:
                continue
            yy, xx = yy[same], xx[same]
            target = guide[yy, xx]
            if target.std(axis=0).max() < 10:
                continue

            def costs(shifts):
                xs, ys = xx[None, :] + shifts[:, :1], yy[None, :] + shifts[:, 1:]
                good = foreground[ys, xs]
                delta = np.abs(source[ys, xs] - target)
                return np.where(good, np.minimum(delta.mean(axis=2), 60), 60).mean(
                    axis=1
                )

            cost = costs(offsets)
            best = np.argmin(cost)
            initial = cost[len(cost) // 2]
            if cost[best] >= 0.8 * initial or initial - cost[best] < 3:
                continue
            # Repeated parallel edges can match many distant features equally well.
            far = np.max(np.abs(offsets - offsets[best]), axis=1) >= 5
            if cost[far].min() < cost[best] + max(1.5, 0.07 * initial):
                continue
            nearby = offsets[best] + np.array(
                [(dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
            )
            if np.max(np.abs(nearby)) > 10:
                continue
            shift = nearby[np.argmin(costs(nearby))]
            nodes[j, i] = shift / np.array([width - 1, height - 1])
            node_owner[j, i] = owner
    # Interpolate offsets on each visible surface. No extrapolation across a
    # depth discontinuity or into a patch with no matching evidence.
    yy, xx = np.indices((height, width))
    iy, ix = yy // stride, xx // stride
    frac_y, frac_x = yy % stride / stride, xx % stride / stride
    field = np.zeros((height, width, 2), np.float32)
    for j, wy in ((iy, 1 - frac_y), (iy + 1, frac_y)):
        for i, wx in ((ix, 1 - frac_x), (ix + 1, frac_x)):
            node_z = depth[
                np.minimum(j * stride, height - 1), np.minimum(i * stride, width - 1)
            ]
            connected = (
                (owners >= 0)
                & (node_owner[j, i] == owners)
                & (np.abs(depth - node_z) < 0.07)
            )
            field += (wy * wx * connected)[:, :, None] * nodes[j, i]
    # Keep the sampled source coordinates locally ordered even at an uncertain
    # patch boundary. Bound the displacement Jacobian in pixel units.
    scale = np.array([width - 1, height - 1])
    for axis in (0, 1):
        slope = np.abs(np.diff(field, axis=axis) * scale).sum(axis=2).max()
        if slope > 0.45:
            field *= 0.45 / slope
    return field, int((node_owner >= 0).sum())


def oblique_color_registration(vs, fs, normals, views, cameras, depth):
    fields, evidence = {}, {}
    for role in ("left_front", "right_front"):
        view, cam = views[role], cameras[role]
        shape = np.maximum(
            32, np.rint(240 * np.array([1, view.aspect]) / max(1, view.aspect))
        ).astype(int)
        h, w = shape
        screen, z = cam.project(vs)
        buffer = np.full(h * w, -np.inf)
        face = np.full(h * w, -1)
        bary = np.zeros((h * w, 3))
        for ids, pixels, weights in triangle_samples(
            screen * (w - 1, h - 1), fs, (h, w)
        ):
            zz = np.einsum("ij,ij->i", z[fs[ids]], weights)
            np.maximum.at(buffer, pixels, zz)
            take = buffer[pixels] == zz
            face[pixels[take]], bary[pixels[take]] = ids[take], weights[take]
        seen = face >= 0
        ids = face[seen]
        points = np.einsum("ij,ijk->ik", bary[seen], vs[fs[ids]])
        norm = unit(np.einsum("ij,ijk->ik", bary[seen], normals[ids]))
        choice = np.full(len(ids), -1)
        best = np.full(len(ids), 0.55)
        rgb = np.zeros((len(ids), 3), np.float32)
        for k, name in enumerate(("front", "back", "left", "right", "top", "bottom")):
            if name not in cameras:
                continue
            anchor = cameras[name]
            if anchor.matrix[2] @ cam.matrix[2] < 0.15:
                continue
            uv, distance = anchor.project(points)
            color, fg = views[name].pixel(uv)
            confidence = (
                (norm @ anchor.matrix[2])
                * depth_visibility(depth[name], uv, distance)
                * fg
            )
            take = confidence > best
            rgb[take], choice[take], best[take] = color[take], k, confidence[take]
        guide = np.zeros((h * w, 3), np.float32)
        owners = np.full(h * w, -1)
        guide[seen], owners[seen] = rgb, choice
        yy, xx = np.indices((h, w))
        color, fg = view.pixel(
            np.column_stack((xx.ravel() / (w - 1), yy.ravel() / (h - 1)))
        )
        normalized_depth = np.where(seen, buffer / max(cam.span), 0).reshape(h, w)
        field, count = match_reference_patches(
            guide.reshape(h, w, 3),
            color.astype(np.float32).reshape(h, w, 3),
            owners.reshape(h, w),
            fg.reshape(h, w),
            normalized_depth,
        )
        fields[role] = field
        evidence[role] = {"accepted_patches": count, "grid_size": [int(w), int(h)]}
    return fields, evidence


def projection_normals(vs, fs, corner_normals):
    """Estimate view directions over connected surface patches for color transfer only."""
    # Across coplanar micro-facets, a change of shading normal must not switch the photograph.
    # Split corners at a crease keep their own side of the surface.
    edges = np.sort(fs[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    adjacent = np.all(edges[order[1:]] == edges[order[:-1]], axis=1)
    left, right = order[:-1][adjacent] // 3, order[1:][adjacent] // 3
    a, b = np.r_[left, right], np.r_[right, left]
    face_normals = unit(corner_normals.sum(axis=1))
    tri = vs[fs]
    area = np.linalg.norm(
        np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1
    )
    dot = np.einsum("ij,ij->i", face_normals[a], face_normals[b])
    conductance = np.clip((dot - 0.5) / 0.5, 0, 1) ** 2 * np.minimum(
        2, np.sqrt(area[b] / np.maximum(area[a], 1e-16))
    )
    patch = face_normals
    for _ in range(5):
        sums = np.stack(
            [
                np.bincount(a, weights=conductance * patch[b, c], minlength=len(fs))
                for c in range(3)
            ],
            axis=1,
        )
        patch = unit(patch + sums)
    # Interpolate the correction over shared vertices within the original smooth fan.
    # Normal keys keep coincident corners on opposite sides of a hard edge separate.
    keys = np.column_stack(
        (fs.ravel(), np.rint(corner_normals.reshape(-1, 3) * 1e5).astype(int))
    )
    _, index = np.unique(keys, axis=0, return_inverse=True)
    index = index.reshape(-1)
    smoothed = np.stack(
        [
            np.bincount(index, weights=np.repeat(patch[:, c] * area, 3))
            for c in range(3)
        ],
        axis=1,
    )
    return unit(0.25 * corner_normals + 0.75 * unit(smoothed)[index].reshape(-1, 3, 3))


def material_strip(mask, ribbon=False):
    """Column limits of a contiguous painted area, allowing holes such as windows."""
    height, width = mask.shape
    support = mask.sum(axis=0)
    threshold = max(1 if ribbon else 3, int(np.quantile(support, 0.95) * 0.12))
    known = support >= threshold
    covered = known.copy()
    if ribbon:
        # Dark trim can be interrupted by glare or tiny fittings. Bridge a short
        # interruption only when the bands on either side are at similar height.
        for a, b in run_indices(~covered, 1):
            if a and b < width and b - a <= width * 0.08:
                left = np.median(np.flatnonzero(mask[:, a - 1]))
                right = np.median(np.flatnonzero(mask[:, b]))
                if abs(left - right) < height * 0.065:
                    covered[a:b] = True
    runs = run_indices(covered, max(6, width // 14))
    if not runs:
        return None
    first, stop = max(runs, key=lambda run: support[slice(*run)].sum())
    minimum = 0.0015 if ribbon else 0.008
    if stop - first < 10 or support[first:stop].sum() < mask.size * minimum:
        return None
    columns = mask[:, first:stop]
    edges = np.column_stack((columns.argmax(axis=0), height - 1 - columns[::-1].argmax(axis=0)))
    if ribbon:
        idx = np.arange(len(edges))
        select = known[first:stop]
        edges = np.column_stack([np.interp(idx, idx[select], side[select]) for side in edges.T])
    # Pigment edges can contain screws, lettering and shadows. A local median
    # follows the chine or the cabin wall, without chasing individual pixels.
    pad = np.pad(edges, ((2, 2), (0, 0)), mode="edge")
    edges = np.median(np.lib.stride_tricks.sliding_window_view(pad, 5, axis=0), axis=-1)
    return np.array([first, stop - 1]) / (width - 1), edges / (height - 1)


def cabin_wall_mask(colors, foreground, projected, hull_hue):
    """Locate the wall paint in the projected cabin neighborhood of an elevation."""
    h, w = foreground.shape
    yy, xx = np.nonzero(projected)
    if len(xx) < 40:
        return None
    x0, x1 = np.quantile(xx, [0.01, 0.99]).astype(int)
    y0, y1 = np.quantile(yy, [0.01, 0.99]).astype(int)
    margin_x, margin_y = max(4, (x1 - x0) // 4), max(4, (y1 - y0) // 4)
    x, y = np.arange(w)[None, :], np.arange(h)[:, None]
    region = foreground & (x >= x0 - margin_x) & (x <= x1 + margin_x)
    region &= (y >= y0 - margin_y) & (y <= y1 + margin_y)
    chroma = colors - colors.mean(axis=2, keepdims=True)
    length = np.linalg.norm(chroma, axis=2)
    direction = chroma / np.maximum(length[:, :, None], 1e-8)
    pigment = region & (length > 13) & (direction @ hull_hue < 0.5)
    candidates = pigment & projected
    if np.count_nonzero(candidates) < len(xx) * 0.14:
        return None
    hue = np.median(direction[candidates], axis=0)
    if np.linalg.norm(hue) < 0.85:
        return None
    walls = pigment & (direction @ unit(hue) > 0.86)
    # A deck rim can use exactly the same paint. It projects beyond the
    # elevated walls. Stop when paint on both sides spans a much wider shelf.
    full = (length > 13) & foreground & (direction @ unit(hue) > 0.86)
    broad = np.any(full & (x < x0 - margin_x), axis=1) & np.any(
        full & (x > x1 + margin_x), axis=1
    )
    below = np.flatnonzero(broad & (np.arange(h) > (y0 + y1) / 2))
    if len(below):
        walls[below[0] :] = False
    return largest_component(walls, False)


def painted_body_mask(view, hue):
    """Include the shadowed flank below observed pigment without crossing a gap to a fitting."""
    paint = loft_pigment(view, hue)
    if not paint.any():
        return paint
    rgb = loft_image(view)
    chroma = rgb - rgb.mean(axis=2, keepdims=True)
    magnitude = np.linalg.norm(chroma, axis=2)
    dark = rgb.mean(axis=2) <= np.quantile(rgb[paint].mean(axis=1), 0.82)
    dark &= view.crop & ((magnitude < 15) | (chroma @ hue > 0.25 * magnitude))
    connected = dark | paint
    result = paint.copy()
    for x in np.flatnonzero(paint.sum(axis=0) >= 3):
        bands = run_indices(paint[:, x], 2)
        if not bands:
            continue
        _, bottom = max(bands, key=lambda band: band[1] - band[0])
        stop = np.flatnonzero(~connected[bottom:, x])
        end = bottom + stop[0] if len(stop) else len(paint)
        result[bottom:end, x] = True
    return result


def captured_rim(view, hue, group):
    """Measure the visible dark trim just over a hull pigment band or above a cabin."""
    rgb = loft_image(view)
    lum = rgb.mean(axis=2)
    if group == "Roof":
        outline = raised_outline(view)
        if outline is None:
            return None
        top, wall, shade = outline
        rows = np.arange(len(lum))[:, None] / (len(lum) - 1)
        return view.crop & (rows >= top) & (rows <= wall) & (lum < shade + 24)
    paint = loft_pigment(view, hue)
    if not paint.any():
        return None
    dark = view.crop & (lum < np.median(lum[paint]) + 45)
    mask = np.zeros_like(paint)
    h = len(mask)
    for x in np.flatnonzero(paint.sum(axis=0) > 0.06 * h):
        spans = run_indices(paint[:, x], max(2, int(0.014 * h)))
        if not spans:
            continue
        start, _ = max(spans, key=lambda v: v[1] - v[0])
        ceiling = max(0, start - round(0.095 * h))
        bright = np.flatnonzero(~dark[ceiling:start, x])
        first = ceiling + bright[-1] + 1 if len(bright) else ceiling
        if 1 <= start - first <= 0.09 * h:
            mask[first:start, x] = True
    return mask


def fit_texture_strip(projected, material, ribbon=False):
    src, dst = material_strip(projected, ribbon), material_strip(material, ribbon)
    if src is None or dst is None:
        return None
    # Measure enough corresponding columns, and abstain on either an
    # implausible width change or a disagreement larger than a local warp.
    sx, sy = src
    dx, dy = dst
    ratio = np.ptp(dx) / np.ptp(sx)
    if not 0.64 < ratio < 1.55 or np.max(np.abs(dx - sx)) > 0.16:
        return None
    t = np.linspace(0, 1, 80)
    s = np.column_stack([np.interp(t, np.linspace(0, 1, len(sy)), c) for c in sy.T])
    d = np.column_stack([np.interp(t, np.linspace(0, 1, len(dy)), c) for c in dy.T])
    height = (d[:, 1] - d[:, 0]) / np.maximum(0.005, s[:, 1] - s[:, 0])
    if np.median(np.abs(d - s)) > 0.13:
        return None
    if not ribbon and not 0.55 < np.median(height) < 1.65:
        return None
    return sx, dx, s, d


def map_texture_strip(uv, strip, ribbon=False):
    sx, dx, src, dst = strip
    t = np.clip((uv[:, 0] - sx[0]) / np.ptp(sx), 0, 1)
    knots = np.linspace(0, 1, len(src))
    lo, hi = (np.interp(t, knots, c) for c in src.T)
    upper, lower = (np.interp(t, knots, c) for c in dst.T)
    height = np.maximum(hi - lo, 1e-6)
    q = (uv[:, 1] - lo) / height
    valid = (uv[:, 0] >= sx[0] - 0.008) & (uv[:, 0] <= sx[1] + 0.008)
    if ribbon:
        q = np.clip(q, 0.18, 0.82)
    else:
        valid &= (q >= -0.05) & (q <= 1.05) & (height > 0.016)
    # A one-sided bilinear footprint stays within observed paint at silhouette boundaries.
    result = np.column_stack((dx[0] + np.ptp(dx) * t, upper + (lower - upper) * np.clip(q, 0.015, 0.985)))
    return result, valid


def face_on_band(view, projected, adjoining_paint):
    """Register both boundaries of a wide flat fascia in a face-on photograph."""
    geometry = material_strip(projected, True)
    if geometry is None:
        return None
    limits, edges = geometry
    core = edges[len(edges) // 10 : len(edges) - len(edges) // 10]
    top, bottom = np.median(core, axis=0)
    height = bottom - top
    edge_drift = np.ptp(np.quantile(core, [0.1, 0.9], axis=0), axis=0).max()
    if np.ptp(limits) < 0.45 or height <= 0 or edge_drift > height / 2:
        return None
    # The adjoining paint supplies a search neighborhood, not a texture mask:
    # fittings and markings within the fascia must retain their captured colors.
    x = np.linspace(*limits, 81)[8:-8]
    columns = np.rint(x * (adjoining_paint.shape[1] - 1)).astype(int)
    paint = adjoining_paint[:, columns]
    occupied = paint.any(axis=0)
    if occupied.mean() < 0.8:
        return None
    paint_top = np.median(paint[:, occupied].argmax(axis=0)) / (len(paint) - 1)
    if abs(paint_top - bottom) > height:
        return None
    pixels = (view.box[3] - view.box[1]) * view.step
    if height * pixels < 5:
        return None
    first = max(0, int((paint_top - 3 * height) * pixels))
    stop = min(pixels, int((paint_top + height) * pixels))
    rows = np.arange(first, stop + 1) / pixels
    xy = np.stack(np.meshgrid(x, rows), axis=-1)
    rgb, fg = view.pixel(xy)
    # Median contrast rejects small fixtures, vertical seams and isolated highlights.
    radius = max(2, round(height * pixels / 5))
    delta = np.linalg.norm(rgb[2 * radius:] - rgb[:-2 * radius], axis=2)
    valid = fg[2 * radius:] & fg[:-2 * radius]
    score = np.median(np.where(valid, delta, 0), axis=1)
    supported = (score >= 20) & (np.mean(valid & (delta > 15), axis=1) >= 0.70)
    rows = rows[radius:-radius]

    def boundary(near, far):
        candidates = np.flatnonzero((rows >= near) & (rows <= far) & supported)
        if not len(candidates):
            return None
        i = candidates[np.argmax(score[candidates])]
        return float(rows[i])

    lower = boundary(paint_top - 0.45 * height, paint_top + 0.45 * height)
    if lower is None:
        return None
    upper = boundary(lower - 2.4 * height, lower - 0.65 * height)
    if upper is None:
        return None
    return {"x": limits.tolist(), "mesh_y": [float(top), float(bottom)], "photo_y": [upper, lower]}


def register_face_on_band(uv, previous, eligible, facing, fit):
    """Keep coordinates continuous across the fascia and the adjacent painted surface."""
    left, right = fit["x"]
    top, bottom = fit["mesh_y"]
    upper, lower = fit["photo_y"]
    height = bottom - top
    x, y = uv.T
    margin = 0.12 * (right - left)
    weight = np.clip(1 + np.minimum(x - left, right - x) / margin, 0, 1)
    weight *= np.clip((facing - 0.45) / 0.4, 0, 1) * eligible
    weight *= np.clip(1 + (y - top) / height, 0, 1) * np.clip(1 - (y - bottom) / (3 * height), 0, 1)
    # Extend by translation below the join, then fade into the flank registration.
    t = np.clip((y - top) / height, 0, 1)
    registered = np.column_stack((x, y + (1 - t) * (upper - top) + t * (lower - bottom)))
    return previous + weight[:, None] * (registered - previous), weight


def layered_color_registration(vs, fs, views, cameras, parts):
    strips, evidence = {}, {}
    if parts.get("kind") != "layered_loft":
        return strips, evidence
    hull_hue = np.asarray(parts["hull_hue"])
    triangles = vs[fs]
    normals = unit(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]))
    first = 0
    for group, count in parts["groups"]:
        last = first + count
        if group in ("Hull", "Cabin", "Roof", "Deck rim"):
            ribbon = group in ("Roof", "Deck rim")
            for role in ("front", "back", "left", "right", "left_front", "right_front"):
                camera, view = cameras[role], views[role]
                wall = normals[first:last] @ camera.matrix[2] > 0.05
                wall &= normals[first:last, 2] < (0.86 if ribbon else 0.65)
                if group == "Deck rim":
                    offset = triangles[first:last, :, :2].mean(axis=1) - vs[:, :2].mean(axis=0)
                    wall &= np.einsum("ij,ij->i", offset, normals[first:last, :2]) > 0
                if not wall.any():
                    continue
                # Use a normalized grid so source aspect and per-camera framing
                # agree with project(). The depth test in the bake stays in the
                # original camera coordinates.
                size = 192
                expected = np.isfinite(raster(vs, fs[first:last][wall], camera, (size, size))[0])
                y, x = np.indices((size, size))
                if group != "Cabin":
                    mask = captured_rim(view, hull_hue, group) if ribbon else painted_body_mask(view, hull_hue)
                    if mask is None:
                        continue
                    target = mask[np.rint(y * (mask.shape[0] - 1) / (size - 1)).astype(int),
                                  np.rint(x * (mask.shape[1] - 1) / (size - 1)).astype(int)]
                else:
                    color, fg = view.pixel(np.stack((x, y), axis=-1) / (size - 1))
                    target = cabin_wall_mask(color, fg, expected, hull_hue)
                if target is None:
                    continue
                fitted = fit_texture_strip(expected, target, ribbon)
                if fitted is not None:
                    if group == "Cabin" and not role.endswith("_front"):
                        # A face-on reference defines a planar wall. A single vertical
                        # scale preserves straight window frames even when a wiper or
                        # a narrow strip of glazing interrupts the paint mask.
                        for edges in fitted[2:]:
                            edges[:] = np.median(edges, axis=0)
                    strips.setdefault(role, []).append((group, first, last, fitted, target))
                    evidence.setdefault(group, {})[role] = {
                        "source_pixels": int(target.sum()),
                        "horizontal_displacement": float(np.max(np.abs(fitted[1] - fitted[0]))),
                        "vertical_displacement_median": float(np.median(np.abs(fitted[2] - fitted[3]))),
                    }
                    if group == "Deck rim" and role in ("front", "back", "left", "right"):
                        planar = wall & (normals[first:last] @ camera.matrix[2] > 0.90)
                        if planar.any():
                            patch = np.isfinite(raster(vs, fs[first:last][planar], camera, (size, size))[0])
                            band = face_on_band(view, patch, loft_pigment(view, hull_hue))
                            if band is not None:
                                evidence[group][role]["face_on_band"] = band
        first = last
    return strips, evidence


def end_glazing(views, cameras, strips):
    """Resolve a raked end window visible in both side sheets and in the end sheet."""
    windows = {}
    for role in ("front", "back", "left", "right"):
        fits = [fit for group, _, _, fit, _ in strips.get(role, []) if group == "Cabin"]
        if not fits:
            return {}
        _, bounds, _, edge = fits[0]
        size = 192
        y, x = np.indices((size, size)) / (size - 1)
        color, fg = views[role].pixel(np.stack((x, y), axis=-1))
        luminance = color.mean(axis=2)
        knots = np.linspace(*bounds, len(edge))
        lo, hi = (np.interp(x[0], knots, c) for c in edge.T)
        height = (y - lo) / np.maximum(hi - lo, 0.005)
        t = (x - bounds[0]) / np.ptp(bounds)
        middle = fg & (t >= 0) & (t <= 1) & (height > 0.17) & (height < 0.76)
        if np.count_nonzero(middle) < 70:
            return {}
        dark = middle & (luminance < np.quantile(luminance[middle], 0.85) - 35)
        coverage = dark.sum(axis=0) / np.maximum(1, middle.sum(axis=0))
        windows[role] = []
        for start, stop in run_indices(coverage > 0.35, 2):
            band = dark & (x >= start / (size - 1)) & (x < stop / (size - 1))
            upper = t[band & (height < 0.38)]
            lower = t[band & (height > 0.56)]
            if len(upper) and len(lower):
                windows[role].append((t[0, start], t[0, stop - 1], np.median(lower) - np.median(upper)))
    for end, sign in (("front", -1), ("back", 1)):
        if len(windows[end]) < 2:
            continue
        pair = {}
        for role in ("left", "right"):
            at_start = cameras[role].matrix[0, 1] * sign < 0
            for a, b, slope in windows[role]:
                near, far = (a, b) if at_start else (1 - b, 1 - a)
                rake = -slope if at_start else slope
                if near < 0.075 and 0.12 < far < 0.27 and 0.024 < rake < 0.13:
                    pair[role] = (at_start, float(far), sign)
        if len(pair) == 2 and abs(pair["left"][1] - pair["right"][1]) < 0.075:
            return pair
    return {}


def bake(vs, fs, uv, normals, views, cameras, parts, bindings=None, size=2048, silhouette_minimum=0.62):
    # Record silhouette fit separately from visibility. An occluded face cannot borrow a foreground decal.
    depth = {}
    iou = {}
    n = 512
    socket = parts.get("kind") == "socket"
    frame = parts.get("kind") == "measured_frame"
    bindings = bindings or {}
    lowpass = {role: foreground_lowpass(view) for role, view in views.items()}
    neutral = views["bottom"].neutral if "bottom" in views else np.median([v.neutral for v in views.values()],axis=0)
    for role, view in views.items():
        pr = cameras[role]
        depth[role] = raster(vs, fs, pr, (n, n))[0]
        observed = observed_rows(view, 150)
        silhouette = np.isfinite(raster(vs, fs, pr, (150, 150))[0])
        iou[role] = intersection_over_union(
            silhouette & observed, grid_mask(view, 150) & observed
        )
    failed = [f"{r} {x:.4f}" for r, x in iou.items() if x < silhouette_minimum]
    require(
        not failed,
        f"Reference silhouette fit below {silhouette_minimum:.4f}: "
        + ", ".join(failed)
        + ". Check the named views and framing.",
    )
    normals = projection_normals(vs, fs, normals)
    registration, evidence = oblique_color_registration(vs, fs, normals, views, cameras, depth)
    strips, strip_evidence = layered_color_registration(vs, fs, views, cameras, parts)
    bands = {role: fit["face_on_band"] for role, fit in strip_evidence.get("Deck rim", {}).items()
             if "face_on_band" in fit}
    layered = parts.get("kind") == "layered_loft"
    if layered:
        group_names, group_sizes = zip(*parts["groups"])
        face_groups = np.repeat(group_names, group_sizes)
        aft = parts.get("aft_material_registration", {})
        aft_cameras = {}
        if aft:
            appendage = vs[np.unique(fs[face_groups == "Transverse appendage"])]
            for role, (yaw, box) in aft["captures"].items():
                aft_cameras[role] = (Projection(appendage, axes(role, yaw, 0)), np.asarray(box))

        xy_center = (vs[:, :2].min(axis=0) + vs[:, :2].max(axis=0)) / 2
        capture_density = {
            r: np.prod((v.box[2:] - v.box[:2]) * v.step / cameras[r].span)
            for r, v in views.items()
        }
        density_scale = np.median(list(capture_density.values()))
        glazing = end_glazing(views, cameras, strips)
    if socket:
        expected = np.asarray(parts["top_projected_box"])
        actual = np.asarray(parts["top_reference_box"])
    coords = np.empty((size * size, 2), np.float32)
    index = np.full(size * size, -1, np.int32)
    flat = np.arange(len(fs) * 3).reshape(-1, 3)
    for face, p, bary in triangle_samples(
        uv.reshape(-1, 2) * (size - 1), flat, (size, size)
    ):
        index[p] = face
        coords[p] = bary[:, :2]
    valid = np.flatnonzero(index >= 0)
    use = dict.fromkeys(views, 0.0)
    atlas = np.zeros((size * size, 3), np.uint8)
    triangles = vs[fs]
    extrapolated = 0
    seen = np.zeros(index.shape, bool)
    for start in range(0, len(valid), 24000):
        sel = valid[start : start + 24000]
        face = index[sel]
        bary = np.column_stack((coords[sel], 1 - coords[sel].sum(axis=1)))
        p = np.einsum("ij,ijk->ik", bary, triangles[face])
        norm = unit(np.einsum("ij,ijk->ik", bary, normals[face]))
        if layered:
            surface_group = face_groups[face]
            cabin_wall = (surface_group == "Cabin") & (np.abs(norm[:, 2]) < 0.72)
            outward = np.einsum("ij,ij->i", p[:, :2] - xy_center, norm[:, :2]) > 0
            rim = ((surface_group == "Roof") | ((surface_group == "Deck rim") & outward)) & (norm[:, 2] < 0.86)
        colors = []
        base_colors = []
        weights = []
        for r, view in views.items():
            pr = cameras[r]
            proj, z = pr.project(p)
            if r in bands:
                image_projection = proj.copy()
            visibility = depth_visibility(depth[r], proj, z)
            visible = visibility > 0
            facing = np.maximum(norm @ pr.matrix[2], 0)
            material_registered = np.zeros(len(face), bool)
            for group, first, last, strip, material in strips.get(r, []):
                ribbon = group in ("Deck rim", "Roof")
                region = (face >= first) & (face < last) & (rim if ribbon else norm[:, 2] < 0.65)
                if region.any():
                    ids = np.flatnonzero(region)
                    mapped, good = map_texture_strip(proj[ids], strip, ribbon)
                    if group == "Cabin" and r in glazing:
                        at_start, extent, sign = glazing[r]
                        a, b = strip[1]
                        side = 1 if at_start else -1
                        t = ((mapped[:, 0] - a) if at_start else (b - mapped[:, 0])) / (b - a)
                        # Transfer the end pane once onto the turning surface.
                        # Preserve a narrow side-on sliver and the distant wall landmarks.
                        turn = np.clip(norm[ids, 1] * sign / 0.36, 0, 1)
                        shift = extent * (0.67 + 0.33 * turn) * np.clip(1 - t / (3 * extent), 0, 1)
                        mapped[:, 0] += side * shift * (b - a)
                    if ribbon:
                        xy = np.clip(np.rint(mapped * (np.array(material.shape[1::-1]) - 1)).astype(int),
                                     0, np.array(material.shape[1::-1]) - 1)
                        good &= material[xy[:, 1], xy[:, 0]]
                    proj[ids[good]] = mapped[good]
                    material_registered[ids[good]] = True
            if r in bands:
                exterior = ((surface_group == "Hull") & (norm[:, 2] < 0.65)) | ((surface_group == "Deck rim") & rim)
                proj, weight = register_face_on_band(image_projection, proj, exterior, facing, bands[r])
                material_registered |= weight > 0.5
            if socket and r == "top":
                insert = face < parts["handset_faces"]
                above = p[:, 2] > 0.77
                image_uv = (proj - expected[0]) / (expected[1] - expected[0]) * (
                    actual[1] - actual[0]
                ) + actual[0]
                under = np.all(
                    (proj > actual[0] - 0.008) & (proj < actual[1] + 0.008), axis=1
                )
                visible &= insert | ~under
                proj = np.where((insert & above)[:, None], image_uv, proj)
            on_bar=np.zeros(len(face),bool)
            for bar in bindings.get("registered_bars",()):
                if r not in bar["observations"]:
                    continue
                tip,root=np.asarray(bar["ends"])
                axis=root-tip
                t=np.clip(((p-tip)@axis)/(axis@axis),0,1)
                centers=tip+t[:,None]*axis
                hit=(np.linalg.norm(p-centers,axis=1)<1.6*bar["radius"]) & (t<.97) & ~on_bar
                uv_tip,uv_root=np.asarray(bar["observations"][r])
                proj[hit]+=uv_tip+t[hit,None]*(uv_root-uv_tip)-pr.project(centers[hit])[0]
                on_bar|=hit
            rgb, fg = view.pixel(proj)
            if r in registration:
                field = registration[r]
                corrected = proj + sample_pixels(field, proj * (np.array(field.shape[1::-1]) - 1))
                aligned, supported = view.pixel(corrected)
                supported &= ~on_bar
                move = supported & fg & ~material_registered
                rgb[move] = aligned[move]
                proj = np.where(move[:, None], corrected, proj)
            patch = sample_lowpass(lowpass[r], view, proj)
            coarse = patch[:, :3]
            valid_sample = visible & fg
            if layered and r not in ("top", "bottom"):
                # Neither a glass window nor the green flank can supply a dark
                # eave or rub rail. Obscured trim is filled within its own mesh.
                valid_sample &= ~rim | material_registered
                trim = material_registered & rim
                coarse[trim] = rgb[trim]
                if r in ("front", "left", "right", "back"):
                    # An independently identified wall with a nearly face-on
                    # view preserves a single photograph's glazing and door.
                    # At rounded corners the priority falls continuously to zero.
                    anchor = np.clip((facing - 0.79) / 0.16, 0, 1)
                    visibility *= 1 + 12 * anchor * cabin_wall * material_registered
            if frame:
                chroma = rgb - rgb.mean(axis=1, keepdims=True)
                is_panel = (
                    chroma @ parts["panel_hue"] > 0.90 * np.linalg.norm(chroma, axis=1)
                ) & (np.linalg.norm(chroma, axis=1) > 13)
                on_panel = face < parts["groups"][0][1]
                if r != "bottom":
                    valid_sample &= is_panel == on_panel
            for binding in bindings.get("tips", []):
                hit, captured, on_material = tip_color_samples(p, r, pr, view, binding)
                if captured is None:
                    valid_sample[hit] = False
                    continue
                rgb[hit] = captured
                coarse[hit] = captured
                valid_sample[hit] = on_material & visible[hit]
                if r == "top":
                    # The tiny end cap faces along the prong: use its adjacent
                    # observed upper edge when the head-on view superimposes the chassis.
                    facing[hit] = np.maximum(facing[hit], 0.65 * np.abs(norm[hit, 1]))
            axial = bindings.get("axial")
            if axial is not None and r == axial[0]:
                _, xs, zs, material, depth_rows = axial
                cell = zs[1] - zs[0]
                iz = np.clip(
                    np.rint((p[:, 2] - zs[0]) / cell).astype(int), 0, len(zs) - 1
                )
                ix = np.clip(
                    np.rint((p[:, 0] - xs[0]) / (xs[1] - xs[0])).astype(int),
                    0,
                    len(xs) - 1,
                )
                lower, upper = depth_rows[iz].T
                axial_patch = (
                    (material[iz, ix] >= -0.6)
                    & (p[:, 2] >= zs[0] - cell)
                    & (p[:, 2] <= zs[-1] + cell)
                    & (p[:, 1] >= lower - 1.6 * cell)
                    & (p[:, 1] <= upper + 1.6 * cell)
                    & visible
                )
                if axial_patch.any():
                    contrast, noise = view.matte_evidence(proj[axial_patch])
                    valid_sample[axial_patch] |= contrast > noise
            if layered and aft:
                detail = surface_group == "Transverse appendage"
                if r in aft_cameras:
                    # The separate photographed fitting occludes the shell. A pose
                    # discrepancy must not stamp the same blade onto both surfaces.
                    _, box = aft_cameras[r]
                    behind = (surface_group == "Hull") & np.all(
                        (proj >= box[0]) & (proj <= box[1]), axis=1
                    )
                    if behind.any():
                        valid_sample[behind] &= ~appendage_pigment(
                            rgb[behind], np.asarray(aft["pigment"])
                        )
                if detail.any():
                    valid_sample[detail] = False
                    if r in aft_cameras:
                        local, box = aft_cameras[r]
                        uv, _ = local.project(p[detail])
                        sample, foreground = view.pixel(box[0] + uv * (box[1] - box[0]))
                        rgb[detail] = coarse[detail] = sample
                        valid_sample[detail] = foreground & visible[detail] & appendage_pigment(sample, np.asarray(aft["pigment"]))
            weight = facing**8 * valid_sample * visibility
            if layered and r in ("front", "back", "left", "right"):
                # The grazing edge of a high-resolution end view can resolve a
                # window better than an almost normal low-resolution side crop.
                # Projected pixel density accounts for both source framing and
                # foreshortening; the measured material and depth still gate it.
                direct = cabin_wall & material_registered
                weight[direct] = (
                    facing[direct]**2 * valid_sample[direct] * visibility[direct]
                    * np.clip(capture_density[r] / density_scale, 0.18, 12)
                )
            if r.endswith("_front"):
                weight *= 0.70
            if r in ("front", "back", "left", "right"):
                # Preserve a face-on marking observed by a cardinal camera. Use
                # contrast over the patch so the owner stays stable across an edge.
                facing_confidence = np.clip((facing - .80) / .15, 0, 1)
                texture_confidence = np.clip((patch[:, 3] - 8) / 24, 0, 1)
                weight *= 1 + 2.5 * facing_confidence * texture_confidence
            if socket and r in ("top", "bottom"):
                weight *= np.where(np.abs(norm[:, 2]) > 0.78, 1.0, 0.005)
            colors.append(rgb)
            base_colors.append(coarse)
            weights.append(weight)
        weights = np.stack(weights, axis=1)
        if layered:
            # If two independent reference poses depict a different set of panes,
            # averaging both duplicates the tracing. Four registered elevations
            # describe the main walls; obliques retain ownership at occlusions.
            elevation = [k for k, role in enumerate(views) if role in ("front", "back", "left", "right")]
            observed_wall = cabin_wall & (weights[:, elevation].max(axis=1) > 0.015)
            for k, role in enumerate(views):
                if role.endswith("_front"):
                    weights[observed_wall, k] *= 0.016
        colors = np.stack(colors, axis=1)
        blend, detail, observed = reference_color_weights(weights)
        coarse = np.stack(base_colors, axis=1)
        # Unseen surfaces use a measured neutral base color, never a projection through the other solid.
        unseen = ~observed
        seen[sel] = ~unseen
        extrapolated += int(unseen.sum())
        for j, r in enumerate(views):
            use[r] += float(blend[:, j].sum())
        rgb = (np.einsum("ij,ijk->ik", blend, coarse)
               + np.einsum("ij,ijk->ik", detail, colors - coarse))
        atlas[sel] = (
            np.where(unseen[:, None], neutral, rgb)
            .clip(0, 255)
            .astype(np.uint8)
        )
    # Transfer material color within the same connected component where no
    # source camera has a direct view. The report keeps these texels separate.
    missing = valid[~seen[valid]]
    if len(missing):
        known = valid[seen[valid]]
        face_count = np.bincount(index[known], minlength=len(fs))
        face_rgb = np.stack(
            [
                np.bincount(index[known], weights=atlas[known, c], minlength=len(fs))
                for c in range(3)
            ],
            axis=1,
        )
        vcount = np.bincount(
            fs.ravel(), weights=np.repeat(face_count, 3), minlength=len(vs)
        )
        vrgb = np.stack(
            [
                np.bincount(
                    fs.ravel(), weights=np.repeat(face_rgb[:, c], 3), minlength=len(vs)
                )
                for c in range(3)
            ],
            axis=1,
        )
        vrgb /= np.maximum(vcount[:, None], 1)
        filled_vertex = vcount > 0
        links = np.vstack((fs[:, [0, 1]], fs[:, [1, 2]], fs[:, [2, 0]]))
        links = np.concatenate((links, links[:, ::-1]))
        for _ in range(48):
            a, b = links[filled_vertex[links[:, 0]] & ~filled_vertex[links[:, 1]]].T
            if not len(b):
                break
            count = np.bincount(b, minlength=len(vs))
            newly = count > 0
            for c in range(3):
                vrgb[newly, c] = (
                    np.bincount(b, weights=vrgb[a, c], minlength=len(vs))[newly]
                    / count[newly]
                )
            filled_vertex |= newly
        vrgb[~filled_vertex] = neutral
        for start in range(0, len(missing), 24000):
            texels = missing[start : start + 24000]
            bary = np.column_stack((coords[texels], 1 - coords[texels].sum(axis=1)))
            atlas[texels] = (
                np.einsum("ij,ijk->ik", bary, vrgb[fs[index[texels]]])
                .clip(0, 255)
                .astype(np.uint8)
            )
    # Fill neighboring empty texels for bilinear filtering without blurring any sampled chart.
    atlas = atlas.reshape(size, size, 3)
    filled = index.reshape(size, size) >= 0
    for _ in range(6):
        prior = filled.copy()
        for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            moved = np.roll(prior, (dy, dx), (0, 1))
            take = moved & ~filled
            atlas[take] = np.roll(atlas, (dy, dx), (0, 1))[take]
            filled |= take
    sampling = {
        "policy": "registered-multiband-v3",
        "oblique_registration": evidence,
        "base_weight_exponent": 1.7,
        "face_on_detail_priority": "foreground patch contrast in cardinal views",
        "detail_weight_exponent": 3,
        "directly_observed_texels": len(valid) - extrapolated,
    }
    if strip_evidence:
        sampling["part_registration"] = strip_evidence
        if bands:
            sampling["policy"] = "registered-multiband-v4"
        sampling["shared_end_glazing"] = {r: width for r, (_, width, _) in glazing.items()}
    return atlas, iou, use, extrapolated / len(valid), sampling


def export(directory, obj, vertices, faces, uv, normals, parts):
    import bpy

    coords = uv.copy()
    coords[:, :, 1] = 1 - coords[:, :, 1]
    mat = bpy.data.materials.new("Reference color")
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = bpy.data.images.load(str(directory / "reference-color.png"))
    node.image.filepath = "//reference-color.png"
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.75
    mat.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    obj.data.materials.append(mat)
    # Save the source image under its absolute path until exporters have read it.
    node.image.filepath = str(directory / "reference-color.png")
    bpy.ops.export_scene.gltf(
        filepath=str(directory / "model.glb"), export_format="GLB", use_selection=True
    )
    bpy.ops.export_scene.fbx(
        filepath=str(directory / "model.fbx"),
        use_selection=True,
        object_types={"MESH"},
        path_mode="RELATIVE",
        add_leaf_bones=False,
    )
    # Emit OBJ with explicit UV indices and native Z-up coordinates for the desktop viewer.
    with (directory / "master.obj").open("w", encoding="ascii") as f:
        f.write("mtllib master.mtl\no Reference_model\n")
        np.savetxt(f, vertices, fmt="v %.8f %.8f %.8f")
        unique, inv = np.unique(coords.reshape(-1, 2), axis=0, return_inverse=True)
        np.savetxt(f, unique, fmt="vt %.8f %.8f")
        norms, nid = np.unique(normals.reshape(-1, 3), axis=0, return_inverse=True)
        np.savetxt(f, norms, fmt="vn %.8f %.8f %.8f")
        f.write("usemtl ReferenceColor\n")
        groups = {}
        start = 0
        for label, count in parts.get("groups", []):
            groups[start] = label.replace(" ", "_")
            start += count
        if parts.get("kind") == "socket":
            groups = {0: "Handset", parts["handset_faces"]: "Cradle"}
        for i, (face, tex, normal) in enumerate(
            zip(faces + 1, inv.reshape(-1, 3) + 1, nid.reshape(-1, 3) + 1)
        ):
            if i in groups:
                f.write("g " + groups[i] + "\n")
            f.write(
                "f "
                + " ".join(f"{a}/{b}/{c}" for a, b, c in zip(face, tex, normal))
                + "\n"
            )
    (directory / "master.mtl").write_text(
        "newmtl ReferenceColor\nKd 1 1 1\nmap_Kd reference-color.png\n",
        encoding="ascii",
    )


def compare_reference_projection(
    vertices, faces, texcoords, texture, camera, source, box, step
):
    """Render the round-tripped mesh into its fitted photograph, without reframing it."""
    matrix = np.asarray(camera["matrix"])
    p = vertices @ matrix.T
    normalized = (p[:, :2] - camera["lo"]) / camera["span"]
    photo_box = np.asarray(box).reshape(2, 2) * step
    full_extent = photo_box[1] - photo_box[0]
    observed_origin = np.maximum(0, photo_box[0])
    extent = photo_box[1] - observed_origin
    scale = 287.0 / max(extent)
    width, height = np.maximum(2, np.rint(extent * scale).astype(int) + 1)
    screen = ((normalized * full_extent + photo_box[0] - observed_origin) / extent) * (
        width - 1,
        height - 1,
    )
    count = width * height
    depth = np.full(count, -np.inf)
    owner = np.full(count, -1, int)
    weights = np.zeros((count, 3))
    for ids, pixels, bary in triangle_samples(screen, faces, (height, width)):
        z = np.einsum("ij,ij->i", p[faces[ids], 2], bary)
        np.maximum.at(depth, pixels, z)
        keep = z == depth[pixels]
        owner[pixels[keep]] = ids[keep]
        weights[pixels[keep]] = bary[keep]
    covered = owner >= 0
    indices = owner[covered]
    uv = np.einsum("ij,ijk->ik", weights[covered], texcoords[indices])
    tx, ty = np.clip(
        np.rint(uv * (np.array(texture.shape[1::-1]) - 1)).astype(int),
        (0, 0),
        np.array(texture.shape[1::-1]) - 1,
    ).T
    color = np.full((count, 3), 220, np.uint8)
    color[covered] = texture[ty, tx, :3]
    clay = np.full_like(color, 220)
    a, b, c = vertices[faces].transpose(1, 0, 2)
    light = unit((matrix[2] - 0.45 * matrix[0] - 0.65 * matrix[1])[None, :])[0]
    brightness = 0.32 + 0.68 * np.maximum(0, unit(np.cross(b - a, c - a)) @ light)
    clay[covered] = (brightness[indices, None] * np.array([177, 183, 190])).astype(
        np.uint8
    )
    x = np.rint(np.linspace(observed_origin[0], photo_box[1, 0], width)).astype(int)
    y = np.rint(np.linspace(observed_origin[1], photo_box[1, 1], height)).astype(int)
    photo = source.rgb[y[:, None], x, :3]
    target = source.mask[
        np.rint(y[:, None] / step).astype(int), np.rint(x / step).astype(int)
    ]
    predicted = covered.reshape(height, width)
    both = ~dilate(~(predicted & target))
    eroded = target.copy()
    for _ in range(3):
        eroded = ~dilate(~eroded)
    opened = eroded
    for _ in range(3):
        opened = dilate(opened)
    fine = target & ~opened
    textured = color.reshape(height, width, 3)
    metrics = {
        "silhouette_iou": intersection_over_union(target, predicted),
        "foreground_recall": float(predicted[target].mean()),
        "fine_silhouette_pixels": int(fine.sum()),
        "fine_silhouette_recall": float(predicted[fine].mean()) if fine.any() else None,
        "interior_mean_absolute_rgb_error_255": float(
            np.abs(photo[both].astype(float) - textured[both]).mean()
        )
        if both.any()
        else None,
    }
    return np.concatenate(
        (photo, textured, clay.reshape(height, width, 3)), axis=1
    ), metrics


def verify(directory):
    """Runs in a fresh Blender process; previews are rasterized from imported GLB geometry and UVs."""
    import bpy

    report = json.loads((directory / "reference.json").read_text())
    relocated = directory.parent / "roundtrip"
    relocated.mkdir()
    for name in ("model.glb", "model.fbx", "reference-color.png"):
        shutil.copyfile(directory / name, relocated / name)
    checks = {}
    previews = []
    for ext in ("fbx", "glb"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        path = str(relocated / ("model." + ext))
        if ext == "fbx":
            bpy.ops.import_scene.fbx(filepath=path, use_image_search=False)
        else:
            bpy.ops.import_scene.gltf(filepath=path)
        objects = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        require(len(objects) == 1, "Expected a single imported mesh")
        obj = objects[0]
        mesh = obj.data
        mesh.calc_loop_triangles()
        require(
            mesh.uv_layers.active and len(mesh.materials) == 1,
            "Imported UV or material missing",
        )
        images = [
            n.image
            for n in mesh.materials[0].node_tree.nodes
            if n.type == "TEX_IMAGE" and n.image
        ]
        require(
            len(images) == 1 and list(images[0].size) == report["atlas"],
            "Imported color map missing",
        )
        if ext == "fbx":
            require(
                Path(bpy.path.abspath(images[0].filepath)).resolve()
                == (relocated / "reference-color.png").resolve(),
                "FBX texture path is not portable",
            )
        else:
            require(
                images[0].packed_file is not None, "GLB did not embed its color texture"
            )
        vs = np.asarray([tuple(obj.matrix_world @ v.co) for v in mesh.vertices])
        fs = np.asarray([tuple(t.vertices) for t in mesh.loop_triangles])
        require(
            len(fs) == report["triangles"]
            and np.isfinite(vs).all()
            and np.all(np.ptp(vs, axis=0) > 0.05),
            f"{ext.upper()} reimport: expected {report['triangles']} triangles, "
            f"read {len(fs)}, bounds {np.ptp(vs, axis=0).tolist()}",
        )
        require(
            np.allclose(np.ptp(vs, axis=0), report["bounds"], atol=0.0001),
            "Imported axes or scale changed",
        )
        checks[ext] = {
            "triangles": len(fs),
            "color": list(images[0].size),
            "embedded": bool(images[0].packed_file),
            "bounds": np.ptp(vs, axis=0).tolist(),
        }
        if ext == "glb":
            tex = np.array(
                [
                    [tuple(mesh.uv_layers.active.data[i].uv) for i in tri.loops]
                    for tri in mesh.loop_triangles
                ]
            )
            tex[:, :, 1] = 1 - tex[:, :, 1]
            packed = directory.parent / "imported-color.png"
            packed.write_bytes(images[0].packed_file.data)
            require(
                hashlib.sha256(packed.read_bytes()).digest()
                == hashlib.sha256(
                    (directory / "reference-color.png").read_bytes()
                ).digest(),
                "Embedded GLB color differs from the exported atlas",
            )
            image = read_image(packed)
            if report.get("photo_projections"):
                comparisons = directory / "comparisons"
                comparisons.mkdir()
                inputs = json.loads((directory.parent / "inputs.json").read_text(encoding="utf-8"))
                results = {}
                for role, crop in report["photo_projections"].items():
                    source = View(inputs[role], role, light_surface=report["method"] == "reference_silhouettes_partial_v1")
                    source_box = source.box.copy()
                    source_box[1] -= crop.get("missing_rows",0)
                    require(np.array_equal(source_box,crop["box"]) and source.step==crop["step"],
                            f"{role}: source frame changed between build and comparison")
                    panel, stats = compare_reference_projection(vs,fs,tex,image,report["cameras"][role],
                                                               source,crop["box"],crop["step"])
                    save_image(comparisons/(role+".png"),panel)
                    results[role] = dict(stats, file=f"comparisons/{role}.png")
                report["source_comparison"] = {"scope":"Fitted input views; independent reimport, no held-out shape ground truth.",
                                               "panels":["source","exported color","untextured mesh"],"views":results}
                worst = min(results,key=lambda r:results[r]["foreground_recall"])
                report["limitations"].append(
                    f"Check comparisons/{worst}.png: source photo, exported color and untextured shape. "
                    f"The mesh covers {results[worst]['foreground_recall']:.0%} of that view's foreground. "
                    "Internal shape and occluded parts require visual review.")
            preview_dir = directory / "previews"
            preview_dir.mkdir()
            for name, yaw, pitch in (
                ("three-quarter", 31, 11),
                ("front", 0, 3),
                ("back", 166, 8),
                ("bottom", 22, -64),
            ):
                pr = Projection(vs, axes("view", yaw, pitch))
                _, img = raster(vs, fs, pr, (460, 370), tex, image, True)
                save_image(preview_dir / (name + ".png"), img)
                previews.append(
                    {
                        "path": f"previews/{name}.png",
                        "view_direction": pr.matrix[2].tolist(),
                    }
                )
    report["previews"] = previews
    report["reimport"] = checks
    report["roundtrip_in_separate_directory"] = True
    (directory / "reference.json").write_text(json.dumps(report, indent=2))
    (directory / "README.txt").write_text(
        "Static reference model | Z up, -Y front in OBJ, physical dimensions unknown.\n"
        "model.glb embeds the color map. Keep model.fbx beside reference-color.png.\n"
        "Open master.obj with master.mtl and reference-color.png in the same folder.\n"
        "Reference color contains lighting. The mesh approximates the outer shape; hidden details,\n"
        "game collision, measured PBR maps and engine-specific import are unverified.\n",
        encoding="utf-8",
    )
    members = sorted(p for p in directory.rglob("*") if p.is_file())
    with zipfile.ZipFile(
        directory / "reference-model.zip", "x", compression=zipfile.ZIP_DEFLATED
    ) as bundle:
        for member in members:
            bundle.write(member, member.relative_to(directory).as_posix())
    with zipfile.ZipFile(directory / "reference-model.zip") as bundle:
        require(bundle.testzip() is None, "Portable package failed its CRC check")


def build(request, directory):
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    directory.mkdir()
    inputs = json.loads(request.read_text(encoding="utf-8"))
    profile, size, limit = reference_options(inputs.get("_mesh_options", {}))
    calibration = inputs.get("_reference_calibration")
    roles = [r for r in (*VIEWS, "high_angle") if r in inputs]
    partial = set(roles) != set(VIEWS)
    require(calibration is None or not partial,
            "Calibrated mode requires exactly eight named views, with no extra high-angle image.")
    views = {r: View(inputs[r], r, light_surface=partial) for r in roles}
    register_cropped_sides(views)
    fit = standing_insert(views) if not partial and calibration is None else None
    parts = {}
    constraints = {}
    bindings = {}
    socket = build_socket(views, fit) if fit is not None else None
    frame = measured_frame(views) if not partial and calibration is None and socket is None else None
    loft = evidence_loft(views) if not partial and calibration is None and frame is None and socket is None else None
    if calibration is not None:
        vs, fs, cameras, angles = calibrated_reference_hull(views, calibration, constraints)
    elif partial:
        vs, fs, cameras, angles = partial_reference_hull(views, constraints)
        registered_bars = list(constraints.get("connecting_bars", []))
        if "upper_bar" in constraints:
            registered_bars.append(constraints["upper_bar"])
        registered_bars.extend(item["texture_binding"] for item in constraints.get("thin_attachments", []))
        bindings["registered_bars"] = registered_bars
    elif loft is not None:
        vs, fs, cameras, angles, parts = loft
    elif frame is not None:
        vs, fs, cameras, angles, parts = frame
    elif socket is not None:
        vs, fs, parts = socket
        cameras = {r: Projection(vs, axes(r, YAWS.get(r, 0), 0)) for r in views}
        angles = {r: (YAWS.get(r, 0), 0) for r in views}
        for r in ("left_front", "right_front"):
            _, cameras[r], angles[r] = fit_view(vs, views[r], YAWS[r])
        refine_cameras(vs, fs, views, cameras, angles)
        cameras["top"], angles["top"] = fit_insert_top(views["top"], vs, parts)
    else:
        vs, fs, cameras, angles = registered_hull(views, constraints, bindings)
    vs, fs, reduction = optimize_reference_mesh(vs, fs, parts, profile, limit)
    obj, vs, fs, uv, normals, uv_attempts = prepare_surface(vs, fs, parts, size)
    detail = None
    if partial and "horizontal_assembly" in constraints:
        detail = observed_radial_grille(vs, fs, views, cameras, constraints)
        if detail is not None and (limit is None or len(fs) + len(detail["faces"]) <= limit):
            role = detail["role"]
            pattern = detail["evidence"]["photo_pattern"]
            fitted_cameras, fitted_angles = cameras.copy(), angles.copy()
            checks = calibrate_observed_assembly_cameras(
                vs, fs, views, fitted_cameras, fitted_angles, [role], {role: pattern}
            )
            constraints["assembly_camera_checks"] = checks
            if fitted_cameras[role] is not cameras[role]:
                revised = grille_shell_patch(
                    vs, fs, views, fitted_cameras, constraints["horizontal_assembly"], pattern
                )
                if revised is not None:
                    cameras, angles, detail = fitted_cameras, fitted_angles, revised
                else:
                    checks[role]["selected"] = "baseline"
                    checks[role]["reason"] = "Refined camera did not support the measured end surface"
    atlas, iou, weights, unseen, sampling = bake(
        vs, fs, uv, normals, views, cameras, parts, bindings, size,
        silhouette_minimum=0.90 if calibration is not None else 0.62,
    )
    if partial:
        if "horizontal_assembly" not in constraints:
            detail = captured_hanging_spindle(vs, fs, views, cameras)
        if detail is not None:
            vs, fs, uv, normals = append_captured_detail(obj, vs, fs, uv, normals, atlas, views, detail, limit, cameras)
            constraints["observed_detail"] = detail["evidence"]
            if detail["evidence"].get("publication") == "added":
                reduction["output_triangles"] = len(fs)
                for role, view in views.items():
                    observed = observed_rows(view, 150)
                    silhouette = np.isfinite(raster(vs, fs, cameras[role], (150, 150))[0])
                    iou[role] = intersection_over_union(silhouette & observed, grid_mask(view, 150) & observed)
                    require(iou[role] >= .62, f"{role} final detail silhouette IoU {iou[role]:.4f} below 0.6200")
                sampling["detail_source"] = detail["evidence"].get("role", detail["evidence"].get("observed_role", detail["evidence"].get("roles")))
                sampling["weight_scope"] = "Original charts; the added chart records its own source observations."
                uv_attempts.append({"stage": "observed_detail", **atlas_overlap(uv, size)})
                require(uv_attempts[-1]["overlap_fraction"] <= .001, "Merged detail UV chart overlaps")
    edges = np.sort(fs[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    require(
        np.all(np.unique(edges, axis=0, return_counts=True)[1] == 2),
        "Open or non-manifold surface",
    )
    require(
        np.min(
            np.linalg.norm(
                np.cross(vs[fs[:, 1]] - vs[fs[:, 0]], vs[fs[:, 2]] - vs[fs[:, 0]]),
                axis=1,
            )
        )
        > 1.0e-12,
        "Degenerate faces",
    )
    save_image(directory / "reference-color.png", atlas)
    export(directory, obj, vs, fs, uv, normals, parts)
    report = {
        "method": "reference_silhouettes_calibrated_v1" if calibration is not None else (
            "reference_silhouettes_partial_v1" if partial else "reference_silhouettes_v5"
        ),
        "mesh_profile": profile,
        "mesh_optimization": reduction,
        "geometry": {
            "measured_frame": "registered_panel_and_frame",
            "socket": "traced_socket_and_insert",
            "layered_loft": "paired_elevation_and_plan_loft",
        }.get(parts.get("kind"), "measured_horizontal_assembly" if "horizontal_assembly" in constraints else "registered_visual_hull"),
        "cameras": {
            r: {
                "matrix": p.matrix.tolist(),
                "lo": p.lo.tolist(),
                "span": p.span.tolist(),
            }
            for r, p in cameras.items()
        },
        "parts": parts,
        "detail_constraints": constraints,
        "input_check": reference_quality_notes(views, cameras, constraints),
        "photo_projections": {
            role: {"box": view.box.tolist(), "step": view.step, "missing_rows": view.missing,
                   "removed_floor_pixels": view.shadow_pixels}
            for role, view in views.items()
        },
        "unobserved_color_texel_fraction": unseen,
        "texture_projection": sampling,
        "uv_projection_checks": uv_attempts,
        "cropped_top_fraction": {
            r: v.missing / v.crop.shape[0] for r, v in views.items() if v.missing
        },
        "quality_status": "quality_limited",
        "units": "unknown",
        "limitations": [
            "Outer envelopes and inferred camera poses; concavities and physical scale are unknown.",
            "Projected reference color includes existing illumination. Roughness is assumed.",
        ] + (["Depth and unseen surfaces are inferred from the available silhouettes. Color on unseen surfaces is extrapolated."] if partial else [])
          + (["Coaxial spans and bed rails are inferred from opposite elevations and a plan. Small fittings and unseen openings need visual review."] if "horizontal_assembly" in constraints else [])
          + (["The cap pattern is photographed. Its relief depth and placement are approximate and its backing is opaque."] if constraints.get("observed_detail", {}).get("kind") == "observed_radial_grille" else [])
          + (["The shaft envelope is fitted from visible profiles. Capture poses disagree, hidden flute geometry is unknown."] if "source_measurements" in constraints.get("observed_detail", {}) else []),
        "bounds": np.ptp(vs, axis=0).tolist(),
        "vertices": len(vs),
        "triangles": len(fs),
        "native_surface_closed": True,
        "atlas": [size, size],
        "silhouette_iou_150px": iou,
        "angle_degrees_yaw_elevation": angles,
        "relative_side_color_weights": {
            r: round(w / sum(weights.values()), 5) for r, w in weights.items()
        },
    }
    (directory / "reference.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    mode, *args = sys.argv[sys.argv.index("--") + 1 :]
    if mode == "build":
        build(*map(Path, args))
    elif mode == "verify":
        verify(Path(args[0]))
    else:
        raise ValueError("Unknown reference model operation")
