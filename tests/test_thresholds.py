from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aerobic_data import Plan, store_run
from conftest import plain_units
from test_dashboard import configure, request
from test_workouts import NOW, setup

from garmin_run_analyzer.config import AppError
from garmin_run_analyzer.garmin_threshold import (
    THRESHOLD_META,
    latest_threshold,
    refresh_garmin_threshold,
    saved_garmin_threshold,
    threshold_history,
)
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.planner_review import coaching_context
from garmin_run_analyzer.store import MIGRATIONS, open_store
from garmin_run_analyzer.util import compact

ZONE = ZoneInfo("Europe/Amsterdam")
TODAY = NOW.date()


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
        assert "Garmin thresholds last synced on" in body
        home = plain_units(request(server, "/?lang=en")[2])
        assert "165 bpm" in home and "4:10 /km" in home and "4.40 W/kg" in home
        assert "Local LT1" not in body and "Local LT2" not in home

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


def test_upgrade_discards_only_local_threshold_cache_and_keeps_garmin_and_endurance(
    tmp_path, monkeypatch
):
    service, _ = setup(tmp_path)
    for identifier, day in ((91, 24), (92, 26)):
        store_run(
            service.cfg,
            identifier,
            datetime(2026, 11, day, 9, tzinfo=UTC),
            Plan([(2820, 3.2, 135)], kind="road_running"),
        )
    saved = {
        "points": {
            "2026-11-20": {"threshold_hr": 162, "threshold_speed": 3.5, "threshold_power": 350},
            "2026-11-23": {"threshold_power_per_kg": 4.77, "weight_date": "2026-11-21"},
        },
        "history_fetched_at": NOW.timestamp(),
    }
    with open_store(tmp_path, write=True) as store, store.db:
        store.set_meta("local_running_thresholds", compact({"history": {"lt1": {}, "lt2": {}}}))
        store.set_meta(f"workouts_{THRESHOLD_META}", compact(saved))
        version = MIGRATIONS.index("DELETE FROM meta WHERE key = 'local_running_thresholds';")
        store.db.execute(f"PRAGMA user_version={version}")
        activity = store.run_payload(91)
        analysis = store.training_analysis(91)
    with open_store(tmp_path, write=True) as store:
        assert store.meta("local_running_thresholds") is None
        assert saved_garmin_threshold(store) == saved
        assert store.run_payload(91) == activity and store.training_analysis(91) == analysis

    reports = RunReports(service.cfg, clock=lambda: NOW)
    performance = reports.get_performance_history("running", "outdoor", None, None)
    coaching = coaching_context(service, history_days=28)
    fitness = performance["fitness_indicators"]
    assert "local_thresholds" not in fitness
    garmin = fitness["garmin_threshold"]
    assert garmin == coaching["fitness_indicators"]["running"]["garmin_threshold"]
    assert "local_thresholds" not in coaching["fitness_indicators"]["running"]
    ratio = garmin["current"]["threshold_power_per_kg"]
    assert ratio["value"] == 4.77 and ratio["date"] == "2026-11-23"
    assert ratio["weight_date"] == "2026-11-21"
    observed = performance["performance"]["endurance_reference"]
    assert (
        observed == coaching["aerobic_efficiency"]["by_surface"]["outdoor"]["endurance_reference"]
    )
    assert observed["activity_count"] == 2 and observed["source"] == "garmin_fit"
    assert set(observed["observed_ranges"]) == {"heart_rate_bpm", "pace_s_per_km", "power_w"}
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        body = request(server, "/performance?lang=en")[2]
        assert "Aerobic endurance reference" in body and "4.77 W/kg" in body
        assert "23 November 2026" in body and "21 November 2026" in body
        assert "Local LT2" not in body and "Activity diagnostics" not in body
