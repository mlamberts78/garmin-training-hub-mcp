from __future__ import annotations

import json
from bisect import bisect_right
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .config import Config
from .garmin_threshold import dated_reference, saved_garmin_threshold
from .normalize import number, rounded
from .planner_preferences import PREFERENCES_KEY
from .sports import stored_sport
from .store import Store
from .util import compact, iso_timestamp

VO2_PROFILE_KEY = "vo2_profile"
VO2_SPORTS = {"running": "generic", "cycling": "cycling", "rowing": "rowing"}
VO2_CLASSES = ("poor", "fair", "good", "excellent", "superior")
# Garmin fēnix 8 standard ratings, based on Cooper Institute data.
# Rows are ages 20–29 through 70–79. Columns are the lower bounds from fair to superior.
VO2_LIMITS = {
    "male": (
        (41.7, 45.4, 51.1, 55.4),
        (40.5, 44.0, 48.3, 54.0),
        (38.5, 42.4, 46.4, 52.5),
        (35.6, 39.2, 43.4, 48.9),
        (32.3, 35.5, 39.5, 45.7),
        (29.4, 32.3, 36.7, 42.1),
    ),
    "female": (
        (36.1, 39.5, 43.9, 49.6),
        (34.4, 37.8, 42.4, 47.4),
        (33.0, 36.3, 39.7, 45.3),
        (30.1, 33.0, 36.7, 41.1),
        (27.5, 30.0, 33.0, 37.8),
        (25.9, 28.1, 30.9, 36.7),
    ),
}

FITNESS_UNITS = {
    "vo2_max": "mL/kg/min",
    "threshold_hr": "bpm",
    "threshold_pace": "s/km",
    "threshold_power": "W",
    "threshold_speed": "m/s",
    "threshold_power_per_kg": "W/kg",
    "ftp": "W",
    "max_hr": "bpm",
    "fitness_age": "years",
}


def pace_zone_reference(
    store: Store, started: float, zone: ZoneInfo, analysis: dict[str, Any] | None
) -> tuple[float, date, str] | None:
    """Choose a Garmin running threshold observed on or before the activity date."""
    activity_day = datetime.fromtimestamp(started, zone).date()
    analysis = analysis or {}
    for key in ("threshold_speed_mps", "listing_threshold_speed_mps"):
        if (speed := number(analysis.get(key), 0.5, 12)) is not None:
            return speed, activity_day, "garmin_activity"
    points = saved_garmin_threshold(store).get("points", {})
    found = dated_reference(points, "threshold_speed", activity_day)
    # Older activity payloads cannot improve on an available Connect observation.
    since = datetime.combine(found[1], time.min, zone).timestamp() if found else 0
    if row := store.previous_pace_threshold(started, since):
        return row["speed"], datetime.fromtimestamp(row["started"], zone).date(), "garmin_activity"
    if found:
        return *found, "garmin_connect"
    return None


def vo2_rating(
    value: float, sex: str, birth_date: date | None, observed: date
) -> dict[str, Any] | None:
    if birth_date is None or sex not in VO2_LIMITS:
        return None
    age = (
        observed.year
        - birth_date.year
        - ((observed.month, observed.day) < (birth_date.month, birth_date.day))
    )
    if not 20 <= age < 80:
        return None
    decade = age // 10
    thresholds = VO2_LIMITS[sex][decade - 2]
    return {
        "category": VO2_CLASSES[bisect_right(thresholds, value)],
        "thresholds": thresholds,
        "age_range": [decade * 10, decade * 10 + 9],
        "source": "garmin_cooper_institute_standard",
    }


def primary_fitness_sport(store: Store) -> str:
    sport = json.loads(store.meta(PREFERENCES_KEY) or "{}").get("primary_sport")
    return sport or "running"


def vo2_profile(config: Config, store: Store) -> tuple[date | None, str]:
    if saved := store.meta(VO2_PROFILE_KEY):
        profile = json.loads(saved)
        return date.fromisoformat(profile["birth_date"]), profile["sex"]
    return config.athlete.birth_date, config.athlete.vo2_reference_sex


def save_vo2_profile(store: Store, birth: str, sex: str, today: date) -> None:
    born = date.fromisoformat(birth)
    if birth != born.isoformat() or not date(1900, 1, 1) <= born <= today or sex not in VO2_LIMITS:
        raise ValueError("invalid_vo2_profile")
    store.set_meta(VO2_PROFILE_KEY, compact({"birth_date": birth, "sex": sex}))


def fitness_indicators(
    config: Config,
    store: Store,
    sport: str,
    today: date,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Use cached Garmin observations for both current and selected-period fitness."""
    zone = ZoneInfo(config.timezone)
    collected: dict[str, dict[tuple[str, int], dict[str, Any]]] = {}
    latest: dict[str, dict[str, Any]] = {}
    lower = start.isoformat() if start else ""
    upper = end.isoformat() if end else ""
    weights: dict[str, float] = {}
    available_sports: set[str] = set()

    def add(key: str, value: float, day: str, source: str, kind: str, **metadata: Any) -> None:
        in_history = lower <= day <= upper
        is_latest = key not in latest or day >= latest[key]["date"]
        if not (in_history or is_latest):
            return
        point = {
            "value": rounded(value),
            "unit": FITNESS_UNITS[key],
            "date": day,
            "sport": sport,
            "source": source,
            "kind": kind,
            **metadata,
        }
        if is_latest:
            latest[key] = point
        if in_history:
            collected.setdefault(key, {})[day, metadata.get("activity_id", 0)] = point

    for row in store.fitness_health(zone.key, today):
        data = json.loads(row["payload"])
        day = row["day"]
        values = data["values"]
        if row["dataset"] == "weight":
            if (weight := number(values.get("weight_kg"), 1, 650)) is not None:
                weights[day] = weight
        elif row["dataset"] == "vo2_max":
            available_sports.update(
                name
                for name, kind in VO2_SPORTS.items()
                if number(values.get(f"vo2_max_{kind}"), 1, 150) is not None
            )
            value = number(values.get(f"vo2_max_{VO2_SPORTS.get(sport, '')}"), 1, 150)
            if value is not None:
                add(
                    "vo2_max",
                    value,
                    day,
                    "garmin_personal_api",
                    "garmin_estimate",
                    fetched_at=iso_timestamp(row["fetched"]),
                    **({"scope": "running_or_walking"} if sport == "running" else {}),
                )
        elif sport == "running":
            value = number(values.get("fitness_age"), 1, 125)
            observed = data.get("measurement_date")
            if value is not None and observed and observed <= today.isoformat():
                add(
                    "fitness_age",
                    value,
                    observed,
                    "garmin_personal_api",
                    "garmin_estimate",
                    fetched_at=iso_timestamp(row["fetched"]),
                    scope="athlete",
                )

    cutoff = datetime.combine(today + timedelta(days=1), time.min, zone)
    for row in store.fitness_activities(cutoff.timestamp(), sport=sport):
        if stored_sport(row) != sport:
            continue
        observed = datetime.fromtimestamp(row["started"], zone)
        day = observed.date().isoformat()
        activity = {
            "activity_id": row["id"],
            "observed_at": observed.isoformat(),
            "date_basis": "activity_date",
        }
        if (bpm := number(row["threshold_hr"], 60, 255)) is not None:
            add("threshold_hr", bpm, day, "garmin_activity", "recorded_reference", **activity)
        if sport == "running":
            if (speed := number(row["threshold_speed"], 0.5, 12)) is not None:
                add(
                    "threshold_pace",
                    1000 / speed,
                    day,
                    "local",
                    "derived",
                    **activity,
                    input_source="garmin_activity",
                    input_speed_mps=speed,
                )
            watts = number(row["threshold_power"], 1, 2000)
            power_key = "threshold_power"
        elif sport == "cycling":
            watts = number(row["ftp"], 1, 1500)
            power_key = "ftp"
        else:
            continue
        if watts is None:
            continue
        relative = {}
        if day in weights:
            relative["relative_power"] = {
                "value": rounded(watts / weights[day]),
                "unit": "W/kg",
                "source": "local",
                "weight_kg": weights[day],
                "weight_date": day,
                "weight_source": "garmin_personal_api",
            }
        add(power_key, watts, day, "garmin_activity", "recorded_reference", **activity, **relative)

    current: dict[str, Any] = {}
    for key, point in latest.items():
        age_days = (today - date.fromisoformat(point["date"])).days
        current[key] = point | {"age_days": age_days}
    if "vo2_max" in current:
        vo2 = current["vo2_max"]
        birth, sex = vo2_profile(config, store)
        if sport == "rowing":
            vo2["rating_unavailable"] = "no_published_rowing_reference"
        elif not birth or sex not in VO2_LIMITS:
            vo2["rating_unavailable"] = "athlete_profile_incomplete"
        elif rating := vo2_rating(
            vo2["value"],
            sex,
            birth,
            date.fromisoformat(vo2["date"]),
        ):
            vo2["rating"] = rating
        else:
            vo2["rating_unavailable"] = "age_outside_published_reference"

    references: dict[str, Any] = {}
    snapshot = json.loads(store.meta("heart_rate_zones_snapshot") or "{}")
    checked = snapshot.get("reference_fetched", snapshot.get("fetched"))
    zones = snapshot.get("sport_references", {"RUNNING": snapshot.get("running_reference", {})})
    for key, field in (("threshold_hr", "lthr_bpm"), ("max_hr", "max_bpm")):
        value = number(zones.get(sport.upper(), {}).get(field), 60, 255)
        if value is not None and isinstance(checked, (int, float)):
            references[key] = {
                "value": value,
                "unit": FITNESS_UNITS[key],
                "date": None,
                "sport": sport,
                "source": "garmin_hr_zones",
                "kind": "configured_reference",
                "checked_at": iso_timestamp(checked),
            }
    athlete = config.athlete
    if (
        sport == "running"
        and athlete.threshold_bpm
        and athlete.threshold_from
        and athlete.threshold_from <= today
    ):
        references["threshold_override"] = {
            "value": athlete.threshold_bpm,
            "unit": "bpm",
            "date": None,
            "sport": sport,
            "source": "athlete_profile",
            "kind": "configured_reference",
            "effective_date": athlete.threshold_from.isoformat(),
        }
    report: dict[str, Any] = {
        "current": current,
        "references": references,
        "as_of_date": today.isoformat(),
        "sports_with_vo2_max": sorted(available_sports),
    }
    if sport == "running":
        garmin = garmin_threshold_indicators(store, today, weights, start, end)
        report["garmin_threshold"] = garmin
        for key, item in garmin["current"].items():
            if (
                key not in {"threshold_hr", "threshold_pace"}
                or key not in current
                or item["date"] > current[key]["date"]
            ):
                current[key] = item
    if start is not None and end is not None:
        report["history"] = {
            key: sorted(series.values(), key=lambda item: item["date"])
            for key, series in collected.items()
        }
    return report


def garmin_threshold_indicators(
    store: Store, today: date, weights: dict[str, float], start: date | None, end: date | None
) -> dict[str, Any]:
    saved = saved_garmin_threshold(store)
    series: dict[str, list[dict[str, Any]]] = {}
    for day, point in sorted(saved.get("points", {}).items()):
        if day > today.isoformat():
            continue
        values = {key: value for key, value in point.items() if key != "weight_date"}
        if speed := values.get("threshold_speed"):
            values["threshold_pace"] = rounded(1000 / speed)
        for key, value in values.items():
            if key not in FITNESS_UNITS:
                continue
            item: dict[str, Any] = {
                "value": value,
                "unit": FITNESS_UNITS[key],
                "date": day,
                "sport": "running",
                "source": "garmin_connect",
                "kind": "garmin_estimate",
            }
            if key == "threshold_pace":
                item.update(kind="derived", input_speed_mps=speed, input_source="garmin_connect")
            if key == "threshold_power":
                if ratio := values.get("threshold_power_per_kg"):
                    item["relative_power"] = {
                        "value": ratio,
                        "unit": "W/kg",
                        "source": "garmin_connect",
                        "weight_date": point.get("weight_date"),
                    }
                elif day in weights:
                    item["relative_power"] = {
                        "value": rounded(value / weights[day]),
                        "unit": "W/kg",
                        "source": "local",
                        "weight_kg": weights[day],
                        "weight_date": day,
                        "weight_source": "garmin_personal_api",
                    }
            if key == "threshold_power_per_kg":
                item["weight_date"] = point.get("weight_date")
            series.setdefault(key, []).append(item)
    current = {
        key: points[-1] | {"age_days": (today - date.fromisoformat(points[-1]["date"])).days}
        for key, points in series.items()
    }
    return {
        "status": "available" if current else "no_dated_estimates",
        "source": "garmin_connect",
        "confidence": "device_estimate" if current else None,
        "history_error": saved.get("history_error"),
        "limitations": [
            "garmin_algorithm_not_independently_verified",
            "only_metrics_with_an_independent_measurement_date_are_included",
        ],
        "current": current,
        "history": {
            key: points
            for key, values in series.items()
            if (
                points := [
                    item
                    for item in values
                    if start and end and start.isoformat() <= item["date"] <= end.isoformat()
                ]
            )
        },
        **{
            field: iso_timestamp(saved[field])
            for field in ("history_fetched_at", "latest_fetched_at")
            if field in saved
        },
    }
