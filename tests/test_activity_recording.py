import json
import re
from dataclasses import replace
from html import unescape
from zoneinfo import ZoneInfo

from garmin_run_analyzer.activity_recording import activity_distance, recorded_kilometre_laps
from garmin_run_analyzer.dashboard import (
    activity_split_entries,
    activity_split_section,
    activity_zone_bars,
    timeline,
)
from garmin_run_analyzer.fit import FitRun
from garmin_run_analyzer.training import FRIEL_ZONE_LABELS, pace_zone_distribution
from garmin_run_analyzer.web_components import heart_rate_ranges


def recorded_run():
    # First kilometre in five minutes and a faster final 400 m in 100 seconds.
    samples = [(t, t * 10 / 3 if t <= 300 else 1000 + (t - 300) * 4) for t in range(0, 401, 5)]
    return FitRun(
        0,
        {"elapsed_s": 400, "timer_s": 400, "distance_m": 1400},
        [],
        [(t, {"heart_rate_bpm": 138 if t < 300 else 150}) for t, _ in samples],
        [],
        False,
        distances=samples,
        elevations=[(t, 10 + t / 100) for t, _ in samples],
    )


def test_distance_splits_preserve_the_final_fraction_and_measured_statistics():
    fit = recorded_run()
    distance = activity_distance(fit, 60, running=True)
    assert distance["points"]["60"] == 200
    first, last = distance["splits"]
    assert (first["distance_m"], first["elapsed_s"], first["elevation_m"]) == (1000, 300, 3)
    assert (last["distance_m"], last["elapsed_s"], last["elevation_m"]) == (400, 100, 1)
    assert (first["heart_rate_bpm"], last["heart_rate_bpm"]) == (138, 150)
    entries = activity_split_entries({"laps": []}, "running", {"distance_recording": distance})
    view = activity_split_section(entries, "running")
    widths = [float(value) for value in re.findall(r'max="1" value="([^"]+)', view)]
    assert "Tussentijden" in view and "0,40 km" in view
    assert "Langer is sneller" not in view
    assert '<th scope="row" title="1,00 km">1</th><td>5:00</td>' in view
    assert '<th scope="row" title="0,40 km">0,40</th><td>4:10</td>' in view
    assert 0 < widths[0] < widths[1] == 1


def test_running_split_bars_use_the_activity_pace_range_and_keep_ties_equal():
    entries = [
        (index, {"distance_m": 1000, "speed_mps": 1000 / seconds})
        for index, seconds in enumerate((345, 350, 330, 300, 330.2), 1)
    ]
    view = activity_split_section(entries, "running")
    widths = [float(value) for value in re.findall(r'max="1" value="([^"]+)', view)]
    assert 0.3 < widths[1] < widths[0] < widths[2] == widths[4] < widths[3] == 1
    assert widths[3] - widths[1] > 0.6

    near_tie = [(1, {"speed_mps": 1000 / 300}), (2, {"speed_mps": 1000 / 301})]
    view = activity_split_section(near_tie, "running")
    assert re.findall(r'max="1" value="([^"]+)', view) == ["1.00000", "0.93333"]


def test_unreliable_splits_do_not_render_manual_laps_as_kilometres():
    fit = recorded_run()
    interrupted = replace(fit, distances=[(t, m) for t, m in fit.distances if not 200 <= t <= 230])
    assert "splits" not in activity_distance(interrupted, 60, running=True)
    paused = replace(fit, summary={**fit.summary, "timer_s": 360})
    assert "splits" not in activity_distance(paused, 60, running=True)
    reset = replace(fit, distances=[*fit.distances[:-1], (400, 20)])
    assert activity_distance(reset, 60, running=True) == {}
    entries = activity_split_entries(
        {
            "laps": [{"index": 1, "offset_s": 0, "metrics": {"distance_m": 750, "timer_s": 240}}],
            "metrics": {"distance_m": {"value": 1500}},
        },
        "running",
        None,
    )
    assert entries == []
    view = activity_split_section(entries, "running")
    assert "Tussentijden" in view and "geen betrouwbare tussentijden" in view
    assert "0,75 km" not in view


def test_only_complete_kilometre_laps_can_supply_legacy_splits():
    laps = [
        {"offset_s": 0, "metrics": {"distance_m": 1001, "timer_s": 300}},
        {"offset_s": 300, "metrics": {"distance_m": 999, "timer_s": 290}},
        {"offset_s": 590, "metrics": {"distance_m": 260, "timer_s": 70}},
    ]
    assert recorded_kilometre_laps(laps, 2260) == [lap["metrics"] for lap in laps]
    assert not recorded_kilometre_laps(laps, 2600)
    assert not recorded_kilometre_laps(laps[1:], 1259)


def test_splits_start_at_the_first_measured_distance():
    fit = recorded_run()
    distance = activity_distance(replace(fit, distances=fit.distances[1:]), 60, running=True)
    assert distance["splits"][0]["distance_m"] == 983.333
    assert distance["splits"][0]["elapsed_s"] == 295


def test_distance_axis_uses_real_samples_and_falls_back_when_a_bin_is_missing():
    payload = {
        "laps": [],
        "time_series": {
            "bin_s": 60,
            "bins": [
                {"offset_s": offset, "values": {"speed_mps": speed}}
                for offset, speed in [(0, 3), (60, 3.2), (120, 4)]
            ],
        },
    }
    recorded = activity_distance(recorded_run(), 60, running=True)

    def chart_data():
        chart, _ = timeline(
            payload,
            "2026-12-12T09:00:00+00:00",
            ZoneInfo("Europe/Amsterdam"),
            analysis={"distance_recording": recorded},
        )
        return json.loads(unescape(re.search(r'data-timeline="([^"]+)', chart)[1]))

    assert chart_data()["distance"] == [0, 200, 400]
    del recorded["points"]["60"]
    assert chart_data()["distance"] == [] and chart_data()["length"] is None


def test_zone_bars_use_recorded_time_and_retain_zeroes():
    view = activity_zone_bars(
        ["Under", "Zone 1", "Zone 2"], heart_rate_ranges([120, 150]), [60, 180, 0]
    )
    assert re.findall(r'<li class="([^"]+)', view) == ["z0", "z1", "z2"]
    assert re.findall(r'max="100" value="([^"]+)', view) == ["25.0000", "75.0000", "0.0000"]
    assert "120–149 bpm" in view and "3:00" in view


def test_pace_zones_use_covered_time_and_assign_threshold_boundaries_once():
    limits, seconds = pace_zone_distribution(
        [(3.1, 25), (3.12, 60), (3.52, 50), (3.8, 15), (4, 45), (4.16, 20), (4.44, 5)],
        4,
    )
    assert limits[3] == 250
    assert seconds == [25, 60, 50, 15, 45, 20, 5]
    html = activity_zone_bars(FRIEL_ZONE_LABELS, [""] * 7, seconds, friel=True)
    assert re.findall(r'<li class="([^"]+)', html) == ["z1", "z2", "z3", "z4", "z5", "z5b", "z5c"]
