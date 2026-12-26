from datetime import UTC, datetime

import pytest

from garmin_run_analyzer.config import Config
from garmin_run_analyzer.garmin import Activity
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.route_segments import geometry, segment_rows, workout_phases
from garmin_run_analyzer.routes import METRES_PER_DEGREE
from garmin_run_analyzer.store import open_store

START = int(datetime(2026, 12, 26, 12, tzinfo=UTC).timestamp())


def north(metres, seconds):
    return 52 + metres / METRES_PER_DEGREE, 5.0, START + seconds


def test_stored_route_paginates_for_non_running_sports_and_preserves_breaks(tmp_path):
    route = [[north(0, 0), north(240, 40)], [north(500, 60), north(562, 80)]]
    with open_store(tmp_path, write=True) as store, store.db:
        for activity_id, kind in ((1, "gravel_cycling"), (2, "indoor_rowing"), (3, "walking")):
            store.discover_activity(
                Activity(activity_id, kind, datetime.fromtimestamp(START, UTC), {}), START
            )
        store.save_route(1, route)
        store.save_route(2, route)
        assert store.has_activity_route(1)
        assert not store.has_activity_route(3)

    reports = RunReports(Config(data=tmp_path))
    page = reports.get_activity_route_segments(1, limit=2)
    assert page["status"] == "ok" and page["next_offset"] == 2
    assert [row["distance_m"] for row in page["segments"]] == [100, 100]
    assert page["segments"][0]["bearing_deg"] == 0
    assert page["segments"][0]["start"] == ["2026-12-26T12:00:00+00:00", 52, 5]
    second = reports.get_activity_route_segments(1, offset=page["next_offset"])
    assert [row["distance_m"] for row in second["segments"]] == [40, 62]
    assert second["next_offset"] is None
    assert reports.get_activity_route_segments(2)["status"] == "indoor_activity"
    assert reports.get_activity_route_segments(3)["status"] == "gps_unavailable"
    assert reports.get_activity_route_segments(4)["status"] == "activity_not_found"
    assert (
        reports.get_activity_route_segments(1, aggregation="workout_phase")["status"]
        == "workout_phases_unavailable"
    )
    km = reports.get_activity_route_segments(1, aggregation="kilometer")
    assert km["segment_length_m"] == 1000
    assert [row["distance_m"] for row in km["segments"]] == [240, 62]


def test_route_filters_jitter_and_avoids_bearing_for_reversals():
    assert not list(geometry([[north(0, 0), north(2, 1), north(1, 21)]], 100, []))
    assert not list(geometry([[north(0, 0), north(6, 30)]], 100, []))
    rows = list(segment_rows([[north(0, 0), north(50, 20), north(0, 40)]], START, {}, {}, 200, []))
    assert rows[0]["distance_m"] == 100
    assert rows[0]["straightness"] == 0
    assert rows[0]["bearing_deg"] is None
    assert "heart_rate_bpm" not in rows[0]


def test_phases_split_geometry_at_recorded_times_and_use_sensor_coverage():
    analysis = {
        "matched_laps": [{"step": 2, "offset_s": 5, "elapsed_s": 20}],
        "elevation": {"0": 100, "10": 110, "20": 112},
        "elevation_bin_s": 10,
    }
    payload = {
        "time_series": {
            "bin_s": 10,
            "bins": [
                {
                    "offset_s": 10,
                    "values": {"heart_rate_bpm": 150, "power_w": 0},
                    "covered_s": {"heart_rate_bpm": 10, "power_w": 5},
                },
            ],
        }
    }
    rows = list(
        segment_rows(
            [[north(0, 0), north(180, 30)]],
            START,
            payload,
            analysis,
            None,
            workout_phases(analysis, START),
        )
    )
    assert [row["distance_m"] for row in rows] == [30, 120, 30]
    phase = rows[1]
    assert phase["workout_step_index"] == 2
    assert phase["start"][0] == "2026-12-26T12:00:05+00:00"
    assert phase["end"][0] == "2026-12-26T12:00:25+00:00"
    assert phase["heart_rate_bpm"] == 150
    assert phase["heart_rate_bpm_coverage"] == 0.5
    assert phase["power_w"] == 0
    assert phase["power_w_coverage"] == 0.25
    assert phase["elevation_change_m"] == 12
    assert phase["pace_s_per_km"] == pytest.approx(166.7)


def test_bearing_and_distance_wrap_across_the_antimeridian():
    rows = list(
        segment_rows([[(0, 179.999, START), (0, -179.999, START + 40)]], START, {}, {}, 100, [])
    )
    assert [row["distance_m"] for row in rows] == [100, 100, 22.4]
    assert all(row["bearing_deg"] == 90 for row in rows)
