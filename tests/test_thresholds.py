from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aerobic_data import Plan, store_run
from test_dashboard import configure, request
from test_workouts import NOW, setup

from garmin_run_analyzer.config import AppError, Config
from garmin_run_analyzer.garmin_threshold import (
    THRESHOLD_META,
    latest_threshold,
    refresh_garmin_threshold,
    saved_garmin_threshold,
    threshold_history,
)
from garmin_run_analyzer.local_threshold import (
    CACHE_KEY,
    aerobic_observations,
    estimate_lt1,
    estimate_lt2,
    intensity_domains,
    refresh_local_thresholds,
    sustained_effort,
    threshold_observation,
)
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.planner_review import coaching_context
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.util import compact

ZONE = ZoneInfo("Europe/Amsterdam")
TODAY = NOW.date()
DATES = ("2026-11-17", "2026-11-19", "2026-11-21")


def test_garmin_threshold_shapes_keep_independent_dates_and_real_units():
    raw = {
        "heart_rate": [
            {
                "from": "2026-11-19",
                "until": "2026-11-29",
                "updatedDate": "2026-11-20",
                "series": "running",
                "value": 173,
                "secret": "ignored",
            },
            {"from": "2026-11-25", "series": "cycling", "value": 155},
        ],
        "speed": [None, {"updatedDate": "2026-11-17T09:10:00", "series": "RUNNING", "value": 0.4}],
        "power": [
            {"from": "2026-11-19", "series": "running", "value": 312},
            {"calendarDate": "2027-01-01", "value": 1000},
        ],
    }
    assert threshold_history(raw, date(2026, 11, 1), TODAY) == {
        "2026-11-17": {"threshold_speed": 4},
        "2026-11-19": {"threshold_hr": 173, "threshold_power": 312},
    }
    latest = {
        "speed_and_heart_rate": {"calendarDate": "2026-11-17", "speed": 0.4, "heartRate": 179},
        "power": {
            "sport": "RUNNING",
            "calendarDate": TODAY.isoformat(),
            "ftpCreateTime": "2026-11-19T23:10:00Z",
            "weightCreateTime": "2026-11-21T08:00:00Z",
            "functionalThresholdPower": 312,
            "powerToWeight": 4.2,
        },
    }
    assert latest_threshold(latest, ZONE, TODAY) == {
        "2026-11-17": {"threshold_speed": 4},
        "2026-11-20": {
            "threshold_power": 312,
            "threshold_power_per_kg": 4.2,
            "weight_date": "2026-11-21",
        },
    }
    assert not latest_threshold(
        {"power": {"calendarDate": TODAY.isoformat(), "powerToWeight": 4.2}}, ZONE, TODAY
    )
    with pytest.raises(AppError, match="garmin_threshold_invalid_response"):
        threshold_history({"speed": "invalid"}, date(2026, 11, 1), TODAY)


def test_sync_persists_history_incrementally_and_preserves_partial_success(tmp_path):
    service, client = setup(tmp_path)
    calls = []

    def retrieve(**kwargs):
        calls.append(kwargs)
        if kwargs:
            return {
                "heart_rate": [{"calendarDate": "2026-11-19", "value": 173}],
                "speed": [{"calendarDate": "2026-11-17", "value": 0.4}],
                "power": [],
            }
        raise AppError("workout_garmin_unavailable", status=503)

    client.get_lactate_threshold = retrieve
    with pytest.raises(AppError):
        refresh_garmin_threshold(service)
    refresh_garmin_threshold(service)
    assert len(calls) == 2 and calls[0]["start_date"] == TODAY - timedelta(days=364)
    service.clock = lambda: NOW + timedelta(days=1, seconds=1)
    with pytest.raises(AppError):
        refresh_garmin_threshold(service)
    assert calls[2]["start_date"] == TODAY - timedelta(days=14)
    with open_store(tmp_path) as store:
        assert saved_garmin_threshold(store)["points"]["2026-11-19"]["threshold_hr"] == 173


def test_upgrade_reloads_discarded_garmin_history_and_keeps_saved_power(tmp_path, monkeypatch):
    service, client = setup(tmp_path)
    service.meta(f"{THRESHOLD_META}_attempt", str(NOW.timestamp()))
    service.meta(
        THRESHOLD_META,
        compact(
            {
                "history_through": TODAY.isoformat(),
                "history_fetched_at": NOW.timestamp(),
                "points": {"2026-09-11": {"threshold_power": 330, "threshold_power_per_kg": 4.4}},
            }
        ),
    )
    calls = []

    def retrieve(**kwargs):
        calls.append(kwargs)
        if not kwargs:
            return {"speed_and_heart_rate": {}, "power": {}}
        return {
            "heart_rate": [
                {
                    "from": "2026-10-28",
                    "updatedDate": "2026-10-30",
                    "series": "running",
                    "value": 165,
                }
            ],
            "speed": [{"from": "2026-10-29", "series": "running", "value": 0.4}],
            "power": [],
        }

    client.get_lactate_threshold = retrieve
    refresh_garmin_threshold(service)
    assert calls[0]["start_date"] == TODAY - timedelta(days=364)
    refresh_garmin_threshold(service)
    assert len(calls) == 2
    indicators = RunReports(service.cfg, clock=lambda: NOW).get_performance_history(
        "running", None, None, None
    )["fitness_indicators"]["garmin_threshold"]
    assert indicators["current"]["threshold_hr"]["date"] == "2026-10-28"
    assert indicators["current"]["threshold_pace"]["value"] == 250
    assert indicators["history"]["threshold_pace"][0]["date"] == "2026-10-29"
    assert indicators["current"]["threshold_power"]["relative_power"]["value"] == 4.4
    assert indicators["history_error"] is None

    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        body = request(server, "/performance?lang=en")[2]
        assert "165 bpm" in body and "4:10 /km" in body and "4.40 W/kg" in body
        assert 'id="threshold-pace-history"' in body

    service.clock = lambda: NOW + timedelta(days=1, seconds=1)
    client.get_lactate_threshold = lambda **kwargs: {"speed": "invalid"} if kwargs else {}
    refresh_garmin_threshold(service)
    with open_store(tmp_path) as store:
        saved = saved_garmin_threshold(store)
        assert saved["points"]["2026-10-28"]["threshold_hr"] == 165
        assert saved["history_error"] == "garmin_threshold_invalid_response"
    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/performance?lang=en")[2]
        assert "The last Garmin threshold history sync failed." in page and "165 bpm" in page


def bins(duration, speed, bpm, *, drift=0, power=320):
    readings = []
    for offset in range(0, duration, 60):
        metrics = {
            "speed_mps": speed,
            "heart_rate_bpm": bpm + (drift if offset >= duration // 2 else 0),
        }
        if power is not None:
            metrics["power_w"] = power
        readings.append(
            {"offset_s": offset, "values": metrics, "covered_s": dict.fromkeys(metrics, 60)}
        )
    return readings


def steady_row(readings, *, race=False, duration=2820, kind="road_running", elapsed=None):
    return {
        "id": 100,
        "kind": kind,
        "started": NOW.timestamp(),
        "bin_s": 60,
        "race": race,
        "workouts": None,
        "matched_laps": None,
        "laps": None,
        "interval_workout": False,
        "metrics": compact(
            {
                "timer_s": duration,
                "elapsed_s": duration if elapsed is None else elapsed,
                "distance_m": duration * 3,
                "elevation_gain_m": 10,
                "elevation_loss_m": 10,
            }
        ),
        "bins": compact(readings),
    }


def test_effort_quality_rejects_short_intervals_terrain_pauses_and_missing_fit():
    row = steady_row(bins(1800, 4, 170), race=True, duration=1800)
    estimate, _ = threshold_observation(row, ZONE)
    assert estimate["pace_s_per_km"] == 250 and estimate["power_w"] == 320
    uninterrupted = bins(1800, 4, 170, power=None)
    result, _ = threshold_observation(steady_row(uninterrupted, race=True, duration=1800), ZONE)
    assert "power_w" not in result
    assert sustained_effort(uninterrupted[1:], 60, 0, 1800, 1200) is None
    uninterrupted[0]["covered_s"]["heart_rate_bpm"] = 0
    assert sustained_effort(uninterrupted, 60, 0, 1800, 1200) is None
    uninterrupted[20]["covered_s"]["heart_rate_bpm"] = 0
    pace_only, _ = threshold_observation(steady_row(uninterrupted, race=True, duration=1800), ZONE)
    estimated = estimate_lt2([pace_only], TODAY, {})
    assert estimated["current"]["pace_s_per_km"] == 250
    assert "heart_rate_bpm" not in estimated["current"]
    assert "insufficient_heart_rate_coverage" in estimated["limitations"]
    for values, reason in (
        ({"kind": "trail_running"}, "unsuitable_terrain"),
        ({"elapsed": 1880}, "interrupted_effort"),
        ({"duration": 900}, "outside_sustained_test_duration"),
    ):
        args = {"race": True, "duration": 1800} | values
        assert threshold_observation(steady_row(bins(1800, 4, 170), **args), ZONE) == (None, reason)
    workout = row | {
        "race": False,
        "workouts": compact([{"steps": [{"index": 1, "intensity": "INTERVAL"}]}]),
        "matched_laps": compact(
            [
                {"step": 1, "offset_s": 0, "elapsed_s": 900, "timer_s": 900},
                {"step": 1, "offset_s": 900, "elapsed_s": 900, "timer_s": 900},
            ]
        ),
    }
    supporting, _ = threshold_observation(workout, ZONE)
    assert supporting["effort"] == "continuous_workout"
    assert estimate_lt2([supporting], TODAY, {})["status"] == "insufficient_data"


def test_lt2_uses_the_single_matched_work_block_of_a_marked_time_trial():
    warmup = bins(900, 2.8, 135)
    timed = bins(2400, 4, 170)  # 40-minute time trial.
    cooldown = bins(900, 2.8, 143)
    for offset, readings in ((900, timed), (3300, cooldown)):
        for item in readings:
            item["offset_s"] += offset
    row = steady_row(warmup + timed + cooldown, race=True, duration=4200) | {
        "workouts": compact(
            [
                {
                    "steps": [
                        {"index": 0, "intensity": "WARMUP"},
                        {"index": 1, "intensity": "ACTIVE"},
                        {"index": 2, "intensity": "COOLDOWN"},
                    ]
                }
            ]
        ),
        "matched_laps": compact([{"step": 1, "offset_s": 900, "elapsed_s": 2400, "timer_s": 2400}]),
    }
    observation, _ = threshold_observation(row, ZONE)
    assert observation["duration_s"] == 2400
    assert observation["pace_s_per_km"] == 250
    assert observation["heart_rate_bpm"] == 170
    assert estimate_lt2([observation], TODAY, {})["confidence"] == "low"
    unmarked, _ = threshold_observation(row | {"race": False}, ZONE)
    assert estimate_lt2([unmarked], TODAY, {})["status"] == "insufficient_data"


def test_lt2_joins_auto_laps_and_confirms_a_tempo_block_without_workout_labels():
    warmup = bins(600, 2.8, 131)
    work = bins(1800, 3.6, 160)
    cooldown = bins(600, 2.9, 144)
    for offset, readings in ((600, work), (2400, cooldown)):
        for item in readings:
            item["offset_s"] += offset
    auto_laps = [(0, 600, 2.8), (2400, 600, 2.9)]
    auto_laps += [(600 + 280 * index, 280, 3.6) for index in range(6)]
    auto_laps.append((2280, 120, 3.6))
    laps = [
        {
            "offset_s": start,
            "metrics": {"elapsed_s": duration, "timer_s": duration, "speed_mps": speed},
        }
        for start, duration, speed in auto_laps
    ]
    steps = [
        {"index": 1, "intensity": "ACTIVE", "duration_type": "TIME"},
        {"index": 2, "intensity": "ACTIVE", "duration_type": "REPEAT_UNTIL_STEPS_CMPLT"},
    ]
    matched = [
        {"offset_s": start, "elapsed_s": duration, "timer_s": duration, "step": 1}
        for start, duration, speed in auto_laps
        if speed == 3.6
    ]
    row = steady_row(warmup + work + cooldown, duration=3000) | {
        "laps": compact(laps),
        "workouts": compact([{"steps": steps}]),
        "matched_laps": compact(matched),
    }
    checked = {}
    linked, _ = threshold_observation(row, ZONE, checked)
    assert linked["duration_s"] == 1800 and linked["effort"] == "threshold_workout"
    assert linked["heart_rate_bpm"] == 160 and checked["work_blocks_s"] == [1800]
    assert not linked["threshold_intent"]
    detected, _ = threshold_observation(row | {"matched_laps": compact(matched[2:4])}, ZONE)
    assert detected["recognition"] == "fit_recorded_laps"
    assert detected["duration_s"] == 1800
    first = linked | {"activity_id": 1, "date": DATES[0]}
    second = detected | {"activity_id": 2, "date": DATES[1]}
    assert estimate_lt2([second, first], TODAY, {})["status"] == "insufficient_data"
    race = linked | {
        "activity_id": 3,
        "date": DATES[2],
        "effort": "long_race",
        "heart_rate_bpm": 165,
    }
    result = estimate_lt2([race, second, first], TODAY, {})
    assert result["current"]["heart_rate_bpm"] == 160
    assert result["observed_ranges"]["heart_rate_bpm"] == [160, 160]
    assert result["supporting_activity_count"] == 3 and result["confidence"] == "low"
    broken = row | {"laps": None, "matched_laps": compact(matched[:2] + matched[3:])}
    assert threshold_observation(broken, ZONE)[0] is None


def test_lt2_provisional_estimate_uses_repeated_recorded_threshold_workouts():
    def workout_row(
        name: str, *, length: int = 600, recovery: int = 120, last_hr: int = 164
    ) -> dict:
        readings = []
        laps = []
        for index, heart in enumerate((162, 163, last_hr)):
            offset = index * (length + recovery)
            work = bins(length, 3.6, heart)
            for item in work:
                item["offset_s"] += offset
            readings.extend(work)
            split = length - 75
            laps.extend(
                [
                    {"step": 1, "offset_s": offset, "elapsed_s": split, "timer_s": split},
                    {"step": 1, "offset_s": offset + split, "elapsed_s": 75, "timer_s": 75},
                ]
            )
        return steady_row(readings, duration=laps[-1]["offset_s"] + laps[-1]["elapsed_s"]) | {
            "workouts": compact([{"name": name, "steps": [{"index": 1, "intensity": "INTERVAL"}]}]),
            "matched_laps": compact(laps),
        }

    observation, _ = threshold_observation(workout_row("Drempel 3 × 10 min"), ZONE)
    assert observation["duration_s"] == 1800 and observation["effort"] == "threshold_workout"
    first = observation | {"activity_id": 1, "date": DATES[0], "heart_rate_bpm": 162}
    second = observation | {"activity_id": 2, "date": DATES[1], "heart_rate_bpm": 164}
    assert estimate_lt2([first], TODAY, {})["status"] == "insufficient_data"
    assert (
        estimate_lt2([first, second | {"date": DATES[0]}], TODAY, {})["status"]
        == "insufficient_data"
    )
    assert (
        estimate_lt2([first, second | {"heart_rate_bpm": 172}], TODAY, {})["status"]
        == "insufficient_data"
    )
    result = estimate_lt2([second, first], TODAY, {})
    assert result["status"] == "provisional" and result["confidence"] == "low"
    assert result["method"] == "repeated_threshold_workouts"
    assert result["current"]["heart_rate_bpm"] == 163
    assert result["current"]["pace_s_per_km"] == pytest.approx(277.778)
    assert result["observed_ranges"]["heart_rate_bpm"] == [162, 164]
    assert "power_w_kg" not in result["current"]
    race = observation | {"activity_id": 3, "date": DATES[2], "effort": "race_or_time_trial"}
    assert estimate_lt2([race, second, first], TODAY, {})["current"] == race
    short, _ = threshold_observation(workout_row("Drempel 3 × 6 min", length=360), ZONE)
    assert short["effort"] == "short_threshold_workout"
    long, _ = threshold_observation(
        steady_row(bins(4290, 3.55, 162), race=True, duration=4290), ZONE
    )
    assert long["effort"] == "long_race"
    long |= {"activity_id": 4, "date": DATES[0]}
    short |= {"activity_id": 5, "date": DATES[1]}
    for evidence in ([short], [long], [short, short | {"date": DATES[0], "activity_id": 6}]):
        assert estimate_lt2(evidence, TODAY, {})["status"] == "insufficient_data"
    mixed = estimate_lt2([short, long], TODAY, {})
    assert mixed["method"] == "long_race_and_threshold_workout"
    assert mixed["status"] == "provisional" and mixed["confidence"] == "low"
    assert mixed["current"]["pace_s_per_km"] == short["pace_s_per_km"]
    assert mixed["supporting_activity_count"] == 2
    assert estimate_lt2([race, short, long], TODAY, {})["confidence"] == "low"
    for row in (
        workout_row("Threshold 3 × 5 min", length=300),
        workout_row("Threshold 3 × 10 min", recovery=240),
        workout_row("Threshold 3 × 10 min", last_hr=174),
    ):
        assert threshold_observation(row, ZONE)[0] is None
    easy, _ = threshold_observation(workout_row("Easy aerobics"), ZONE)
    assert estimate_lt2([easy, long], TODAY, {})["status"] == "insufficient_data"


def test_lt1_uses_repeated_intensities_and_accepts_progressive_steady_blocks():
    first = bins(2760, 3.2, 135)
    second = bins(2400, 3.55, 144, drift=10)
    for item in second:
        item["offset_s"] += 2760
    progressive = steady_row(first + second, duration=5160)
    efforts = aerobic_observations(progressive, ZONE)
    assert len(efforts) == 2 and efforts[0]["decoupling_pct"] == 0
    assert efforts[1]["decoupling_pct"] >= 5
    assert not aerobic_observations(steady_row(first, duration=2760, elapsed=2850), ZONE)
    assert estimate_lt1(efforts, TODAY)["status"] == "insufficient_data"
    copies = [
        item | {"activity_id": identifier, "date": day}
        for identifier, day in enumerate(DATES, 1)
        for item in efforts
    ]
    assert (
        estimate_lt1([item for item in copies if item["decoupling_pct"] == 0], TODAY)["status"]
        == "insufficient_data"
    )
    lt1 = estimate_lt1(copies, TODAY)
    assert lt1["confidence"] == "moderate" and lt1["status"] == "provisional"
    assert lt1["observed_ranges"]["heart_rate_bpm"] == [135, 149]
    assert "power_w" not in lt1["current"]  # Power did not meaningfully separate the intensities.
    lt2 = {"confidence": "moderate", "current": {"heart_rate_bpm": 167, "pace_s_per_km": 250}}
    assert intensity_domains(lt1, lt2)["status"] == "indicative"
    lt2["current"]["heart_rate_bpm"] = 130
    assert intensity_domains(lt1, lt2) == {"status": "inconsistent", "metrics": ["heart_rate_bpm"]}


def test_lt1_finds_a_later_steady_block_and_groups_nearby_heart_rates():
    # The first minutes after the six-minute skip are still part of the warm-up.
    warmup = bins(900, 2.5, 120)
    steady = bins(2400, 3.2, 134)
    for item in steady:
        item["offset_s"] += 900
    observations = aerobic_observations(steady_row(warmup + steady, duration=3300), ZONE)
    assert len(observations) == 1
    assert observations[0]["offset_s"] > 360
    low = observations[0] | {"heart_rate_bpm": 134, "decoupling_pct": 1}
    high = low | {"heart_rate_bpm": 144, "speed_mps": 3.5, "decoupling_pct": 6}
    samples = [
        low | {"activity_id": 1, "date": DATES[0]},
        low | {"activity_id": 2, "date": DATES[1], "heart_rate_bpm": 135},
        high | {"activity_id": 3, "date": DATES[0]},
        high | {"activity_id": 4, "date": DATES[1], "heart_rate_bpm": 145},
    ]
    estimate = estimate_lt1(samples, TODAY)
    assert estimate["status"] == "provisional"
    assert estimate["observed_ranges"]["heart_rate_bpm"] == [134.5, 144.5]
    samples[3]["date"] = DATES[0]
    assert estimate_lt1(samples, TODAY)["status"] == "insufficient_data"
    contrast = high | {"activity_id": 5, "date": DATES[2]}
    provisional = estimate_lt1([*samples[:2], contrast], TODAY)
    assert provisional["status"] == "provisional" and provisional["confidence"] == "low"
    assert provisional["observed_ranges"]["heart_rate_bpm"] == [134.5, 144]
    assert "higher_drift_has_only_one_observation" in provisional["limitations"]
    assert "power_w" not in provisional["current"]
    contradictory = contrast | {"activity_id": 6, "date": DATES[1], "decoupling_pct": 1}
    missing = estimate_lt1([*samples[:2], contrast, contradictory], TODAY)
    assert missing["status"] == "insufficient_data" and len(missing["candidate_efforts"]) == 4


def test_missing_local_estimates_report_coverage_and_exclusion_in_dashboard(tmp_path, monkeypatch):
    service, _ = setup(tmp_path)
    start = NOW - timedelta(days=1)
    store_run(service.cfg, 91, start, Plan([(6510, 3.2, 166)], kind="road_running"))
    store_run(service.cfg, 92, start, Plan([(4290, 3.52, 163)], kind="road_running"))
    store_run(service.cfg, 93, start, Plan([(2820, 2.85, 133)], kind="road_running"))
    store_run(
        service.cfg, 94, start - timedelta(days=1), Plan([(2820, 2.90, 138)], kind="road_running")
    )
    with open_store(tmp_path, write=True) as store, store.db:
        for identifier in (91, 92):
            prior = store.training_analysis(identifier)
            store.save_training_analysis(identifier, start.timestamp(), prior | {"race": True})
        refresh_local_thresholds(store, ZONE, TODAY)
    reports = RunReports(service.cfg, clock=lambda: NOW)
    selected = reports.get_performance_history("running", None, None, None)["fitness_indicators"]
    local = selected["local_thresholds"]
    assert local["recent_runs"] == 4
    assert local["lt1"]["eligible_effort_count"] == 2
    assert local["lt1"]["steady_reference"]["observed_ranges"]["heart_rate_bpm"] == pytest.approx(
        [133, 138], abs=0.1
    )
    assert local["lt2"]["excluded_activities"]["outside_sustained_test_duration"] == 1
    assert local["lt2"]["field_tests_outside_duration"][0]["timer_s"] == 6510
    assert local["lt2"]["race_reference"]["duration_s"] == 4290
    assert local["lt2"]["race_reference"]["activity_id"] == 92
    assert "current" not in local["lt1"] and "current" not in local["lt2"]
    assert local["domains"] == {"status": "insufficient_data"}
    row = next(item for item in local["activity_diagnostics"] if item["activity_id"] == 91)
    assert row["lt2"]["reason"] == "outside_sustained_test_duration"
    assert row["lt2"]["timer_s"] == 6510 and row["lt2"]["maximum_timer_s"] == 5400
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        body = request(server, "/performance?lang=en")[2]
        assert "Runs reviewed in the last 90 days" in body
        assert "Usable 40-minute blocks for LT1" in body
        assert "Race or time trial outside the usable duration range" in body
        assert "Durations of excluded races and time trials" in body and "/runs/91" in body
        assert "Aerobic endurance reference" in body and "133–138 bpm" in body
        assert "Race reference" in body and "/runs/92" in body
        assert "Activity diagnostics" in body and "1:30:00" in body


def seed_thresholds(config: Config) -> None:
    for offset in range(6):
        intensity = offset % 2
        speed = 3.2 if intensity == 0 else 3.55
        first_hr, second_hr = (135, 135) if intensity == 0 else (144, 154)
        store_run(
            config,
            20 + offset,
            datetime(2026, 11, 10 + offset, 9, tzinfo=UTC),
            Plan([(1560, speed, first_hr), (1200, speed, second_hr)], kind="road_running"),
        )
    for identifier, day, speed in ((11, 17, 4), (12, 21, 4.03)):
        start = datetime(2026, 11, day, 9, tzinfo=UTC)
        store_run(config, identifier, start, Plan([(1800, speed, 170)], kind="road_running"))
        with open_store(config.data, write=True) as store, store.db:
            prior = store.training_analysis(identifier)
            store.save_training_analysis(identifier, start.timestamp(), prior | {"race": True})
    with open_store(config.data, write=True) as store, store.db:
        store.set_meta(
            f"workouts_{THRESHOLD_META}",
            compact(
                {
                    "points": {
                        "2026-11-20": {
                            "threshold_hr": 182,
                            "threshold_speed": 4.3,
                            "threshold_power": 390,
                        }
                    }
                }
            ),
        )
        store.save_health(
            [
                (
                    ZONE.key,
                    "2026-11-21",
                    "weight",
                    NOW.timestamp(),
                    compact({"values": {"weight_kg": 70}, "timestamps": {}, "series": {}}),
                )
            ]
        )
        refresh_local_thresholds(store, ZONE, TODAY)


def test_history_is_cached_without_future_leakage_and_website_matches_mcp(tmp_path, monkeypatch):
    service, _ = setup(tmp_path)
    seed_thresholds(service.cfg)
    reports = RunReports(service.cfg, clock=lambda: NOW)
    older = reports.get_performance_history("running", None, "2026-11-01", "2026-11-19")[
        "fitness_indicators"
    ]
    assert older["local_thresholds"]["lt2"]["history"] == []
    early = reports.get_performance_history("running", None, "2026-11-01", "2026-11-13")[
        "fitness_indicators"
    ]
    assert early["local_thresholds"]["lt1"]["history"] == []
    selected = reports.get_performance_history("running", None, "2026-11-05", TODAY.isoformat())[
        "fitness_indicators"
    ]
    lt2 = selected["local_thresholds"]["lt2"]
    lt1 = selected["local_thresholds"]["lt1"]
    assert lt2["current"]["heart_rate_bpm"] == pytest.approx(170, abs=0.2)
    assert lt2["confidence"] == "moderate"
    assert lt2["current"]["weight_date"] == "2026-11-21"
    assert len(lt2["history"]) == 1 and lt2["history"][0]["date"] == "2026-11-21"
    assert len(lt1["history"]) == 1 and lt1["history"][0]["date"] == "2026-11-15"
    assert selected["local_thresholds"]["domains"]["status"] == "indicative"
    assert selected["garmin_threshold"]["current"]["threshold_hr"]["value"] == 182
    assert coaching_context(service, history_days=28)["fitness_indicators"]["running"] == selected
    with open_store(tmp_path, write=True) as store:
        before = store.meta(CACHE_KEY)
        refresh_local_thresholds(store, ZONE, TODAY)
        assert store.meta(CACHE_KEY) == before
        assert store.training_analysis(11)["friel"]["lthr_bpm"] == 170
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        body = request(server, "/performance?lang=en")[2]
        assert "Local LT1" in body and "Local LT2" in body and "Garmin LT2" in body
        assert "170 bpm" in body and "182 bpm" in body and "/runs/12" in body
        home = request(server, "/?lang=en")[2]
        assert "Garmin Connect estimate" in home and "Local LT1" in home
