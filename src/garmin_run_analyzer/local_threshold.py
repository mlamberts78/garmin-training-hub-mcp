from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from itertools import combinations, pairwise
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
WORKOUT_METHOD = "repeated_threshold_workouts"
RACE_AND_WORKOUT_METHOD = "long_race_and_threshold_workout"
CACHE_KEY = "local_running_thresholds"
CACHE_VERSION = 5
FIELD_TEST_MAX_S = 65 * 60
LONG_RACE_MAX_S = 90 * 60
LAP_TOLERANCE_S = 2
WORK_RECOVERY_MAX_S = 180
MIN_TEMPO_S = 25 * 60
FIELD_TEST_TYPES = {"race", "running_race", "time_trial"}
ROAD = {"running", "road_running", "track_running"} | FIELD_TEST_TYPES
THRESHOLD_WORKOUT = re.compile(
    r"^(?:(?:lactaat|lactate)[ -]?)?(?:drempel|threshold|lt2)\b", re.IGNORECASE
)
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
    checks: dict[str, Any] | None = None,
    allow_missing_heart_rate: bool = False,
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
            if checks is not None:
                checks.update(recording_issue="missing_bin", offset_s=offset)
            return None
        covered, values = item["covered_s"], item["values"]
        coverage = covered.get("speed_mps", 0)
        if not allow_missing_heart_rate:
            coverage = min(coverage, covered.get("heart_rate_bpm", 0))
        if (
            coverage < 0.9 * bin_s
            or number(values.get("speed_mps"), 1.1, 8.5) is None
            or (
                not allow_missing_heart_rate
                and number(values.get("heart_rate_bpm"), 70, 220) is None
            )
        ):
            if checks is not None:
                checks.update(
                    recording_issue="incomplete_bin",
                    offset_s=offset,
                    coverage_pct=rounded(100 * coverage / bin_s),
                    minimum_coverage_pct=90,
                )
            return None
        loaded.append(item)
    tail = loaded[-(tail_s // bin_s) :]
    middle = len(tail) // 2
    if not middle:
        return None
    result: dict[str, float] = {}
    if all(
        item["covered_s"].get("heart_rate_bpm", 0) >= 0.9 * bin_s
        and number(item["values"].get("heart_rate_bpm"), 70, 220) is not None
        for item in tail
    ):
        heart = weighted(tail, "heart_rate_bpm")
        first = weighted(tail[:middle], "heart_rate_bpm")
        last = weighted(tail[middle:], "heart_rate_bpm")
        if heart is None or first is None or last is None:
            return None
        if abs(last - first) > max_hr_change:
            if checks is not None:
                checks.update(
                    recording_issue="heart_rate_stability",
                    heart_rate_change_bpm=rounded(abs(last - first)),
                    maximum_heart_rate_change_bpm=max_hr_change,
                )
            return None
        result["heart_rate_bpm"] = rounded(heart)
    speeds = [item["values"]["speed_mps"] for item in loaded]
    typical = median(speeds)
    steady_share = sum(abs(value / typical - 1) <= 0.10 for value in speeds) / len(speeds)
    if steady_share < 0.9:
        if checks is not None:
            checks.update(
                recording_issue="speed_stability",
                steady_speed_pct=rounded(100 * steady_share),
                minimum_steady_speed_pct=90,
            )
        return None
    speed = weighted(loaded, "speed_mps")
    if speed is None:
        return None
    result["speed_mps"] = rounded(speed)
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


def structured_efforts(
    workouts: list[dict[str, Any]], laps: list[dict[str, Any]]
) -> list[tuple[float, float]]:
    """Reconstruct work from step timing. Auto-laps do not end a workout step."""
    if len(workouts) != 1:
        return []
    work = {
        step["index"]
        for step in workouts[0].get("steps", [])
        if step["intensity"] in {"ACTIVE", "INTERVAL"}
        and step.get("duration_type") != "REPEAT_UNTIL_STEPS_CMPLT"
    }
    efforts: list[tuple[float, float]] = []
    previous_step = None
    for lap in sorted(laps, key=lambda item: item["offset_s"]):
        start, step = lap["offset_s"], lap["step"]
        elapsed, timer = lap.get("elapsed_s"), lap.get("timer_s")
        if step not in work or not elapsed or not timer or not 0 <= elapsed - timer <= 10:
            previous_step = None
            continue
        end = start + elapsed
        if step == previous_step and abs(start - efforts[-1][1]) <= LAP_TOLERANCE_S:
            efforts[-1] = (efforts[-1][0], max(efforts[-1][1], end))
        else:
            efforts.append((start, end))
        previous_step = step
    return efforts


def recorded_tempo_blocks(laps: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """Find continuous pace plateaus from FIT laps, with no search for a fastest segment."""
    groups: list[tuple[float, float, float]] = []
    for lap in sorted(laps, key=lambda item: item["offset_s"]):
        start, metrics = lap["offset_s"], lap["metrics"]
        pace = number(metrics.get("speed_mps"), 1.8, 8.5)
        elapsed, timer = metrics.get("elapsed_s"), metrics.get("timer_s")
        if pace is None or not elapsed or not timer or not 0 <= elapsed - timer <= 10:
            continue
        end = start + elapsed
        if groups and abs(start - groups[-1][1]) <= LAP_TOLERANCE_S:
            first, _, initial_pace = groups[-1]
            if 0.90 <= pace / initial_pace <= 1.10:
                groups[-1] = (first, max(end, groups[-1][1]), initial_pace)
                continue
        groups.append((start, end, pace))
    return [(start, end) for start, end, _ in groups if end - start >= MIN_TEMPO_S]


def surrounded_by_slower_running(
    bins: list[dict[str, Any]], bin_s: int, start: float, end: float, speed: float
) -> bool:
    """Confirm a faster work block against the recording on both sides."""
    for left, right in ((start - 360, start), (end, end + 360)):
        surrounding = [
            item
            for item in bins
            if left <= item["offset_s"] <= right - bin_s
            and item["covered_s"].get("speed_mps", 0) >= 0.9 * bin_s
        ]
        observed_speed = weighted(surrounding, "speed_mps")
        if len(surrounding) * bin_s < 180 or not observed_speed or speed < 1.08 * observed_speed:
            return False
    return True


def threshold_observation(
    row: Any, zone: ZoneInfo, checks: dict[str, Any] | None = None
) -> tuple[dict[str, Any] | None, str]:
    checks = checks if checks is not None else {}
    hard = bool(row["race"]) or row["kind"] in FIELD_TEST_TYPES
    workouts = json.loads(row["workouts"] or "[]")
    named_threshold = (
        not hard
        and len(workouts) == 1
        and bool(THRESHOLD_WORKOUT.match(workouts[0].get("name", "").strip()))
    )
    matched = json.loads(row["matched_laps"] or "[]")
    efforts = structured_efforts(workouts, matched)
    recognition = "fit_workout_steps"
    if (
        not hard
        and len(efforts) <= 1
        and not any(end - start >= MIN_TEMPO_S - LAP_TOLERANCE_S for start, end in efforts)
    ):
        inferred = recorded_tempo_blocks(json.loads(row["laps"] or "[]"))
        if efforts:
            known_start, known_end = efforts[0]
            inferred = [
                span for span in inferred if span[0] <= known_start and span[1] >= known_end
            ]
        if inferred:
            efforts = inferred
            recognition = "fit_recorded_laps"
    if hard and (
        len(efforts) != 1
        or not 28 * 60 - LAP_TOLERANCE_S <= efforts[0][1] - efforts[0][0] <= FIELD_TEST_MAX_S
    ):
        efforts = []
        recognition = "recorded_race"
    if not (hard or efforts):
        checks["matched_lap_count"] = len(matched)
        return None, "workout_laps_unavailable" if named_threshold else "no_verified_hard_effort"
    if row["kind"] not in ROAD:
        return None, "unsuitable_terrain"
    metrics = json.loads(row["metrics"] or "{}")
    distance = metrics.get("distance_m", 0)
    gain, loss = metrics.get("elevation_gain_m"), metrics.get("elevation_loss_m")
    if distance and gain is not None and loss is not None:
        checks.update(
            terrain_m_per_km=rounded(1000 * (gain + loss) / distance), maximum_terrain_m_per_km=20
        )
    if not distance or gain is None or loss is None or (gain + loss) / distance > 0.02:
        return None, "hilly_or_unknown_elevation"
    timer = metrics.get("timer_s")
    elapsed = metrics.get("elapsed_s")
    long_race = False
    if hard and not efforts:
        checks.update(timer_s=timer, minimum_timer_s=28 * 60, maximum_timer_s=LONG_RACE_MAX_S)
        if timer is None or elapsed is None or not 28 * 60 <= timer <= LONG_RACE_MAX_S:
            return None, "outside_sustained_test_duration"
        if not 0 <= elapsed - timer <= 10:
            checks.update(pause_s=rounded(elapsed - timer), maximum_pause_s=10)
            return None, "interrupted_effort"
        efforts = [(0, elapsed)]
        long_race = timer > FIELD_TEST_MAX_S
    durations = [end - start for start, end in efforts]
    checks.update(recognition=recognition, work_blocks_s=[rounded(value) for value in durations])
    if not hard:
        if len(efforts) == 1 and durations[0] < MIN_TEMPO_S - LAP_TOLERANCE_S:
            checks.update(work_s=rounded(durations[0]), minimum_work_s=MIN_TEMPO_S)
            return None, "insufficient_sustained_work"
        if len(efforts) > 1:
            shortest, total = min(durations), sum(durations)
            recovery = max(right[0] - left[1] for left, right in pairwise(efforts))
            checks.update(
                work_s=rounded(total),
                minimum_work_s=18 * 60,
                shortest_block_s=rounded(shortest),
                minimum_block_s=6 * 60,
                longest_recovery_s=rounded(recovery),
                maximum_recovery_s=WORK_RECOVERY_MAX_S,
            )
            if (
                shortest < 6 * 60 - LAP_TOLERANCE_S
                or total < 18 * 60 - len(efforts) * LAP_TOLERANCE_S
                or recovery > WORK_RECOVERY_MAX_S + LAP_TOLERANCE_S
                or any(right[0] - left[1] < -LAP_TOLERANCE_S for left, right in pairwise(efforts))
            ):
                return None, "insufficient_sustained_work"
    bins = json.loads(row["bins"] or "[]")
    bin_s = row["bin_s"]
    if type(bin_s) is not int or not 1 <= bin_s <= 120:
        checks.update(bin_s=bin_s, maximum_bin_s=120)
        return None, "missing_or_coarse_recording"
    if any(
        start < 0 or elapsed is None or end > elapsed + LAP_TOLERANCE_S for start, end in efforts
    ):
        return None, "incomplete_or_unsteady_recording"
    shorter_workout = (
        not hard
        and len(efforts) > 1
        and (
            min(durations) < 10 * 60 - LAP_TOLERANCE_S
            or sum(durations) < 30 * 60 - len(efforts) * LAP_TOLERANCE_S
        )
    )
    tail_s = 1200 if hard else (240 if shorter_workout else 600)
    samples = [
        sample
        for start, end in efforts
        if (
            sample := sustained_effort(
                bins,
                bin_s,
                start,
                end,
                tail_s,
                checks=checks,
                allow_missing_heart_rate=hard and not long_race,
            )
        )
    ]
    if len(samples) != len(efforts):
        return None, "incomplete_or_unsteady_recording"
    if not hard and len(samples) > 1:
        hearts = [sample["heart_rate_bpm"] for sample in samples]
        speeds = [sample["speed_mps"] for sample in samples]
        checks.update(
            heart_rate_spread_bpm=rounded(max(hearts) - min(hearts)),
            maximum_heart_rate_spread_bpm=6,
            speed_spread_pct=rounded(100 * (max(speeds) / min(speeds) - 1)),
            maximum_speed_spread_pct=5,
        )
        if max(hearts) - min(hearts) > 6 or max(speeds) > 1.05 * min(speeds):
            return None, "work_blocks_disagree"
    values = {
        key: rounded(median(sample[key] for sample in samples))
        for key in ("heart_rate_bpm", "speed_mps", "power_w")
        if all(key in sample for sample in samples)
    }
    effort = "long_work_intervals" if len(efforts) > 1 else "continuous_workout"
    faster_work = not hard and surrounded_by_slower_running(
        bins, bin_s, efforts[0][0], efforts[-1][1], values["speed_mps"]
    )
    if recognition == "fit_recorded_laps" and not faster_work:
        return None, "no_verified_hard_effort"
    if not hard and shorter_workout and not (named_threshold or faster_work):
        return None, "insufficient_sustained_work"
    if hard:
        effort = "long_race" if long_race else "race_or_time_trial"
    elif named_threshold or faster_work:
        effort = "short_threshold_workout" if shorter_workout else "threshold_workout"
    return {
        "activity_id": row["id"],
        "date": datetime.fromtimestamp(row["started"], zone).date().isoformat(),
        "effort": effort,
        "recognition": recognition,
        "threshold_intent": named_threshold,
        "duration_s": rounded(sum(durations)),
        **values,
        "pace_s_per_km": rounded(1000 / values["speed_mps"]),
    }, ""


def comparable_threshold_efforts(left: dict[str, Any], right: dict[str, Any]) -> bool:
    speeds = left["speed_mps"], right["speed_mps"]
    left_hr, right_hr = left.get("heart_rate_bpm"), right.get("heart_rate_bpm")
    return (
        left_hr is not None
        and right_hr is not None
        and abs(left_hr - right_hr) <= 6
        and max(speeds) <= 1.05 * min(speeds)
    )


def nearby_threshold_efforts(left: dict[str, Any], right: dict[str, Any]) -> bool:
    days = abs((date.fromisoformat(left["date"]) - date.fromisoformat(right["date"])).days)
    return 0 < days <= 35 and comparable_threshold_efforts(left, right)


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
        workouts = [
            row
            for row in recent
            if row["effort"] in {"threshold_workout", "short_threshold_workout"}
        ]
        long_races = [row for row in recent if row["effort"] == "long_race"]
        supported = next(
            (
                [left, right]
                for left, right in combinations(workouts, 2)
                if left["effort"] == right["effort"] == "threshold_workout"
                and nearby_threshold_efforts(left, right)
                and (
                    (left.get("threshold_intent") and right.get("threshold_intent"))
                    or any(
                        nearby_threshold_efforts(left, race)
                        or nearby_threshold_efforts(right, race)
                        for race in long_races
                    )
                )
            ),
            [],
        )
        method = WORKOUT_METHOD
        metric_evidence = supported
        if not supported:
            supported = next(
                (
                    [workout, race]
                    for workout in workouts
                    for race in long_races
                    if nearby_threshold_efforts(workout, race)
                ),
                [],
            )
            metric_evidence = supported[:1]
            method = RACE_AND_WORKOUT_METHOD
        elif race := next(
            (
                race
                for race in long_races
                if any(nearby_threshold_efforts(w, race) for w in supported)
            ),
            None,
        ):
            supported = [*supported, race]
        if not supported:
            result["candidate_efforts"] = workouts[:8]
            return result
        current = {"date": max(item["date"] for item in metric_evidence)} | {
            key: rounded(median(item[key] for item in metric_evidence))
            for key in ("heart_rate_bpm", "pace_s_per_km", "power_w", "power_w_kg")
            if all(key in item for item in metric_evidence)
        }
        result.update(
            status="provisional",
            method=method,
            confidence="low",
            current=current,
            supporting_activities=supported,
            supporting_activity_count=len(supported),
            observed_ranges={
                key: sorted(item[key] for item in metric_evidence)
                for key in ("heart_rate_bpm", "pace_s_per_km", "power_w", "power_w_kg")
                if len(metric_evidence) > 1 and key in current
            },
        )
        result["limitations"].append("workout_intent_does_not_confirm_physiological_threshold")
        return result
    corroborated = []
    disagreement = False
    for row in recent:
        if row["activity_id"] == anchor["activity_id"]:
            continue
        days_apart = abs(
            (date.fromisoformat(row["date"]) - date.fromisoformat(anchor["date"])).days
        )
        if (
            row["effort"] not in {"long_race", "short_threshold_workout"}
            and comparable_threshold_efforts(row, anchor)
            and days_apart <= 35
        ):
            corroborated.append(row)
        elif (
            row["effort"] == "race_or_time_trial"
            and (today - date.fromisoformat(row["date"])).days <= 30
        ):
            disagreement = True
    supporting = [anchor, *corroborated]
    if disagreement:
        result["limitations"].append("recent_field_tests_disagree")
    if "heart_rate_bpm" not in anchor:
        result["limitations"].append("insufficient_heart_rate_coverage")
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


def aerobic_observations(
    row: Any, zone: ZoneInfo, checks: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Compare equal forty-minute portions of flat steady or genuinely progressive runs."""
    checks = checks if checks is not None else {}
    if row["kind"] not in ROAD - FIELD_TEST_TYPES or row["race"] or row["interval_workout"]:
        checks["reason"] = "lt1_race_interval_or_surface"
        return []
    metrics = json.loads(row["metrics"] or "{}")
    distance = metrics.get("distance_m", 0)
    gain, loss = metrics.get("elevation_gain_m"), metrics.get("elevation_loss_m")
    timer, elapsed = metrics.get("timer_s"), metrics.get("elapsed_s")
    bin_s = row["bin_s"]
    if distance and gain is not None and loss is not None:
        checks.update(
            terrain_m_per_km=rounded(1000 * (gain + loss) / distance), maximum_terrain_m_per_km=20
        )
    if not distance or gain is None or loss is None or (gain + loss) / distance > 0.02:
        checks["reason"] = "hilly_or_unknown_elevation"
        return []
    if timer is None or elapsed is None:
        checks["reason"] = "missing_run_duration"
        return []
    if not 0 <= elapsed - timer <= 10:
        checks.update(
            reason="interrupted_effort", pause_s=rounded(elapsed - timer), maximum_pause_s=10
        )
        return []
    if type(bin_s) is not int or not 1 <= bin_s <= 120 or not row["bins"]:
        checks.update(reason="missing_or_coarse_recording", bin_s=bin_s, maximum_bin_s=120)
        return []
    span = ceil(2400 / bin_s) * bin_s
    offset = ceil(SKIP_S / bin_s) * bin_s
    available = max(0, elapsed - offset)
    if available < span:
        checks.update(reason="lt1_duration", work_s=rounded(available), minimum_work_s=span)
        return []
    bins = {item["offset_s"]: item for item in json.loads(row["bins"] or "[]")}
    result = []
    best_failed_window: dict[str, Any] = {}
    while offset + span <= elapsed:
        start = offset
        offset += bin_s
        block = [bins[key] for key in range(start, start + span, bin_s) if key in bins]
        window_checks: dict[str, Any] = {}
        if not (
            sample := sustained_effort(
                block,
                bin_s,
                start,
                start + span,
                span,
                max_hr_change=15,
                checks=window_checks,
            )
        ):
            if not best_failed_window or window_checks.get(
                "steady_speed_pct", 0
            ) > best_failed_window.get("steady_speed_pct", 0):
                best_failed_window = window_checks
            continue
        half = len(block) // 2
        first, last = weighted(block[:half], "speed_mps"), weighted(block[half:], "speed_mps")
        if first is None or last is None or abs(last / first - 1) > 0.03:
            continue
        drift = bin_decoupling(block, bin_s, "speed_mps", 0.10, 1.8)
        if drift is not None:
            offset = start + span
            result.append(
                {
                    **sample,
                    "activity_id": row["id"],
                    "date": datetime.fromtimestamp(row["started"], zone).date().isoformat(),
                    "offset_s": start,
                    "duration_s": span,
                    "decoupling_pct": drift,
                    "pace_s_per_km": rounded(1000 / sample["speed_mps"]),
                }
            )
    checks.update(
        reason="eligible" if result else "lt1_no_steady_block",
        work_blocks_s=[item["duration_s"] for item in result],
    )
    if not result:
        checks.update(best_failed_window)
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
    groups = []
    for floor in sorted({item["heart_rate_bpm"] for item in samples}):
        group: dict[int, dict[str, Any]] = {}
        for item in samples:
            if floor <= item["heart_rate_bpm"] <= floor + 5:
                group.setdefault(item["activity_id"], item)
        observations = list(group.values())
        groups.append(
            (
                observations,
                median(item["decoupling_pct"] for item in observations),
                median(item["heart_rate_bpm"] for item in observations),
                median(item["speed_mps"] for item in observations),
                min(item["heart_rate_bpm"] for item in observations),
                max(item["heart_rate_bpm"] for item in observations),
            )
        )
    pairs = sorted(combinations(groups, 2), key=lambda pair: pair[1][2] - pair[0][2])
    bracket = None
    for lower, upper in pairs:
        low, low_drift, low_hr, low_speed, _, low_max = lower
        high, high_drift, high_hr, high_speed, high_min, _ = upper
        if (
            low_max >= high_min
            or abs(low_drift) > 3
            or high_drift < 5
            or high_drift - low_drift < 3
            or not 3 <= high_hr - low_hr <= 15
            or high_speed <= low_speed
        ):
            continue
        low_days = {item["date"] for item in low if abs(item["decoupling_pct"]) <= 3}
        high_days = {item["date"] for item in high if item["decoupling_pct"] >= 5}
        if len(low_days) < 2 or not high_days:
            continue
        matched_days = min(len(low_days), len(high_days))
        if matched_days >= 2:
            bracket = lower, upper, matched_days
            break
        if (
            bracket is None
            and len(low_days | high_days) >= 3
            and not any(
                abs(item["heart_rate_bpm"] - high_hr) <= 5
                and abs(item["speed_mps"] / high_speed - 1) <= 0.05
                and item["decoupling_pct"] < 5
                for item in samples
            )
        ):
            bracket = lower, upper, matched_days
    if bracket is None:
        result["limitations"].append("insufficient_repeated_intensities_to_bracket_lt1")
        result["candidate_efforts"] = samples[:8]
        steady = [item for item in samples if abs(item["decoupling_pct"]) <= 3]
        if len({item["date"] for item in steady}) >= 2:
            result["steady_reference"] = {
                "source": "local_fit",
                "observed_ranges": {
                    key: [min(values), max(values)]
                    for key in ("heart_rate_bpm", "pace_s_per_km", "power_w")
                    if len(values := [item[key] for item in steady if key in item]) >= 2
                },
                "activity_count": len({item["activity_id"] for item in steady}),
            }
        return result

    lower, upper, matched_days = bracket
    low, low_drift, low_hr, low_speed, _, _ = lower
    high, high_drift, high_hr, high_speed, _, _ = upper
    support = low + high
    ranges = {
        "heart_rate_bpm": [rounded(low_hr), rounded(high_hr)],
        "pace_s_per_km": [rounded(1000 / high_speed), rounded(1000 / low_speed)],
    }
    if matched_days == 1:
        result["limitations"].append("higher_drift_has_only_one_observation")
    else:
        for field in ("power_w", "power_w_kg"):
            below = [item[field] for item in low if field in item]
            above = [item[field] for item in high if field in item]
            if len(below) >= 2 and len(above) >= 2 and median(below) < median(above):
                ranges[field] = [rounded(median(below)), rounded(median(above))]
    result.update(
        status="provisional",
        confidence="moderate" if matched_days >= 3 else "low",
        current={key: rounded(sum(bounds) / 2) for key, bounds in ranges.items()}
        | {"date": max(item["date"] for item in support)},
        observed_ranges=ranges,
        supporting_activities=support[:8],
        supporting_activity_count=len(support),
        band_median_decoupling_pct=[low_drift, high_drift],
    )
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
    revision = [CACHE_VERSION, today.isoformat(), zone.key, *revision]
    if saved.get("revision") == revision:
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
    field_tests_outside_window: list[dict[str, Any]] = []
    race_reference: dict[str, Any] = {}
    diagnostics: list[dict[str, Any]] = []
    recent_runs = 0
    cutoff = today - timedelta(days=WINDOW_DAYS - 1)
    for row in store.aerobic_runs(start, end):
        day = datetime.fromtimestamp(row["started"], zone).date()
        recent = day >= cutoff
        recent_runs += recent
        if recent and not race_reference and (row["race"] or row["kind"] in FIELD_TEST_TYPES):
            metrics = json.loads(row["metrics"] or "{}")
            timer, distance = metrics.get("timer_s"), metrics.get("distance_m")
            if timer and FIELD_TEST_MAX_S < timer <= LONG_RACE_MAX_S and distance:
                race_reference = {
                    "activity_id": row["id"],
                    "date": day.isoformat(),
                    "source": "garmin_activity",
                    "duration_s": timer,
                    "pace_s_per_km": rounded(1000 * timer / distance),
                } | {key: metrics[key] for key in ("heart_rate_bpm", "power_w") if metrics.get(key)}
        lt1_checks: dict[str, Any] = {}
        lt2_checks: dict[str, Any] = {}
        aerobic.extend(
            reading_with_weight(item, weights)
            for item in aerobic_observations(row, zone, lt1_checks)
        )
        item, reason = threshold_observation(row, zone, lt2_checks)
        lt2_checks["reason"] = reason or "eligible"
        if item:
            hard.append(reading_with_weight(item, weights))
            lt2_checks["effort"] = item["effort"]
            lt2_checks["measurements"] = {
                key: item[key]
                for key in ("heart_rate_bpm", "pace_s_per_km", "power_w")
                if key in item
            }
        elif recent:
            excluded[reason] = excluded.get(reason, 0) + 1
            if reason == "outside_sustained_test_duration" and len(field_tests_outside_window) < 8:
                metrics = json.loads(row["metrics"] or "{}")
                field_tests_outside_window.append(
                    {
                        "activity_id": row["id"],
                        "date": day.isoformat(),
                        "timer_s": metrics.get("timer_s"),
                    }
                )
        if recent and len(diagnostics) < 100:
            diagnostics.append(
                {
                    "activity_id": row["id"],
                    "date": day.isoformat(),
                    "lt1": lt1_checks,
                    "lt2": lt2_checks,
                }
            )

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
    if race_reference and lt2["status"] == "insufficient_data":
        lt2["race_reference"] = race_reference
    if field_tests_outside_window and lt2["status"] != "estimated":
        lt2["field_tests_outside_duration"] = field_tests_outside_window
    for key, threshold in (("lt1", lt1), ("lt2", lt2)):
        evidence = {item["activity_id"] for item in threshold["supporting_activities"]}
        for item in diagnostics:
            if item["activity_id"] in evidence:
                item[key]["reason"] = (
                    "corroborating_race"
                    if item[key].get("effort") == "long_race"
                    else "supporting_estimate"
                )
    with store.db:
        store.set_meta(
            CACHE_KEY,
            compact(
                {
                    "revision": revision,
                    "recent_runs": recent_runs,
                    "activity_diagnostics": diagnostics,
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
        "recent_runs": saved.get("recent_runs"),
        "activity_diagnostics": saved.get("activity_diagnostics", []),
    }
    for key in ("lt1", "lt2"):
        points = saved.get("history", {}).get(key, {})
        result[key]["history"] = [
            item
            for day, item in sorted(points.items())
            if start and end and start.isoformat() <= day <= end.isoformat()
        ]
    return result
