"""Regression tests for long historical periods, custom ranges and chart resolution."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest
from test_dashboard import configure, request

from garmin_run_analyzer.dashboard import history_chart_data
from garmin_run_analyzer.garmin import Activity, Run
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.web_components import (
    HISTORY_PERIODS,
    chart_resolution,
    custom_start,
    period_bounds,
    period_label,
    period_picker,
    resample,
    shift_months,
)

NOW = datetime(2026, 12, 7, 10, tzinfo=UTC)
ZONE = "Europe/Amsterdam"


@pytest.mark.parametrize(
    ("period", "day", "start"),
    (
        ("months6", date(2026, 12, 7), date(2026, 6, 8)),
        ("months12", date(2026, 12, 7), date(2025, 12, 8)),
        ("years2", date(2026, 12, 7), date(2024, 12, 8)),
        ("years3", date(2026, 12, 7), date(2023, 12, 8)),
        # Leap days and month ends clamp to the shorter month before the next day starts.
        ("months12", date(2028, 2, 29), date(2027, 3, 1)),
        ("years2", date(2028, 2, 29), date(2026, 3, 1)),
        ("months6", date(2026, 8, 31), date(2026, 3, 1)),
        ("months12", date(2027, 1, 1), date(2026, 1, 2)),
    ),
)
def test_rolling_month_periods_end_inclusively_on_the_selected_day(period, day, start):
    assert period_bounds(period, day) == (start, day + timedelta(days=1))


def test_calendar_custom_and_all_periods_keep_local_calendar_bounds():
    assert period_bounds("year", date(2024, 2, 29)) == (date(2024, 1, 1), date(2025, 1, 1))
    assert period_bounds("custom", date(2026, 1, 3), date(2025, 12, 30)) == (
        date(2025, 12, 30),
        date(2026, 1, 4),
    )
    assert period_bounds("all", date(2026, 12, 7), date(2019, 3, 4)) == (
        date(2019, 3, 4),
        date(2026, 12, 8),
    )
    # Without stored data "all" is the selected day only.
    assert period_bounds("all", date(2026, 12, 7)) == (date(2026, 12, 7), date(2026, 12, 8))
    assert shift_months(date(2024, 3, 31), -1) == date(2024, 2, 29)
    assert custom_start("week", date(2026, 12, 7), "garbage") is None
    assert custom_start("custom", date(2026, 12, 7), "") == date(2026, 11, 10)
    for value in ("2026-12-08", "2006-12-07", "2026-1-01"):
        with pytest.raises(ValueError):
            custom_start("custom", date(2026, 12, 7), value)
    label = period_label("years2", date(2024, 12, 8), date(2026, 12, 8))
    assert label == "Laatste 2 jaar · 8 december 2024 – 7 december 2026"


def test_resolution_and_aggregation_never_turn_missing_readings_into_zero():
    assert chart_resolution(date(2026, 1, 1), date(2026, 12, 31)) == "day"
    assert chart_resolution(date(2023, 12, 8), date(2026, 12, 7)) == "week"
    assert chart_resolution(date(2019, 1, 1), date(2026, 12, 7)) == "month"
    assert chart_resolution(date(2010, 1, 1), date(2026, 12, 7)) == "year"
    days = [date(2026, 11, 30) + timedelta(days=offset) for offset in range(14)]
    values = [5.0, None, 7.0, None, None, None, None, *[None] * 7]
    assert resample(days, values, "week", "sum") == (
        [date(2026, 11, 30), date(2026, 12, 7)],
        [12.0, None],
        [2, 0],
    )
    assert resample(days, values, "week", "mean")[1] == [6.0, None]
    assert resample(days, values, "week", "last")[1] == [7.0, None]
    assert resample(days, values, "day") == (days, values, [1, 0, 1, *[0] * 11])


def seed(tmp_path) -> None:
    """Runs over three years with a gap, a weekly ride and health readings from 2025."""
    with open_store(tmp_path, write=True) as store, store.db:
        store.set_meta("initialized", str(NOW.timestamp()))
        for identifier, day, metres in (
            (1, date(2023, 6, 1), 10000),
            (2, date(2024, 1, 10), 12000),
            (3, date(2025, 12, 20), 8000),
            (4, date(2026, 11, 30), 5000),
            (5, date(2026, 12, 6), 7000),
        ):
            start = datetime(day.year, day.month, day.day, 7, tzinfo=UTC)
            store.discover(
                Run(
                    identifier,
                    "running",
                    start,
                    {"distance_m": metres, "timer_s": metres / 3, "activity_training_load": 50},
                ),
                NOW.timestamp(),
            )
        store.discover_activity(
            Activity(
                90,
                "road_biking",
                datetime(2025, 5, 3, 9, tzinfo=UTC),
                {"distance_m": 40000, "timer_s": 4800, "activity_training_load": 80},
            ),
            NOW.timestamp(),
        )
        records = []
        for offset in range(0, 700, 2):
            day = date(2025, 1, 6) + timedelta(days=offset)
            if day > date(2026, 12, 6):
                break
            values = {"hrv_nightly_average": 40 + offset % 10, "steps": 1000}
            records.append(
                (
                    ZONE,
                    day.isoformat(),
                    "daily_summary",
                    NOW.timestamp(),
                    json.dumps({"values": values, "timestamps": {}, "series": {}}),
                )
            )
        store.save_health(records)


def visible(page: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", page)).split())


def test_long_training_periods_total_every_activity_and_stay_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    seed(tmp_path)
    with configure(tmp_path, monkeypatch) as server:
        status, _, page = request(server, "/summary?period=years3")
        assert status == 200
        text = visible(page)
        assert "Laatste 3 jaar · 8 december 2023 – 7 december 2026" in text
        # 12 + 8 + 5 + 7 km; the 2023 run lies before the period.
        assert "32,00 km" in text
        assert "Trainingstotalen per week" in text
        assert "Periodes langer dan een jaar worden niet met eerdere periodes vergeleken." in text
        assert 'action="/summary/zones"' not in page
        assert 'aria-label="Laatste 3 jaar" aria-current="page">3 j</a>' in page

        everything = visible(request(server, "/summary?period=all")[2])
        assert "Alle historie · 1 juni 2023 – 7 december 2026" in everything
        assert "42,00 km" in everything
        assert "Trainingstotalen per maand" in everything
        # The May 2025 ride does not count as running distance across all sports.
        assert "Mei 2025 1 — 1:20:00" in everything
        assert "Hardloopafstand Tijd" in everything

        # The cycling history starts later than running; "all" follows the selected sport.
        cycling = visible(request(server, "/summary?period=all&sport=cycling")[2])
        assert "Alle historie · 3 mei 2025 – 7 december 2026" in cycling

        custom = request(server, "/summary?period=custom&from=2024-01-01&date=2025-12-31")[2]
        assert "Aangepaste periode · 1 januari 2024 – 31 december 2025" in visible(custom)
        assert 'name="from" value="2024-01-01"' in custom
        assert "20,00 km" in visible(custom)
        assert "Opgeslagen gegevens beginnen op" not in custom
        before = request(server, "/summary?period=custom&from=2020-01-01&date=2023-12-31")[2]
        assert "Opgeslagen gegevens beginnen op 1 juni 2023." in visible(before)

        # Bulk zone refreshes stay limited to a year, also when posted directly.
        refresh = request(
            server,
            "/summary/zones",
            body={
                "csrf": server.csrf,
                "period": "years3",
                "date": "2026-12-07",
                "from": "",
            },
        )
        assert refresh[0] == 400
        assert not list(tmp_path.glob("*zone*"))


def test_custom_ranges_carry_between_pages_with_filters(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    seed(tmp_path)
    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/performance?period=custom&from=2024-02-01&date=2026-01-31")[2]
        carried = "?period=custom&amp;date=2026-01-31&amp;from=2024-02-01"
        for path in ("/summary", "/performance", "/health"):
            assert f'<a href="{path}{carried}"' in page
        assert '<a href="/planner"><svg class="icon"' in page
        # Phones only show the date fields for a custom range.
        assert 'aria-labelledby="period-picker-title" data-custom>' in page
        assert page.count('<label class="period-date">') == 2
        assert "data-custom" not in request(server, "/performance?period=months6")[2]
        for path in ("/summary", "/health"):
            status, _, view = request(server, path + carried.replace("&amp;", "&"))
            assert status == 200, path
            assert "1 februari 2024 – 31 januari 2026" in visible(view)

        indoor = request(server, "/performance?period=years2&surface=indoor")[2]
        assert '<input type="hidden" name="surface"' not in indoor
        assert '<option value="indoor" selected>' in indoor
        assert 'aria-label="Laatste 2 jaar" aria-current="page">2 j</a>' in indoor
        # The custom shortcut keeps the shown range and the page filters.
        sleep = request(server, "/health?period=custom&from=2025-01-01&date=2025-12-31&view=sleep")[
            2
        ]
        assert (
            'href="/health?date=2025-12-31&amp;period=custom&amp;from=2025-01-01&amp;view=sleep"'
            in sleep
        )
        assert "<span>365 dagen</span>" in sleep
        # Submitting the form as shown keeps the preset; a changed start selects a custom range.
        kept = request(server, "/summary?period=months12&from=2025-12-08&date=2026-12-07")[2]
        assert 'aria-current="page">1 j</a>' in kept
        changed = request(server, "/summary?period=months12&from=2025-06-01&date=2026-12-07")[2]
        assert 'aria-current="page">Aangepast</a>' in changed
        assert "1 juni 2025 – 7 december 2026" in visible(changed)
        # A start after the end stays invalid, also when it turns a preset into a range.
        assert request(server, "/performance?period=week&from=2026-11-30&date=2026-11-20")[0] == 400
        assert 'name="view" value="sleep"' in sleep


def test_legacy_period_urls_and_validation_remain_supported(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    seed(tmp_path)
    with configure(tmp_path, monkeypatch) as server:
        for path in (
            "/performance?days=1096",
            "/performance?days=365&surface=indoor",
            "/health?days=180",
            "/health?date=2026-12-01",
            "/health?period=archive",
            "/?period=previous-week",
            "/?period=rolling28",
            "/summary?period=weeks12",
            "/summary?period=custom&date=2026-11-25",
            "/weeks/2026-11-30",
        ):
            assert request(server, path)[0] == 200, path
        legacy = request(server, "/performance?days=1096")[2]
        # Unlisted spans continue as the equivalent custom range in the form.
        assert 'aria-label="Aangepaste periode" aria-current="page">Aangepast</a>' in legacy
        for path in (
            "/summary?period=years4",
            "/performance?period=all&date=2026-12-08",
            "/health?period=custom&from=2026-12-01&date=2026-11-01",
            "/performance?days=200",
        ):
            assert request(server, path)[0] == 400, path
        # The calendar keeps its short periods.
        assert "Laatste 2 jaar" not in request(server, "/planner?period=week")[2]


def test_long_health_periods_average_measured_days_per_bucket(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    seed(tmp_path)
    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/health?period=all")[2]
        text = visible(page)
        # Health history starts with its own first reading, not with the first activity.
        assert "Alle historie · 6 januari 2025 – 7 december 2026" in text
        assert "Gemiddelden per week" in text
        charts = [
            json.loads(unescape(item)) for item in re.findall(r'data-health-chart="([^"]+)"', page)
        ]
        hrv = next(chart for chart in charts if chart["label"] == "Nachtelijke HRV")
        assert hrv["resolution"] == "week"
        assert len(hrv["points"]) == len(hrv["dates"]) == len(hrv["counts"]) < 110
        assert hrv["dates"][0] == "2025-01-06"
        # Every second day is measured, so weeks have three or four readings and no zeros.
        assert set(hrv["counts"]) <= {0, 3, 4}
        assert all(value is None or value >= 40 for value in hrv["points"])
        assert "/health?date=2025-01-06&amp;period=week" in page
        steps = visible(request(server, "/health?period=all&metric=steps")[2])
        # Totals keep using daily readings: 350 measured days of 1,000 steps.
        assert "Stappen totaal 350.000 stappen 350 van 701 meetdagen" in steps

        english = request(
            server, "/health?period=years2", request_headers=(("Cookie", "gra_language=en"),)
        )[2]
        assert "Last 2 years · 8 December 2024 – 7 December 2026" in visible(english)
        assert "Averages per week" in visible(english)


def test_dashboard_keeps_current_panels_and_bounds_historical_queries(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    seed(tmp_path)
    calls: list[tuple[float, float]] = []
    original = __import__("garmin_run_analyzer.store", fromlist=["Store"]).Store.activities_between

    def recorded(self, start, end):
        calls.append((start, end))
        return original(self, start, end)

    monkeypatch.setattr("garmin_run_analyzer.store.Store.activities_between", recorded)
    with configure(tmp_path, monkeypatch) as server:
        for path in (
            "/",
            "/?period=year&date=2024-06-01",
            "/?period=years3",
            "/?period=custom&from=1990-01-01&date=2026-12-07",
            "/?date=invalid&period=bad",
        ):
            calls.clear()
            status, _, page = request(server, path)
            assert status == 200
            assert "Gekozen periode" not in page and "period-picker" not in page
            assert "Laatste activiteit" in page and "6 december" in page
            assert "Trainingsintensiteit" not in page and "planner-progress" not in page
            assert '<a href="/performance">Naar prestaties</a>' in page
            assert calls == [(datetime(2026, 9, 20, 22, tzinfo=UTC).timestamp(), NOW.timestamp())]


def test_dashboard_weekly_coverage_and_time_weighted_zones(tmp_path, monkeypatch):
    now = datetime(2026, 1, 7, 10, tzinfo=UTC)
    first = datetime(2025, 12, 1, 9, tzinfo=UTC)
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: now)
    with open_store(tmp_path, write=True) as store, store.db:
        # A partial week before the first full Monday is not a confirmed rest week.
        store.record_activity_window(first - timedelta(days=2), now, ZONE)
        for ident, offset, metres in [(1, 0, 5000), (2, 14, 8000), (3, 35, 3400), (4, 35, 1200)]:
            start = first + timedelta(days=offset, hours=ident)
            store.discover(Run(ident, "running", start, {"distance_m": metres}), now.timestamp())
        store.discover_activity(
            Activity(5, "walking", first + timedelta(days=7), {"activity_training_load": 18}),
            now.timestamp(),
        )
        for ident, bins in [
            (2, [0] * 7),
            (3, [0, 900, 0, 0, 0, 0, 0]),
            (4, [0, 0, 300, 0, 0, 0, 0]),
        ]:
            store.save_training_analysis(ident, now.timestamp(), {"friel": {"seconds": bins}})
    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/?sport=running&period=all&lang=en")[2]
        assert "Training week" in page and 'href="/summary">Go to training' in page
        # Without workout management, the card keeps the running distance from activities.
        week = page.split('class="panel dashboard-training-week"', 1)[1].split("</section>", 1)[0]
        assert "<dt>Running</dt>" in week and "Total training time" not in week
        charts = [
            json.loads(unescape(item)) for item in re.findall(r'data-health-chart="([^"]+)"', page)
        ]
        assert [chart["weeklyAxis"] for chart in charts] == ["distance", "load", "percent", "days"]
        distance, load, zones, days = charts
        for chart in charts:
            assert len(chart["points"]) == len(chart["dates"]) == 12
            assert chart["dates"][-2:] == ["2025-12-29", "2026-01-05"]
            assert [date.fromisoformat(day).isocalendar().week for day in chart["dates"]] == [
                *range(43, 53),
                1,
                2,
            ]
            assert chart["points"][:6] == [None] * 6
        assert distance["points"][6:] == [5, 0, 8, 0, 0, 4.6]
        assert distance["incomplete"] == list(range(6))
        assert days["points"][6:] == [1, 0, 1, 0, 0, 1]
        assert load["points"][6:] == [None, 0, None, 0, 0, None]
        assert zones["points"] == [None] * 11 + [75]
        assert zones["zoneCoverage"][6:] == [
            [0, 1, None],
            [0, 0, None],
            [0, 1, None],
            [0, 0, None],
            [0, 0, None],
            [2, 2, None],
        ]
        assert zones["incomplete"] == list(range(6))
        assert zones["ongoing"]
        with open_store(tmp_path, write=True) as store, store.db:
            store.save_training_analysis(
                2, now.timestamp(), {"friel": {"seconds": [0, 0, 20, 0, 0, 0, 0], "timer_s": 20}}
            )
        changed = request(server, "/?sport=running")[2]
        updated = json.loads(unescape(re.findall(r'data-health-chart="([^"]+)"', changed)[2]))
        assert updated["points"][8] == 0 and updated["zoneCoverage"][8] == [1, 1, 100]
        with open_store(tmp_path, write=True) as store, store.db:
            store.discover(Run(6, "running", first + timedelta(days=21), {}), now.timestamp())
        home = request(server, "/?sport=running")[2]
        distance = json.loads(unescape(re.search(r'data-health-chart="([^"]+)"', home)[1]))
        assert distance["points"][9] is None


def test_dashboard_marks_zone_share_with_partial_run_coverage(tmp_path, monkeypatch):
    now = datetime(2026, 1, 7, 10, tzinfo=UTC)
    monday = datetime(2025, 12, 29, 7, tzinfo=UTC)
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: now)
    with open_store(tmp_path, write=True) as store, store.db:
        store.record_activity_window(now - timedelta(days=90), now, ZONE)
        # Only the first of four runs has Friel zone time: 1700 of 4000 seconds.
        for ident, timer in [(1, 1700), (2, 800), (3, 750), (4, 750)]:
            run = Run(ident, "running", monday + timedelta(hours=ident), {"timer_s": timer})
            store.discover(run, now.timestamp())
        bins = [0, 1700, 0, 0, 0, 0, 0]
        store.save_training_analysis(1, now.timestamp(), {"friel": {"seconds": bins}})
        for ident in (2, 3, 4):
            store.save_training_analysis(ident, now.timestamp(), {"friel": None})
    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/?sport=running")[2]
        charts = [
            json.loads(unescape(item)) for item in re.findall(r'data-health-chart="([^"]+)"', page)
        ]
        zones = next(chart for chart in charts if chart["weeklyAxis"] == "percent")
        # The share is kept, but marked partial and annotated instead of looking representative.
        assert zones["points"][-2:] == [100, None]
        assert zones["zoneCoverage"][-2:] == [[1, 4, 42.5], [0, 0, None]]
        assert len(zones["points"]) - 2 in zones["incomplete"]
        assert len(zones["points"]) - 1 not in zones["incomplete"]


def test_legacy_archive_only_confirms_fully_listed_weeks(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with open_store(tmp_path, write=True) as store, store.db:
        store.set_meta("watermark", str(NOW.timestamp()))
        assert store.activity_windows(ZONE) == []
        store.set_meta(
            "archive_result",
            json.dumps({"activities_until": "2026-11-18", "end": "2026-12-01"}),
        )
    with configure(tmp_path, monkeypatch) as server:

        def distance_points():
            page = request(server, "/")[2]
            return json.loads(unescape(re.search(r'data-health-chart="([^"]+)"', page)[1]))[
                "points"
            ]

        assert distance_points()[-4:] == [None, 0, None, None]
        with open_store(tmp_path, write=True) as store, store.db:
            store.record_activity_window(NOW - timedelta(days=8), NOW, ZONE)
        assert distance_points()[-4:] == [None, 0, 0, 0]


def test_dashboard_multisport_selection_and_weekly_measurements(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with open_store(tmp_path, write=True) as store, store.db:
        store.record_activity_window(NOW - timedelta(days=100), NOW, ZONE)
        for ident, (kind, hours, metrics) in enumerate(
            [
                ("road_biking", 168, {"timer_s": 1800, "distance_m": 0, "power_w": 0}),
                (
                    "gravel_cycling",
                    5,
                    {
                        "timer_s": 3600,
                        "distance_m": 27000,
                        "power_w": 180,
                        "ftp_w": 250,
                        "activity_training_load": 40,
                    },
                ),
                (
                    "indoor_cycling",
                    3,
                    {"timer_s": 1800, "power_w": 120, "activity_training_load": 0},
                ),
                (
                    "indoor_rowing",
                    1,
                    {"timer_s": 900, "distance_m": 3000, "activity_training_load": 10},
                ),
            ],
            1,
        ):
            store.discover_activity(
                Activity(ident, kind, NOW - timedelta(hours=hours), metrics), NOW.timestamp()
            )
        store.discover(
            Run(100, "running", NOW - timedelta(days=99), {"timer_s": 300}), NOW.timestamp()
        )

    def charts(page):
        return {
            chart["weeklyAxis"]: chart
            for item in re.findall(r'data-health-chart="([^"]+)"', page)
            if "weeklyAxis" in (chart := json.loads(unescape(item)))
        }

    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/?lang=en")[2]
        assert '<option value="running"' not in page
        assert 'action="/#development" data-autosubmit' in page
        assert '<option value="cycling">Cycling</option>' in page
        assert '<option value="rowing">Rowing</option>' in page
        assert 'name="type"' not in page
        assert 'type="date"' not in page
        all_sports = charts(page)
        assert list(all_sports) == ["time", "load", "days", "split"]
        assert all_sports["time"]["points"][-1] == 1.75
        assert all_sports["days"]["points"][-1] == 1
        assert all_sports["load"]["points"][-1] == 50
        assert all_sports["split"]["stacks"][-1] == [1.5, 0.25]
        assert all_sports["split"]["stackLabels"] == ["Cycling", "Rowing"]
        assert "distance" not in charts(request(server, "/?sport=running")[2])
        bike = request(server, "/?sport=cycling")[2]
        cycling = charts(bike)
        assert cycling["metric"]["points"][-2:] == [0, 160]
        assert cycling["distance"]["points"][-2:] == [0, 27]
        assert cycling["distance"]["incomplete"] == [11]
        assert "250 W" in visible(bike)
        rowing = request(server, "/?sport=rowing")[2]
        assert charts(rowing)["metric"]["points"][-1] == 150
        assert "250 W" not in visible(rowing)
        assert "Hardloopvolume" not in request(server, "/summary?period=week")[2]
        comparison = visible(request(server, "/compare")[2])
        assert "Fietsafstand 27,00 km" in comparison
        assert "Roeiafstand 3,00 km" in comparison
        assert "30,00 km" not in comparison


def test_dashboard_discovers_walking_variants_and_unlisted_activity_types(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with open_store(tmp_path, write=True) as store, store.db:
        store.record_activity_window(NOW - timedelta(days=100), NOW, ZONE)
        for ident, kind in enumerate(
            (
                "walking",
                "indoor_walking",
                "yoga",
                "kayaking",
                "strength_training",
                "new_sport",
                "hiking",
            ),
            1,
        ):
            metrics = {"timer_s": 1800}
            if kind in {"walking", "indoor_walking"}:
                metrics["distance_m"] = 1000 * ident
            store.discover_activity(
                Activity(ident, kind, NOW - timedelta(hours=ident), metrics), NOW.timestamp()
            )

    def charts(page):
        return {
            chart["weeklyAxis"]: chart["points"][-1]
            for chart in (
                json.loads(unescape(item))
                for item in re.findall(r'data-health-chart="([^"]+)"', page)
            )
            if "weeklyAxis" in chart
        }

    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/")[2]
        assert '<option value="walking">Wandelen</option>' in page
        assert '<option value="new_sport">New sport</option>' in page
        assert '<option value="running"' not in page
        assert "<dt>Wandelen</dt>" in page
        split = json.loads(unescape(re.findall(r'data-health-chart="([^"]+)"', page)[3]))
        assert dict(zip(split["stackLabels"], split["stacks"][-1], strict=True)) == {
            "Wandelen": 1,
            "Yoga": 0.5,
            "Kajakken": 0.5,
            "Krachttraining": 0.5,
            "New sport": 0.5,
            "Trektocht": 0.5,
        }
        assert charts(page)["time"] == 3.5
        walking = request(server, "/?sport=walking")[2]
        assert 'href="/performance?sport=walking"' in walking
        assert '<option value="walking" selected>Wandelen</option>' in walking
        assert 'name="type"' in walking
        assert '<option value="indoor_walking">Binnen</option>' in walking
        indoor = request(server, "/?sport=walking&type=indoor_walking")[2]
        assert '<option value="indoor_walking" selected>' in indoor
        assert charts(walking) == {"distance": 3, "time": 1, "days": 1, "load": None}
        assert charts(indoor)["distance"] == 2
        assert charts(request(server, "/?sport=walking&type=yoga")[2])["distance"] == 3
        strength = request(server, "/?sport=strength_training&lang=en")[2]
        assert charts(strength) == {"sessions": 1, "time": 0.5, "days": 1, "load": None}
        assert "Strength training" in strength and "Activities per week" in strength
        assert request(server, "/summary?sport=new_sport")[0] == 200
        comparison = visible(request(server, "/compare")[2])
        assert "Wandelen · Afstand 3,00 km" in comparison
        assert "Yoga · Tijd 30:00" in comparison


def test_treadmill_and_virtual_runs_share_one_filter(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with open_store(tmp_path, write=True) as store, store.db:
        store.set_meta("initialized", str(NOW.timestamp()))
        for ident, kind in enumerate(
            ("treadmill_running", "virtual_run", "running", "indoor_track_running"), 1
        ):
            sample = json.loads(Path("docs/examples/run.json").read_text())
            sample["metrics"]["distance_m"]["value"] = ident * 1000
            store.discover(Run(ident, kind, NOW - timedelta(hours=ident), {}), NOW.timestamp())
            store.finish(
                ident, NOW.timestamp(), sample | {"activity_id": ident, "activity_type": kind}
            )
        store.export_pending()
    with configure(tmp_path, monkeypatch) as server:
        for kind in ("indoor", "treadmill_running", "virtual_run"):
            query = f"?sport=running&type={kind}"
            home = request(server, "/" + query)[2]
            listing = request(server, "/activities" + query)[2]
            for page in (home, listing):
                assert '<option value="indoor" selected>Binnen</option>' in page
                assert '<option value="virtual_run"' not in page
                assert '<option value="outdoor">Buiten</option>' in page
            chart = json.loads(unescape(re.search(r'data-health-chart="([^"]+)"', home)[1]))
            assert chart["points"][-1] == 7
            assert 'href="/runs/1"' in listing and 'href="/runs/2"' in listing
            assert 'href="/runs/3"' not in listing and 'href="/runs/4"' in listing
            assert "Virtueel hardlopen" in listing and "Hardlopen op de loopband" in listing


def test_cycling_filters_group_virtual_and_indoor_rides(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with open_store(tmp_path, write=True) as store, store.db:
        store.set_meta("initialized", str(NOW.timestamp()))
        for ident, kind in enumerate(
            ("virtual_ride", "indoor_cycling", "gravel_cycling", "road_biking", "mountain_biking"),
            1,
        ):
            store.discover_activity(
                Activity(ident, kind, NOW - timedelta(hours=ident), {"distance_m": ident * 1000}),
                NOW.timestamp(),
            )
    with configure(tmp_path, monkeypatch) as server:
        for group, ids in [("indoor", {1, 2}), ("outdoor", {3, 4, 5})]:
            query = f"?sport=cycling&type={group}&lang=en"
            home = request(server, "/" + query)[2]
            listing = request(server, "/activities" + query)[2]
            for page in (home, listing):
                assert f'<option value="{group}" selected>{group.title()}</option>' in page
                assert '<option value="virtual_ride"' not in page
            chart = json.loads(unescape(re.search(r'data-health-chart="([^"]+)"', home)[1]))
            assert chart["points"][-1] == sum(ids)
            assert {int(ident) for ident in re.findall(r'href="/activities/(\d+)"', listing)} == ids


def test_hrv_band_uses_paired_garmin_limits_and_preserves_nightly_readings():
    low, high = "hrv_baseline_balanced_low", "hrv_baseline_balanced_high"
    weekly = "hrv_7_day_average"
    nightly = "hrv_nightly_average"
    history = {
        date(2026, 12, 1): {nightly: 22, weekly: 35, low: 35, high: 45},
        date(2026, 12, 2): {nightly: 55, weekly: 34, low: 37, high: 47},
        date(2026, 12, 7): {weekly: 39, low: 36},
        date(2026, 12, 8): {weekly: 38, high: 46},
        date(2026, 12, 9): {weekly: 37, low: 48, high: 35},
    }
    daily = history_chart_data(history, nightly, "day", str)
    assert daily["points"] == [22, 55, None, None, None]
    assert daily["overlays"] == [[35, 34, 39, 38, 37]]
    assert daily["hrvBand"] == [(35, 45), (37, 47), None, None, None]
    grouped = history_chart_data(history, weekly, "week", str)
    assert grouped["points"] == [34.5, 38]
    assert grouped["hrvBand"] == [(36, 46), None]
    assert "overlays" not in grouped
    assert "hrvBand" not in history_chart_data(history, "steps", "day", str)


@pytest.mark.parametrize(
    ("period", "previous", "later"),
    [
        ("rolling7", "2024-02-22", "2024-03-07"),
        ("rolling30", "2024-01-30", "2024-03-30"),
        ("rolling90", "2023-12-01", "2024-05-29"),
        ("months6", "2023-08-29", "2024-08-31"),
        ("months12", "2023-02-28", "2025-02-28"),
        ("years2", "2022-02-28", "2026-02-28"),
        ("years3", "2021-02-28", "2027-02-28"),
    ],
)
def test_history_navigation_steps_whole_ranges_and_preserves_filters(period, previous, later):
    day = date(2024, 2, 29)

    def render(today):
        return period_picker(
            "/performance",
            period,
            day,
            today,
            period_bounds(period, day),
            filters={"sport": "cycling", "surface": "indoor"},
            choices=HISTORY_PERIODS,
        )

    next_end = date.fromisoformat(later)
    page = render(next_end)
    suffix = f"period={period}&amp;sport=cycling&amp;surface=indoor"
    assert f'?date={previous}&amp;{suffix}">Vorige' in page
    assert f'?date={later}&amp;{suffix}">Volgende' in page
    assert f'?{suffix}">Vandaag' in page
    assert 'type="date"' not in page and ">Tonen</button>" not in page
    assert "disabled>Volgende</button>" in render(next_end - timedelta(days=1))


def test_custom_navigation_keeps_inclusive_length_across_months_and_today():
    start, selected = date(2024, 2, 28), date(2024, 3, 1)
    today = date(2024, 4, 1)
    page = period_picker(
        "/health",
        "custom",
        selected,
        today,
        period_bounds("custom", selected, start),
        filters={"view": "sleep"},
        choices=HISTORY_PERIODS,
    )
    assert page.count('type="date"') == 2 and ">Tonen</button>" in page
    for label, first, last in (
        ("Vorige", "2024-02-25", "2024-02-27"),
        ("Volgende", "2024-03-02", "2024-03-04"),
        ("Vandaag", "2024-03-30", "2024-04-01"),
    ):
        assert f'?date={last}&amp;period=custom&amp;from={first}&amp;view=sleep">{label}' in page
    everything = period_picker(
        "/health", "all", today, today, period_bounds("all", today, start), choices=HISTORY_PERIODS
    )
    assert "period-steps" not in everything and 'type="date"' not in everything
