import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from test_worker import AnalysisSource, Clock
from test_workouts import setup

from garmin_run_analyzer import friel
from garmin_run_analyzer.config import AthleteProfile, Config
from garmin_run_analyzer.fitness import fitness_indicators, pace_zone_reference
from garmin_run_analyzer.garmin import Run
from garmin_run_analyzer.planner_review import performance_summary
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.worker import Worker

START = datetime(2026, 9, 28, 8, tzinfo=UTC)
NOW = START + timedelta(days=70)
KEY = "workouts_running_threshold"


def save_run(store, ident, day, **extra):
    start = START + timedelta(days=day)
    store.discover(Run(ident, "running", start, {"timer_s": 100}), NOW.timestamp())
    store.save_training_analysis(
        ident,
        NOW.timestamp(),
        {
            "status": "complete",
            "heart_rate_time": {"140": 100},
            "heart_rate_timer_s": 100,
            "workouts": [],
            "errors": {},
            **extra,
        },
    )


def test_local_backfill_resumes_during_garmin_block_and_reacts_to_better_inputs(
    tmp_path, monkeypatch
):
    cfg = Config(data=tmp_path)
    source = AnalysisSource()
    clock = Clock(NOW)
    monkeypatch.setattr(friel, "BATCH_SIZE", 5)
    with open_store(tmp_path, write=True) as store, store.db:
        store.set_meta("listing_error", "garmin_http_401")
        for ident in range(1, 15):
            save_run(store, ident, 2 * (ident - 1), friel_backfill=1)
        store.set_meta(KEY, json.dumps({"points": {"2026-11-02": {"threshold_hr": 180}}}))
        for _ in range(3):
            Worker(cfg, store, source, lambda _: None, clock).backfill_analyses()
        assert store.analysis_progress()["zones_without_threshold"] == 14
        store.set_meta(KEY, json.dumps({"points": {"2026-09-27": {"threshold_hr": 160}}}))
        Worker(cfg, store, source, lambda _: None, clock).backfill_analyses()
        assert store.analysis_progress()["zones_estimated"] == 5
    with open_store(tmp_path, write=True) as store:
        for _ in range(2):
            Worker(cfg, store, source, lambda _: None, clock).backfill_analyses()
        assert store.analysis_progress()["zones_estimated"] == 14
        before = store.training_analysis(14)
        assert "friel_backfill" not in before
        assert before["friel"]["source"] == "garmin_connect"
        assert before["friel"]["seconds"] == [0, 100, 0, 0, 0, 0, 0]
        changes = store.db.total_changes
        Worker(cfg, store, source, lambda _: None, clock).backfill_analyses()
        assert store.db.total_changes == changes
        manual = replace(
            cfg, athlete=AthleteProfile(threshold_bpm=150, threshold_from=date(2026, 10, 1))
        )
        for _ in range(3):
            Worker(manual, store, source, lambda _: None, clock).backfill_analyses()
        assert store.analysis_progress()["zones_estimated"] == 2
        assert store.analysis_progress()["zones_complete"] == 14
        assert store.training_analysis(14)["friel"]["seconds"] == [0, 0, 100, 0, 0, 0, 0]
        assert not source.calls and not source.downloads


def test_newer_activity_beats_older_connect_for_web_and_mcp(tmp_path):
    service, _ = setup(tmp_path)
    zone = ZoneInfo(service.cfg.timezone)
    with open_store(tmp_path, write=True) as store, store.db:
        save_run(store, 1, 1, activity_lthr=161, threshold_speed_mps=4)
        save_run(store, 2, 2)
        points = {
            "2026-09-28": {"threshold_hr": 153, "threshold_speed": 3.5},
            "2026-10-01": {"threshold_hr": 180, "threshold_speed": 5},
        }
        store.set_meta(KEY, json.dumps({"points": points}))
        friel.refresh_zones(store, service.cfg, NOW.timestamp())
        assert store.training_analysis(2)["friel"]["lthr_bpm"] == 161
        start = START + timedelta(days=2)
        assert pace_zone_reference(store, start.timestamp(), zone, None) == (
            4,
            date(2026, 9, 29),
            "garmin_activity",
        )
        current = fitness_indicators(service.cfg, store, "running", start.date())["current"]
        assert current["threshold_hr"]["value"] == 161 and current["threshold_pace"]["value"] == 250
        points["2026-09-30"] = {"threshold_hr": 165, "threshold_speed": 3.2}
        store.set_meta(KEY, json.dumps({"points": points}))
        friel.refresh_zones(store, service.cfg, NOW.timestamp())
        assert store.training_analysis(1)["friel"]["confidence"] == "recorded"
        assert store.training_analysis(2)["friel"]["lthr_bpm"] == 165
        rows = store.activities_between(START.timestamp(), NOW.timestamp())
        summary = performance_summary(service, store, rows, START.date(), start.date())
        assert summary["threshold_pace"] == {
            "source": "garmin_connect",
            "effective": "2026-09-30",
            "confidence": "estimated",
            "pace_s_per_km": 312.5,
        }
        assert summary["lactate_threshold"]["effective"] == "2026-09-30"


def test_activity_changes_and_method_upgrade_refresh_stale_histograms(tmp_path, monkeypatch):
    cfg = Config(data=tmp_path)
    with open_store(tmp_path, write=True) as store, store.db:
        save_run(store, 1, 1)
        save_run(store, 2, 2)
        friel.refresh_zones(store, cfg, NOW.timestamp())
        save_run(store, 1, 1, activity_lthr=160)
        friel.refresh_zones(store, cfg, NOW.timestamp())
        second = store.training_analysis(2)
        assert second["friel"]["source"] == "garmin_history"
        second["heart_rate_time"] = {"180": 80}
        store.save_training_analysis(2, NOW.timestamp(), second)
        friel.refresh_zones(store, cfg, NOW.timestamp())
        assert store.training_analysis(2)["friel"]["seconds"][-1] == 80
        store.db.execute(
            "UPDATE training_analysis SET payload=json_set(payload,'$.friel.seconds[6]',0) WHERE activity_id=2"
        )
        monkeypatch.setattr(friel, "METHOD_VERSION", 2)
        friel.refresh_zones(store, cfg, NOW.timestamp())
        assert store.training_analysis(2)["friel"]["seconds"][-1] == 80
