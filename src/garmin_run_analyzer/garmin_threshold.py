from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from .config import AppError
from .health_data import timestamp
from .normalize import number, rounded
from .util import compact

if TYPE_CHECKING:
    from .store import Store
    from .workout_service import WorkoutManager

THRESHOLD_META = "running_threshold"
THRESHOLD_SYNC_SECONDS = 86400
THRESHOLD_HISTORY_VERSION = 2
LIMITS = {
    "threshold_hr": (60, 255),
    "threshold_speed": (1.1, 8.5),
    "threshold_power": (1, 2000),
    "threshold_power_per_kg": (0.1, 25),
}


def measurement_day(value: object) -> date | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None
    return day if day.isoformat() == value else None


def threshold_value(metric: str, raw: object) -> float | None:
    if metric == "threshold_speed" and (scaled := number(raw, 0.11, 0.85)) is not None:
        # Connect may report threshold speed in cm/ms instead of m/s.
        raw = scaled * 10
    value = number(raw, *LIMITS[metric])
    return rounded(value) if value is not None else None


def dated_reference(
    points: dict[str, Any], metric: str, day: date, previous: date | None = None
) -> tuple[float, date] | None:
    """Prefer a direct activity observation on ties and exclude later days."""
    for key in sorted(points, reverse=True):
        observed = measurement_day(key)
        if observed is None or observed > day:
            continue
        if previous and observed <= previous:
            break
        if value := number(points[key].get(metric), *LIMITS[metric]):
            return value, observed
    return None


def change_day(row: dict[str, Any]) -> date | None:
    # Daily Connect history reports change dates, distinct from the latest snapshot's date.
    for key in ("from", "updatedDate", "calendarDate"):
        value = row.get(key)
        if (day := measurement_day(value)) is not None:
            return day
        if isinstance(value, str) and value[10:11] in {"T", " "}:
            try:
                return datetime.fromisoformat(value).date()
            except ValueError:
                continue
    return None


def threshold_history(raw: object, start: date, end: date) -> dict[str, dict[str, float]]:
    if not isinstance(raw, dict):
        raise AppError("garmin_threshold_invalid_response")
    history: dict[str, dict[str, float]] = {}
    for field, metric in (
        ("heart_rate", "threshold_hr"),
        ("speed", "threshold_speed"),
        ("power", "threshold_power"),
    ):
        rows = raw.get(field)
        if not isinstance(rows, list) or len(rows) > 400:
            raise AppError("garmin_threshold_invalid_response")
        for item in rows:
            if item is None:
                continue
            if not isinstance(item, dict):
                raise AppError("garmin_threshold_invalid_response")
            if str(item.get("series") or "running").lower() != "running":
                continue
            day = change_day(item)
            value = threshold_value(metric, item.get("value"))
            if day is not None and start <= day <= end and value is not None:
                history.setdefault(day.isoformat(), {})[metric] = value
    return history


def latest_threshold(raw: object, zone: ZoneInfo, today: date) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise AppError("garmin_threshold_invalid_response")
    points: dict[str, dict[str, Any]] = {}
    speed = raw.get("speed_and_heart_rate")
    # The SDK merges separate HR and speed rows, keeping the speed date only.
    if (
        isinstance(speed, dict)
        and (day := measurement_day(speed.get("calendarDate")))
        and day <= today
        and (value := threshold_value("threshold_speed", speed.get("speed")))
    ):
        points[day.isoformat()] = {"threshold_speed": value}
    power = raw.get("power")
    if isinstance(power, dict) and str(power.get("sport") or "running").lower() == "running":
        power_at = timestamp(power.get("ftpCreateTime"))
        day = (
            power_at.astimezone(zone).date()
            if power_at
            else measurement_day(power.get("ftpCreateTime"))
        )
        if day is not None and day <= today:
            values = points.setdefault(day.isoformat(), {})
            if value := threshold_value("threshold_power", power.get("functionalThresholdPower")):
                values["threshold_power"] = value
            if ratio := threshold_value("threshold_power_per_kg", power.get("powerToWeight")):
                values["threshold_power_per_kg"] = ratio
                weight_at = timestamp(power.get("weightCreateTime"))
                if weight_at and weight_at.astimezone(zone).date() <= today:
                    values["weight_date"] = weight_at.astimezone(zone).date().isoformat()
    return points


def saved_garmin_threshold(store: Store) -> dict[str, Any]:
    return json.loads(store.meta(f"workouts_{THRESHOLD_META}") or "{}")


def refresh_garmin_threshold(service: WorkoutManager) -> None:
    """Keep dated estimates when Garmin is empty, temporarily unavailable, or changes shape."""
    with service.exclusive():
        now = service.now()
        attempt = f"{THRESHOLD_META}_attempt_v{THRESHOLD_HISTORY_VERSION}"
        if now - float(service.meta(attempt) or 0) < THRESHOLD_SYNC_SECONDS:
            return
        service.meta(attempt, str(now))
        client = service.connect()
        retrieve = getattr(client, "get_lactate_threshold", None)
        if retrieve is None:
            return
        zone = ZoneInfo(service.cfg.timezone)
        today = service.clock().astimezone(zone).date()
        saved = json.loads(service.meta(THRESHOLD_META) or "{}")
        previous = measurement_day(saved.get("history_through"))
        first = today - timedelta(days=364)
        if (
            previous is not None
            and previous <= today
            and saved.get("history_version") == THRESHOLD_HISTORY_VERSION
        ):
            first = max(first, previous - timedelta(days=14))
        points = saved.setdefault("points", {})
        try:
            raw = service.execute(partial(retrieve, latest=False, start_date=first, end_date=today))
            for day, values in threshold_history(raw, first, today).items():
                points.setdefault(day, {}).update(values)
            saved.update(
                history_through=today.isoformat(),
                history_fetched_at=now,
                history_version=THRESHOLD_HISTORY_VERSION,
            )
            saved.pop("history_error", None)
            service.meta(THRESHOLD_META, compact(saved))
        except AppError as exc:
            saved["history_error"] = exc.code
            service.meta(THRESHOLD_META, compact(saved))
            if exc.status in {401, 403, 429}:
                raise
        # A successful history request stays saved if the separate latest request fails.
        raw = service.execute(retrieve)
        for day, values in latest_threshold(raw, zone, today).items():
            saved_values = points.setdefault(day, {})
            for key, value in values.items():
                # The dated daily series wins when both endpoints have a reading for that day.
                if key in {"threshold_power_per_kg", "weight_date"}:
                    saved_values[key] = value
                else:
                    saved_values.setdefault(key, value)
        saved["latest_fetched_at"] = now
        service.meta(THRESHOLD_META, compact(saved))
