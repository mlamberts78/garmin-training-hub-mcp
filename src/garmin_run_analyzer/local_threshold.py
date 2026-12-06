from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from math import ceil
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from .aerobic import SKIP_S, bin_decoupling, weighted
from .normalize import number, rounded
from .store import Store
from .util import compact

WINDOW_DAYS = 90
METHOD = "sustained_running_field_test"
CACHE_KEY = "local_running_thresholds"
ROAD = {"running", "road_running", "track_running", "race", "running_race", "time_trial"}
UNITS = {
    "heart_rate_bpm": "bpm",
    "speed_mps": "m/s",
    "pace_s_per_km": "s/km",
    "power_w": "W",
    "power_w_kg": "W/kg",
    "weight_kg": "kg",
}
LIMITATIONS = (
    "performance_proxy_not_blood_lactate",
    "race_or_time_trial_effort_cannot_be_verified",
    "recorded_running_power_depends_on_device_and_conditions",
)


def sustained_effort(
    bins: list[dict[str, Any]],
    bin_s: int,
    start: float,
    end: float,
    tail_s: int,
    *,
    max_hr_change: int = 8,
) -> dict[str, float] | None:
    """Reduce only the specified effort, without searching for a fastest segment."""
    finish = end // bin_s * bin_s
    expected = range(ceil(start / bin_s) * bin_s, int(finish), bin_s)
    if not expected or len(expected) * bin_s < end - start - 2 * bin_s:
        return None
    indexed = {item["offset_s"]: item for item in bins}
    loaded = []
    for offset in expected:
        item = indexed.get(offset)
        if item is None:
            return None
        covered, values = item["covered_s"], item["values"]
        if (
            min(covered.get("speed_mps", 0), covered.get("heart_rate_bpm", 0)) < 0.9 * bin_s
            or number(values.get("speed_mps"), 1.1, 8.5) is None
            or number(values.get("heart_rate_bpm"), 70, 220) is None
        ):
            return None
        loaded.append(item)
    tail = loaded[-(tail_s // bin_s) :]
    middle = len(tail) // 2
    if not middle:
        return None
    heart = weighted(tail, "heart_rate_bpm")
    first = weighted(tail[:middle], "heart_rate_bpm")
    last = weighted(tail[middle:], "heart_rate_bpm")
    if heart is None or first is None or last is None or abs(last - first) > max_hr_change:
        return None
    speeds = [item["values"]["speed_mps"] for item in loaded]
    typical = median(speeds)
    if sum(abs(value / typical - 1) <= 0.10 for value in speeds) < 0.9 * len(speeds):
        return None
    speed = weighted(loaded, "speed_mps")
    if speed is None:
        return None
    result = {"heart_rate_bpm": rounded(heart), "speed_mps": rounded(speed)}
    if (
        all(
            item["covered_s"].get("power_w", 0) >= 0.9 * bin_s
            and number(item["values"].get("power_w"), 1, 2000) is not None
            for item in tail
        )
        and (power := weighted(tail, "power_w")) is not None
    ):
        result["power_w"] = rounded(power)
    return result


def structured_efforts(row: Any) -> list[tuple[float, float]]:
    workouts = json.loads(row["workouts"] or "[]")
    if len(workouts) != 1:
        return []
    work = {
        step["index"]
        for step in workouts[0].get("steps", [])
        if step["intensity"] in {"ACTIVE", "INTERVAL"}
    }
    return [
        (lap["offset_s"], lap["offset_s"] + elapsed)
        for lap in json.loads(row["matched_laps"] or "[]")
        if lap["step"] in work
        and (elapsed := lap.get("elapsed_s")) is not None
        and 15 * 60 <= elapsed <= 35 * 60
        and abs(elapsed - (lap.get("timer_s") or 0)) <= 10
    ]


def threshold_observation(row: Any, zone: ZoneInfo) -> tuple[dict[str, Any] | None, str]:
    hard = bool(row["race"]) or row["kind"] in {"race", "running_race", "time_trial"}
    efforts = [] if hard else structured_efforts(row)
    if not (hard or efforts):
        return None, "no_verified_hard_effort"
    if row["kind"] not in ROAD:
        return None, "unsuitable_terrain"
    metrics = json.loads(row["metrics"] or "{}")
    distance = metrics.get("distance_m", 0)
    gain, loss = metrics.get("elevation_gain_m"), metrics.get("elevation_loss_m")
    if not distance or gain is None or loss is None or (gain + loss) / distance > 0.02:
        return None, "hilly_or_unknown_elevation"
    timer = metrics.get("timer_s")
    elapsed = metrics.get("elapsed_s")
    if hard:
        if timer is None or elapsed is None or not 28 * 60 <= timer <= 65 * 60:
            return None, "outside_sustained_test_duration"
        if not 0 <= elapsed - timer <= 10:
            return None, "interrupted_effort"
        efforts = [(0, elapsed)]
    elif len(efforts) == 1 and efforts[0][1] - efforts[0][0] < 25 * 60:
        return None, "insufficient_sustained_work"
    bins = json.loads(row["bins"] or "[]")
    bin_s = row["bin_s"]
    if type(bin_s) is not int or not 1 <= bin_s <= 120:
        return None, "missing_or_coarse_recording"
    samples = [
        sample
        for start, end in efforts
        if (sample := sustained_effort(bins, bin_s, start, end, 1200 if hard else 600))
    ]
    if len(samples) != len(efforts):
        return None, "incomplete_or_unsteady_recording"
    values = {
        key: rounded(median(sample[key] for sample in samples))
        for key in ("heart_rate_bpm", "speed_mps", "power_w")
        if all(key in sample for sample in samples)
    }
    return {
        "activity_id": row["id"],
        "date": datetime.fromtimestamp(row["started"], zone).date().isoformat(),
        "effort": "race_or_time_trial"
        if hard
        else ("long_work_intervals" if len(efforts) > 1 else "continuous_workout"),
        "duration_s": rounded(sum(end - start for start, end in efforts)),
        **values,
        "pace_s_per_km": rounded(1000 / values["speed_mps"]),
    }, ""


def estimate_lt2(
    recent: list[dict[str, Any]],
    today: date,
    excluded: dict[str, int],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "insufficient_data",
        "source": "local_fit",
        "method": METHOD,
        "units": UNITS,
        "estimated_on": today.isoformat(),
        "window_days": WINDOW_DAYS,
        "limitations": list(LIMITATIONS),
        "excluded_activities": excluded,
        "supporting_activities": [],
    }
    anchor = next((row for row in recent if row["effort"] == "race_or_time_trial"), None)
    if anchor is None:
        result["limitations"].append("no_recent_qualifying_race_or_time_trial")
        return result
    corroborated = []
    disagreement = False
    for row in recent:
        if row["activity_id"] == anchor["activity_id"]:
            continue
        bpm = abs(row["heart_rate_bpm"] - anchor["heart_rate_bpm"])
        speed = abs(row["speed_mps"] / anchor["speed_mps"] - 1)
        days_apart = abs(
            (date.fromisoformat(row["date"]) - date.fromisoformat(anchor["date"])).days
        )
        if bpm <= 6 and speed <= 0.05 and days_apart <= 35:
            corroborated.append(row)
        elif (
            row["effort"] == "race_or_time_trial"
            and (today - date.fromisoformat(row["date"])).days <= 30
        ):
            disagreement = True
    supporting = [anchor, *corroborated]
    if disagreement:
        result["limitations"].append("recent_field_tests_disagree")
    if "power_w" not in anchor:
        result["limitations"].append("insufficient_running_power_coverage")
    elif "power_w_kg" not in anchor:
        result["limitations"].append("no_same_day_weigh_in")
    result.update(
        status="estimated",
        confidence="moderate" if corroborated and not disagreement else "low",
        current=anchor,
        supporting_activities=supporting[:8],
        supporting_activity_count=len(supporting),
        observed_ranges={
            key: [min(values), max(values)]
            for key in ("heart_rate_bpm", "pace_s_per_km", "power_w")
            if len(values := [item[key] for item in supporting if key in item]) > 1
        },
    )
    return result


def aerobic_observations(row: Any, zone: ZoneInfo) -> list[dict[str, Any]]:
    """Compare equal forty-minute portions of flat steady or genuinely progressive runs."""
    if row["kind"] not in ROAD or row["race"] or row["interval_workout"]:
        return []
    metrics = json.loads(row["metrics"] or "{}")
    distance = metrics.get("distance_m", 0)
    gain, loss = metrics.get("elevation_gain_m"), metrics.get("elevation_loss_m")
    timer, elapsed = metrics.get("timer_s"), metrics.get("elapsed_s")
    bin_s = row["bin_s"]
    if (
        not distance
        or gain is None
        or loss is None
        or (gain + loss) / distance > 0.02
        or timer is None
        or elapsed is None
        or not 0 <= elapsed - timer <= 10
        or type(bin_s) is not int
        or not 1 <= bin_s <= 120
    ):
        return []
    span = ceil(2400 / bin_s) * bin_s
    start = ceil(SKIP_S / bin_s) * bin_s
    bins = json.loads(row["bins"] or "[]")
    result = []
    for offset in range(start, int(elapsed) - span + 1, span):
        block = [item for item in bins if offset <= item["offset_s"] < offset + span]
        if not (
            sample := sustained_effort(
                block,
                bin_s,
                offset,
                offset + span,
                span,
                max_hr_change=15,
            )
        ):
            continue
        half = len(block) // 2
        first, last = weighted(block[:half], "speed_mps"), weighted(block[half:], "speed_mps")
        if first is None or last is None or abs(last / first - 1) > 0.03:
            continue
        drift = bin_decoupling(block, bin_s, "speed_mps", 0.10, 1.8)
        if drift is not None:
            result.append(
                {
                    **sample,
                    "activity_id": row["id"],
                    "date": datetime.fromtimestamp(row["started"], zone).date().isoformat(),
                    "offset_s": offset,
                    "duration_s": span,
                    "decoupling_pct": drift,
                    "pace_s_per_km": rounded(1000 / sample["speed_mps"]),
                }
            )
    return result


def estimate_lt1(samples: list[dict[str, Any]], today: date) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "insufficient_data",
        "source": "local_fit",
        "method": "repeated_steady_efforts",
        "estimated_on": today.isoformat(),
        "window_days": WINDOW_DAYS,
        "units": UNITS,
        "limitations": [
            "performance_proxy_not_blood_lactate",
            "decoupling_can_reflect_heat_hydration_fatigue_or_sensor_errors",
        ],
        "supporting_activities": [],
        "eligible_effort_count": len(samples),
    }
    bands: dict[int, dict[int, dict[str, Any]]] = {}
    for sample in samples:
        key = int(sample["heart_rate_bpm"] // 5) * 5
        bands.setdefault(key, {}).setdefault(sample["activity_id"], sample)
    groups = []
    for band, group in sorted(bands.items()):
        observations = list(group.values())
        if len({item["date"] for item in observations}) < 2:
            continue
        groups.append(
            (
                band,
                observations,
                median(item["decoupling_pct"] for item in observations),
                median(item["heart_rate_bpm"] for item in observations),
                median(item["speed_mps"] for item in observations),
            )
        )
    for lower, upper in pairwise(groups):
        _, low, low_drift, low_hr, low_speed = lower
        _, high, high_drift, high_hr, high_speed = upper
        if (
            abs(low_drift) > 3
            or high_drift < 5
            or high_drift - low_drift < 3
            or not 3 <= high_hr - low_hr <= 15
            or high_speed <= low_speed
            or sum(abs(item["decoupling_pct"]) <= 3 for item in low) < 2
            or sum(item["decoupling_pct"] >= 5 for item in high) < 2
        ):
            continue
        support = low + high
        ranges = {
            "heart_rate_bpm": [rounded(low_hr), rounded(high_hr)],
            "pace_s_per_km": [rounded(1000 / high_speed), rounded(1000 / low_speed)],
        }
        for field in ("power_w", "power_w_kg"):
            below = [item[field] for item in low if field in item]
            above = [item[field] for item in high if field in item]
            if len(below) >= 2 and len(above) >= 2 and median(below) < median(above):
                ranges[field] = [rounded(median(below)), rounded(median(above))]
        counts = [len({item["date"] for item in evidence}) for evidence in (low, high)]
        result.update(
            status="provisional",
            confidence="moderate" if min(counts) >= 3 else "low",
            current={key: rounded(sum(bounds) / 2) for key, bounds in ranges.items()}
            | {"date": max(item["date"] for item in support)},
            observed_ranges=ranges,
            supporting_activities=support[:8],
            supporting_activity_count=len(support),
            band_median_decoupling_pct=[low_drift, high_drift],
        )
        return result
    result["limitations"].append("insufficient_repeated_intensities_to_bracket_lt1")
    return result


def intensity_domains(lt1: dict[str, Any], lt2: dict[str, Any]) -> dict[str, Any]:
    lower, upper = lt1.get("current"), lt2.get("current")
    if not lower or not upper:
        return {"status": "insufficient_data"}
    inconsistent = [
        key
        for key in ("heart_rate_bpm", "power_w")
        if key in lower and key in upper and lower[key] >= upper[key]
    ]
    if lower["pace_s_per_km"] <= upper["pace_s_per_km"]:
        inconsistent.append("pace_s_per_km")
    if inconsistent:
        return {"status": "inconsistent", "metrics": inconsistent}
    lt1_upper = lt1["observed_ranges"]["heart_rate_bpm"][1]
    if (
        lt1.get("confidence") != "moderate"
        or lt2.get("confidence") != "moderate"
        or lt1_upper >= upper["heart_rate_bpm"]
    ):
        return {"status": "insufficient_confidence"}
    return {
        "status": "indicative",
        "unit": "bpm",
        "source": "local_fit",
        "below_lt1": lower["heart_rate_bpm"],
        "above_lt2": upper["heart_rate_bpm"],
        "lt1_range_bpm": lt1["observed_ranges"]["heart_rate_bpm"],
    }


def reading_with_weight(measurement: dict[str, Any], weights: dict[str, float]) -> dict[str, Any]:
    if (watts := measurement.get("power_w")) and (weight := weights.get(measurement["date"])):
        measurement.update(
            power_w_kg=rounded(watts / weight), weight_kg=weight, weight_date=measurement["date"]
        )
    return measurement


def meaningful_change(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    if not previous or previous["confidence"] != current["confidence"]:
        return True
    for key, absolute, relative in (
        ("heart_rate_bpm", 3, 0),
        ("pace_s_per_km", 0, 0.02),
        ("power_w", 0, 0.05),
    ):
        if key in current and (
            key not in previous
            or abs(current[key] - previous[key]) >= max(absolute, relative * previous[key])
        ):
            return True
    return False


def refresh_local_thresholds(store: Store, zone: ZoneInfo, today: date) -> None:
    first = today - timedelta(days=2 * (WINDOW_DAYS - 1))
    start = datetime.combine(first, time.min, zone).timestamp()
    end = datetime.combine(today + timedelta(days=1), time.min, zone).timestamp()
    revision = list(
        store.db.execute(
            """SELECT count(*), max(a.completed), max(t.fetched),
                  (SELECT max(fetched) FROM health_cache WHERE dataset='weight' AND timezone=?)
           FROM activities a LEFT JOIN training_analysis t ON a.id=t.activity_id
           WHERE a.kind!='pruned' AND a.started>=? AND a.started<?""",
            (zone.key, start, end),
        ).fetchone()
    )
    saved = json.loads(store.meta(CACHE_KEY) or "{}")
    if saved.get("revision") == [today.isoformat(), zone.key, *revision]:
        return
    weights = {
        row["day"]: weight
        for row in store.fitness_health(zone.key, today)
        if row["dataset"] == "weight"
        and (weight := number(json.loads(row["payload"])["values"].get("weight_kg"), 1, 650))
    }
    aerobic: list[dict[str, Any]] = []
    hard: list[dict[str, Any]] = []
    excluded: dict[str, int] = {}
    cutoff = today - timedelta(days=WINDOW_DAYS - 1)
    for row in store.aerobic_runs(start, end):
        aerobic.extend(
            reading_with_weight(item, weights) for item in aerobic_observations(row, zone)
        )
        item, reason = threshold_observation(row, zone)
        if item:
            hard.append(reading_with_weight(item, weights))
        elif datetime.fromtimestamp(row["started"], zone).date() >= cutoff:
            excluded[reason] = excluded.get(reason, 0) + 1

    def as_of(samples: list[dict[str, Any]], day: date) -> list[dict[str, Any]]:
        lower = (day - timedelta(days=WINDOW_DAYS - 1)).isoformat()
        return [item for item in samples if lower <= item["date"] <= day.isoformat()]

    history = saved.get("history", {"lt1": {}, "lt2": {}})
    dates = sorted(
        {
            date.fromisoformat(item["date"])
            for item in aerobic + hard
            if item["date"] >= cutoff.isoformat()
        }
    )
    for day in dates:
        for key, estimate in (
            ("lt1", estimate_lt1(as_of(aerobic, day), day)),
            ("lt2", estimate_lt2(as_of(hard, day), day, {})),
        ):
            if estimate.get("confidence") != "moderate" or day.isoformat() in history[key]:
                continue
            point = estimate["current"] | {
                "date": day.isoformat(),
                "evidence_date": estimate["current"]["date"],
                "confidence": estimate["confidence"],
                "observed_ranges": estimate["observed_ranges"],
            }
            earlier = max((value for value in history[key] if value < day.isoformat()), default="")
            if meaningful_change(history[key].get(earlier, {}), point):
                history[key][day.isoformat()] = point
    lt1 = estimate_lt1(as_of(aerobic, today), today)
    lt2 = estimate_lt2(as_of(hard, today), today, excluded)
    with store.db:
        store.set_meta(
            CACHE_KEY,
            compact(
                {
                    "revision": [today.isoformat(), zone.key, *revision],
                    "lt1": lt1,
                    "lt2": lt2,
                    "domains": intensity_domains(lt1, lt2),
                    "history": history,
                }
            ),
        )


def saved_local_thresholds(
    store: Store,
    today: date,
    start: date | None,
    end: date | None,
) -> dict[str, Any]:
    saved = json.loads(store.meta(CACHE_KEY) or "{}")
    result = {
        "lt1": saved.get("lt1", estimate_lt1([], today)).copy(),
        "lt2": saved.get("lt2", estimate_lt2([], today, {})).copy(),
        "domains": saved.get("domains", {"status": "insufficient_data"}),
    }
    for key in ("lt1", "lt2"):
        points = saved.get("history", {}).get(key, {})
        result[key]["history"] = [
            item
            for day, item in sorted(points.items())
            if start and end and start.isoformat() <= day <= end.isoformat()
        ]
    return result
