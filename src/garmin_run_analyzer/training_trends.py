"""Period trends from the same bounded activity rows as the dashboard and training view."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time, timedelta
from typing import Any

from .health import previous_date
from .normalize import rowing_speed
from .sports import sport_key
from .web_components import RESOLUTION_LABELS, bucket_start, chart_series, sport_label

PERFORMANCE_SPORTS = {"running": "Hardlopen", "cycling": "Fietsen", "rowing": "Roeien"}


def available_sports(rows: list[sqlite3.Row]) -> list[str]:
    return ordered_sports({sport_key(row) for row in rows})


def ordered_sports(present: set[str]) -> list[str]:
    return [key for key in PERFORMANCE_SPORTS if key in present] + sorted(
        present.difference(PERFORMANCE_SPORTS), key=sport_label
    )


def week_buckets(
    rows: list[sqlite3.Row], now: datetime, start: date | None = None, resolution: str = "week"
) -> tuple[list[date], dict[date, list[sqlite3.Row]]]:
    """Group activities per calendar week, or per month or year for long periods."""
    today = now.date()
    current = bucket_start(today, resolution)
    if start:
        first = bucket_start(start, resolution)
    else:
        first = previous_date(current, 77)
    weeks = [first]
    while weeks[-1] < current:
        weeks.append(
            bucket_start(
                weeks[-1]
                + timedelta(
                    days=7 if resolution == "week" else 32 if resolution == "month" else 366
                ),
                resolution,
            )
        )
    bucket: dict[date, list[sqlite3.Row]] = {week: [] for week in weeks}
    for row in rows:
        day = datetime.fromtimestamp(row["started"], now.tzinfo).date()
        week = bucket_start(day, resolution)
        if week in bucket:
            bucket[week].append(row)
    return weeks, bucket


def week_covered(week: date, now: datetime, coverage: list[tuple[float, float]]) -> bool:
    first = datetime.combine(week, time.min, now.tzinfo).timestamp()
    through = min(week + timedelta(weeks=1), now.date())
    last = datetime.combine(through, time.min, now.tzinfo).timestamp()
    return any(a <= first < b and b >= last for a, b in coverage)


def sport_metric(sport: str, metrics: list[dict[str, Any]]) -> tuple[float | None, int]:
    """Time-weighted power or pace over recorded rowing distance."""
    weighted = elapsed = 0.0
    count = 0
    for data in metrics:
        seconds = data.get("timer_s")
        if not seconds:
            continue
        if sport == "cycling":
            value = data.get("power_w")
        else:
            value = rowing_speed(data)
        if value is not None:
            elapsed += seconds
            weighted += seconds * value
            count += 1
    if not elapsed:
        return None, 0
    return (weighted / elapsed if sport == "cycling" else 500 * elapsed / weighted), count


def sport_charts(
    rows: list[sqlite3.Row],
    now: datetime,
    start: date | None = None,
    resolution: str = "week",
    *,
    sport: str,
    coverage: list[tuple[float, float]] | None = None,
) -> str:
    """Only a single sport can have a distance series. Empty verified weeks have zero volume."""
    dashboard = coverage is not None
    resolution = "week" if resolution in {"day", "week"} else resolution
    weeks, bucket = week_buckets(rows, now, start, resolution)
    keys = available_sports(rows) if not sport else []
    stacks: list[list[float | None] | None] = []
    values: dict[str, list[float | None]] = {
        axis: [] for axis in ("time", "distance", "load", "days", "metric")
    }
    missing: dict[str, list[int]] = {axis: [] for axis in values}
    totals = {"time": ("timer_s", 3600), "load": ("activity_training_load", 1)}
    if sport:
        totals["distance"] = ("distance_m", 1000)
    has_distance = False
    for index, week in enumerate(weeks):
        group = bucket[week]
        metrics = [json.loads(row["metrics"] or "{}") for row in group]
        covered = coverage is None or week_covered(week, now, coverage)
        empty = 0.0 if dashboard and covered and not group else None

        readings: dict[str, tuple[float | None, int]] = {}
        for axis, (key, scale) in totals.items():
            measured = [item[key] for item in metrics if item.get(key) is not None]
            if axis == "distance" and measured:
                has_distance = True
            readings[axis] = (sum(measured) / scale if measured else empty, len(measured))
        days = {datetime.fromtimestamp(row["started"], now.tzinfo).date() for row in group}
        readings["days"] = (float(len(days)) if group or covered else None, len(group))
        if dashboard and sport in {"cycling", "rowing"}:
            readings["metric"] = sport_metric(sport, metrics)
        for axis, (value, count) in readings.items():
            values[axis].append(value)
            if not covered or count < len(group):
                missing[axis].append(index)
        if not sport:
            times: dict[str, list[float]] = {}
            for row, data in zip(group, metrics):
                recorded = times.setdefault(sport_key(row), [])
                if data.get("timer_s") is not None:
                    recorded.append(data["timer_s"])
            stacks.append(
                [
                    sum(times[key]) / 3600
                    if times.get(key)
                    else None
                    if key in times or not covered
                    else 0
                    for key in keys
                ]
                if group or covered
                else None
            )

    def series(axis: str, label: str, unit: str) -> str:
        split = axis == "split"
        key = "time" if split else axis
        labels = [sport_label(k) for k in keys] if split else []
        return chart_series(
            f"{label} {RESOLUTION_LABELS[resolution]}",
            unit,
            weeks,
            values[key],
            resolution=resolution,
            counts=[len(bucket[w]) for w in weeks] if start else [],
            weekly_axis=axis if dashboard else "",
            incomplete=missing[key],
            stacks=stacks if split else (),
            stack_labels=labels,
        )

    hours = series("time", "Tijd", "uur")
    load = series("load", "Garmin-belasting", "punten")
    if dashboard and any(v is not None for v in values["metric"]):
        extra = (
            series("metric", "Gemiddeld vermogen", "W")
            if sport == "cycling"
            else series("metric", "Roeitempo", "min/500 m")
        )
    else:
        extra = series("days", "Trainingsdagen", "dagen")
    if sport:
        if dashboard and not has_distance:
            values["sessions"] = [
                float(len(bucket[week])) if bucket[week] or values["days"][i] is not None else None
                for i, week in enumerate(weeks)
            ]
            missing["sessions"] = missing["days"]
            volume = series("sessions", "Activiteiten", "")
        else:
            volume = series("distance", "Afstand", "km")
        charts = volume + hours + load + extra
    else:
        charts = hours + load + extra + series("split", "Tijdverdeling", "uur")
    if not rows and not dashboard:
        return '<p class="muted">Er zijn geen activiteiten van deze sport in deze periode.</p>'
    return f'<div class="health-charts">{charts}</div>'
