"""Cut out one specified object with manual keyframes or local SAM 2.1 clicks."""

from functools import lru_cache
import json
import os
import numpy as np
import cv2

from .resources import ensure_room


def keys_for(data, n):
    method = data.get("method", "click")
    if method not in ("outline", "click"):
        raise ValueError("Choose Click or Outline.")
    keys = {}
    for key in data.get("keys", [data]):
        idx = int(key["i"])
        if idx < 0 or idx >= n:
            raise ValueError("Select an available frame.")
        p = key["points"]
        if len(p) > 1024 or len(p) < (3 if method == "outline" else 1):
            raise ValueError(
                "Place three or more vertices."
                if method == "outline"
                else "Click your subject."
            )
        xy = np.array([[float(pt["x"]), float(pt["y"])] for pt in p], np.float32)
        if not (np.isfinite(xy).all() and np.min(xy) >= 0 and np.max(xy) <= 1):
            raise ValueError("Click inside the video.")
        if method == "outline":
            if abs(cv2.contourArea(xy)) < 1e-6:
                raise ValueError("Draw a wider outline.")
            keys[idx] = xy
        else:
            labels = [int(pt.get("label", 1)) for pt in p]
            if not set(labels) <= {0, 1} or 1 not in labels:
                raise ValueError("Include at least one positive point.")
            keys[idx] = (xy, labels)
    if not keys:
        raise ValueError("Choose an object first.")
    return method, dict(sorted(keys.items()))


def _sample(shape, n):
    closed = np.vstack((shape, shape[0]))
    dist = np.r_[0, np.cumsum(np.linalg.norm(np.diff(closed, axis=0), axis=1))]
    positions = np.arange(n) * dist[-1] / n
    return np.column_stack([np.interp(positions, dist, closed[:, j]) for j in range(2)])


def outline(keys, i, w, h):
    left = max((j for j in keys if j <= i), default=min(keys))
    right = min((j for j in keys if j >= i), default=max(keys))
    a = keys[left] * [w - 1, h - 1]
    if left != right:
        b = keys[right] * [w - 1, h - 1]
        if (
            cv2.contourArea(a.astype("f"), oriented=True)
            * cv2.contourArea(b.astype("f"), oriented=True)
            < 0
        ):
            b = np.vstack((b[0], b[:0:-1]))
        if len(a) != len(b):
            n = max(192, len(a), len(b))
            a, b = _sample(a, n), _sample(b, n)
        # Match the starting corner even when the artist starts at a different vertex.
        delta = (a - a.mean(0)) - (b - b.mean(0))
        if np.linalg.norm(delta) > 1e-4:
            cost = [
                np.mean(((a - a.mean(0)) - np.roll(b - b.mean(0), k, axis=0)) ** 2)
                for k in range(len(a))
            ]
            b = np.roll(b, int(np.argmin(cost)), axis=0)
        a = a + (b - a) * ((i - left) / (right - left))
    image = np.zeros((h, w), np.uint8)
    cv2.fillPoly(
        image, [np.rint(a * 16).astype(np.int32)], 255, lineType=cv2.LINE_AA, shift=4
    )
    return image


@lru_cache(maxsize=1)
def engine(device):
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    from .weights import MODEL, FILES

    if not all((MODEL / f).is_file() for f in FILES):
        raise RuntimeError(
            "Run setup.command once for Click mode. Outline works offline without a model."
        )
    import torch
    from transformers import Sam2VideoModel, Sam2VideoProcessor

    torch.set_num_threads(2)
    if device == "auto":
        device = "mps" if torch.backends.mps.is_available() else "cpu"
    processor = Sam2VideoProcessor.from_pretrained(MODEL, local_files_only=True)
    model = (
        Sam2VideoModel.from_pretrained(
            MODEL, local_files_only=True, attn_implementation="sdpa"
        )
        .eval()
        .to(device)
    )
    return torch, device, processor, model


def _track(job, keys, w, h, n, once, report, device):
    torch, device, processor, model = engine(device)
    with torch.inference_mode():
        session = processor.init_video_session(
            inference_device=device,
            video_storage_device="cpu",
            inference_state_device="cpu",
            processing_device="cpu",
        )
        # Keep indices for reverse propagation. Decode only one image tensor at a time.
        session.processed_frames = dict.fromkeys(range(n))
        anchors = sorted(keys)
        order = [(i, False) for i in anchors]
        if not once:
            order.extend((i, False) for i in range(anchors[0] + 1, n) if i not in keys)
            order.extend((i, True) for i in range(anchors[0] - 1, -1, -1))
        for ix, (i, reverse) in enumerate(order):
            if ix % 12 == 0:
                if device == "mps":
                    torch.mps.empty_cache()
                info = ensure_room()
                if info["level"] > 1:
                    import time

                    time.sleep(0.3)
            report(f"Tracking frame {i+1} of {n}", ix / len(order))
            frame = cv2.imread(str(job / "frames" / f"{i}.jpg"))
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            values = processor(images=rgb, return_tensors="pt").pixel_values[0]
            if i in keys:
                xy, labels = keys[i]
                processor.add_inputs_to_inference_session(
                    inference_session=session,
                    frame_idx=i,
                    obj_ids=1,
                    input_points=[[(xy * [w - 1, h - 1]).tolist()]],
                    input_labels=[[labels]],
                    original_size=(h, w),
                )
            output = model(
                inference_session=session, frame_idx=i, frame=values, reverse=reverse
            )
            session.processed_frames[i] = None
            # Limit memory to the temporal neighborhood SAM 2 actually attends to.
            # User-supplied conditioning frames remain available for both directions.
            cache = session.output_dict_per_obj[0]["non_cond_frame_outputs"]
            for old in list(cache):
                if abs(i - old) > 24:
                    del cache[old]
            logits = output.pred_masks[0, 0].float().cpu().numpy()
            resized = cv2.resize(logits, (w, h), interpolation=cv2.INTER_LINEAR)
            # A narrow transition avoids a hard staircase without fogging the original frame.
            yield i, np.clip(127.5 + resized * 88, 0, 255).astype(np.uint8)
        del session
        if device == "mps":
            torch.mps.empty_cache()


def masks(job, data, report, once=False):
    meta = json.loads((job / "clip.json").read_text())
    w, h, n = [meta[k] for k in ("width", "height", "count")]
    method, keys = keys_for(data, n)
    if method == "outline":
        for i in (keys if once else range(n)):
            report(f"Interpolating outline {i+1} of {n}", i / n)
            yield i, outline(keys, i, w, h)
        return
    report("Loading the local tracker", 0)
    device = os.environ.get("TIME_TRAILS_DEVICE", "auto")
    try:
        yield from _track(job, keys, w, h, n, once, report, device)
    except (RuntimeError, NotImplementedError) as exc:
        if device == "cpu" or not any(
            s in str(exc).lower() for s in ("mps", "metal", "bfloat16")
        ):
            raise
        report("Using the CPU for this clip", 0)
        engine.cache_clear()
        yield from _track(job, keys, w, h, n, once, report, "cpu")
