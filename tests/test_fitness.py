from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest
from conftest import plain_units
from test_dashboard import configure, request
from test_workouts import setup

from garmin_run_analyzer.config import AthleteProfile, Config
from garmin_run_analyzer.dashboard import current_fitness_panel, recent_composition
from garmin_run_analyzer.fitness import VO2_PROFILE_KEY, fitness_indicators, vo2_rating
from garmin_run_analyzer.garmin import Activity, Run
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.planner_preferences import PREFERENCES_KEY
from garmin_run_analyzer.planner_review import coaching_context
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.util import compact
from garmin_run_analyzer.web_components import mini_trend, vo2_gauge_positions

NOW = datetime(2026, 12, 2, 17, tzinfo=UTC)
ZONE = ZoneInfo("Europe/Amsterdam")
PROFILE = AthleteProfile(birth_date=date(1978, 12, 15), vo2_reference_sex="male")


@pytest.mark.parametrize("dated_hr, configured_hr", [(162, 162), (162, 165), (None, 162)])
def test_current_fitness_distinguishes_dated_and_configured_thresholds(dated_hr, configured_hr):
    def measurement(value, unit, day):
        return {"value": value, "unit": unit, "date": day, "source": "garmin_connect"}

    current = {
        "threshold_power": measurement(352, "W", "2026-11-20"),
        "threshold_power_per_kg": measurement(4.77, "W/kg", "2026-11-23")
        | {"weight_date": "2026-11-21"},
    }
    if dated_hr:
        current["threshold_hr"] = measurement(dated_hr, "bpm", "2026-11-20")
    report = {
        "as_of_date": "2026-12-02",
        "current": current,
        "references": {
            "threshold_hr": {
                "value": configured_hr,
                "unit": "bpm",
                "source": "garmin_hr_zones",
                "checked_at": NOW.isoformat(),
            }
        },
        "garmin_threshold": {"history_fetched_at": "2026-11-25T10:00:00+00:00"},
    }
    page = plain_units(current_fitness_panel(report, "running", ZONE, csrf="", profile=(None, "")))
    primary, secondary = page.split('<details class="fitness-secondary">')
    assert primary.count("162 bpm") == 1 and "165 bpm" not in primary
    assert ("165 bpm" in secondary) == (dated_hr == 162 and configured_hr == 165)
    assert ("Volgens Garmin-zoneprofiel" in primary) == (dated_hr is None)
    # The W/kg estimate of 23 November does not belong to the 352 W measured on 20 November.
    assert "352 W" in primary and '352 W<span class="fitness-relative">' not in primary
    relative = primary.split("<dt>Relatief drempelvermogen</dt>", 1)[1].split("</div>", 1)[0]
    assert "4,77 W/kg" in relative and 'datetime="2026-11-23"' in relative
    assert 'datetime="2026-11-21"' in relative and "Garmin Connect-schatting" in relative
    assert all(f'datetime="2026-11-{day}"' in primary for day in (20, 21, 23))
    assert 'role="status"' in primary and "meer dan twee dagen niet bijgewerkt" in primary
    assert "laatst gesynchroniseerd" in secondary


@pytest.mark.parametrize(
    ("relative_date", "own_ratio", "expected"),
    [
        # Same-day Garmin W/kg belongs to the absolute value.
        ("2026-11-20", None, '352 W<span class="fitness-relative">4,77 W/kg'),
        # A ratio derived with that day's weighing wins over a later independent estimate.
        ("2026-11-23", 4.86, '352 W<span class="fitness-relative">4,86 W/kg'),
    ],
)
def test_threshold_power_shows_only_a_matching_relative_value(relative_date, own_ratio, expected):
    power = {"value": 352, "unit": "W", "date": "2026-11-20", "source": "garmin_connect"}
    if own_ratio:
        power["relative_power"] = {
            "value": own_ratio,
            "unit": "W/kg",
            "source": "local",
            "weight_date": "2026-11-20",
        }
    report = {
        "as_of_date": "2026-11-24",
        "current": {
            "threshold_power": power,
            "threshold_power_per_kg": {
                "value": 4.77,
                "unit": "W/kg",
                "date": relative_date,
                "source": "garmin_connect",
                "weight_date": "2026-11-19",
            },
        },
        "references": {},
    }
    page = plain_units(current_fitness_panel(report, "running", ZONE, csrf="", profile=(None, "")))
    primary = page.split('<details class="fitness-secondary">', 1)[0]
    assert expected in primary and "<dt>Relatief drempelvermogen</dt>" not in primary
    if own_ratio:
        secondary = page.split('<details class="fitness-secondary">', 1)[1]
        assert "<dt>Relatief drempelvermogen</dt>" in secondary
        assert all(f'datetime="{day}"' in secondary for day in (relative_date, "2026-11-19"))
        assert "4,77 W/kg" in secondary and "Garmin Connect-schatting" in secondary
    assert page.count("4,77 W/kg") == 1


def test_mini_trend_uses_only_recorded_values_and_marks_gaps():
    assert mini_trend([None, 10, None, 12]) == ""
    svg = mini_trend([None, 10, 0, None, 12])
    assert svg.count("<circle") == 3
    assert svg.count('class="trend-gap"') == 1
    assert 'aria-hidden="true"' in svg


def test_dashboard_composition_shows_latest_available_measurements_and_trends():
    values = {"weight_kg": 73.4, "body_fat_pct": 18.5, "muscle_mass_kg": 32.6}
    day = NOW.date()
    history = {
        day - timedelta(days=2): values | {"muscle_mass_kg": 32.1},
        day - timedelta(days=1): values | {"muscle_mass_kg": 32.3},
        day: values,
    }
    card = plain_units(recent_composition(history, day))
    assert "<dt>Gewicht</dt><dd>73,4 kg</dd>" in card
    assert "<dt>Vetpercentage</dt><dd>18,5 %</dd>" in card
    assert "<dt>Spiermassa</dt><dd>32,6 kg</dd>" in card
    assert "metric=body_composition" in card and card.count('class="mini-trend"') == 3


def test_composition_change_compares_medians_of_recent_and_earlier_weigh_ins():
    day = NOW.date()
    history = {}
    for offset, weight, fat in ((0, 72.0, 18.0), (5, 73.4, 18.6), (10, 72.2, 18.2)):
        history[day - timedelta(days=offset)] = {"weight_kg": weight, "body_fat_pct": fat}
    for offset, weight, fat in ((30, 73.0, 18.9), (36, 73.6, 19.1)):
        history[day - timedelta(days=offset)] = {"weight_kg": weight, "body_fat_pct": fat}
    card = plain_units(recent_composition(history, day))
    # Medians 72.2 vs 73.3 kg; a single outlier (73.4) does not define the change.
    assert ">−1,1 kg t.o.v. 4 weken eerder</small>" in card
    assert "−0,8 procentpunt t.o.v. 4 weken eerder" in card
    assert "Spiermassa" not in card and 'title="Verschillen vergelijken de mediaan' in card
    sparse = {day: {"weight_kg": 72.0}, day - timedelta(days=30): {"weight_kg": 73.0}}
    assert "kpi-change" not in recent_composition(sparse, day)


def test_dashboard_vo2_change_uses_an_earlier_dated_estimate():
    report = {
        "as_of_date": "2026-12-02",
        "current": {
            "vo2_max": {"value": 53.0, "unit": "mL/kg/min", "date": "2026-11-29"},
        },
        "references": {},
        "history": {
            "vo2_max": [
                {"date": "2026-10-25", "value": 51.0},
                {"date": "2026-11-10", "value": 52.0},
                {"date": "2026-11-29", "value": 53.0},
            ]
        },
    }
    page = current_fitness_panel(
        report, "rowing", ZONE, csrf="", profile=(None, ""), dashboard=True
    )
    assert "<span>+2,0</span> <span>t.o.v. meting van</span>" in page
    assert 'datetime="2026-10-25"' in page
    report["history"]["vo2_max"] = report["history"]["vo2_max"][1:]
    page = current_fitness_panel(
        report, "rowing", ZONE, csrf="", profile=(None, ""), dashboard=True
    )
    assert "t.o.v. meting van" not in page


def seed_fitness(config: Config) -> None:
    now = NOW.timestamp()
    with open_store(config.data, write=True) as store, store.db:
        store.save_health(
            [
                (
                    config.timezone,
                    day,
                    dataset,
                    now,
                    compact(
                        {
                            "values": values,
                            "timestamps": {},
                            "series": {},
                            **(
                                {"measurement_date": "2026-11-27"}
                                if dataset == "fitness_age"
                                else {}
                            ),
                        }
                    ),
                )
                for day, dataset, values in (
                    ("2026-11-10", "vo2_max", {"vo2_max_generic": 48}),
                    ("2026-11-27", "vo2_max", {"vo2_max_generic": 49.7, "vo2_max_cycling": 47.2}),
                    ("2026-07-14", "vo2_max", {"vo2_max_rowing": 42.8}),
                    ("2026-11-17", "weight", {"weight_kg": 70}),
                    ("2026-11-29", "weight", {"weight_kg": 72}),
                    ("2026-12-01", "weight", {"weight_kg": 71}),
                    ("2026-12-02", "fitness_age", {"fitness_age": 43.5}),
                )
            ]
        )
        for identifier, day, details in (
            (
                100,
                "2026-11-10",
                {"activity_lthr": 164, "threshold_speed_mps": 3.8, "threshold_power_w": 310},
            ),
            (
                101,
                "2026-11-29",
                {"activity_lthr": 167, "threshold_speed_mps": 4.0, "threshold_power_w": 324},
            ),
            (102, "2026-12-01", {"friel": {"lthr_bpm": 180, "source": "manual"}}),
        ):
            start = datetime.fromisoformat(day + "T08:30:00+00:00")
            store.discover(Run(identifier, "running", start, {}), now)
            store.save_training_analysis(identifier, now, details)
        for identifier, kind, day, metrics in (
            (103, "indoor_cycling", "2026-11-17", {"ftp_w": 231, "lactate_threshold_hr_bpm": 151}),
            (104, "road_biking", "2026-12-01", {"ftp_w": 246}),
            (105, "indoor_rowing", "2026-12-01", {"lactate_threshold_hr_bpm": 156}),
        ):
            start = datetime.fromisoformat(day + "T08:00:00+00:00")
            store.discover_activity(Activity(identifier, kind, start, metrics), now)
        store.set_meta(
            "heart_rate_zones_snapshot",
            compact(
                {
                    "fetched": now,
                    "sport_references": {
                        "RUNNING": {"lthr_bpm": 170, "max_bpm": 181},
                        "CYCLING": {"lthr_bpm": 154},
                        "DEFAULT": {"lthr_bpm": 172},
                    },
                }
            ),
        )


@pytest.mark.parametrize(
    ("sex", "born", "observed", "value", "category", "first"),
    [
        ("male", date(1976, 12, 2), date(2026, 12, 1), 46.4, "excellent", 38.5),
        ("male", date(1976, 12, 2), date(2026, 12, 2), 46.4, "excellent", 35.6),
        ("female", date(1976, 12, 2), date(2026, 12, 1), 45.3, "superior", 33.0),
        ("female", date(1976, 12, 2), date(2026, 12, 1), 32.9, "poor", 33.0),
    ],
)
def test_vo2_rating_uses_age_at_measurement_and_published_boundaries(
    sex, born, observed, value, category, first
):
    rating = vo2_rating(value, sex, born, observed)
    assert rating["category"] == category and rating["thresholds"][0] == first
    assert "percentile" not in rating
    assert vo2_rating(value, "", born, observed) is None
    assert vo2_rating(value, sex, None, observed) is None
    assert vo2_rating(value, sex, date(2008, 2, 1), observed) is None


def test_gauge_positions_use_linear_value_scale():
    limits = (38.5, 42.4, 46.4, 52.5)
    boundaries, index = vo2_gauge_positions(46.4, limits)
    assert index == boundaries[3]
    widths = [b - a for a, b in pairwise(boundaries)]
    assert widths[3] / widths[2] == pytest.approx((52.5 - 46.4) / (46.4 - 42.4))
    assert vo2_gauge_positions(1.0, limits)[1] == 0
    assert vo2_gauge_positions(100.0, limits)[1] == 1


def test_indicators_preserve_provenance_sport_and_actual_observation_dates(tmp_path):
    config = Config(data=tmp_path, athlete=PROFILE)
    seed_fitness(config)
    reports = RunReports(config, clock=lambda: NOW)
    running = reports.get_performance_history("running", "indoor", "2026-11-01", "2026-11-20")
    indicators = running["fitness_indicators"]
    current = indicators["current"]
    assert current["vo2_max"]["value"] == 49.7 and current["vo2_max"]["date"] == "2026-11-27"
    assert current["vo2_max"]["rating"]["category"] == "excellent"
    assert current["threshold_hr"]["value"] == 167
    assert current["threshold_pace"]["value"] == 250
    assert current["threshold_pace"]["unit"] == "s/km"
    assert current["threshold_pace"]["input_speed_mps"] == 4.0
    assert current["threshold_power"]["relative_power"]["value"] == 4.5
    assert current["fitness_age"]["date"] == "2026-11-27"
    assert indicators["references"]["threshold_hr"]["value"] == 170
    assert indicators["references"]["threshold_hr"]["date"] is None
    assert [point["value"] for point in indicators["history"]["threshold_hr"]] == [164]
    assert "relative_power" not in indicators["history"]["threshold_power"][0]

    cycling = reports.get_performance_history("cycling", "outdoor", None, None)[
        "fitness_indicators"
    ]
    assert cycling["current"]["vo2_max"]["value"] == 47.2
    assert cycling["current"]["ftp"]["value"] == 246
    assert cycling["current"]["ftp"]["relative_power"]["weight_date"] == "2026-12-01"
    assert [point["value"] for point in cycling["history"]["ftp"]] == [231, 246]
    assert cycling["current"]["threshold_hr"]["value"] == 151
    assert cycling["references"]["threshold_hr"]["value"] == 154
    assert "threshold_pace" not in cycling["current"]

    rowing = reports.get_performance_history("rowing", None, None, None)["fitness_indicators"]
    assert rowing["current"]["vo2_max"]["date"] == "2026-07-14"
    assert rowing["current"]["vo2_max"]["age_days"] > 90
    assert rowing["current"]["vo2_max"]["rating_unavailable"] == "no_published_rowing_reference"
    assert "vo2_max" not in rowing["history"]
    assert rowing["current"]["threshold_hr"]["value"] == 156
    assert rowing["references"] == {} and "ftp" not in rowing["current"]


def test_dashboard_performance_and_coaching_share_the_cached_fitness(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    monkeypatch.setenv("GRA_BIRTH_DATE", "1978-12-15")
    monkeypatch.setenv("GRA_VO2_REFERENCE_SEX", "male")
    with configure(tmp_path, monkeypatch) as server:
        server.config = replace(server.config, athlete=AthleteProfile.load())
        empty = request(server, "/")[2]
        assert 'id="current-fitness"' not in empty and 'class="dashboard-fitness-grid"' not in empty
        seed_fitness(server.config)
        home = plain_units(request(server, "/?period=month&date=2026-10-15&lang=en")[2])
        assert "Current Fitness" in home and "49.7 <small>mL/kg/min</small>" in home
        assert "Excellent" in home and "27 November 2026" in home
        assert '<a href="/performance?sport=running">Go to performance</a>' in home
        current, fitness_row = home.split('<div class="dashboard-fitness-grid">', 1)
        assert current.index('class="panel today-training"') < current.index(
            'class="panel athlete-recovery"'
        )
        assert fitness_row.index('id="current-fitness"') < fitness_row.index(
            'class="panel dashboard-composition"'
        )
        composition = fitness_row.split('class="panel dashboard-composition"', 1)[1].split(
            "</section>", 1
        )[0]
        assert "<dt>Weight</dt>" in composition and "<dt>Muscle mass</dt>" not in composition
        page = plain_units(request(server, "/performance?period=month&date=2026-10-15&lang=en")[2])
        assert "49.7 <small>mL/kg/min</small>" in page and 'id="fitness-history"' not in page
        assert "4:10 /km" in page and "4.50 W/kg" in page
        url = "/performance?period=rolling90&date=2026-11-29"
        assert f'<a href="{url.replace("&", "&amp;")}#threshold-pace-history">4:10 /km</a>' in home
        history = request(server, f"{url}&lang=en")[2]
        assert 'id="threshold-pace-history"' in history and "Threshold pace" in history
        row_page = request(server, "/performance?sport=rowing&lang=en")[2]
        assert "42.8 <small>mL/kg/min</small>" in row_page and "14 July 2026" in row_page
        assert 'class="fitness-gauge"' not in row_page
        with open_store(tmp_path, write=True) as store, store.db:
            store.set_meta(PREFERENCES_KEY, '{"primary_sport":"cycling"}')
        bike_home = plain_units(request(server, "/?lang=en")[2])
        assert "47.2 <small>mL/kg/min</small>" in bike_home and "246 W" in bike_home
        assert '<a href="/performance?sport=cycling">Go to performance</a>' in bike_home

    service, _ = setup(tmp_path)
    service.cfg = replace(service.cfg, athlete=PROFILE)
    context = coaching_context(service, history_days=28)
    reports = RunReports(service.cfg, clock=lambda: NOW)
    running = reports.get_performance_history("running", None, "2026-11-05", "2026-12-02")
    assert context["fitness_indicators"]["running"] == running["fitness_indicators"]
    with open_store(tmp_path) as store:
        fallback = fitness_indicators(
            replace(service.cfg, athlete=AthleteProfile()),
            store,
            "running",
            NOW.astimezone(ZONE).date(),
        )
    assert fallback["current"]["vo2_max"]["value"] == 49.7
    assert fallback["current"]["vo2_max"]["rating_unavailable"] == "athlete_profile_incomplete"


def test_listed_threshold_pace_is_saved_and_activity_detail_takes_precedence(tmp_path):
    config = Config(data=tmp_path)
    start = NOW - timedelta(days=1)
    run = Run(123, "running", start, {}, threshold_speed_mps=3.806)
    with open_store(tmp_path, write=True) as store, store.db:
        assert store.discover(run, NOW.timestamp())
        assert (
            store.activities_between(start.timestamp(), NOW.timestamp())[0]["threshold_speed_mps"]
            == 3.806
        )
    reports = RunReports(config, clock=lambda: NOW)
    current = reports.get_performance_history("running", None, None, None)["fitness_indicators"][
        "current"
    ]
    assert current["threshold_pace"]["value"] == pytest.approx(262.743)
    with open_store(tmp_path, write=True) as store, store.db:
        analysis = store.training_analysis(run.id)
        store.save_training_analysis(
            run.id, NOW.timestamp(), analysis | {"status": "complete", "threshold_speed_mps": 4}
        )
        assert not store.discover(replace(run, threshold_speed_mps=3.9), NOW.timestamp())
        assert store.training_analysis(run.id)["status"] == "complete"
    current = reports.get_performance_history("running", None, None, None)["fitness_indicators"][
        "current"
    ]
    assert current["threshold_pace"]["value"] == 250


def test_vo2_popup_saves_profile_for_dashboard_and_mcp(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    route = "/performance?sport=cycling&period=month&date=2026-10-15&lang=en"
    with configure(tmp_path, monkeypatch) as server:
        seed_fitness(server.config)
        status, _, page = request(server, route)
        assert status == 200 and "Enter your date of birth and sex" in page
        assert 'id="vo2-profile"' in page and 'class="fitness-gauge"' not in page
        assert 'id="vo2-profile"' in request(server, "/")[2]
        assert 'id="vo2-profile"' not in request(server, "/performance?sport=rowing")[2]

        inputs = {
            "csrf": server.csrf,
            "return_to": route,
            "birth_date": "1978-12-15",
            "sex": "male",
        }
        status, headers, _ = request(
            server,
            "/fitness/profile",
            body=inputs,
            host="garmin.example.com",
            origin="https://garmin.example.com",
            peer="172.18.0.2",
        )
        assert status == 303 and f"Location: {route}#current-fitness" in headers
        page = request(server, route)[2]
        assert 'class="fitness-gauge"' in page and "Edit VO₂ max profile" in page
        assert 'name="birth_date" value="1978-12-15"' in page
        assert 'class="fitness-gauge"' in request(server, "/")[2]

        fallback = replace(server.config, athlete=replace(PROFILE, vo2_reference_sex="female"))
        result = RunReports(fallback, clock=lambda: NOW).get_performance_history(
            "running",
            None,
            None,
            None,
        )
        vo2 = result["fitness_indicators"]["current"]["vo2_max"]
        assert vo2["rating"]["category"] == "excellent"
        assert "birth_date" not in compact(result) and "1978-12-15" not in compact(result)

        status, _, _ = request(server, "/fitness/profile", body=inputs | {"sex": "female"})
        assert status == 303 and "Superieur" in request(server, "/")[2]


def test_vo2_profile_rejects_invalid_and_cross_origin_forms(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        seed_fitness(server.config)
        inputs = {
            "csrf": server.csrf,
            "return_to": "/",
            "birth_date": "1978-12-15",
            "sex": "male",
        }
        path = "/fitness/profile"
        assert request(server, path, body=inputs, origin="https://example.invalid")[0] == 403
        assert request(server, path, body=inputs | {"csrf": "invalid"})[0] == 403
        for invalid in (
            {"return_to": "//example.invalid"},
            {"birth_date": "2027-01-01"},
            {"birth_date": "2026-02-30"},
            {"sex": ""},
        ):
            assert request(server, path, body=inputs | invalid)[0] == 400
        with open_store(tmp_path) as store:
            assert store.meta(VO2_PROFILE_KEY) is None
