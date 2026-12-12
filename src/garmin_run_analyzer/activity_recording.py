from __future__ import annotations

from bisect import bisect_left
from itertools import pairwise
from math import ceil
from typing import Any

from .fit import FitRun
from .normalize import rounded

MAX_RECORDING_GAP = 10


def recorded_kilometre_laps(
    laps: list[dict[str, Any]], total: float | None
) -> list[dict[str, Any]]:
    """Reuse complete kilometre laps from older reports, including the final remainder."""
    if not laps or not total or total < 1000 or laps[0]["offset_s"] > MAX_RECORDING_GAP:
        return []
    metres = 0.0
    for index, lap in enumerate(laps, 1):
        length = lap["metrics"].get("distance_m", 0)
        if not 0 < length <= 1005:
            return []
        metres += length
        if index < len(laps) and (abs(length - 1000) > 5 or abs(metres - index * 1000) > 10):
            return []
    return [lap["metrics"] for lap in laps] if abs(metres - total) <= 10 else []


def activity_distance(fit: FitRun, interval: int, *, running: bool) -> dict[str, Any]:
    """Keep recorded cumulative distance and conservative kilometre splits for the website."""
    finish = fit.start + fit.summary["elapsed_s"]
    samples = sorted({t: metres for t, metres in fit.distances if fit.start <= t <= finish}.items())
    total = fit.summary.get("distance_m", 0)
    if len(samples) < 3 or not total:
        return {}
    (first, origin), (last, final) = samples[0], samples[-1]
    if (
        first - fit.start > MAX_RECORDING_GAP
        or finish - last > MAX_RECORDING_GAP
        or origin > 25
        or not 0.97 * total <= final <= 1.03 * total
        or any(right[1] < left[1] for left, right in pairwise(samples))
    ):
        return {}
    offsets: dict[str, float] = {}
    for when, metres in samples:
        offsets.setdefault(str(int((when - fit.start) // interval * interval)), metres)
    # A missing fixed bin stays a gap. Each x coordinate comes from a device sample.
    result: dict[str, Any] = {"bin_s": interval, "points": offsets, "total_m": final}
    if (
        not running
        or fit.summary["elapsed_s"] - fit.summary["timer_s"] > 2
        or any(right[0] - left[0] > MAX_RECORDING_GAP for left, right in pairwise(samples))
    ):
        return result
    result["splits"] = kilometre_splits(fit, samples)
    return result


def kilometre_splits(fit: FitRun, samples: list[tuple[float, float]]) -> list[dict[str, float]]:
    """Interpolate boundary times only between adjacent measured distances."""
    origin, total = samples[0][1], samples[-1][1]
    if total < 1000:
        return []
    metres = [value for _, value in samples]
    offsets = {t: metrics for t, metrics in fit.records}
    heights = dict(fit.elevations)
    boundaries = [*range(1000, ceil(total), 1000), total]
    if len(boundaries) > 250:
        return []
    previous_m = origin
    left = samples[0][0]
    start_height = heights.get(left)
    rows = []
    start_index = 0
    for target in boundaries:
        index = bisect_left(metres, target)
        t1, m1 = samples[index - 1]
        t2, m2 = samples[index]
        fraction = (target - m1) / (m2 - m1)
        right = t1 + (t2 - t1) * fraction
        if right <= left or target <= previous_m:
            return []
        seconds = right - left
        row = {
            "offset_s": rounded(left - fit.start),
            "distance_m": rounded(target - previous_m),
            "elapsed_s": rounded(seconds),
            "speed_mps": rounded((target - previous_m) / seconds),
        }
        heart_sum = heart_seconds = 0.0
        for sample_index in range(start_index, index):
            begin, end = samples[sample_index][0], samples[sample_index + 1][0]
            heart = offsets.get(begin, {}).get("heart_rate_bpm")
            if heart is not None and offsets.get(end, {}).get("heart_rate_bpm") is not None:
                overlap = max(0.0, min(right, end) - max(left, begin))
                heart_sum += heart * overlap
                heart_seconds += overlap
        if heart_seconds >= seconds * 0.8:
            row["heart_rate_bpm"] = rounded(heart_sum / heart_seconds)
        end_height = (
            heights[t1] + (heights[t2] - heights[t1]) * fraction
            if t1 in heights and t2 in heights
            else None
        )
        if start_height is not None and end_height is not None:
            row["elevation_m"] = rounded(end_height - start_height)
        rows.append(row)
        left, previous_m, start_height = right, target, end_height
        start_index = index - 1
    return rows
