"""Regression tests for dashboard usability: current data, coaching updates and progress."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from conftest import plain_units
from test_dashboard import configure, request
from test_fitness import seed_fitness
from test_planner import fake_events, garmin_event, indoor
from test_workouts import NOW, setup, threshold

from garmin_run_analyzer.config import AthleteProfile, Config
from garmin_run_analyzer.dashboard import activity_detail
from garmin_run_analyzer.garmin import Activity, Run
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.planner_events import refresh_events
from garmin_run_analyzer.planner_preferences import PlanningPreferences, training_profile
from garmin_run_analyzer.planner_review import review_period
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.web_components import (
    coaching_update_panel,
    period_label,
)
from garmin_run_analyzer.workout_model import MultisportPlan, StructuredWorkout

TODAY = date(2026, 12, 2)  # NOW in local time (Wednesday, ISO week 49)


def local(day: date, hour: int = 7) -> datetime:
    return datetime.fromisoformat(f"{day.isoformat()}T{hour:02d}:00:00+01:00")


def run(name: str, day: date, metres: int, classification: str = "easy") -> StructuredWorkout:
    return StructuredWorkout.model_validate(
        {
            "name": name,
            "sport_type": "running",
            "classification": classification,
            "scheduled_date": day.isoformat(),
            "steps": [{"kind": "run", "duration": {"type": "distance", "value": metres}}],
        }
    )


def publish(service, plan: MultisportPlan) -> None:
    result = service.submit_multisport(plan)
    if result["status"] == "in_progress":
        result = service.continue_plan(result["operation_id"])
    assert result["status"] == "succeeded", result


def save_update(config, period: str, day: str, markdown: str, at: datetime) -> None:
    RunReports(config, clock=lambda: at).save_coaching_update(period, day, markdown)


# Coaching updates


def test_coaching_update_follows_the_applicable_period_not_the_latest_edit(tmp_path):
    config = Config(data=tmp_path)
    with open_store(tmp_path, write=True) as store, store.db:
        assert store.applicable_coaching_update(TODAY) == (None, "")
    save_update(config, "week", "2026-11-10", "Week 46.", NOW - timedelta(days=20))
    with open_store(tmp_path) as store:
        row, relation = store.applicable_coaching_update(TODAY)
        assert row["markdown"] == "Week 46." and relation == "previous"
    save_update(config, "month", "2026-12-01", "December focus.", NOW - timedelta(days=2))
    with open_store(tmp_path) as store:
        row, relation = store.applicable_coaching_update(TODAY)
        assert row["markdown"] == "December focus." and relation == "month"
    save_update(config, "week", "2026-12-09", "Next week planned.", NOW)
    with open_store(tmp_path) as store:
        row, relation = store.applicable_coaching_update(TODAY)
        assert row["markdown"] == "Next week planned." and relation == "upcoming"
    save_update(config, "week", "2026-12-01", "Current week.", NOW - timedelta(days=3))
    # A retrospective edit of an older week must not replace the current update.
    save_update(config, "week", "2026-11-24", "Edited review.", NOW + timedelta(hours=1))
    with open_store(tmp_path) as store:
        row, relation = store.applicable_coaching_update(TODAY)
        assert row["markdown"] == "Current week." and relation == "current"
        assert row["period_start"] == "2026-11-30"


def test_coaching_update_panel_labels_period_and_folds_long_updates(tmp_path):
    config = Config(data=tmp_path)
    long = "## Week 49\n\nShort summary.\n\n" + "\n\n".join(
        f"Paragraph {index} " + "detail " * 30 for index in range(4)
    )
    long += "\n\n<script>unsafe()</script>\n"
    save_update(config, "week", "2026-12-02", long, NOW)
    save_update(config, "month", "2026-12-02", "December.", NOW)
    with open_store(tmp_path) as store:
        week = store.coaching_update("week", date(2026, 11, 30))
        month = store.coaching_update("month", date(2026, 12, 1))
    zone = config.timezone
    from zoneinfo import ZoneInfo

    panel = coaching_update_panel(
        week, ZoneInfo(zone), calendar_link=True, relation="upcoming", collapsible=True
    )
    assert "<strong>Week 49</strong>" in panel and "30 november – 6 december 2026" in panel
    assert '<span class="pill">Komende week</span>' in panel
    assert "Bijgewerkt" in panel and "2 december 2026, 18:00 CET" in panel
    assert "Lezen" in panel and "Short summary." in panel
    assert "&lt;script&gt;unsafe()&lt;/script&gt;" in panel and "<script>" not in panel
    assert 'href="/planner?period=week&amp;date=2026-11-30"' in panel
    monthly = coaching_update_panel(month, ZoneInfo(zone), relation="month")
    assert "<strong>December 2026</strong>" in monthly and "Maandupdate" in monthly
    assert "Volledige update tonen" not in monthly


def test_events_link_to_the_applicable_coaching_assessment(tmp_path, monkeypatch):
    service, fake = setup(tmp_path)
    fake_events(fake)
    refresh_events(service)
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        page = request(server, "/planner/events")[2]
        assert "Laatste beoordeling van je wedstrijddoelen" not in page
        save_update(service.cfg, "week", "2026-11-24", "Race goal looks realistic.", NOW)
        page = request(server, "/planner/events")[2]
        assert "Laatste beoordeling van je wedstrijddoelen" in page
        assert '<span class="pill">Eerdere update</span>' in page
        assert "<strong>Week 48</strong>" in page and "Beoordeling bekijken" in page
        assert 'href="/planner?period=week&amp;date=2026-11-23"' in page
        assert "Synthetic 10 Miles" in page and "Doel 1:15:00 · 4:40 /km" in page


# Latest activity and the Today panel


@pytest.mark.parametrize(
    ("activity", "expected", "path"),
    [
        (
            Run(71, "running", local(TODAY), {"distance_m": 10000, "timer_s": 3000}),
            ("10,00 km", "50:00", "5:00 /km"),
            "/runs/71",
        ),
        (
            Activity(
                72,
                "road_biking",
                local(TODAY),
                {
                    "distance_m": 36000,
                    "timer_s": 3600,
                    "heart_rate_bpm": 130,
                    "power_w": 190,
                    "activity_training_load": 55,
                },
            ),
            ("36,00 km", "1:00:00", "36,0 km/u", "130 bpm", "190 W", "55,0"),
            "/activities/72",
        ),
        (
            Activity(
                73,
                "indoor_rowing",
                local(TODAY),
                {"distance_m": 6000, "timer_s": 1500, "stroke_rate_spm": 26},
            ),
            ("25:00", "6,00 km", "2:05 /500 m", "26 spm"),
            "/activities/73",
        ),
    ],
)
def test_dashboard_shows_the_latest_activity_of_any_sport(
    tmp_path, monkeypatch, activity, expected, path
):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        with open_store(tmp_path, write=True) as store, store.db:
            store.discover(Run(70, "running", local(TODAY - timedelta(days=2)), {}), 0)
            if isinstance(activity, Run):
                store.discover(activity, NOW.timestamp())
            else:
                store.discover_activity(activity, NOW.timestamp())
        RunReports(server.config, clock=lambda: NOW).save_activity_analysis(
            activity.id, "Saved analysis."
        )
        page = request(server, "/")[2]
        latest = (
            plain_units(page).split('class="panel today-training"', 1)[1].split("</section>", 1)[0]
        )
        assert "Laatste activiteit" not in latest and f'href="{path}"' in latest
        assert f'href="{path}#chatgpt-analysis"' in latest
        assert all(value in latest for value in expected)
        assert "/runs/70" not in latest


def test_today_shows_completed_unplanned_and_remaining_workouts(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    service.save_preferences(PlanningPreferences(max_sessions_per_day=3))
    linked = service.submit_workout("create_schedule", run("Easy 8 km", TODAY, 8000))
    service.submit_workout("create_schedule", threshold(TODAY.isoformat()), additional=True)
    with open_store(tmp_path, write=True) as store, store.db:
        store.discover(Run(81, "running", local(TODAY), {"distance_m": 8100, "timer_s": 2700}), 0)
        store.discover_activity(
            Activity(82, "walking", local(TODAY, 12), {"distance_m": 3000, "timer_s": 2400}), 0
        )
    service.associate(linked["occurrence_id"], 81)
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        top = plain_units(request(server, "/")[2]).split('<div class="dashboard-overview">', 1)[1]
        today = top.split("</section>", 1)[0]
        assert "3 trainingen vandaag" in today and "Geen workout gepland" not in today
        done = today.split("Easy 8 km", 1)[1].split("</li>", 1)[0]
        assert (
            "Uitgevoerd" in done
            and "8,10 km" in done
            and "45:00" in done
            and 'href="/runs/81"' in done
        )
        assert "Threshold 3 × 6" in today and "Gepland in Garmin" in today
        walk = today.split('href="/activities/82">Wandelen</a>', 1)[1].split("</li>", 1)[0]
        assert "Uitgevoerd · extra activiteit" in walk and "3,00 km" in walk and "40:00" in walk
        assert today.count('href="/runs/81"') == 1


def test_today_keeps_rest_days_and_optional_workouts_visible(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    service.save_preferences(
        PlanningPreferences.model_validate({"mandatory_rest_days": ["wednesday"]})
    )
    with open_store(tmp_path, write=True) as store, store.db:
        store.discover_activity(
            Activity(91, "walking", local(TODAY, 12), {"distance_m": 2000, "timer_s": 1500}), 0
        )
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        today = request(server, "/")[2].split('<div class="dashboard-overview">', 1)[1]
        today = today.split("</section>", 1)[0]
        assert "Rustdag volgens je planning" in today and "Wandelen" in today
        assert '<p class="today-state">Rustdag</p>' not in today

    (tmp_path / "optional").mkdir()
    optional, _ = setup(tmp_path / "optional")
    optional.save_preferences(PlanningPreferences(max_sessions_per_day=3))
    plan = MultisportPlan.model_validate(
        {
            "name": "Optional day",
            "start_date": TODAY.isoformat(),
            "end_date": TODAY.isoformat(),
            "sessions": [
                {"workout": threshold(TODAY.isoformat()).model_dump(), "role": "required"},
                {
                    "workout": indoor("cycling", TODAY.isoformat()).model_dump(),
                    "role": "optional",
                    "selected": True,
                },
            ],
        }
    )
    publish(optional, plan)
    with configure(tmp_path / "optional", monkeypatch, workouts=True) as server:
        server.workouts = optional
        today = request(server, "/")[2].split('<div class="dashboard-overview">', 1)[1]
        today = today.split("</section>", 1)[0]
        assert "Threshold 3 × 6" in today and "Indoor cycling" in today
        assert "Optioneel" in today


@pytest.mark.parametrize("distance, status", [(7900, "Uitgevoerd"), (4200, "Deels uitgevoerd")])
def test_actual_run_keeps_optional_local_rowing_and_analysis(
    tmp_path, monkeypatch, distance, status
):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    service.save_preferences(PlanningPreferences(max_sessions_per_day=3))
    day = TODAY.isoformat()
    publish(
        service,
        MultisportPlan.model_validate(
            {
                "name": "Double",
                "start_date": day,
                "end_date": day,
                "sessions": [
                    {"workout": run("Morning", TODAY, 8000).model_dump(), "role": "required"},
                    {
                        "workout": indoor("rowing", day).model_dump(),
                        "role": "optional",
                        "selected": True,
                    },
                ],
            }
        ),
    )
    occurrence = service.completed(day, day)["workouts"][0]["occurrence_id"]
    with open_store(tmp_path, write=True) as store, store.db:
        store.discover(
            Run(
                82,
                "running",
                local(TODAY),
                {"distance_m": distance, "timer_s": 2400, "heart_rate_bpm": 143},
            ),
            0,
        )
    service.associate(occurrence, 82)
    RunReports(service.cfg, clock=lambda: NOW).save_activity_analysis(82, "Saved.")
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        page = plain_units(request(server, "/")[2])
    today = page.split('class="panel today-training"', 1)[1].split("</section>", 1)[0]
    assert status in today and "143 bpm" in today and "40:00" in today
    assert today.index("7,90 km" if distance == 7900 else "4,20 km") < today.index("8,00 km")
    assert page.count('href="/runs/82"') == page.count('href="/runs/82#chatgpt-analysis"') == 1
    assert "Laatste activiteit" not in today and "Morning" in today and "/planner/workout?" in today
    assert "Indoor rowing" in today and "Optioneel · Alleen lokaal" in today
    assert "/planner/local-workout?" in today and "2 trainingen vandaag" in today


def test_today_keeps_cross_day_results_distinct_by_id(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    current = service.submit_workout("create_schedule", run("Morning", TODAY, 7000))
    other = service.submit_workout(
        "create_schedule", run("Morning", TODAY + timedelta(days=1), 7000)
    )
    with open_store(tmp_path, write=True) as store, store.db:
        for ident, day in [(83, TODAY - timedelta(days=1)), (84, TODAY), (85, TODAY)]:
            store.discover(Run(ident, "running", local(day), {"distance_m": 7000}), 0)
    service.associate(current["occurrence_id"], 83)
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        service.associate(other["occurrence_id"], 84)
        page = request(server, "/")[2]
    today = page.split('class="panel today-training"', 1)[1].split("</section>", 1)[0]
    assert "1 december" in today and today.count("extra activiteit") == 1
    assert today.count("Morning") == 1 and "3 trainingen vandaag" in today
    for ident in (83, 84, 85):
        assert page.count(f'href="/runs/{ident}"') == 1
    assert "extra activiteit" not in today.split('href="/runs/84"', 1)[1].split("</li>", 1)[0]
    assert "Laatste activiteit" not in page


def test_previous_activity_before_and_after_cross_day_association(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    with open_store(tmp_path, write=True) as store, store.db:
        store.discover(
            Run(86, "running", local(TODAY - timedelta(days=1)), {"distance_m": 5200}), 0
        )
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        page = plain_units(request(server, "/")[2])
        assert "Geen workout gepland" in page and "Laatste activiteit" in page and "5,20 km" in page
        service.save_preferences(PlanningPreferences(mandatory_rest_days=["wednesday"]))
        page = request(server, "/")[2]
        assert "Rustdag" in page and "Laatste activiteit" in page
        service.save_preferences(PlanningPreferences(mandatory_rest_days=[]))
        plan = service.submit_workout("create_schedule", run("Morning", TODAY, 5000))
        page = request(server, "/")[2]
        assert (
            page.index("Morning") < page.index("Laatste activiteit") < page.index('href="/runs/86"')
        )
        service.associate(plan["occurrence_id"], 86)
        page = request(server, "/")[2]
        assert "Laatste activiteit" not in page and page.count('href="/runs/86"') == 1
        assert "1 december" in page


def test_dashboard_order_events_and_closed_reports(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, fake = setup(tmp_path)
    seed_fitness(service.cfg)
    with open_store(tmp_path, write=True) as store, store.db:
        store.save_coaching_update(
            "week",
            date(2026, 11, 30),
            "**First**\n\n" + "Details. " * 60 + "Last.",
            NOW.timestamp(),
        )
        store.save_health_update(date(2026, 11, 23), "Recovery report.", NOW.timestamp())
    service.submit_workout("create_schedule", run("Later run", TODAY + timedelta(days=5), 5000))
    service.submit_workout("create_schedule", indoor("rowing", "2026-12-03"))
    events, primary = fake_events(fake)
    events[1] = garmin_event(1, "2026-12-02", name="Race today")
    events[3] = garmin_event(3, "2026-12-08", name="Race in six days")
    events[2] = garmin_event(2, "2026-12-09", name="Race in seven days")
    primary[0] = 2
    refresh_events(service)
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        page = request(server, "/?period=month&date=2025-01-01")[2]
    markers = [
        'class="panel today-training"',
        "Race today",
        "Race in six days",
        'class="panel athlete-recovery"',
        'class="panel dashboard-training-week"',
        'class="panel development"',
        'id="current-fitness"',
        'class="panel dashboard-composition"',
        'class="panel upcoming-workouts"',
        "Indoor rowing",
        "Later run",
        "<h2>Coachupdate</h2>",
        "<h2>Gezondheidsupdate</h2>",
        'class="panel dashboard-events"',
        "Race in seven days",
    ]
    positions = [page.index(marker) for marker in markers]
    assert positions == sorted(positions)
    assert all(
        page.count(name) == 1 for name in ("Race today", "Race in six days", "Race in seven days")
    )
    assert "Eerstvolgend" in page and "Primair in Garmin" in page
    assert 'class="period-picker"' not in page and "afgelopen 12 weken" in page
    panels = page.split('<details class="panel coaching-update" data-collapsible')[1:]
    assert len(panels) == 2
    for panel, week, content in zip(panels, (49, 48), ("Last.", "Recovery report."), strict=True):
        assert "open" not in panel.split(">", 1)[0]
        summary, body = panel.split("</details>", 1)[0].split("</summary>", 1)
        assert f"Week {week}" in summary and "Lezen" in summary and content not in summary
        assert content in body and "href=" in body


def test_dashboard_links_to_unidentified_calendar_feed_without_duplicating_plans(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    service.submit_workout("create_schedule", run("Morning", TODAY, 7000))
    url = "https://connect.garmin.com/modern/calendar/export/synthetic-calendar-token"
    with configure(tmp_path, monkeypatch, workouts=True, calendar_url=url) as server:
        server.workouts = service
        monkeypatch.setattr(
            server.calendar, "upcoming", lambda: pytest.fail("Unexpected feed request")
        )
        page = request(server, "/")[2]
        assert page.count("Morning") == 1 and 'href="/summary#garmin-calendar"' in page


# Athlete preferences


def test_saved_training_preferences_override_configured_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    service, _ = setup(tmp_path)
    service.cfg = replace(service.cfg, athlete=AthleteProfile(weekly_runs=5, weekly_km=40))
    assert training_profile(service.cfg).distance_target() == (40, 40)
    assert training_profile(service.cfg).weekly_runs == 5
    service.save_preferences(
        PlanningPreferences.model_validate(
            {"running_sessions": 0, "running_distance_km": [55, 60], "easy_time_percent": [70, 80]}
        )
    )
    profile = training_profile(service.cfg)
    assert profile.weekly_runs == 0 and profile.distance_target() == (55, 60)
    assert (profile.easy_min, profile.easy_max) == (70, 80)
    assert service.status()["weekly_running_sessions"] == 0
    assert service.weekly_routine()["weekly_running_sessions"] == 0
    missing = Config(data=tmp_path / "empty", athlete=AthleteProfile(weekly_runs=3))
    assert training_profile(missing).weekly_runs == 3
    service.save_preferences(PlanningPreferences(running_sessions=4))
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        page = request(server, "/summary")[2]
        assert "Voorkeur 4 per week" in page and "Weekdoel" not in page


# Planned-versus-completed progress


def test_progress_separates_required_optional_and_additional_training(tmp_path, monkeypatch):
    service, _ = setup(tmp_path)
    service.save_preferences(PlanningPreferences(max_sessions_per_day=3))
    monday = date(2026, 11, 30)
    done = service.submit_workout("create_schedule", run("Easy 10 km", monday, 10000))
    service.submit_workout("create_schedule", run("Missed 6 km", monday + timedelta(days=1), 6000))
    cancelled = service.submit_workout("create_schedule", run("Dropped", TODAY, 5000))
    service.submit_workout("create_schedule", run("Long 18 km", monday + timedelta(days=6), 18000))
    plan = MultisportPlan.model_validate(
        {
            "name": "Thursday options",
            "start_date": "2026-12-03",
            "end_date": "2026-12-03",
            "sessions": [
                {
                    "workout": indoor("cycling", "2026-12-03").model_dump(),
                    "role": "alternative",
                    "alternative_group": "main",
                    "selected": True,
                },
                {
                    "workout": indoor("rowing", "2026-12-03").model_dump(),
                    "role": "alternative",
                    "alternative_group": "main",
                },
                {
                    "workout": indoor("rowing", "2026-12-03", name="Extra row").model_dump(),
                    "role": "optional",
                    "selected": True,
                },
            ],
        }
    )
    publish(service, plan)
    with open_store(tmp_path, write=True) as store, store.db:
        # Completed with a shorter distance than planned, plus an unplanned run.
        store.discover(Run(61, "running", local(monday), {"distance_m": 9200, "timer_s": 3000}), 0)
        store.discover(Run(62, "running", local(TODAY), {"distance_m": 4000, "timer_s": 1500}), 0)
        store.db.execute(
            "UPDATE workout_occurrences SET state='cancelled' WHERE id=?",
            (cancelled["occurrence_id"],),
        )
    service.associate(done["occurrence_id"], 61)
    review = review_period(service, monday, monday + timedelta(days=6))
    running = review["adherence"]["by_sport"]["running"]
    assert running["required"] == {
        "planned": 3,
        "completed": 1,
        "remaining": 1,
        "not_completed": 1,
    }
    assert running["according_to_plan"]["distance_m"]["recorded_sum"] == 9200
    assert running["additional"]["sessions"] == 1
    assert running["additional"]["distance_m"]["recorded_sum"] == 4000
    rowing = review["adherence"]["by_sport"]["rowing"]
    # The unselected alternative is neither planned nor missed; the optional row is open.
    assert rowing["required"]["planned"] == 0 and rowing["optional"] == {
        "planned": 1,
        "completed": 0,
    }
    assert review["adherence"]["by_sport"]["cycling"]["required"]["remaining"] == 1
    assert review["actual"]["by_sport"]["running"]["distance_m"]["recorded_sum"] == 13200

    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        week = request(server, "/planner?date=2026-11-30&period=week")[2]
        progress = plain_units(week).split('class="panel planner-progress"', 1)[1]
        progress = progress.split("</section>", 1)[0]
        assert "<dd>13,20 km</dd>" in progress
        assert "<span>Verplicht gepland 34,00 km</span>" in progress
        assert "<span>1 van 3 verplichte workouts</span>" in progress
        assert "<span>extra 4,00 km</span>" in progress
        assert "<span>optioneel 0 van 1</span>" in progress
        grid = week.split('<div class="planner-calendar">', 1)[1]
        extra = grid.split('href="/runs/62"', 1)[1].split("</li>", 1)[0]
        assert "Uitgevoerd · extra activiteit" in extra and "Geen gekoppelde workout" not in extra
        monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
        home = request(server, "/")[2]
        assert "planner-progress" not in home and "Gekozen periode" not in home
        assert "1 van 3 verplichte workouts uitgevoerd" in home
        week_card = home.split('class="panel dashboard-training-week"', 1)[1].split(
            "</section>", 1
        )[0]
        sports = dict(re.findall(r"<dt>([^<]+)</dt><dd>(.*?)</dd>", plain_units(week_card)))
        # Running shows distance and the other sports duration, each against its own plan.
        assert sports["Hardlopen"] == "13,20 km / 34,00 km"
        assert sports["Fietsen"] == "0:00 / 30:00"
        # An optional session is no required target; a partial total plan is left out.
        assert sports["Roeien"] == "0:00" and sports["Totale trainingstijd"] == "1:15:00"
        assert "<dt>Roeien</dt><dd>0:00</dd><small><span>optioneel 0 van 1</span>" in week_card
        assert "<span>1 extra</span>" in week_card and "deels bepaald" not in week_card
        assert "0 van 1 verplichte workouts uitgevoerd" in week_card
        assert (
            home.index('class="panel today-training"')
            < home.index("<h2>Herstel</h2>")
            < home.index("Trainingsontwikkeling")
        )
        english = request(server, "/planner?period=week&date=2026-11-30&lang=en")[2]
        assert "<span>1 of 3 required workouts</span>" in english
        assert "<span>additional 4.00 km</span>" in english


# Activity details


def stored_activity(tmp_path, activity: Activity):
    with open_store(tmp_path, write=True) as store, store.db:
        store.discover_activity(activity, 0)
    with open_store(tmp_path) as store:
        return store.activity_summary(activity.id)


@pytest.mark.parametrize(
    ("kind", "metrics", "primary", "secondary"),
    [
        (
            "road_biking",
            {
                "distance_m": 40000,
                "timer_s": 4800,
                "speed_mps": 8.3,
                "heart_rate_bpm": 131,
                "cycling_cadence_rpm": 88,
                "power_w": 185,
                "normalized_power_w": 201,
                "max_power_w": 610,
                "ftp_w": 250,
                "training_stress_score": 80,
            },
            ("Gemiddelde cadans", "Genormaliseerd vermogen", "Gemiddeld vermogen"),
            ("Hoogste vermogen", "FTP bij activiteit", "Trainingsstress (TSS)"),
        ),
        (
            "indoor_rowing",
            {
                "distance_m": 6000,
                "timer_s": 1500,
                "stroke_rate_spm": 25,
                "stroke_count": 600,
                "max_heart_rate_bpm": 160,
            },
            ("Gemiddeld tempo", "Slagfrequentie"),
            ("Aantal slagen", "Hoogste hartslag"),
        ),
        (
            "yoga",
            {"timer_s": 3600, "elapsed_s": 3650, "calories_kcal": 200},
            ("Timertijd", "Calorieën"),
            ("Verstreken tijd",),
        ),
    ],
)
def test_activity_details_put_primary_measurements_first(
    tmp_path, kind, metrics, primary, secondary
):
    from zoneinfo import ZoneInfo

    row = stored_activity(tmp_path, Activity(55, kind, local(TODAY), metrics))
    page = activity_detail(row, ZoneInfo("Europe/Amsterdam"), "", "", [])
    top, _, more = page.partition("<summary>Meer metingen</summary>")
    assert all(f"<dt>{label}</dt>" in top for label in primary)
    assert all(f"<dt>{label}</dt>" in more for label in secondary)
    assert "Gemiddelde hartslag" not in page or "heart_rate_bpm" in metrics


# Period navigation


def test_navigation_carries_supported_periods_between_pages(tmp_path, monkeypatch):
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        page = request(server, "/summary?period=month&date=2026-11-15")[2]
        carried = "?period=month&amp;date=2026-11-15"
        assert '<a href="/">' in page and f'href="/{carried}"' not in page
        for path in ("/summary", "/performance", "/health"):
            assert f'<a href="{path}{carried}"' in page
        assert '<a href="/planner"><svg class="icon"' in page
        assert carried not in request(server, "/summary")[2]
        assert carried not in request(server, "/planner/events")[2]
        health = request(server, f"/health{carried.replace('&amp;', '&')}")[0]
        performance = request(server, f"/performance{carried.replace('&amp;', '&')}")[0]
        assert health == performance == 200
        week = request(server, "/summary?period=week&date=2025-12-31")[2]
        assert "Week 1 · 29 december 2025 – 4 januari 2026" in week
        assert 'href="/health?period=week&amp;date=2025-12-31"' in week
    assert period_label("day", TODAY, TODAY + timedelta(days=1)) == "Woensdag 2 december 2026"
    assert period_label("month", date(2026, 12, 1), date(2027, 1, 1)) == "December 2026"


# Health overview


def test_health_overview_omits_empty_cards_and_keeps_detail_links(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch) as server:
        with open_store(tmp_path, write=True) as store, store.db:
            store.set_meta("initialized", str(NOW.timestamp()))
            store.save_health(
                [
                    (
                        "Europe/Amsterdam",
                        "2026-12-01",
                        "daily_summary",
                        NOW.timestamp(),
                        json.dumps(
                            {"values": {"resting_heart_rate": 48}, "timestamps": {}, "series": {}}
                        ),
                    )
                ]
            )
        page = request(server, "/health?period=week&date=2026-12-02")[2]
        assert "<h2>Rusthartslag</h2>" in page and "49 bpm" not in page
        assert '<details class="health-missing"><summary>Ontbrekende metingen</summary>' in page
        assert 'metric=resting_or_min_heart_rate">Rusthartslag of laagste hartslag</a>' in page
        assert 'metric=hrv_nightly_average">HRV</a>' in page
        assert "Rubrieken zonder metingen" in page and "<h2>Slaap</h2>" not in page
        assert page.index("Herstel rond de gekozen datum") < page.index(
            '<h2 class="group-label"><span>Gekozen periode'
        )
        assert page.count("<h2>Herstel rond de gekozen datum</h2>") == 1


# Presentation refinements


def test_progress_bars_keep_volume_apart_from_workout_completion():
    from garmin_run_analyzer.workout_web import volume_bar

    def planned(value, quality="exact"):
        return {"distance_m": {"value": value, "quality": quality}}

    over = volume_bar(41000, planned(34000), "distance_m")
    # Beyond the plan the bar is full and the actual share stays visible, without a verdict.
    assert 'max="41000" value="41000"' in over and "<small>121%</small>" in over
    assert "121% van het verplicht geplande volume" in over and "load-" not in over
    assert volume_bar(9000, planned(None, "unavailable"), "distance_m") == ""
    assert volume_bar(9000, None, "distance_m") == ""
    assert volume_bar(None, planned(34000), "distance_m") == ""


def volume(value, quality="exact"):
    known = quality in {"exact", "estimated"}
    return {
        "value": value if known else None,
        "quality": quality,
        "known_or_estimated_parts": value,
    }


def recorded(distance_m=None, duration_s=None, sessions=1):
    return {
        "sessions": sessions,
        "distance_m": {"recorded_sum": distance_m},
        "duration_s": {"recorded_sum": duration_s},
    }


def counts(required=(0, 0), optional=(0, 0), additional=0):
    return {
        "required": {"completed": required[0], "planned": required[1]},
        "optional": {"completed": optional[0], "planned": optional[1]},
        "additional": {"sessions": additional},
    }


def week_report(committed=None, optional=None, actual=None, adherence=None, total=None):
    actual = actual or {}
    durations = [item["duration_s"]["recorded_sum"] for item in actual.values()]
    return {
        "planned": {
            "committed": {
                "by_sport": committed or {},
                "total_duration_s": total or volume(None, "empty"),
            },
            "optional": {"by_sport": optional or {}},
        },
        "actual": {
            "by_sport": actual,
            "total_duration_s": {"recorded_sum": sum(d for d in durations if d) or None},
        },
        "adherence": {"by_sport": adherence or {}},
    }


def week_rows(report):
    from garmin_run_analyzer.workout_web import dashboard_training_week

    card = plain_units(dashboard_training_week(TODAY, report))
    return {
        label: (value, notes)
        for label, value, notes in re.findall(
            r"<dt>([^<]+)</dt><dd>(.*?)</dd>(?:(?!<dt>).)*?(?:<small>(<span>.*?)</small>)?</div>"
            r"(?=<div><dt>|</dl>)",
            card,
        )
    }, card


def test_running_only_week_shows_distance_against_its_plan():
    rows, card = week_rows(
        week_report(
            committed={
                "running": {"distance_m": volume(28000), "duration_s": volume(None, "empty")}
            },
            actual={"running": recorded(14000, 4800, 2)},
            adherence={"running": counts(required=(1, 2), additional=1)},
        )
    )
    assert list(rows) == ["Hardlopen", "Totale trainingstijd"]
    assert rows["Hardlopen"][0] == "14,00 km / 28,00 km"
    assert "1 van 2 verplichte workouts uitgevoerd" in rows["Hardlopen"][1]
    assert "<span>1 extra</span>" in rows["Hardlopen"][1]
    assert rows["Totale trainingstijd"][0] == "1:20:00"
    assert "<small>50%</small>" in card and card.count("<meter") == 1


def test_multisport_week_keeps_each_sport_on_its_own_measure():
    rows, card = week_rows(
        week_report(
            committed={
                "running": {"distance_m": volume(20000), "duration_s": volume(7200)},
                "cycling": {"distance_m": volume(None, "unavailable"), "duration_s": volume(5400)},
                "rowing": {"distance_m": volume(None, "unavailable"), "duration_s": volume(1800)},
            },
            actual={
                "running": recorded(10000, 3600),
                "cycling": recorded(42500, 6000),
                "rowing": recorded(5000, 1200),
            },
            adherence={
                "running": counts(required=(1, 2)),
                "cycling": counts(required=(1, 1)),
                "rowing": counts(required=(1, 1)),
            },
            total=volume(14400),
        )
    )
    assert list(rows) == ["Hardlopen", "Fietsen", "Roeien", "Totale trainingstijd"]
    assert rows["Hardlopen"][0] == "10,00 km / 20,00 km"
    assert rows["Fietsen"][0] == "1:40:00 / 1:30:00"
    assert rows["Fietsen"][1].startswith("<span>42,50 km</span>")
    assert rows["Roeien"][0] == "20:00 / 30:00"
    # Distances are never added up across sports; the total is training time.
    assert rows["Totale trainingstijd"][0] == "3:00:00 / 4:00:00"
    assert "57,50 km" not in card and "km" not in rows["Roeien"][0]
    # Exceeding the planned volume is reported as a share, not as a verdict.
    assert "<small>111%</small>" in card and "load-" not in card


def test_week_separates_optional_and_unplanned_activities_without_targets():
    rows, card = week_rows(
        week_report(
            committed={"running": {"distance_m": volume(10000), "duration_s": volume(3600)}},
            optional={"rowing": {"duration_s": volume(1800)}},
            actual={"running": recorded(10000, 3600), "cycling": recorded(20000, 2400)},
            adherence={
                "running": counts(required=(1, 1)),
                "rowing": counts(optional=(0, 1)),
                "cycling": counts(additional=1),
            },
        )
    )
    assert list(rows) == ["Hardlopen", "Fietsen", "Roeien", "Totale trainingstijd"]
    # Optional sessions and unplanned rides add no target.
    assert rows["Roeien"] == ("0:00", "<span>optioneel 0 van 1</span>")
    assert rows["Fietsen"] == ("40:00", "<span>20,00 km</span> · <span>1 niet gepland</span>")
    assert card.count("<meter") == 1


def test_week_omits_missing_or_partial_planned_volume_and_empty_sports():
    rows, card = week_rows(
        week_report(
            committed={
                "running": {
                    "distance_m": volume(None, "unavailable"),
                    "duration_s": volume(None, "unavailable"),
                },
                "cycling": {
                    "distance_m": volume(None, "unavailable"),
                    "duration_s": volume(900, "partial"),
                },
            },
            actual={"running": recorded(None, None)},
            adherence={"running": counts(required=(0, 1)), "cycling": counts(required=(0, 1))},
            total=volume(900, "partial"),
        )
    )
    assert list(rows) == ["Hardlopen", "Fietsen", "Totale trainingstijd"]
    assert rows["Hardlopen"][0] == "—" and rows["Fietsen"][0] == "0:00"
    assert "deels bepaald" not in card and "<meter" not in card and "Roeien" not in card
    assert week_rows(week_report())[1] == ""


def test_dashboard_progress_and_current_updates_layout(tmp_path, monkeypatch):
    service, _ = setup(tmp_path)
    monday = date(2026, 11, 30)
    done = service.submit_workout("create_schedule", run("Easy 10 km", monday, 10000))
    service.submit_workout("create_schedule", run("Long 18 km", monday + timedelta(days=6), 18000))
    with open_store(tmp_path, write=True) as store, store.db:
        store.discover(Run(61, "running", local(monday), {"distance_m": 11000, "timer_s": 3600}), 0)
        store.discover(Run(62, "running", local(TODAY), {"distance_m": 30000, "timer_s": 9000}), 0)
    service.associate(done["occurrence_id"], 61)
    save_update(service.cfg, "week", "2026-11-30", "Current week.", NOW)
    RunReports(service.cfg, clock=lambda: NOW).save_health_update("2026-11-25", "Stable week.")
    monkeypatch.setattr("garmin_run_analyzer.dashboard.utcnow", lambda: NOW)
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        server.workouts = service
        home = request(server, "/")[2]
        week_card = plain_units(home.split('class="panel dashboard-training-week"', 1)[1])
        week_card = week_card.split("</section>", 1)[0]
        assert "41,00 km" in week_card and "/ 28,00 km" in week_card
        assert "<small>146%</small>" in week_card and "1 van 2 verplichte workouts" in week_card
        assert "planner-progress" not in home
        calendar = request(server, "/planner?period=week&date=2026-11-30")[2]
        progress = plain_units(calendar).split('class="panel planner-progress"', 1)[1]
        progress = progress.split("</section>", 1)[0]
        # 41 km recorded (including the unlinked run) against 28 km planned: 146%.
        assert "<dd>41,00 km</dd>" in progress and "<small>146%</small>" in progress
        assert "<small>1/2</small>" in progress and "1 van 2 verplichte workouts" in progress
        assert "extra 30,00 km" in progress
        assert home.index("<h2>Herstel</h2>") < home.index('class="updates-grid"')
        assert "Gekozen periode" not in home and "Current week." in home and "Stable week." in home
        assert "Recente updates" not in home
        english = request(server, "/?lang=en")[2]
        assert "<h2>Training week</h2>" in english
        assert "1 of 2 required workouts completed" in english
        assert "146% of the planned required volume" in english
        previous = request(server, "/?period=week&date=2026-11-23")[2]
        assert 'class="panel dashboard-training-week"' in previous
        assert (
            "date=2026-12-02"
            in previous.split('class="panel dashboard-training-week"', 1)[1].split("</section>", 1)[
                0
            ]
        )
