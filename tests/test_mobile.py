"""Regression tests for the phone presentation: shell, period picker, readings and previews."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from conftest import START, plain_units
from test_dashboard import configure, request

from garmin_run_analyzer.dashboard import recovery_overview
from garmin_run_analyzer.dashboard_language import language
from garmin_run_analyzer.garmin import Activity
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.web_components import (
    HISTORY_PERIODS,
    display_range,
    layout,
    markdown_preview,
    period_bounds,
    period_picker,
    reading_html,
)

TODAY = date(2026, 12, 11)


def picker(period: str, **options) -> str:
    bounds = period_bounds(period, TODAY, options.pop("first", None))
    return period_picker(
        "/performance", period, TODAY, TODAY, bounds, choices=HISTORY_PERIODS, **options
    )


def test_readings_keep_numbers_prominent_and_units_subordinate():
    assert reading_html("52 ms") == '52 <span class="unit">ms</span>'
    assert reading_html("4:35 /km") == '4:35 <span class="unit">/km</span>'
    assert reading_html("6 u 57 min") == (
        '6 <span class="unit">u</span> 57 <span class="unit">min</span>'
    )
    assert reading_html("66 / 100") == '66 <span class="unit">/ 100</span>'
    assert reading_html("45:00") == "45:00"
    # Values without a number, such as a category or a missing reading, stay unchanged.
    assert reading_html("In balans") == "In balans" and reading_html("—") == "—"
    assert reading_html("<1 km") == '&lt;1 <span class="unit">km</span>'


def test_english_readings_are_translated_before_their_units_are_split():
    token = language.set("en")
    try:
        assert reading_html("10,00 km (deels bepaald)") != "10,00 km (deels bepaald)"
        assert "deels" not in reading_html("10,00 km (deels bepaald)")
    finally:
        language.reset(token)


def test_compact_recovery_combines_same_night_sleep_score_and_keeps_real_trends():
    daily = {
        TODAY - timedelta(days=age): {
            "hrv_nightly_average": 42 - age % 3,
            "resting_heart_rate": 44 + age % 2,
            "sleep_duration": 27000,
        }
        for age in range(10)
    }
    daily[TODAY].update(sleep_score=82, body_battery_latest=84)
    compact = recovery_overview(daily, TODAY, show_trends=True, compact=True)
    assert "Rond normaal" in compact
    assert compact.count('class="mini-trend"') == 2
    assert "<small>Slaapscore 82</small>" in compact
    assert 'value="84" aria-label="Body Battery"' in compact
    daily[TODAY].pop("sleep_score")
    daily[TODAY - timedelta(days=1)]["sleep_score"] = 91
    compact = recovery_overview(daily, TODAY, show_trends=True, compact=True)
    assert "Slaapscore 91" not in compact


def test_phone_period_picker_shows_common_ranges_and_reveals_the_others():
    page = picker("rolling30")
    chips = page.split('aria-label="Periode">', 1)[1].split("</nav>", 1)[0]
    common = [label for label in ("7 d", "30 d", "90 d", "1 j") if f">{label}</a>" in chips]
    assert common == ["7 d", "30 d", "90 d", "1 j"]
    for label in ("6 m", "2 j", "3 j", "Alles"):
        assert re.search(
            rf'class="period-chip period-extra" href="[^"]+" aria-label="[^"]+">{label}<', chips
        )
    assert 'class="period-chip period-extra period-custom"' in chips
    # The toggle controls the picker and starts closed; the calendar choices are extra.
    assert 'class="period-chip period-toggle" aria-expanded="false"' in chips
    assert 'aria-controls="period-picker" aria-label="Meer perioden">Meer' in chips
    assert 'id="period-picker"' in page and "data-expanded" not in page
    assert '<nav class="period-chips period-extra" aria-label="Kalenderperiode">' in page
    # Every existing period remains available as a link with its full name.
    for key, name in HISTORY_PERIODS.items():
        assert f'aria-label="{name}"' in page, key


def test_phone_period_toggle_names_a_selected_period_that_is_not_a_common_range():
    three_years = picker("years3")
    assert 'aria-label="Meer perioden (Laatste 3 jaar)" data-selected>3 j' in three_years
    week = picker("week")
    assert 'aria-label="Meer perioden (Week)" data-selected>Week' in week
    assert 'class="period-steps"' in week  # Calendar navigation stays reachable.
    custom = picker("custom", first=TODAY - timedelta(days=40))
    assert "data-selected>Aangepast" in custom and " data-custom>" in custom
    assert "data-selected" not in picker("months12")


def test_phone_shell_keeps_one_title_and_moves_the_language_choice_to_the_sheet():
    body = '<div class="heading"><div><h1>Prestaties</h1></div></div>'
    page = layout("Prestaties", body)
    assert '<main id="main" class="content title-in-topbar"' in page
    assert "<strong>Prestaties</strong></div>" in page
    assert 'data-history-back aria-label="Terug" title="Terug" disabled' in page
    assert page.index("data-history-back") < page.index('class="breadcrumbs"')
    # Tab bar pages are marked so the "Meer" sheet only lists the other pages on phones.
    assert '<a href="/planner" class="nav-tab">' in page
    assert '<a href="/performance" aria-current=page>' in page
    assert '<nav class="segmented" aria-labelledby="language-heading" translate="no">' in page
    assert 'lang="nl" hreflang="nl" aria-current=true>Nederlands</a>' in page
    assert 'lang="en" hreflang="en">English</a>' in page
    # The top bar keeps its language select for wider screens.
    assert '<select class="language-switch" aria-label="Taal">' in page
    detail = layout("Hardlopen", "<h1>Hardlopen</h1>", section="/activities")
    assert 'class="content title-in-topbar"' in detail
    assert '<strong class="desktop-page-title">Activiteiten</strong>' in detail
    assert '<strong class="mobile-page-title">Hardlopen</strong>' in detail


def test_previews_never_end_with_a_heading_and_keep_the_complete_markdown():
    markdown = (
        "## Week focus\n\n"
        + "A short paragraph about the week. " * 6
        + "\n\n## Status so far\n\n"
        + "- Done: intervals\n- Done: tempo\n\n"
        + "## Looking ahead\n\nRest on Friday.\n"
    )
    head, rest = markdown_preview(markdown, 240)
    assert head + rest == markdown and rest
    assert not head.rstrip().splitlines()[-1].startswith("#")
    assert rest.startswith("## Status so far")
    # A preview that would only hold a heading still starts with its first paragraph.
    head, rest = markdown_preview("# Title\n\n" + "Long paragraph. " * 40 + "\n\nMore.\n", 10)
    assert head.startswith("# Title") and "Long paragraph" in head and rest.strip() == "More."


def test_phone_shows_dashboard_trends_and_lists_activities_as_rows(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, tzinfo=UTC)
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: now)
    with configure(tmp_path, monkeypatch) as server:
        with open_store(tmp_path, write=True) as store, store.db:
            store.set_meta("initialized", str(START.timestamp()))
            store.discover_activity(Activity(5, "strength_training", START, {}), START.timestamp())
        home = request(server, "/")[2]
        assert '<section class="panel development">' in home
        assert home.count('class="week-reading"') == 4
        assert "period-picker" not in home
        listing = request(server, "/activities")[2]
        assert '<div class="activity-rows"><div class="table-scroll">' in listing
        assert 'class="controls activity-filters" method="get"' in listing
        assert "data-autosubmit" in listing
        english = request(server, "/?lang=en")[2]
        assert "Training trends <span" in english and "· last 12 weeks" in english


def test_health_overview_lists_measurements_before_the_weekly_update(tmp_path, monkeypatch):
    now = datetime(2026, 12, 3, 10, tzinfo=UTC)
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: now)
    with configure(tmp_path, monkeypatch) as server:
        with open_store(tmp_path, write=True) as store, store.db:
            store.set_meta("initialized", str(START.timestamp()))
        RunReports(server.config, clock=lambda: now).save_health_update(
            "2026-11-30", "## Health summary\n\nRecovery is stable."
        )
        page = plain_units(request(server, "/health?period=week&date=2026-12-03")[2])
        assert page.index("Herstel rond de gekozen datum") < page.index('id="health-update"')
        assert '<p class="muted period-title">' in page


def test_calendar_coaching_update_starts_closed_with_its_full_text(tmp_path, monkeypatch):
    now = datetime(2026, 12, 2, 10, tzinfo=UTC)
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: now)
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        markdown = "## Focus\n\n" + "Steady week. " * 40 + "\n\n## Later\n\nRest on Friday.\n"
        RunReports(server.config, clock=lambda: now).save_coaching_update(
            "week", "2026-11-30", markdown
        )
        week = request(server, "/planner?period=week&date=2026-11-30")[2]
        panel = week.split('<details class="panel coaching-update" data-collapsible', 1)[1]
        panel = panel.split("</details>", 1)[0]
        # Closed on every screen; "Lezen" opens the complete update.
        assert panel.startswith(">") and " open" not in panel.split(">", 1)[0]
        assert '<summary><span class="update-title"><h2>Coachupdate</h2>' in panel
        assert '<span class="when-closed">Lezen</span>' in panel
        assert "Rest on Friday." in panel and "Volledige update tonen" not in panel
        assert week.index("<h2>Coachupdate</h2>") < week.index('class="planner-calendar"')
        english = request(server, "/planner?period=week&date=2026-11-30&lang=en")[2]
        assert '<span class="when-closed">Read</span>' in english
        assert ">Library</a>" in english and ">Preferences</a>" in english
        menu = week.split('<details class="planner-views">', 1)[1].split("</details>", 1)[0]
        assert 'period=week" aria-current="page">Week</a>' in menu
        assert 'period=month">Maand</a>' in menu and 'period=day">Dag</a>' in menu


def test_date_ranges_name_a_shared_month_once():
    assert display_range(date(2026, 12, 7), date(2026, 12, 13)) == "7–13 december 2026"
    assert display_range(date(2026, 11, 30), date(2026, 12, 6)) == "30 november – 6 december 2026"
    assert display_range(date(2025, 12, 29), date(2026, 1, 4)) == (
        "29 december 2025 – 4 januari 2026"
    )
    # A single day keeps its existing form; callers name single days themselves.
    assert display_range(date(2026, 12, 7), date(2026, 12, 7)) == "7 december – 7 december 2026"
