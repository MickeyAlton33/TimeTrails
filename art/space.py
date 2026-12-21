"""One calibrated time axis and one closed, textured shell per recorded silhouette.

Movie X/Y are measured in output pixels. Increasing Z is elapsed playback time.
The distance field gives the visible outline a rounded cross section. It cannot
recover the hidden side of an object from a single camera.
"""

from types import SimpleNamespace
import math
import struct

import cv2
import numpy as np

from . import composite as c
from .layers import Mix, _float


def camera(raw):
    return dict(
        yaw=_float(raw, "yaw", 34, -180, 180),
        pitch=_float(raw, "pitch", 10, -85, 85),
        zoom=_float(raw, "zoom", 0.8, 0.2, 4),
        depth=_float(raw, "depth", 1, 0.05, 6),
        thickness=_float(raw, "thickness", 1, 0.05, 5),
        sweep=_float(raw, "sweep", 0, -360, 360),
        backdrop=bool(raw.get("backdrop", True)),
        path=bool(raw.get("path", False)),
    )


def _shell(alpha, samples):
    """Clip lattice triangles at alpha=0.5. The two caps share their exact rim."""
    h, w = alpha.shape
    ratio = min(1, samples / max(h, w))
    nx, ny = max(2, round(w * ratio)), max(2, round(h * ratio))
    field = np.pad(cv2.resize(alpha, (nx, ny), interpolation=cv2.INTER_AREA), 1)
    if field.max() < 128:
        field = np.pad(cv2.resize(alpha, (nx, ny), interpolation=cv2.INTER_NEAREST), 1)
    inside = field >= 128
    if not np.any(inside):
        return None
    stride = nx + 2
    y, x = np.nonzero(
        inside[:-1, :-1] | inside[:-1, 1:] | inside[1:, :-1] | inside[1:, 1:]
    )
    a = (y * stride + x).astype(np.int32)
    b, d, e = a + 1, a + stride, a + stride + 1
    # Counterclockwise after converting image Y down to world Y up.
    tri = np.column_stack((a, d, e, a, e, b)).reshape(-1, 3)
    flags = inside.ravel()[tri]
    counts = flags.sum(axis=1)
    grid = np.flatnonzero(inside)
    n = len(grid)
    lookup = np.full(field.size, -1, np.int32)
    lookup[grid] = np.arange(n)
    faces = [lookup[tri[counts == 3]]]
    # Stable, unique ID for every crossing on a horizontal, vertical or diagonal edge.
    seam = np.full(field.size * 3, -1, np.int32)
    edge_coords = []
    for k in (1, 2):
        active = counts == k
        if not active.any():
            continue
        idx = np.argmax(flags[active] == (k == 1), axis=1)
        p, q, r = np.take_along_axis(
            tri[active], (idx[:, None] + np.arange(3)) % 3, axis=1
        ).T
        u, v = np.r_[p, p], np.r_[q, r]
        size = np.abs(u - v)
        key = np.minimum(u, v) * 3 + (size > 1).astype(int) + (size > stride)
        edge_coords.append((u, v, key))
        seam[key] = 0
    border = np.flatnonzero(seam == 0)
    seam[border] = np.arange(len(border)) + 2 * n
    xy = np.zeros((2 * n + len(border), 2), np.float32)
    xy[:n] = np.column_stack((grid % stride, grid // stride))
    xy[n : 2 * n] = xy[:n]
    raw = field.ravel().astype(np.float32)
    for k in (1, 2):
        active = counts == k
        if not active.any():
            continue
        u, v, key = edge_coords.pop(0)
        f = (127.5 - raw[u]) / (raw[v] - raw[u])
        xy[seam[key], 0] = u % stride + (v % stride - u % stride) * f
        xy[seam[key], 1] = u // stride + (v // stride - u // stride) * f
        first, last = np.split(seam[key], 2)
        if k == 1:
            faces.append(np.column_stack((lookup[u[: len(first)]], first, last)))
        else:
            q, r = np.split(lookup[v], 2)
            faces.extend(
                (np.column_stack((first, q, r)), np.column_stack((first, r, last)))
            )
    top = np.vstack(faces)
    bottom = np.where(top < n, top + n, top)[:, ::-1]
    # Round toward the medial axis. A short diffusion softens ridges between limbs.
    dist = cv2.distanceTransform(inside.astype(np.uint8), cv2.DIST_L2, 5)
    radius = max(1.5, max(nx, ny) * 0.079)
    t = np.clip((dist - 0.5) / radius, 0, 1)
    profile = np.sqrt(t * (2 - t)) * radius
    for _ in range(3):
        profile = cv2.GaussianBlur(profile, (5, 5), 1.1) * inside
    z = np.zeros(len(xy), np.float32)
    z[:n] = np.maximum(profile.ravel()[grid], 0.33) / ratio
    z[n : 2 * n] = -z[:n]
    uv = (xy - 0.5) / np.float32([nx, ny])
    uv[:, 1] = 1 - uv[:, 1]
    xyz = np.column_stack(((uv - 0.5) * np.float32([w, h]), z))
    return np.column_stack((xyz, uv)).astype("<f4"), np.vstack((top, bottom)).astype(
        "<u4"
    )


def pose(folder, index, samples=148, texture_size=1280):
    """Return a mesh in local source pixels, its source origin and a padded RGB texture."""
    mask = c._read(folder / "masks" / f"{index}.png", 0)
    # Keep the softer parts of an outline (fast hands and translucent fabric),
    # then remove specks large enough to become detached floating geometry.
    silhouette = np.uint8(mask >= 78)
    if not np.any(silhouette):
        return None
    size = max(1, round(max(mask.shape) / 600))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * size + 1, 2 * size + 1))
    closed = cv2.morphologyEx(silhouette, cv2.MORPH_CLOSE, kernel)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(closed)
    areas = stats[:, cv2.CC_STAT_AREA]
    areas[0] = 0
    keep = (areas >= max(1, areas.max() * 0.003))[labels]
    mask = np.where(keep, np.maximum(mask, 170), 0).astype(np.uint8)
    x, y, w, h = cv2.boundingRect(mask)
    if not w * h:
        return None
    alpha = mask[y : y + h, x : x + w]
    shell = _shell(alpha, samples)
    if shell is None:
        return None
    image = c._read(folder / "frames" / f"{index}.jpg", 1)[y : y + h, x : x + w]
    ratio = min(1, texture_size / max(w, h))
    if ratio < 1:
        shape = (max(1, round(w * ratio)), max(1, round(h * ratio)))
        image = cv2.resize(image, shape, interpolation=cv2.INTER_AREA)
        alpha = cv2.resize(alpha, shape, interpolation=cv2.INTER_AREA)
    # Extend foreground colors past the rim for linear texture filtering.
    if np.any(alpha < 128):
        outside = np.uint8(alpha < 128)
        dist, label = cv2.distanceTransformWithLabels(
            outside, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        valid = outside == 0
        colors = np.zeros((int(label.max()) + 1, 3), np.uint8)
        colors[label[valid]] = image[valid]
        image = colors[label]
        image[dist > max(8, max(alpha.shape) * 0.035)] = 0
    ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 96])
    if not ok:
        raise RuntimeError("Could not texture a pose.")
    return (*shell, (x + w / 2, y + h / 2), jpg.tobytes())


def packet(item):
    if item is None:
        return b""
    vertices, faces, center, jpg = item
    return b"".join(
        (
            struct.pack("<IIff", len(vertices), len(faces), *center),
            vertices.tobytes(),
            faces.tobytes(),
            jpg,
        )
    )


def backdrop(folder, index, remove):
    """Keep the shot playing. Approximate the area occluded by the moving mesh."""
    file = folder / "frames" / f"{index}.jpg"
    if not remove:
        return file.read_bytes()
    alpha = c._read(folder / "masks" / f"{index}.png", 0)
    if not np.any(alpha):
        return file.read_bytes()
    stage = c._read(file, 1)
    h, w = alpha.shape
    matte = cv2.dilate(np.uint8(alpha > 30), np.ones((9, 9), np.uint8))
    scale = min(1, 384 / max(h, w))
    shape = max(1, round(w * scale)), max(1, round(h * scale))
    # Borrow unobstructed pixels near this instant before filling the unseen center.
    holes = matte.copy()
    for gap in (-6, 6, -18, 18, -45, 45):
        i = index + gap
        ref = folder / "masks" / f"{i}.png"
        if not ref.is_file() or not np.any(holes):
            continue
        present = cv2.dilate(c._read(ref, 0), np.ones((7, 7), np.uint8))
        take = (holes > 0) & (present < 10)
        if np.any(take):
            other = c._read(folder / "frames" / f"{i}.jpg", 1)
            stage[take] = other[take]
            holes[take] = 0
    if np.any(holes):
        small = cv2.resize(stage, shape, interpolation=cv2.INTER_AREA)
        m = cv2.dilate(
            cv2.resize(holes * 255, shape, interpolation=cv2.INTER_AREA),
            np.ones((3, 3), np.uint8),
        )
        filled = cv2.inpaint(small, m, 3, cv2.INPAINT_TELEA)
        cv2.copyTo(cv2.resize(filled, (w, h)), holes, stage)
    return cv2.imencode(".jpg", stage, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


def _matrix(m):
    # Similarity transform in the image plane, plus registration when enabled.
    return np.round(m[:2].ravel(), 7).tolist()


def describe(mix, raw, view, tracked):
    """Each exposure owns a clock. A delayed pose returns to its original world Z."""
    w, h, n, fps = mix.w, mix.h, mix.n, mix.fps
    spec = dict(
        width=w,
        height=h,
        count=n,
        fps=fps,
        camera=camera(view),
        background=raw[0]["id"],
        clean=bool(tracked),
        tracks=[],
    )
    subjects = list(zip(raw[1:], mix.objects))
    if tracked:
        subjects.insert(0, (raw[0], None))
    for number, (entry, obj) in enumerate(subjects):
        timeline = obj.track if obj else mix.base
        alpha = obj.alpha if obj else 1
        speed = obj.speed if obj else 1
        offset = obj.start if obj else 0
        count = timeline.count if entry.get("trails", True) else 0
        transform = obj.pose if obj else np.eye(3)
        setting = dict(
            stabilize=timeline.stabilize,
            blend=timeline.blend,
            shape=timeline.shape,
            blur=timeline.blur,
        )
        track = dict(
            name=f"Subject {number+1:02d}",
            id=entry["id"],
            length=timeline.n,
            visible=bool(entry.get("visible", True)),
            pose=_matrix(transform),
            z=_float(entry, "z", 0, -2, 2),
            settings=setting,
            anchor=[entry.get("x", 0.5), entry.get("y", 0.5)],
            exposures=[],
        )
        spec["tracks"].append(track)
        for k in range(count + 1):
            strength, lut = timeline.layers[k - 1] if k else (1, None)
            palette = None if lut is None else lut[[0, 158, 255], 0, ::-1].tolist()
            track["exposures"].append(
                dict(
                    lag=k * timeline.spacing,
                    opacity=alpha * strength,
                    palette=palette,
                    mix=timeline.mix,
                    frames=[],
                )
            )
        for i in range(n):
            seconds = i / fps
            j = obj.index(seconds) if obj else i
            indices = {}
            if j is not None:
                rate = speed * timeline.fps
                actual = math.floor((seconds - offset) * rate + 1e-6)
                # Hold freezes all coordinates. A loop starts a new lap in time.
                lap = actual - j if obj and obj.repeat == "loop" else 0

                def sample(src, registration=None):
                    # Continuous playback clock even for a slowed-down source frame.
                    moment = offset + (lap + src) / rate
                    if not (obj and obj.repeat == "hold" and actual >= timeline.n - 1):
                        moment += max(0, seconds - offset - actual / rate)
                    z = (moment * fps / max(1, n - 1) - 0.5) * max(w, h)
                    return [
                        src,
                        round(z, 5),
                        (
                            None
                            if registration is None
                            else _matrix(transform @ registration)
                        ),
                    ]

                indices[0] = sample(j)
                if count:
                    for previous, register, _, _ in timeline.echoes(j):
                        indices[j - previous] = sample(previous, register)
            for exposure in track["exposures"]:
                exposure["frames"].append(indices.get(exposure["lag"]))
    return spec


def prepare(store, data, style, active=None, generation="active"):
    """Resolve both editor modes without changing the user's active selection."""
    if "layers" in data:
        raw = data["layers"]
        source = store
    else:
        if not active or not (active / "masks").is_dir():
            raise ValueError("Track an object before opening the 3D view.")
        raw = [dict(id=active.name, settings=data["settings"])]
        source = SimpleNamespace(
            root=active.parent,
            takes={active.name: dict(id=active.name, role="base", tracked=True)},
        )
    if (
        not isinstance(raw, list)
        or not 1 <= len(raw) <= 13
        or not all(isinstance(p, dict) for p in raw)
    ):
        raise ValueError("Choose a background and up to twelve subjects.")
    mix = Mix(source, [dict(p, visible=True) for p in raw], style)
    spec = describe(
        mix, raw, data.get("camera", {}), source.takes[raw[0]["id"]]["tracked"]
    )
    if "layers" not in data:
        spec["background"] = spec["tracks"][0]["id"] = generation
    return spec, mix
