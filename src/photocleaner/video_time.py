"""Estimate active video processing time from verified batches in the same approved run."""
from collections import defaultdict
from itertools import combinations
import math

import numpy as np


def workload(clips):
    # Fixed work per item, plus separate byte costs for encoding and transferring an existing render.
    counts = [0, 0., 0.]
    for clip in clips:
        counts[0] += 1
        ready = clip.get("prepared")
        size = ready[3] if ready else clip["source_bytes"]
        counts[2 if ready or clip.get("preset") == "asis" else 1] += size / 1e9
    return counts


def fit_seconds(samples, remaining):
    """Suppress extrapolations until several batches cover the outstanding mix."""
    if len(samples) < 6:
        return None
    work = np.array([x for x, _ in samples])
    seconds = np.array([y for _, y in samples])
    target = np.array(remaining)
    columns = np.flatnonzero(work.sum(axis=0) > 0)
    if np.any((target > 0) & (work.sum(axis=0) == 0)) or target[0] == 0:
        return None
    # Largest-first scheduling can make the first few videos hundreds of times larger than
    # the rest. Require samples with comparable per-clip load before showing a time.
    means = work[:, 1:].sum(axis=1) / work[:, 0]
    mean_left = target[1:].sum() / target[0]
    if mean_left < min(means) / 2 or mean_left > max(means) * 2:
        return None
    # Non-negative least squares with only three possible costs. Fit relative error so a
    # single exceptionally long batch cannot dominate the estimate.
    design = work / seconds[:, None]
    scaled = design[:, columns]
    if np.linalg.matrix_rank(scaled) < len(columns):
        return None
    best_error, prediction = math.inf, None
    for n in range(1, len(columns) + 1):
        for cols in combinations(columns, n):
            matrix = design[:, list(cols)]
            rates = np.linalg.lstsq(matrix, np.ones(len(samples)), rcond=None)[0]
            if min(rates) < 0:
                continue
            errors = matrix @ rates - 1
            error = float(np.mean(errors ** 2))
            if error < best_error:
                best_error, prediction = error, target[list(cols)] @ rates
    if prediction is None or best_error > .25 ** 2:
        return None
    return max(1, round(float(prediction)))


def status(conn, run_id, clips):
    # Batch timings and delivery claims survive reconnection and engine restart.
    outstanding = set(clips)
    by_batch = defaultdict(list)
    duration = {}
    for key, batch, seconds in conn.execute(
        "SELECT a.asset_key,b.id,b.video_seconds FROM run_attempt a JOIN batch b ON b.id=a.batch_id "
        "WHERE a.run_id=? AND a.kind='shrink'", (run_id,)
    ):
        outstanding.discard(key)
        if key in clips and seconds and seconds > 0:
            by_batch[batch].append(clips[key])
            duration[batch] = seconds
    remaining = [clips[k] for k in outstanding]
    pending = workload(remaining)
    result = {"remaining_clips": len(remaining), "remaining_source_bytes": sum(c["source_bytes"] for c in remaining)}
    seconds = fit_seconds([(workload(items), duration[b]) for b, items in by_batch.items()], pending)
    if seconds is not None:
        result["seconds"] = seconds
    return result
