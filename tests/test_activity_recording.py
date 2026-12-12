import json
import re
from dataclasses import replace
from html import unescape
from zoneinfo import ZoneInfo

from garmin_run_analyzer.activity_recording import activity_distance
from garmin_run_analyzer.dashboard import activity_split_section, activity_zone_bars, timeline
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
    view = activity_split_section({"laps": []}, "running", {"distance_recording": distance})
    widths = [float(value) for value in re.findall(r'max="1" value="([^"]+)', view)]
    assert "Kilometersplits" in view and "0,40 km" in view
    assert 0 < widths[0] < widths[1] == 1


def test_unreliable_splits_fall_back_to_recorded_laps():
    fit = recorded_run()
    interrupted = replace(fit, distances=[(t, m) for t, m in fit.distances if not 200 <= t <= 230])
    assert "splits" not in activity_distance(interrupted, 60, running=True)
    paused = replace(fit, summary={**fit.summary, "timer_s": 360})
    assert "splits" not in activity_distance(paused, 60, running=True)
    reset = replace(fit, distances=[*fit.distances[:-1], (400, 20)])
    assert activity_distance(reset, 60, running=True) == {}
    view = activity_split_section(
        {"laps": [{"index": 1, "metrics": {"distance_m": 750, "timer_s": 240}}]}, "running", None
    )
    assert "Opgenomen rondes" in view and "0,75 km" in view
    assert "Kilometersplits" not in view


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
