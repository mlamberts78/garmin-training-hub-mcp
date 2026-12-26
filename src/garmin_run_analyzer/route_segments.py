from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterator
from itertools import pairwise
from math import asin, atan2, cos, degrees, floor, radians, sin, sqrt
from typing import Any

from .routes import Route, longitude_delta
from .util import iso_timestamp

type Point = tuple[float, float, float]
type Phase = tuple[float, float, int]

MIN_MOVEMENT_M = 5
MIN_SPEED_MPS = 0.35


def displacement(start: Point, end: Point) -> tuple[float, float]:
    lat, next_lat = radians(start[0]), radians(end[0])
    delta = radians(longitude_delta(end[1], start[1]))
    a = sin((next_lat - lat) / 2) ** 2 + cos(lat) * cos(next_lat) * sin(delta / 2) ** 2
    distance = 12_742_000 * asin(min(1, sqrt(a)))
    bearing = degrees(
        atan2(
            sin(delta) * cos(next_lat),
            cos(lat) * sin(next_lat) - sin(lat) * cos(next_lat) * cos(delta),
        )
    )
    return distance, bearing % 360


def interpolate(start: Point, end: Point, fraction: float) -> Point:
    if fraction >= 1:
        return end
    return (
        start[0] + (end[0] - start[0]) * fraction,
        (start[1] + longitude_delta(end[1], start[1]) * fraction + 180) % 360 - 180,
        start[2] + (end[2] - start[2]) * fraction,
    )


def workout_phases(analysis: dict[str, Any], started: float) -> list[Phase]:
    phases = []
    for lap in analysis.get("matched_laps", []):
        if (duration := lap.get("elapsed_s")) and duration > 0:
            first = started + lap["offset_s"]
            phases.append((first, first + duration, lap["step"]))
    phases.sort()
    # Conflicting lap times cannot establish phase boundaries.
    return phases if all(a[1] <= b[0] for a, b in pairwise(phases)) else []


def geometry(
    route: Route, target_m: int | None, phases: list[Phase]
) -> Iterator[tuple[Point, Point, float, int | None]]:
    boundaries = sorted({time for begin, end, _ in phases for time in (begin, end)})
    phase_starts = [phase[0] for phase in phases]
    for track in route:
        anchor: Point = track[0]
        start = anchor
        end = anchor
        distance = 0.0
        for point in track[1:]:
            metres, _ = displacement(anchor, point)
            seconds = point[2] - anchor[2]
            if seconds <= 0 or metres < MIN_MOVEMENT_M:
                # Advance time through a stationary stretch without counting jitter as movement.
                if seconds > 15:
                    if distance >= MIN_MOVEMENT_M:
                        yield start, end, distance, phase_at(phase_starts, phases, start[2])
                    distance, anchor = 0, point
                continue
            if metres / seconds < MIN_SPEED_MPS:
                if distance >= MIN_MOVEMENT_M:
                    yield start, end, distance, phase_at(phase_starts, phases, start[2])
                distance, anchor = 0, point
                continue
            cuts = boundaries[
                bisect_right(boundaries, anchor[2]) : bisect_right(boundaries, point[2])
            ]
            fractions = [(cut - anchor[2]) / seconds for cut in cuts]
            for first, last in pairwise([0.0, *fractions, 1.0]):
                left = interpolate(anchor, point, first)
                length = (last - first) * metres
                while length > 1e-6:
                    if not distance:
                        start = left
                    take = min(length, target_m - distance) if target_m else length
                    first += take / metres
                    end = interpolate(anchor, point, first)
                    distance += take
                    length -= take
                    if target_m and distance >= target_m - 1e-6:
                        yield start, end, distance, phase_at(phase_starts, phases, start[2])
                        distance = 0
                    left = end
                if cuts and last in fractions:
                    if distance >= MIN_MOVEMENT_M:
                        yield start, end, distance, phase_at(phase_starts, phases, start[2])
                    distance = 0
            anchor = point
        if distance >= MIN_MOVEMENT_M:
            yield start, end, distance, phase_at(phase_starts, phases, start[2])


def phase_at(starts: list[float], phases: list[Phase], when: float) -> int | None:
    index = bisect_right(starts, when + 1e-6) - 1
    if index >= 0 and when < phases[index][1] - 1e-6:
        return phases[index][2]
    return None


def segment_rows(
    route: Route,
    started: float,
    payload: dict[str, Any],
    analysis: dict[str, Any],
    target_m: int | None,
    phases: list[Phase],
) -> Iterator[dict[str, Any]]:
    series = payload.get("time_series") or {}
    interval = series.get("bin_s") or 60
    bins = {row["offset_s"]: row for row in series.get("bins", [])}
    heights = analysis.get("elevation") or {
        str(offset): row["values"]["elevation_m"]
        for offset, row in bins.items()
        if "elevation_m" in row["values"]
    }
    height_interval = analysis.get("elevation_bin_s") or interval
    for start, end, metres, step in geometry(route, target_m, phases):
        seconds = end[2] - start[2]
        chord, direction = displacement(start, end)
        straightness = chord / metres
        reliable = chord >= MIN_MOVEMENT_M and straightness >= 0.7
        row: dict[str, Any] = {
            "start": [iso_timestamp(start[2]), round(start[0], 6), round(start[1], 6)],
            "end": [iso_timestamp(end[2]), round(end[0], 6), round(end[1], 6)],
            "distance_m": round(metres, 1),
            "bearing_deg": round(direction, 1) % 360 if reliable else None,
            "straightness": round(min(1, straightness), 2),
            "speed_mps": round(metres / seconds, 2),
            "pace_s_per_km": round(1000 * seconds / metres, 1),
        }
        if step is not None:
            row["workout_step_index"] = step
        left, right = start[2] - started, end[2] - started
        for key in ("heart_rate_bpm", "power_w"):
            total = weight = 0.0
            for offset in range(floor(left / interval) * interval, int(right) + 1, interval):
                bucket = bins.get(offset)
                if bucket and key in bucket["values"]:
                    overlap = max(0, min(right, offset + interval) - max(left, offset))
                    covered = overlap * min(1, bucket.get("covered_s", {}).get(key, 0) / interval)
                    weight += covered
                    total += bucket["values"][key] * covered
            if weight:
                row[key] = round(total / weight, 1)
                row[key + "_coverage"] = round(weight / seconds, 2)
        h1 = floor(left / height_interval) * height_interval
        h2 = floor((right - 1e-6) / height_interval) * height_interval
        if h1 != h2 and str(h1) in heights and str(h2) in heights:
            row["elevation_change_m"] = round(heights[str(h2)] - heights[str(h1)], 1)
        yield row
