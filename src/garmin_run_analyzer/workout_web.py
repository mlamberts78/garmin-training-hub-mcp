from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlencode

from .config import AppError
from .dashboard_language import language, translate
from .planner_events import event_context
from .planner_preferences import rule_for_day
from .planner_reconciliation import reconciliation_status
from .planner_review import review_period
from .planner_web import (
    SPORT_LABELS,
    WORKOUT_ENVIRONMENTS,
    WORKOUT_LIBRARY_LIMIT,
    control,
    delete_workouts_button,
    event_facts,
    event_goal_label,
    events_page,
    handle_planner_form,
    href,
    input_field,
    library_page,
    page,
    preferences_page,
    reconciliation_page,
    workout_sport_label,
)
from .sports import stored_sport
from .store import open_store
from .util import compact
from .web_components import (
    PERIOD_CHOICES,
    ROLLING_DAYS,
    activity_metrics,
    activity_name,
    analysis_link,
    coaching_update_panel,
    display_date,
    display_month,
    distance,
    duration,
    format_number,
    icon,
    kpi_strip,
    per_km,
    period_bounds,
    period_label,
    table,
    text,
    verbatim,
    weekday_name,
)
from .web_components import (
    sport_label as recorded_label,
)
from .workout_completion import compare_period
from .workout_model import (
    GARMIN_WORKOUT_SPORTS,
    SPORT_SUBTYPES,
    SPORT_TARGETS,
    TARGET_LIMITS,
    Repeat,
    Step,
    StructuredWorkout,
    local_day,
    parse_model,
    sport_capabilities,
    target_speeds,
    workout_summary,
)
from .workout_service import WorkoutManager, positive_id

CLASSIFICATIONS = {
    "easy": "Rustige duur",
    "recovery": "Herstel",
    "long": "Lange duur",
    "tempo": "Tempo",
    "threshold": "Drempel",
    "interval": "Intervallen",
    "race": "Wedstrijd",
    "other": "Overig",
}
WEEKDAYS_SHORT = {
    "nl": ("Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}
KINDS = {
    "warmup": "Inlopen",
    "run": "Hardlopen",
    "recovery": "Herstel",
    "rest": "Rust",
    "cooldown": "Uitlopen",
}
STATES = {
    "preview": "Validatievoorbeeld",
    "superseded": "Al gepubliceerd",
    "pending": "Wacht op goedkeuring",
    "approved": "Goedgekeurd",
    "in_progress": "In uitvoering",
    "published": "Gepland in Garmin",
    "completed": "Uitgevoerd",
    "partially_completed": "Deels uitgevoerd",
    "missed": "Niet uitgevoerd",
    "unmatched": "Geen betrouwbare match",
    "cancelled": "Verwijderd uit agenda",
    "succeeded": "Geverifieerd",
    "failed": "Mislukt",
    "partial": "Deels voltooid",
    "expired": "Verlopen",
}
ACTIONS = {
    "create": "Workout publiceren",
    "create_schedule": "Workout publiceren en plannen",
    "schedule": "Inplannen",
    "reschedule": "Verplaatsen",
    "unschedule": "Uit agenda verwijderen",
    "delete": "Workout verwijderen",
    "update": "Workout bijwerken",
    "plan": "Planning publiceren",
    "replace": "Dagtraining vervangen",
}


def status_panel(summary: dict[str, Any]) -> str:
    enabled = summary.get("enabled")
    state = {
        "authenticated": "Aangemeld",
        "token_saved": "Sessie opgeslagen",
        "workout_authentication_required": "Aanmelden via de CLI",
        "workout_reauthentication_required": "Opnieuw aanmelden via de CLI",
        "workout_token_storage_unsafe": "Beveiliging van tokenopslag controleren",
        "workout_status_unavailable": "Status tijdelijk niet beschikbaar",
    }.get(summary.get("session_status", ""), "Gereed voor configuratie")
    versions = f'<p class="muted">garminconnect {text(summary.get("library_version") or "—")}</p>'
    details = (
        f"<p>{state} · {summary.get('pending_approvals', 0)} wachtend op goedkeuring · {summary.get('incomplete_operations', 0)} onvolledige acties</p>"
        f'<p class="muted">Laatste actie {text(summary.get("last_successful_operation") or "—")} · publicatie {text(summary.get("last_publication") or "—")} · agendacontrole {text(summary.get("last_calendar_verification") or "—")}</p>'
        if enabled and not summary.get("configuration_error")
        else "<p>Workoutbeheer is uitgeschakeld.</p>"
        if not enabled
        else "<p>Controleer de configuratie van workoutbeheer.</p>"
    )
    return f'<section class="panel" id="workout-management"><div class="heading"><h2>Workoutbeheer</h2><a href="/planner">Naar agenda</a></div>{details}{versions}<a href="/planner/reconcile">Garmin-agendacontrole</a> · <a href="/planner/events">Evenementensynchronisatie</a></section>'


def dashboard_events(service: WorkoutManager) -> tuple[str, str]:
    """Split the stored Garmin snapshot between Today and the events footer."""
    snapshot = event_context(service)
    upcoming = snapshot["upcoming_events"]
    primary = snapshot["primary_event"]
    if (
        primary
        and primary["state"] == "observed"
        and primary["days_remaining"] >= 0
        and primary.get("garmin_status") not in {"cancelled", "canceled"}
        and all(item["event_id"] != primary["event_id"] for item in upcoming)
    ):
        upcoming.append({**primary, "primary": True})
    notices: list[str] = []
    later: list[str] = []
    for index, item in enumerate(upcoming):
        imminent = item["days_remaining"] < 7
        if not imminent and index and not item.get("primary"):
            continue
        labels = ["Eerstvolgend"] if index == 0 else []
        if item.get("primary"):
            labels.append("Primair in Garmin")
        label = f'<p class="label">{" · ".join(labels)}</p>' if labels else ""
        (notices if imminent else later).append(
            f'<div class="event-summary">{label}'
            f'<a class="event-name" href="{href("/planner/events", id=item["event_id"])}">{verbatim(item["name"])}</a>'
            f'<p class="muted">{event_facts(item, sport=not imminent)}</p><p>{event_goal_label(item)}</p></div>'
        )
    if not upcoming:
        later.append(
            '<p class="muted">Evenementen zijn nog niet gesynchroniseerd met Garmin Connect.</p>'
            if snapshot["status"] == "unavailable"
            else '<p class="muted">Geen aankomende Garmin-evenementen.</p>'
        )
    if snapshot["status"] == "stale":
        for group in (notices, later):
            if group:
                group.append('<p class="muted chart-note">Laatst opgeslagen Garmin-gegevens</p>')
    footer = (
        '<section class="panel dashboard-events"><div class="heading"><h2>Evenementen</h2>'
        f'<a href="/planner/events">Alle evenementen</a></div>{"".join(later)}</section>'
    )
    return "".join(notices), footer


def workout_targets(workout: StructuredWorkout) -> str:
    labels = list(
        dict.fromkeys(
            target_label(step, sport=workout.sport_type)
            for item in workout.steps
            for step in (item.steps if isinstance(item, Repeat) else [item])
            if step.kind == "run" and step.target is not None
        )
    )
    return " · ".join(labels[:2]) + (" …" if len(labels) > 2 else "")


class DashboardWorkout(NamedTuple):
    day: str
    workout: StructuredWorkout
    details: str
    status: str
    label: str
    activity_id: int | None


def dashboard_workouts(
    service: WorkoutManager, today: date, report: dict[str, Any] | None
) -> list[DashboardWorkout]:
    """Reuse the current week's execution states and read the upcoming definitions together."""
    first = today.isoformat()
    end = (today + timedelta(days=6)).isoformat()
    executions = {entry["occurrence_id"]: entry for entry in report["workouts"]} if report else {}
    plans = []
    for row in service.rows(
        """SELECT o.id,o.day,o.definition,o.workout_id,o.role,a.activity_id
           FROM workout_occurrences o LEFT JOIN training_associations a ON a.occurrence_id=o.id
           WHERE o.state='published' AND o.day BETWEEN ? AND ? ORDER BY o.day,o.id""",
        first,
        end,
    ):
        entry = executions.get(
            row["id"],
            {
                "status": "completed" if row["activity_id"] is not None else "published",
                "role": row["role"],
                "activity_id": row["activity_id"],
            },
        )
        if row["day"] > first and entry["activity_id"] is not None:
            continue
        details = href("/planner/workout", id=row["workout_id"], occurrence=row["id"])
        plans.append(
            DashboardWorkout(
                row["day"],
                StructuredWorkout.model_validate_json(row["definition"]),
                details,
                *remote_status(entry, problem=False),
                entry["activity_id"],
            )
        )
    local = report["local_workouts"] if report else service.local_structured(first, end)
    if report and report["end_date"] < end:
        local = local + service.local_structured(
            (local_day(report["end_date"]) + timedelta(days=1)).isoformat(), end
        )
    for item in local:
        if (
            item["day"] < first
            or item["state"] == "unselected"
            or (item["day"] > first and item["activity_id"] is not None)
        ):
            continue
        details = href("/planner/local-workout", id=item["id"])
        plans.append(
            DashboardWorkout(
                item["day"],
                StructuredWorkout.model_validate(item["workout"]),
                details,
                *local_status(item),
                item["activity_id"],
            )
        )
    return sorted(plans, key=lambda plan: plan.day)


def today_item(plan: DashboardWorkout, result: str) -> str:
    workout = plan.workout
    sport = workout_sport_label(workout.sport_type, workout.activity_type)
    kind = translate(CLASSIFICATIONS[workout.classification])
    volume = planned_volume(workout_summary(workout))
    targets = workout_targets(workout)
    goal = f" · <span>Doel {targets}</span>" if targets else ""
    planned = f"<span>Gepland</span> · {sport}" if result else sport
    return (
        f'<li class="today-item entry-{plan.status}">'
        f'<a class="today-name" href="{plan.details}">{verbatim(workout.name)}</a>{status_label(plan.status, plan.label)}'
        f'{result}<p class="muted today-facts">{planned} · {kind} · <span>{volume}</span>{goal}</p></li>'
    )


def upcoming_panel(plans: list[DashboardWorkout], today: date) -> str:
    rows = []
    for plan in plans:
        day = local_day(plan.day)
        if day <= today:
            continue
        workout = plan.workout
        facts = " · ".join(
            filter(
                None,
                (
                    workout_sport_label(workout.sport_type, workout.activity_type),
                    planned_volume(workout_summary(workout)),
                    workout_targets(workout),
                ),
            )
        )
        rows.append(
            f"<li><span>{weekday_name(day)} {display_date(day, include_year=False)}</span>"
            f'<div><a href="{plan.details}">{verbatim(workout.name)}</a> {status_label(plan.status, plan.label)}'
            f'<p class="muted">{facts}</p></div></li>'
        )
    if not rows:
        return ""
    return (
        '<section class="panel upcoming-workouts"><div class="heading"><h2>Komende trainingen</h2>'
        f'<a href="/planner">Naar agenda</a></div><ul class="today-list">{"".join(rows)}</ul></section>'
    )


def today_state(service: WorkoutManager, today: date, has_items: bool) -> str:
    key = today.isoformat()
    rule = rule_for_day(service.preferences(key, key), today)
    rest_day = any(day["activity"] == "rest" for day in service.local_plan_days(key, key))
    rest = rest_day or (rule["blocked"] and rule["reason"] == "rest")
    if has_items:
        return '<p class="muted">Rustdag volgens je planning</p>' if rest else ""
    elif rest:
        content = '<p class="today-state">Rustdag</p>'
    elif rule["blocked"] and rule["reason"] == "unavailable":
        content = '<p class="today-state">Verhinderd</p>'
    else:
        preference = ""
        if not rule["blocked"] and (sport := rule.get("sport")):
            choices = " of ".join(
                SPORT_LABELS[item] for item in [sport, *rule.get("alternatives", [])]
            )
            preference = f'<p class="muted">Weekindeling · {choices}</p>'
        content = f'<p class="today-state">Geen workout gepland</p>{preference}'
    return content


def today_panel(
    today: date,
    plans: list[DashboardWorkout],
    results: dict[int, str],
    previous: str,
    state: str,
    notices: str,
    enabled: bool,
) -> str:
    key = today.isoformat()
    items = []
    for plan in sorted(plans, key=lambda item: item.activity_id is None):
        if plan.day == key:
            result = results.pop(plan.activity_id, "") if plan.activity_id is not None else ""
            items.append(today_item(plan, result))
    items.extend(
        f'<li class="today-item entry-completed">{result}</li>' for result in results.values()
    )
    link = (
        f'<a href="{href("/planner", date=key, period="week")}">Naar agenda</a>' if enabled else ""
    )
    if len(items) > 1:
        state += f'<p class="muted">{len(items)} trainingen vandaag</p>'
    content = f'<ul class="today-list">{"".join(items)}</ul>' if items else ""
    if not content and not state:
        state = '<p class="muted">Vandaag nog geen activiteiten.</p>'
    return (
        '<section class="panel today-training"><div class="heading">'
        f'<h2><span class="today-icon">{icon("activity")}</span>Vandaag</h2>{link}</div>'
        f"{state}{content}{previous}{notices}</section>"
    )


STATUS_MARKS = {
    "completed": "✓",
    "partial": "◐",
    "missed": "✕",
    "problem": "!",
    "event": "⚑",
    "optional": "○",
    "local": "◇",
}


def status_label(status: str, label: str) -> str:
    mark = STATUS_MARKS.get(status)
    prefix = f'<span aria-hidden="true">{mark}</span> ' if mark else ""
    return f'<small class="entry-status">{prefix}{label}</small>'


def remote_status(entry: dict[str, Any], *, problem: bool) -> tuple[str, str]:
    state = entry["status"]
    optional = entry.get("role") == "optional"
    if state == "published" and problem:
        return "problem", "Gepland · Garmin controleren"
    status = {
        "completed": "completed",
        "partially_completed": "partial",
        "missed": "missed",
        "unmatched": "open",
        "cancelled": "cancelled",
    }.get(state, "optional" if optional else "scheduled")
    label = STATES[state]
    if optional and state not in {"completed", "partially_completed"}:
        label = f"Optioneel · {label}"
    return status, label


def local_status(item: dict[str, Any]) -> tuple[str, str]:
    if item["activity_id"] is not None:
        return "completed", "Uitgevoerd · Alleen lokaal"
    if item["state"] == "choice":
        return "optional", "Keuze · Alleen lokaal"
    if item["role"] == "optional":
        return "optional", "Optioneel · Alleen lokaal"
    return "local", "Alleen lokaal"


def activity_links(
    activity_id: int, running: bool, analysis: bool, *, compact: bool = False
) -> str:
    path = f"/{'runs' if running else 'activities'}/{activity_id}"
    link = f'<a href="{path}">{"Activiteit" if compact else "Activiteit bekijken"}</a>'
    return link + (analysis_link(path) if analysis else "")


def stored_measurements(
    service: WorkoutManager, start: date, end: date, activity_ids: set[int]
) -> tuple[list[sqlite3.Row], dict[int, tuple[str, dict[str, Any]]], set[int], set[int]]:
    """Read stored activities for local days and the measurements of linked activities.

    Returns the activities within the days, measurements by activity, run ids and the ids
    with a saved ChatGPT analysis.
    """
    if not (service.cfg.data / "analyzer.sqlite3").is_file():
        return [], {}, set(), set()
    measured: dict[int, tuple[str, dict[str, Any]]] = {}
    run_ids: set[int] = set()
    with open_store(service.cfg.data) as store:
        first = datetime.combine(start, time.min, service.zone).timestamp()
        last = datetime.combine(end + timedelta(days=1), time.min, service.zone).timestamp()
        rows = store.activities_between(first, last)
        for row in rows:
            measured[row["id"]] = (stored_sport(row), json.loads(row["metrics"] or "{}"))
            if row["is_run"]:
                run_ids.add(row["id"])
        for activity_id in activity_ids - set(measured):
            if (run := store.run_state(activity_id)) is not None:
                run_ids.add(activity_id)
                measured[activity_id] = ("running", json.loads(run["metrics"] or "{}"))
            elif (other := store.activity_summary(activity_id)) is not None:
                measured[activity_id] = (stored_sport(other), json.loads(other["metrics"] or "{}"))
        analysis_ids = store.activity_analysis_ids(activity_ids | set(measured))
    return rows, measured, run_ids, analysis_ids


def planned_volume(totals: dict[str, Any]) -> str:
    entries = []
    if totals["exact_distance_m"] is not None:
        entries.append(distance(totals["exact_distance_m"]))
    elif totals["estimated_distance_m"]:
        entries.append(
            "ca. "
            + "–".join(dict.fromkeys(distance(value) for value in totals["estimated_distance_m"]))
        )
    elif totals.get("calculable_distance_m") is not None:
        entries.append(f"{distance(totals['calculable_distance_m'])} deels bepaald")
    if totals["exact_duration_s"] is not None:
        entries.append(duration(totals["exact_duration_s"]))
    elif totals["estimated_duration_s"]:
        entries.append(
            "ca. "
            + "–".join(dict.fromkeys(duration(value) for value in totals["estimated_duration_s"]))
        )
    elif totals.get("calculable_duration_s") is not None:
        entries.append(f"{duration(totals['calculable_duration_s'])} deels bepaald")
    return " · ".join(entries) or "Open duur"


def target_label(step: Step, *, sport: str = "running") -> str:
    if step.target is None:
        return "Vrij"
    if step.target.type == "speed":
        values = [
            format_number(float(bound), 3).rstrip("0").rstrip(".,")
            for bound in (step.target.low, step.target.high)
        ]
        return "–".join(dict.fromkeys(values)) + " km/h"
    low, high = int(step.target.low), int(step.target.high)
    if step.target.type == "pace":
        return per_km(low) if low == high else f"{duration(low)}–{per_km(high)}"
    if step.target.type == "rowing_pace":
        return (
            f"{duration(low)} /500 m" if low == high else f"{duration(low)}–{duration(high)} /500 m"
        )
    unit = {
        "heart_rate": "bpm",
        "power": "W",
        "cadence": "rpm" if sport == "cycling" else "spm",
        "stroke_rate": "slagen/min",
    }[step.target.type]
    return f"{low} {unit}" if low == high else f"{low}–{high} {unit}"


# Qualitative heights for steps whose effort cannot be placed on the quantitative scale.
# They stay below the lowest quantitative level so known target progressions keep their order.
PROFILE_LEVELS = {"rest": 0.15, "recovery": 0.25, "warmup": 0.25, "cooldown": 0.25, "run": 0.6}
# Only targets on a shared physiological scale are compared. Cadence and stroke rate
# describe technique, not intensity.
EFFORT_SCALES = {
    "pace": "speed",
    "rowing_pace": "speed",
    "speed": "speed",
    "heart_rate": "heart_rate",
    "power": "power",
}


def step_seconds(step: Step) -> float | None:
    """Planned duration; distance steps use their speed target, like the workout summary."""
    if step.duration.type == "time":
        return float(step.duration.value or 0)
    speeds = target_speeds(step.target)
    if step.duration.type == "distance" and speeds:
        return sum((step.duration.value or 0) / speed for speed in speeds) / 2
    return None


def step_effort(step: Step) -> tuple[str, float] | None:
    """The target midpoint on its scale; faster pace means a higher speed."""
    if step.target is None or (scale := EFFORT_SCALES.get(step.target.type)) is None:
        return None
    low, high = target_speeds(step.target) or (int(step.target.low), int(step.target.high))
    return scale, (low + high) / 2


def workout_profile(steps: list[tuple[Step, str]]) -> str:
    """Render the planned steps as blocks: width follows duration, height follows effort.

    Steps sharing the most common comparable target scale get quantitative heights. Other
    steps get a lighter block at a level for their step type; open durations are outlined.
    """
    if not steps:
        return ""
    known = [seconds for step, _ in steps if (seconds := step_seconds(step))]
    fallback = sum(known) / len(known) if known else 60.0
    widths = [step_seconds(step) or fallback for step, _ in steps]
    efforts = [step_effort(step) for step, _ in steps]
    scales = Counter(effort[0] for effort in efforts if effort)
    scale = max(scales, key=lambda name: scales[name]) if scales else None
    values = [effort[1] for effort in efforts if effort and effort[0] == scale]
    low, high = min(values, default=0.0), max(values, default=0.0)
    gap = min(4.0, 200 / len(steps))
    ratio = (1000 - gap * (len(steps) - 1)) / sum(widths)
    blocks = []
    x = 0.0
    for (step, label), width, effort in zip(steps, widths, efforts, strict=True):
        classes = f"step-{step.kind}"
        if effort and effort[0] == scale:
            level = 1.0 if high == low else 0.35 + 0.65 * (effort[1] - low) / (high - low)
        else:
            level = PROFILE_LEVELS[step.kind]
            classes += " step-approx"
            label += f" · {translate('hoogte op staptype')}"
        if step_seconds(step) is None:
            classes += " step-open"
        height = 100 * level
        blocks.append(
            f'<rect class="{classes}" x="{x:.1f}" y="{100 - height:.1f}" '
            f'width="{width * ratio:.1f}" height="{height:.1f}" data-label="{text(label)}"></rect>'
        )
        x += width * ratio + gap
    caption = translate("Gepland workoutprofiel")
    return (
        f'<figure class="workout-profile-chart" data-workout-profile><figcaption class="label">{caption}</figcaption>'
        f'<svg class="workout-profile" viewBox="0 0 1000 100" preserveAspectRatio="none" tabindex="0" '
        f'role="img" aria-label="{caption}. {translate("Gebruik de pijltjestoetsen om stappen te bekijken.")}">'
        f"{''.join(blocks)}</svg>"
        '<output class="chart-tooltip" aria-live="polite" hidden></output></figure>'
    )


def workout_view(workout: StructuredWorkout) -> str:
    rows = []
    profile: list[tuple[Step, str]] = []
    summary = workout_summary(workout)
    for index, item in enumerate(workout.steps, 1):
        steps = item.steps if isinstance(item, Repeat) else [item]
        repetitions = item.repetitions if isinstance(item, Repeat) else 1
        if isinstance(item, Repeat):
            skip = " · <span>laatste herstel vervalt</span>" if item.skips() else ""
            rows.append((str(index), f"<span>{item.repetitions}× herhalen</span>{skip}", "—", "—"))
        described = []
        for item_index, step in enumerate(steps, 1):
            step_number = f"{index}.{item_index}" if isinstance(item, Repeat) else str(index)
            unit = step.duration.type
            value = (
                duration(step.duration.value)
                if unit == "time"
                else distance(step.duration.value)
                if unit == "distance"
                else "Lap-knop"
            )
            kind = SPORT_LABELS[workout.sport_type] if step.kind == "run" else KINDS[step.kind]
            goal = target_label(step, sport=workout.sport_type)
            swatch = f'<span class="step-swatch step-{step.kind}" aria-hidden="true"></span>'
            rows.append(
                (step_number, f'<span class="step-kind">{swatch}{kind}</span>', value, goal)
            )
            planned = translate(value)
            if (seconds := step_seconds(step)) is None:
                planned += f" · {translate('duur onbekend')}"
            elif unit == "distance":
                planned += f" (ca. {duration(seconds)})"
            label = " · ".join(
                (f"{translate('Stap')} {step_number}", translate(kind), planned, translate(goal))
            )
            described.append((step, label))
        for repetition in range(repetitions):
            skipped = repetition == repetitions - 1 and isinstance(item, Repeat) and item.skips()
            profile.extend(described[:-1] if skipped else described)
    notes = "".join(
        f'<p class="workout-text">{verbatim(value)}</p>'
        for value in (workout.description, workout.purpose, workout.notes)
        if value
    )
    bars = workout_profile(profile)
    sport_label = workout_sport_label(workout.sport_type, workout.activity_type)
    classification = translate(CLASSIFICATIONS[workout.classification])
    return f'<section class="panel"><div class="heading"><h2>{verbatim(workout.name)}</h2><span class="pill">{sport_label} · {classification}</span></div>{notes}<p class="insight">{planned_volume(summary)}</p>{bars}<div class="workout-steps">{table(("Stap", "Inspanning", "Duur of afstand", "Doel"), rows)}</div></section>'


def comparisons(entries: list[dict[str, Any]], *, activity_id: int | None = None) -> str:
    rows = []
    for entry in entries:
        ident = entry["activity_id"]
        if activity_id is not None and ident != activity_id:
            continue
        label = {
            "manual": "Handmatig gekoppeld",
            "explicit_garmin": "Garmin-koppeling",
            "inferred_name_and_steps": "Afgeleid uit naam en stappen",
        }.get(entry.get("match") or "", "")
        destination = (
            f'<a href="{href("/planner/execution", id=entry["occurrence_id"])}">{label or "Koppeling bekijken"}</a>'
            if entry["status"] != "cancelled"
            else "—"
        )
        rows.append(
            (
                text(entry["date"]),
                f'<a href="{href("/planner/workout", id=entry["workout_id"])}">{verbatim(entry["name"])}</a>',
                STATES[entry["status"]],
                planned_volume(entry["planned"]),
                f"{distance(entry['actual_distance_m'])} · {duration(entry['actual_duration_s'])}"
                if ident
                else "—",
                destination,
            )
        )
    if not rows:
        return ""
    return (
        '<details class="panel"><summary>Gepland en uitgevoerd</summary>'
        + table(
            ("Datum", "Workout", "Status", "Gepland", "Uitgevoerd", "Koppeling"),
            rows,
        )
        + "</details>"
    )


def calendar_entry(
    status: str,
    name: str,
    label: str,
    summary: str = "",
    context: str = "",
    links: str = "",
    *,
    compact: bool,
    classes: str = "",
    title: str = "",
    symbol: str = "activity",
) -> str:
    lines = [context, summary]
    body = "".join(f"<small>{line}</small>" for line in lines if line)
    if links:
        body += f'<small class="entry-links">{links}</small>'
    title_attr = f' title="{text(title)}"' if title and compact else ""
    marker = "" if compact else f'<i class="entry-icon">{icon(symbol)}</i>'
    return (
        f'<li class="workout-entry entry-{status}{" " + classes if classes else ""}"{title_attr}>'
        f"{name}{marker}{status_label(status, label)}{body}</li>"
    )


def calendar_year(service: WorkoutManager, start: date, stop: date) -> str:
    planned = {
        row["month"]: row["sessions"]
        for row in service.rows(
            """SELECT substr(day,1,7) AS month, count(*) AS sessions FROM (
                   SELECT day FROM workout_occurrences WHERE state='published' AND day>=? AND day<?
                   UNION ALL
                   SELECT day FROM local_training_sessions WHERE state='planned' AND day>=? AND day<?
               ) GROUP BY month""",
            start.isoformat(),
            stop.isoformat(),
            start.isoformat(),
            stop.isoformat(),
        )
    }
    recorded: Counter[str] = Counter()
    if (service.cfg.data / "analyzer.sqlite3").is_file():
        with open_store(service.cfg.data) as store:
            rows = store.training_activities(
                datetime.combine(start, time.min, service.zone).timestamp(),
                datetime.combine(stop, time.min, service.zone).timestamp(),
            )
            recorded.update(
                datetime.fromtimestamp(row["started"], service.zone).strftime("%Y-%m")
                for row in rows
            )
    months = (start.replace(month=index) for index in range(1, 13))
    return (
        '<section class="panel">'
        + table(
            ("Maand", "Workouts in de planner", "Uitgevoerde activiteiten"),
            [
                (
                    f'<a href="{href("/planner", date=month, period="month")}">{display_month(month)}</a>',
                    str(planned.get(month.isoformat()[:7], 0)),
                    str(recorded[month.isoformat()[:7]]),
                )
                for month in months
            ],
        )
        + "</section>"
    )


def calendar_navigation(period: str, selected: date, today: date, start: date, stop: date) -> str:
    end = stop - timedelta(days=1)
    if period == "week":
        same_year = start.year == end.year
        first = (
            str(start.day)
            if same_year and start.month == end.month
            else display_date(start, include_year=not same_year)
        )
        caption = (
            f"{first} – {display_date(end, include_year=not same_year or end.year != today.year)}"
        )
    else:
        caption = period_label(period, start, stop)
    previous = (
        f'<a href="{href("/planner", date=start - timedelta(days=1), period=period)}" aria-label="Vorige" rel="prev">{icon("chevron-left", 22)}</a>'
        if start > date.min
        else "<span></span>"
    )
    following = selected + (stop - start) if period in ROLLING_DAYS else stop
    next_link = f'<a href="{href("/planner", date=following, period=period)}" aria-label="Volgende" rel="next">{icon("chevron-right", 22)}</a>'
    return (
        f'<nav class="planner-period-navigation" aria-label="Periodenavigatie">'
        f"{previous}<strong>{text(caption)}</strong>{next_link}</nav>"
    )


def calendar_html(
    service: WorkoutManager,
    selected: date,
    period: str,
    csrf: str,
    live: bool,
) -> str:
    if period not in PERIOD_CHOICES:
        raise AppError("invalid_workout_calendar_range")
    start, stop = period_bounds(period, selected)
    end = stop - timedelta(days=1)
    days = (stop - start).days
    compact = days > 7
    today = service.today()
    views = "".join(
        f'<a href="{href("/planner", date=selected, period=key)}"'
        f"{' aria-current="page"' if key == period else ''}>{label}</a>"
        for key, label in PERIOD_CHOICES.items()
    )
    refresh = (
        f'<a href="{href("/planner", date=selected, period=period, live=1)}">Garmin-agenda ophalen</a>'
        if period != "year"
        else ""
    )
    page_heading = f"""<div class="heading planner-heading"><h1>Agenda</h1><div class="planner-actions">
<a class="button" href="/planner/builder">Workout maken</a>
<details class="planner-views"><summary class="icon-button" aria-label="Agendaweergave" title="{text(translate("Agendaweergave"))}">{icon("calendar", 22)}</summary>
<nav aria-label="Agendaweergave"><a href="{href("/planner", period=period)}">Vandaag</a>{views}{refresh}</nav></details></div></div>"""
    controls = calendar_navigation(period, selected, today, start, stop)
    if period == "year":
        return page(f"{page_heading}{controls}{calendar_year(service, start, stop)}")
    report = review_period(service, start, end, activity_limit=None)
    entries = report["workouts"]
    local_workouts = report["local_workouts"]
    activities = report["actual"]["recent_activities"]
    linked_ids = {
        item["activity_id"]
        for item in [*entries, *local_workouts]
        if item["activity_id"] is not None
    }
    activity_ids = linked_ids | {item["activity_id"] for item in activities}
    update, relation = None, ""
    if (service.cfg.data / "analyzer.sqlite3").is_file():
        with open_store(service.cfg.data) as store:
            if period in {"week", "month"}:
                update = store.coaching_update(period, start)
            if update is None and period == "week":
                # A week belongs to the month that contains its Thursday (ISO week rule).
                month = (start + timedelta(days=3)).replace(day=1)
                update, relation = store.coaching_update("month", month), "month"
    _, measured, run_ids, analysis_ids = (
        stored_measurements(service, start, end, activity_ids)
        if activity_ids
        else ([], {}, set(), set())
    )

    def completion_links(activity_id: int) -> str:
        return activity_links(
            activity_id, activity_id in run_ids, activity_id in analysis_ids, compact=compact
        )

    def actual_summary(activity_id: int) -> str:
        sport, metrics = measured.get(activity_id, ("other", {}))
        values = activity_metrics(sport, metrics)
        return (values[0] if compact else " · ".join(values)) if values else ""

    def planned_summary(totals: dict[str, Any]) -> str:
        volume = planned_volume(totals)
        return volume.split(" · ")[0] if compact else volume

    preferences = service.preferences(start.isoformat(), end.isoformat())
    events = event_context(service, limit=30)
    observation = reconciliation_status(service, include_calendar=True)
    external = [
        item
        for item in observation.get("calendar", ())
        if not item["managed"] and start.isoformat() <= item["date"] <= end.isoformat()
    ]
    notice = ""
    if live:
        try:
            external = [
                item
                for item in service.scheduled(start.isoformat(), end.isoformat())["workouts"]
                if not item["managed"]
            ]
        except AppError as exc:
            notice = f'<p class="message">{text(exc.code)}</p>'
    requests = (
        service.rows(
            """
        SELECT id, operation, body, state, source FROM workout_requests
        WHERE (state IN ('pending','approved') AND expires>?) OR state IN ('partial','in_progress')
        ORDER BY created DESC LIMIT 25""",
            service.now(),
        )
        if service.cfg.workouts.enabled
        else []
    )
    local_days = (
        {
            entry["date"]: entry
            for entry in service.local_plan_days(start.isoformat(), end.isoformat())
        }
        if service.cfg.workouts.enabled
        else {}
    )
    card_items: dict[str, list[str]] = {}
    discrepancies = {item["occurrence_id"]: item for item in observation.get("discrepancies", ())}
    scheduled_sports: dict[str, set[str]] = {}
    for entry in entries:
        if entry["status"] == "cancelled":
            continue
        day = entry["date"]
        classification = entry["classification"]
        sport_label = workout_sport_label(entry["sport"], entry["activity_type"])
        scheduled_sports.setdefault(day, set()).add(entry["sport"])
        status, label = remote_status(entry, problem=entry["occurrence_id"] in discrepancies)
        activity_id = entry["activity_id"]
        details = href(
            "/planner/workout",
            id=entry["workout_id"],
            occurrence=entry["occurrence_id"],
            date=selected,
            period=period,
        )
        card_items.setdefault(day, []).append(
            calendar_entry(
                status,
                f'<a href="{details}">{verbatim(entry["name"])}</a>',
                label,
                (actual_summary(activity_id) if activity_id is not None else "")
                or planned_summary(entry["planned"]),
                f"{sport_label} · {translate(CLASSIFICATIONS[classification])}",
                completion_links(activity_id) if activity_id is not None else "",
                compact=compact,
                classes=f"workout-{classification}",
                title=entry["name"],
            )
        )
    alternative_links = []
    for item in local_workouts:
        workout = StructuredWorkout.model_validate(item["workout"])
        details = href("/planner/local-workout", id=item["id"], date=selected, period=period)
        link = f'<a href="{details}">{verbatim(workout.name)}</a>'
        if item["state"] == "unselected":
            alternative_links.append(f"<li>{link} · {display_date(local_day(item['day']))}</li>")
            continue
        sport_label = workout_sport_label(workout.sport_type, workout.activity_type)
        if item["state"] == "planned":
            scheduled_sports.setdefault(item["day"], set()).add(workout.sport_type)
        status, label = local_status(item)
        activity_id = item["activity_id"]
        card_items.setdefault(item["day"], []).append(
            calendar_entry(
                status,
                link,
                label,
                (actual_summary(activity_id) if activity_id is not None else "")
                or planned_summary(workout_summary(workout)),
                f"{sport_label} · {translate(CLASSIFICATIONS[workout.classification])}",
                completion_links(activity_id) if activity_id is not None else "",
                compact=compact,
                classes=f"workout-{workout.classification}",
                title=workout.name,
            )
        )
    for event in events["upcoming_events"]:
        goal = "" if compact else event_goal_label(event)
        card_items.setdefault(event["date"], []).append(
            calendar_entry(
                "event",
                f'<a href="{href("/planner/events", id=event["event_id"])}">{verbatim(event["name"])}</a>',
                "Primair Garmin-evenement" if event.get("primary") else "Garmin-evenement",
                " · ".join(
                    part
                    for part in (
                        distance(event["distance_m"]) if event["distance_m"] is not None else "",
                        goal,
                    )
                    if part
                ),
                compact=compact,
                classes="planner-event",
                title=event["name"],
                symbol="trophy",
            )
        )
    for activity in activities:
        activity_id = activity["activity_id"]
        if activity_id in linked_ids:
            continue
        path = f"/{'runs' if activity_id in run_ids else 'activities'}/{activity_id}"
        card_items.setdefault(activity["started_at"][:10], []).append(
            calendar_entry(
                "completed",
                f'<a href="{path}">{text(activity_name(activity["type"]))}</a>',
                "Uitgevoerd · extra activiteit",
                actual_summary(activity_id),
                links=analysis_link(path).strip() if activity_id in analysis_ids else "",
                compact=compact,
                classes="entry-additional",
            )
        )
    for entry in external:
        difference = discrepancies.get(entry["occurrence_id"], {}).get("kind")
        moved = difference == "moved_externally"
        sport_label = (
            workout_sport_label(entry["sport"], entry.get("activity_type"))
            if entry.get("sport") in SPORT_LABELS
            else ""
        )
        card_items.setdefault(entry["date"], []).append(
            calendar_entry(
                "problem" if moved else "scheduled",
                f"<strong>{verbatim(entry['name'] or 'Garmin-workout')}</strong>",
                "Verplaatst in Garmin" if moved else "Externe Garmin-workout",
                context=sport_label,
                compact=compact,
                title=entry["name"] or "Garmin-workout",
            )
        )
    pending = []
    for request in requests:
        body = json.loads(request["body"])
        name = (
            body.get("name")
            or (body.get("workout") or {}).get("name")
            or ACTIONS[request["operation"]]
        )
        label = f'<a href="{href("/planner/request", id=request["id"])}">{text(name)}</a>'
        pending.append(
            (
                label,
                ACTIONS[request["operation"]],
                STATES[request["state"]],
                text(request["source"]),
            )
        )
        planned = body.get("entries") if request["operation"] == "plan" else [body]
        if request["state"] in {"approved", "pending"}:
            for item in planned:
                if day := item.get("date"):
                    entry_name = (item.get("workout") or {}).get("name") or name
                    card_items.setdefault(day, []).append(
                        calendar_entry(
                            "pending",
                            f'<a href="{href("/planner/request", id=request["id"])}">{verbatim(entry_name)}</a>',
                            STATES[request["state"]],
                            compact=compact,
                            title=entry_name,
                        )
                    )
    active_days = []
    day_strip = []
    for index in range(days):
        day = start + timedelta(days=index)
        key = day.isoformat()
        weekday = WEEKDAYS_SHORT[language.get()][day.weekday()]
        heading_day = weekday_name(day).capitalize() if period == "week" else weekday
        day_label = (
            display_date(day, include_year=False) if period.startswith("rolling") else day.day
        )
        local = local_days.get(key)
        rule = rule_for_day(preferences, day)
        local_card = ""
        if local:
            rest = local["activity"] == "rest"
            label = (
                ("Verplichte rustdag" if rule["reason"] == "rest" else "Geplande rustdag")
                if rest
                else text(local["activity"])
            )
            local_card = calendar_entry(
                "rest" if rest else "local",
                f'<a href="{href("/planner/request", id=local["operation_id"])}">{label}</a>',
                "Rust" if rest else "Alleen in de trainingsplanner",
                compact=compact,
                classes="planner-rest" if rest else "",
                symbol="moon" if rest else "activity",
            )
        if rule["blocked"] and not (local and local["activity"] == "rest"):
            label = {
                "rest": "Verplichte rustdag",
                "unavailable": "Verhinderd",
                "session_limit": "Geen sessies beschikbaar",
                "conflicting_exceptions": "Beschikbaarheid controleren",
            }[rule["reason"]]
            local_card += (
                f'<li class="workout-entry entry-rest planner-rest"><strong>{label}</strong>'
                f'<i class="entry-icon">{icon("moon")}</i></li>'
            )
        if (
            day >= today
            and not rule["blocked"]
            and not card_items.get(key)
            and (main_sport := rule.get("sport"))
        ):
            choices = [main_sport, *rule.get("alternatives", [])]
            label = " of ".join(SPORT_LABELS[sport] for sport in choices)
            status = "Verplicht" if rule.get("strength") == "required" else "Voorkeur"
            hint = "" if compact else f"<small>{status} · nog niet gepland</small>"
            local_card += f'<li class="workout-entry entry-hint"><span>{label}</span>{hint}</li>'
        available_optional = [
            sport
            for sport in rule.get("optional_sports", ())
            if sport not in scheduled_sports.get(key, ())
        ]
        if day >= today and not rule["blocked"] and available_optional and not compact:
            label = " / ".join(SPORT_LABELS[sport] for sport in available_optional)
            local_card += (
                f'<li class="workout-entry entry-hint"><small>Optioneel · {label}</small></li>'
            )
        content = "".join(card_items.get(key, ())) + local_card
        classes = "planner-day" + (" planner-today" if day == today else "")
        classes += "" if content else " planner-empty"
        heading = (
            f'<time datetime="{key}" aria-current="date">{heading_day} {day_label}</time> '
            '<span class="today-badge">Vandaag</span>'
            if day == today
            else f'<time datetime="{key}">{heading_day} {day_label}</time>'
        )
        day_anchor = ""
        if period == "week":
            day_anchor = f' id="agenda-{key}" tabindex="-1"'
            current = ' aria-current="date"' if day == today else ""
            marker = '<span class="planner-day-dot" aria-hidden="true"></span>'
            label = f"{weekday_name(day).capitalize()} {display_date(day)}"
            has_entries = bool(card_items.get(key) or (local and local["activity"] != "rest"))
            day_strip.append(
                f'<a href="#agenda-{key}" aria-label="{text(label)}"{current}>'
                f"<span>{weekday}</span><strong>{day.day}</strong>"
                f"{marker if has_entries else ''}</a>"
            )
        active_days.append(
            f'<section class="{classes}"{day_anchor}><h3>{heading}</h3><ul>{content}</ul></section>'
        )
    if compact:
        active_days[:0] = ['<div class="planner-skip" aria-hidden="true"></div>'] * start.weekday()
    waiting = (
        table(("Workout of plan", "Actie", "Status", "Bron"), pending)
        if pending
        else '<p class="muted">Geen openstaande verzoeken.</p>'
    )
    next_event = next(
        (item for item in events["upcoming_events"] if item["date"] > end.isoformat()), None
    )
    event_link = (
        f'<p class="planner-next-event">Volgend evenement · <a href="{href("/planner/events", id=next_event["event_id"])}">{verbatim(next_event["name"])}</a> · {event_facts(next_event, sport=False)}</p>'
        if next_event
        and not any(item["date"] <= end.isoformat() for item in events["upcoming_events"])
        else ""
    )
    if observation.get("discrepancies"):
        notice += '<p class="message">De Garmin-agenda wijkt af van de planning. <a href="/planner/reconcile">Bekijk de verschillen</a>.</p>'
    weekdays = "".join(f"<span>{name}</span>" for name in WEEKDAYS_SHORT[language.get()])
    header = f'<div class="planner-weekdays" aria-hidden="true">{weekdays}</div>' if compact else ""
    if period == "week":
        calendar_class = " planner-week"
        controls += (
            f'<nav class="planner-day-strip" aria-label="Weekdagen">{"".join(day_strip)}</nav>'
        )
    else:
        calendar_class = " planner-month" if compact else " planner-single-day" if days == 1 else ""
    return page(f"""{page_heading}{controls}{notice}{coaching_update_panel(update, service.zone, relation=relation, collapsible=True)}{progress_summary(report)}
<section class="panel planner-calendar-panel{calendar_class}" aria-label="Agenda">{event_link}{header}<div class="planner-calendar">{"".join(active_days)}</div></section>{period_progress(report, alternative_links)}{comparisons(entries)}
<details class="panel"><summary>Publicatie en verzoeken</summary>{waiting}</details>""")


def planned_amount(value: dict[str, Any], formatter: Callable[[float | None], str]) -> str:
    if value["quality"] in {"empty", "unavailable"}:
        return "—"
    if value["quality"] == "partial":
        return f"{formatter(value['known_or_estimated_parts'])} (deels bepaald)"
    if value["quality"] == "estimated":
        return f"ca. {formatter(value['value'])}"
    return formatter(value["value"])


def progress_bar(
    label: str, value: float, target: float, reading: str, description: str, *, kind: str
) -> str:
    """A compact labelled bar; amounts beyond the target fill it and stay visible as text."""
    return (
        f'<div class="progress-row progress-{kind}"><span>{label}</span><meter min="0" max="{max(value, target):g}" '
        f'value="{value:g}" aria-label="{text(description)}"></meter><small>{reading}</small></div>'
    )


def volume_bar(done: float | None, committed: dict[str, Any] | None, key: str) -> str:
    """All recorded volume against the planned required volume, only for a known target."""
    target = committed[key]["value"] if committed else None
    if done is None or not target:
        return ""
    share = round(100 * done / target)
    return progress_bar(
        "Volume",
        done,
        target,
        f"{share}%",
        f"{share}% van het verplicht geplande volume",
        kind="volume",
    )


def choice_note(choice: dict[str, Any] | None) -> str:
    if not choice:
        return ""
    amount = planned_amount(choice["duration_s"], duration)
    if amount == "—":
        amount = planned_amount(choice["distance_m"], distance)
    value = amount if choice["sessions"] == 1 and amount != "—" else str(choice["sessions"])
    optional = choice.get("optional_sessions", 0)
    if optional == choice["sessions"]:
        return f"Optionele keuze · {value}"
    if not optional:
        return f"Alternatief · {value}"
    return f"Keuze · {value}"


def progress_summary(report: dict[str, Any]) -> str:
    """Planned-versus-completed totals per sport, kept apart from workout adherence."""
    planned, actual = report["planned"], report["actual"]
    items: list[tuple[str, str, list[str]]] = []
    bars: dict[str, str] = {}
    adherence = report.get("adherence", {}).get("by_sport", {})
    for sport in dict.fromkeys([*SPORT_TARGETS, *actual["by_sport"]]):
        committed = planned["committed"]["by_sport"].get(sport)
        optional = planned["optional"]["by_sport"].get(sport)
        recorded = actual["by_sport"].get(sport)
        choice = planned["choices"]["by_sport"].get(sport)
        if not (committed or optional or recorded or choice):
            continue
        key, formatter = (
            ("distance_m", distance) if sport == "running" else ("duration_s", duration)
        )
        done = recorded[key]["recorded_sum"] if recorded else None
        value = formatter(done) if done is not None else "—"
        state = adherence.get(sport, {})
        required = state.get("required", {})
        extra = state.get("additional", {})
        notes = []
        if committed:
            notes.append(f"Verplicht gepland {planned_amount(committed[key], formatter)}")
        if required.get("planned"):
            notes.append(f"{required['completed']} van {required['planned']} verplichte workouts")
        if (chosen := state.get("optional", {})).get("planned"):
            notes.append(f"optioneel {chosen['completed']} van {chosen['planned']}")
        if choice:
            notes.append(choice_note(choice))
        if extra.get("sessions"):
            amount = extra[key]["recorded_sum"]
            notes.append(
                f"extra {formatter(amount)}"
                if committed and amount is not None
                else f"{extra['sessions']} extra"
                if committed
                else f"{extra['sessions']} niet gepland"
            )
        if not state and not committed and recorded:
            notes.append(f"{recorded['sessions']} uitgevoerd")
        bar = volume_bar(done, committed, key)
        if required.get("planned"):
            done_count, planned_count = required["completed"], required["planned"]
            bar += progress_bar(
                "Workouts",
                done_count,
                planned_count,
                f"{done_count}/{planned_count}",
                f"{done_count} van {planned_count} verplichte workouts uitgevoerd",
                kind="workouts",
            )
        if bar:
            bars[recorded_label(sport)] = f'<div class="progress-bars">{bar}</div>'
        items.append((recorded_label(sport), value, notes))
    heading = '<div class="heading"><h2>Voortgang</h2></div>'
    if not items:
        return (
            f'<section class="panel planner-progress">{heading}'
            '<p class="muted">Nog geen geplande of uitgevoerde trainingen in deze periode.</p></section>'
        )
    total = (actual.get("total_duration_s") or {}).get("recorded_sum")
    target = planned["committed"]["total_duration_s"]
    total_notes = ["alle sporten"]
    if target["quality"] != "empty":
        total_notes.insert(0, f"Verplicht gepland {planned_amount(target, duration)}")
    items.append(
        ("Totale trainingstijd", duration(total) if total is not None else "—", total_notes)
    )
    if bar := volume_bar(total, planned["committed"], "total_duration_s"):
        bars["Totale trainingstijd"] = f'<div class="progress-bars">{bar}</div>'
    return f'<section class="panel planner-progress">{heading}{kpi_strip(items, trends=bars)}</section>'


def week_amount(
    done: float | None, target: dict[str, Any] | None, formatter: Callable[[float | None], str]
) -> str:
    """Recorded volume, followed by the required planned volume when it is fully known.

    A partially determined plan is left out here; the calendar progress explains it.
    """
    value = formatter(done) if done is not None else "—"
    if target and target["quality"] in {"exact", "estimated"}:
        value += f" / {planned_amount(target, formatter)}"
    return value


def week_notes(state: dict[str, Any]) -> list[str]:
    """Workout completion counts, kept apart from the recorded volume."""
    notes = []
    required, optional = state.get("required", {}), state.get("optional", {})
    if required.get("planned"):
        notes.append(
            f"{required['completed']} van {required['planned']} verplichte workouts uitgevoerd"
        )
    if optional.get("planned"):
        notes.append(f"optioneel {optional['completed']} van {optional['planned']}")
    if extra := state.get("additional", {}).get("sessions"):
        planned = required.get("planned") or optional.get("planned")
        notes.append(f"{extra} extra" if planned else f"{extra} niet gepland")
    return notes


def dashboard_training_week(today: date, report: dict[str, Any]) -> str:
    """Recorded volume per sport against its required plan, plus workout completion counts.

    Running uses distance; cycling and rowing use duration. Distances are never combined
    across sports, and only sports with planned or recorded training are shown.
    """
    planned, actual = report["planned"], report["actual"]
    adherence = report["adherence"]["by_sport"]
    items: list[tuple[str, str, list[str]]] = []
    bars: dict[str, str] = {}
    for sport in dict.fromkeys([*SPORT_TARGETS, *actual["by_sport"]]):
        committed = planned["committed"]["by_sport"].get(sport)
        recorded = actual["by_sport"].get(sport)
        state = adherence.get(sport, {})
        choice = planned.get("choices", {}).get("by_sport", {}).get(sport)
        if not (
            committed or recorded or planned["optional"]["by_sport"].get(sport) or state or choice
        ):
            continue
        key, formatter = (
            ("distance_m", distance) if sport == "running" else ("duration_s", duration)
        )
        done = recorded[key]["recorded_sum"] if recorded else 0
        notes = week_notes(state)
        if choice:
            notes.append(choice_note(choice))
        if sport == "cycling" and recorded and (metres := recorded["distance_m"]["recorded_sum"]):
            notes.insert(0, distance(metres))
        label = recorded_label(sport)
        items.append(
            (label, week_amount(done, committed[key] if committed else None, formatter), notes)
        )
        if bar := volume_bar(done, committed, key):
            bars[label] = f'<div class="progress-bars">{bar}</div>'
    if not items:
        return ""
    total = (actual.get("total_duration_s") or {}).get("recorded_sum")
    if total is None and not actual["by_sport"]:
        total = 0
    target = planned["committed"]
    items.append(
        (
            "Totale trainingstijd",
            week_amount(total, target["total_duration_s"], duration),
            ["alle sporten"],
        )
    )
    if bar := volume_bar(total, target, "total_duration_s"):
        bars["Totale trainingstijd"] = f'<div class="progress-bars">{bar}</div>'
    return training_week_panel(today, items, bars)


def training_week_panel(
    today: date,
    items: list[tuple[str, str, list[str]]],
    bars: dict[str, str] | None = None,
    *,
    planned: bool = True,
) -> str:
    calendar = href("/planner", date=today, period="week")
    link = (
        f'<a href="{calendar}">Naar agenda</a>'
        if planned
        else '<a href="/summary">Naar training</a>'
    )
    return (
        '<section class="panel dashboard-training-week"><div class="heading">'
        f"<h2>Trainingsweek</h2>{link}</div>{kpi_strip(items, trends=bars)}</section>"
    )


def period_progress(report: dict[str, Any], alternative_links: list[str]) -> str:
    planned, actual, rows = report["planned"], report["actual"], []
    amount = planned_amount
    for sport in dict.fromkeys([*SPORT_TARGETS, *actual["by_sport"]]):
        prediction = planned["committed"]["by_sport"].get(sport)
        recorded = actual["by_sport"].get(sport)
        optional = planned["optional"]["by_sport"].get(sport)
        choice = planned["choices"]["by_sport"].get(sport)
        if prediction or recorded or optional or choice:
            rows.append(
                (
                    text(recorded_label(sport)),
                    str(prediction["sessions"]) if prediction else "—",
                    str(recorded["sessions"]) if recorded else "—",
                    amount(prediction["distance_m"], distance) if prediction else "—",
                    distance(recorded["distance_m"]["recorded_sum"]) if recorded else "—",
                    amount(prediction["duration_s"], duration) if prediction else "—",
                    duration(recorded["duration_s"]["recorded_sum"]) if recorded else "—",
                    amount(optional["duration_s"], duration) if optional else "—",
                    choice_note(choice) or "—",
                )
            )
    if not rows and not alternative_links:
        return ""
    total = actual.get("total_duration_s") or {}
    total_text = f"<p>Totale duur · gepland {amount(planned['committed']['total_duration_s'], duration)} · uitgevoerd {duration(total.get('recorded_sum'))}</p>"
    intensities = []
    for sport, item in planned["committed"]["by_sport"].items():
        times = item["planned_intensity_s"]
        missing = item["intensity_unresolved_steps"]
        intensity_text = f"{duration(times['easy'])} rustig · {duration(times['moderate'])} matig · {duration(times['high'])} intensief · {duration(times['unclassified'])} oningedeeld"
        intensities.append((SPORT_LABELS[sport], intensity_text, str(missing) if missing else "—"))
    intensity_html = (
        "<h3>Geplande intensiteit</h3>"
        + table(("Sport", "Tijd per intensiteit", "Stappen met onbekende duur"), intensities)
        if intensities
        else ""
    )
    return (
        '<details class="panel"><summary>Trainingsoverzicht per sport en intensiteit</summary>'
        + total_text
        + table(
            (
                "Sport",
                "Geplande sessies",
                "Uitgevoerd",
                "Geplande afstand",
                "Afstand uitgevoerd",
                "Geplande duur",
                "Duur uitgevoerd",
                "Optioneel",
                "Keuze",
            ),
            rows,
        )
        + intensity_html
        + (
            f"<h3>Niet gekozen alternatieven</h3><ul>{''.join(alternative_links)}</ul>"
            if alternative_links
            else ""
        )
        + "</details>"
    )


def request_html(service: WorkoutManager, identifier: str, csrf: str) -> str:
    item = service.inspect_request(identifier)
    body = item["body"]
    action = item["operation"]
    state = item["state"]
    preview = body.get("workout")
    workout = workout_view(parse_model(StructuredWorkout, preview)) if preview else ""
    if action == "plan":
        workouts = [
            workout_view(parse_model(StructuredWorkout, entry["workout"]))
            for entry in body["entries"]
        ]
        workout = "".join(
            f"<h3>{text(entry['date'])}</h3>{view}"
            for entry, view in zip(body["entries"], workouts, strict=True)
        )
        if body.get("weeks"):
            totals = [
                (
                    text(week),
                    str(values["workouts"]),
                    distance(values["known_distance_m"] or None),
                    duration(values["known_duration_s"] or None),
                )
                for week, values in body["weeks"].items()
            ]
            workout = (
                table(("Week vanaf", "Workouts", "Bekende afstand", "Bekende tijd"), totals)
                + workout
            )
        if body.get("rest_days"):
            workout += f"<p>Rustdagen {text(', '.join(body['rest_days']))}</p>"
        if body.get("other_sessions"):
            workout += table(
                ("Datum", "Training in de planner", "Notitie"),
                [
                    (
                        text(session["date"]),
                        verbatim(session["activity"]),
                        verbatim(session["notes"]),
                    )
                    for session in body["other_sessions"]
                ],
            )
    date_text = (
        f"<p>{text(body.get('original_date') or '')} → {text(body['date'])}</p>"
        if body.get("date")
        else ""
    )
    advice = body.get("advice", {})
    if advice.get("calendar_entries"):
        date_text += "<p class='muted'>Garmin bevat al een vermelding op een of meer gekozen dagen. De planner controleert de agenda opnieuw bij uitvoering.</p>"
        date_text += table(
            ("Datum", "Garmin-agenda"),
            [
                (text(entry["date"]), verbatim(entry["name"] or "Workout"))
                for entry in advice["calendar_entries"]
            ],
        )
    if advice.get("duplicate_candidates"):
        date_text += '<p class="muted">Identieke Garmin-definitie beschikbaar. De publicatie hergebruikt de definitie als verificatie slaagt.</p>'
    if advice.get("warnings"):
        date_text += '<p class="muted">De agendacontrole in het voorbeeld leverde geen actuele gegevens op.</p>'
    actions = ""
    if state == "pending":
        confirm = service.confirmation(item)
        actions = control(csrf, {"id": identifier}, "approve")
        if confirm == "approve":
            actions += '<input type="hidden" name="confirm" value="approve">'
        else:
            actions += f'<label>Typ {text(confirm)} <input name="confirm" maxlength="32" required autocomplete="off"></label>'
        actions += '<button type="submit">Deze aanvraag goedkeuren</button></form>'
        if preview and action in {"create", "create_schedule"}:
            actions += (
                f'<a href="{href("/planner/builder", draft=identifier)}">Concept aanpassen</a>'
            )
    if state == "approved":
        publish_label = (
            "Opslaan in de planner"
            if preview
            and action in {"create", "create_schedule"}
            and preview["sport_type"] not in GARMIN_WORKOUT_SPORTS
            else "Uitvoeren in Garmin Connect"
        )
        actions = (
            control(csrf, {"id": identifier}, "publish")
            + f'<button type="submit">{publish_label}</button></form>'
        )
    if state == "in_progress" and action == "plan":
        actions = (
            control(csrf, {"id": identifier}, "continue")
            + "<button>Volgende groep publiceren</button></form>"
        )
    if (
        state == "partial"
        and action == "replace"
        and item["source"] == "mcp"
        and not (item["result"] or {}).get("replacement_retry_id")
    ):
        actions = (
            control(csrf, {"id": identifier}, "replacement-retry")
            + "<button>Vervanging opnieuw controleren</button></form>"
        )
    result = ""
    if item["result"]:
        outcome = item["result"]
        result_rows = []
        for entry in outcome.get("entries", [outcome]):
            creation = {
                "created": "Aangemaakt",
                "reused": "Hergebruikt",
                "reconciled": "Teruggevonden",
                "unverified": "Onbevestigd",
            }.get(entry.get("creation", ""), "—")
            scheduling = {
                "scheduled": "Gepland",
                "already_present": "Al aanwezig",
                "present_ownership_unconfirmed": "Aanwezig, eigendom onbekend",
                "publication_uncertain": "Onbevestigd",
            }.get(entry.get("scheduling", ""), "—")
            if entry.get("planning") == "local_only":
                scheduling = "Alleen in de trainingsplanner"
            result_rows.append(
                (
                    text(entry.get("date") or "—"),
                    verbatim(entry.get("name") or "—"),
                    text(STATES.get(entry.get("status"), entry.get("status"))),
                    text(entry.get("workout_id") or "—"),
                    creation,
                    scheduling,
                    text(entry.get("error") or "—"),
                )
            )
        result = table(
            ("Datum", "Workout", "Resultaat", "Garmin-ID", "Definitie", "Agenda", "Detail"),
            result_rows,
        )
        result += '<p class="muted">Synchronisatie met het horloge is onbekend.</p>'
        if action == "plan" and state in {"partial", "failed"}:
            result += (
                control(csrf, {"id": identifier}, "retry")
                + "<button>Alleen mislukte onderdelen opnieuw beoordelen</button></form>"
            )
    label = body.get("name") or (preview or {}).get("name") or ACTIONS[action]
    return page(
        f'<div class="heading"><div><h1>{text(label)}</h1><p>{ACTIONS[action]} · {STATES.get(state, state)}</p></div><a href="/planner">Naar agenda</a></div>{date_text}{workout}<section class="panel" id="approval">{actions}{result}</section>'
    )


def removal_form(csrf: str, identifier: int | str, day: str, query: dict[str, list[str]]) -> str:
    return (
        control(
            csrf,
            {
                "id": identifier,
                "date": day,
                "view_date": query.get("date", [day])[0],
                "period": query.get("period", ["week"])[0],
            },
            "remove-occurrence",
        )
        + '<button class="secondary" data-confirm="Deze workout uit de agenda verwijderen?">Verwijderen uit agenda</button></form>'
    )


def workout_html(
    service: WorkoutManager, ident: int, csrf: str, query: dict[str, list[str]]
) -> str:
    row = service.owned(ident, include_deleted=True)
    deleted = row["state"] == "deleted"
    workout = parse_model(StructuredWorkout, json.loads(row["definition"]))
    actions = (
        control(csrf, {"operation": "schedule", "workout_id": ident}, "change")
        + '<label>Datum <input type="date" name="date" required></label><button>Inplannen</button></form>'
        + f'<a href="{href("/planner/builder", duplicate=ident)}">Dupliceren</a> · <a href="{href("/planner/builder", edit=ident)}">Bewerken</a>'
        + control(csrf, {"workout_id": ident}, "delete-workouts")
        + delete_workouts_button("Workout verwijderen")
        + "</form>"
        if not deleted
        else ""
    )
    status = (
        "Workout verwijderd uit bibliotheek"
        if deleted
        else "Definitie geverifieerd bij publicatie."
    )
    requests = service.rows(
        """
        SELECT id,operation,state,source FROM workout_requests
        WHERE json_extract(result,'$.workout_id')=? OR json_extract(body,'$.workout_id')=?
           OR EXISTS (SELECT 1 FROM json_each(result,'$.entries') WHERE json_extract(value,'$.workout_id')=?)
        ORDER BY created DESC LIMIT 20""",
        ident,
        ident,
        ident,
    )
    audit = [
        (
            f'<a href="{href("/planner/request", id=item["id"])}">{ACTIONS[item["operation"]]}</a>',
            STATES.get(item["state"], item["state"]),
            text(item["source"]),
        )
        for item in requests
    ]
    occurrences = []
    linked: list[dict[str, Any]] = []
    selected_occurrence = query.get("occurrence", [""])[0]
    with open_store(service.cfg.data) as store:
        scheduled = store.db.execute(
            """SELECT id,day,state,definition FROM workout_occurrences WHERE workout_id=?
               ORDER BY (id=?) DESC,day DESC LIMIT 30""",
            (ident, selected_occurrence),
        )
        for entry in scheduled:
            if str(entry["id"]) == selected_occurrence:
                workout = parse_model(StructuredWorkout, json.loads(entry["definition"]))
            day = date.fromisoformat(entry["day"])
            comparison = next(
                item
                for item in compare_period(store, service.zone, day, day, service.clock())
                if item["occurrence_id"] == entry["id"]
            )
            linked.append(comparison)
            item_actions = ""
            if not deleted and entry["state"] == "published":
                item_actions = (
                    control(
                        csrf, {"operation": "reschedule", "occurrence_id": entry["id"]}, "change"
                    )
                    + '<label>Nieuwe datum <input type="date" name="date" required></label><button class="secondary">Verplaatsen</button></form>'
                )
                if comparison["activity_id"] is None and (
                    not selected_occurrence or selected_occurrence == str(entry["id"])
                ):
                    item_actions += removal_form(csrf, entry["id"], entry["day"], query)
            occurrences.append((text(entry["day"]), STATES[comparison["status"]], item_actions))
    return page(
        f'<div class="heading"><h1>{verbatim(workout.name)}</h1><a href="/planner">Naar agenda</a></div>{workout_view(workout)}'
        f'<section class="panel"><h2>Garmin-workout {ident}</h2><p>{status}</p>{actions}</section>'
        f'<section class="panel"><h2>Agendavermeldingen</h2>{table(("Datum", "Status", "Acties"), occurrences)}</section>'
        f'{comparisons(linked)}<details class="panel"><summary>Actiegeschiedenis</summary>{table(("Actie", "Status", "Bron"), audit)}</details>'
    )


PRESETS = {
    "easy": ("Rustige duurloop", "easy"),
    "recovery": ("Herstelloop", "recovery"),
    "long": ("Lange duurloop", "long"),
    "threshold": ("Drempelblokken", "threshold"),
    "vo2max": ("VO₂max-intervallen", "interval"),
    "distance_intervals": ("Afstandsintervallen", "interval"),
    "strides": ("Strides", "interval"),
    "progression": ("Progressieve duurloop", "tempo"),
}


def workout_preset(key: str) -> dict[str, Any]:
    if key not in PRESETS:
        raise AppError("unknown_workout_template")
    name, classification = PRESETS[key]

    def step(kind: str, amount: int, unit: str = "time") -> dict[str, Any]:
        return {"kind": kind, "duration": {"type": unit, "value": amount}}

    if key in {"easy", "recovery", "long"}:
        steps = [step("run", {"easy": 10000, "recovery": 5000, "long": 18000}[key], "distance")]
    elif key == "progression":
        steps = [step("run", amount, "distance") for amount in (5000, 5000, 3000)] + [
            step("cooldown", 2000, "distance")
        ]
    else:
        count, load, unit, recovery = {
            "threshold": (3, 360, "time", 180),
            "vo2max": (5, 240, "time", 120),
            "distance_intervals": (10, 400, "distance", 90),
            "strides": (8, 15, "time", 60),
        }[key]
        steps = [
            step("warmup", 1200 if key == "strides" else 900),
            {
                "kind": "repeat",
                "repetitions": count,
                "skip_last_recovery": True,
                "steps": [step("run", load, unit), step("recovery", recovery)],
            },
            step("cooldown", 900 if key == "vo2max" else 600),
        ]
    return {"name": name, "classification": classification, "steps": steps}


def builder(
    config: WorkoutManager,
    query: dict[str, list[str]],
    csrf: str,
    *,
    error: str = "",
    definition=None,
) -> str:
    workout_id = positive_id(int(query.get("edit", query.get("duplicate", ["0"]))[0]))
    if definition is None and workout_id:
        definition = json.loads(config.owned(workout_id)["definition"])
    if definition is None and (draft := query.get("draft", [""])[0]):
        data = config.inspect_request(draft)["body"]
        definition = {**(data.get("workout") or {}), "scheduled_date": data.get("date")}
    if definition is None and (preset := query.get("template", [""])[0]):
        definition = workout_preset(preset)
    definition = definition or {}
    edit = workout_id if "edit" in query else None
    classes = "".join(
        f'<option value="{key}">{name}</option>' for key, name in CLASSIFICATIONS.items()
    )
    phases = "".join(f'<option value="{key}">{name}</option>' for key, name in KINDS.items())
    error_html = f'<p class="message" role="alert">{text(error)}</p>' if error else ""
    data = text(compact(definition))
    capabilities = text(compact(sport_capabilities()))
    sports = "".join(
        f'<option value="{sport}">{SPORT_LABELS[sport]}</option>' for sport in SPORT_TARGETS
    )
    activity_types = sorted(set().union(*SPORT_SUBTYPES.values()))
    subtypes = "".join(
        f'<option value="{kind}">{WORKOUT_ENVIRONMENTS.get(kind) or activity_name(kind)}</option>'
        for kind in activity_types
    )
    presets = ""
    if not edit and not definition:
        links = "".join(
            f'<a href="{href("/planner/builder", template=key)}">{label}</a>'
            for key, (label, _) in PRESETS.items()
        )
        presets = f'<details class="panel"><summary>Start met een sjabloon</summary><nav class="tabs">{links}</nav></details>'
    content = f'''<div class="heading"><h1>{"Workout bewerken" if edit else "Workout maken"}</h1><a href="/planner">Naar agenda</a></div>{presets}{error_html}
<noscript><p>Schakel JavaScript in om de workoutstappen te bewerken.</p></noscript>
<form class="panel workout-builder" method="post" action="/planner/preview" data-workout-builder="{data}" data-workout-sports="{capabilities}" data-target-limits="{text(compact(TARGET_LIMITS))}">
<input type="hidden" name="csrf" value="{text(csrf)}"><input type="hidden" name="workout" value="">
<input type="hidden" name="edit" value="{edit or ""}">
<div class="builder-meta"><label>Naam <input data-field="name" required maxlength="80"></label>
<label>Sport <select data-field="sport_type"{" disabled" if edit else ""}>{sports}</select></label>
<label>Activiteitsvariant <select data-field="activity_type"><option value="">Vrij</option>{subtypes}</select></label>
<label>Type <select data-field="classification">{classes}</select></label>
{"" if edit else '<label>Agendadatum <input type="date" data-field="scheduled_date"></label>'}
<label>Beschrijving <textarea data-field="description" maxlength="700" rows="2"></textarea></label>
<label>Trainingsdoel <input data-field="purpose" maxlength="200"></label>
<label>Privénotitie <textarea data-field="notes" maxlength="500" rows="2"></textarea></label></div>
<div class="heading"><h2>Stappen</h2><div class="controls"><button type="button" data-add-step>Stap toevoegen</button>
<button type="button" class="secondary" data-add-repeat>Herhaalblok toevoegen</button></div></div>
<div class="builder-steps" data-steps></div>
<p class="muted" data-local-workout hidden>Alleen lokaal</p>
<button type="submit">Voorbeeld bekijken</button>
<template data-step-template><fieldset class="builder-step"><legend>Stap</legend><div class="builder-fields">
<label>Inspanning <select data-step-kind>{phases}</select></label>
<label>Geplande intensiteit <select data-step-intensity><option value="">Afleiden</option><option value="easy">Rustig</option><option value="moderate">Matig</option><option value="high">Intensief</option><option value="unclassified">Onbekend</option></select></label>
<label>Duurtype <select data-duration-type><option value="time">Tijd</option><option value="distance">Afstand</option><option value="lap_button">Lap-knop</option></select></label>
<label><span data-duration-label></span><input data-duration-value required></label>
<label>Doel <select data-target-type><option value="">Vrij</option><option value="pace">Tempo (min/km)</option><option value="heart_rate">Hartslag</option><option value="power">Vermogen</option><option value="cadence">Cadans</option><option value="speed">Snelheid (km/h)</option><option value="rowing_pace">Tempo /500 m</option><option value="stroke_rate">Slagfrequentie</option></select></label>
<label><span data-low-label></span><input data-target-low></label><label><span data-high-label></span><input data-target-high></label>
<output class="muted" data-target-equivalent hidden></output></div>
<div class="controls"><button type="button" class="secondary" data-up>Omhoog</button><button type="button" class="secondary" data-down>Omlaag</button><button type="button" class="secondary" data-remove>Verwijderen</button></div></fieldset></template>
<template data-repeat-template><fieldset class="builder-repeat"><legend>Herhaalblok</legend><div class="controls">
<label>Herhalingen <input type="number" min="2" max="40" required data-count value="3"></label>
<label><input type="checkbox" data-skip checked> Laatste herstel overslaan</label></div><div class="builder-steps" data-repeat-steps></div>
<div class="controls"><button type="button" data-add-child>Stap in blok toevoegen</button><button type="button" class="secondary" data-up>Omhoog</button><button type="button" class="secondary" data-down>Omlaag</button><button type="button" class="secondary" data-remove>Blok verwijderen</button></div></fieldset></template>
</form>'''
    return page(content)


def execution_target(step: Step, average: float | None, *, sport: str = "running") -> str:
    if average is None or step.target is None:
        return "—"
    target_type = step.target.type
    if target_type == "pace":
        return per_km(average)
    if target_type == "rowing_pace":
        return f"{duration(average)} /500 m"
    unit = {
        "heart_rate": "bpm",
        "power": "W",
        "cadence": "rpm" if sport == "cycling" else "spm",
        "stroke_rate": "slagen/min",
        "speed": "km/u",
    }[target_type]
    return f"{round(average, 1):g} {unit}"


def execution_page(service: WorkoutManager, occurrence_id: int | str, csrf: str) -> str:
    item = service.execution(occurrence_id)
    execution = item["execution"]
    candidate_ids = item["candidate_activity_ids"]
    candidates = (
        f'<p class="muted">Mogelijke activiteiten · {text(", ".join(str(value) for value in candidate_ids))}</p>'
        if candidate_ids
        else ""
    )
    form = (
        control(csrf, {"occurrence_id": occurrence_id}, "association")
        + input_field(
            "activity_id",
            "Activiteit-ID",
            item["activity_id"],
            kind="number",
            attributes='min="1" required',
        )
        + input_field("reason", "Toelichting", attributes='maxlength="400"')
        + '<label><input name="substitution" type="checkbox" value="1"> Bewuste vervanging door een andere sport</label><button>Koppeling opslaan</button></form>'
    )
    if item["activity_id"] is not None:
        form += (
            control(csrf, {"occurrence_id": occurrence_id}, "association")
            + '<button class="secondary">Koppeling verwijderen</button></form>'
        )
    rows = []
    for step in execution["steps"]:
        planned = Step.model_validate(step["planned"])
        amount = (
            duration(planned.duration.value)
            if planned.duration.type == "time"
            else distance(planned.duration.value)
            if planned.duration.type == "distance"
            else "Lap-knop"
        )
        rows.append(
            (
                KINDS[step["kind"]],
                amount,
                f"{duration(step.get('actual_duration_s'))} · {distance(step.get('actual_distance_m'))}",
                target_label(planned, sport=item["sport"]),
                execution_target(planned, step.get("actual_target_value"), sport=item["sport"]),
                "Binnen bereik"
                if step.get("target_achieved_by_average") is True
                else "Buiten bereik"
                if step.get("target_achieved_by_average") is False
                else "—",
                text(
                    step.get("recovery_heart_rate_drop_bpm")
                    if step.get("recovery_heart_rate_drop_bpm") is not None
                    else "—"
                ),
            )
        )
    summary = (
        table(
            ("Stap", "Gepland", "Gemeten", "Doel", "Gemiddelde", "Beoordeling", "HF-daling (bpm)"),
            rows,
        )
        if rows
        else "<p>Onvoldoende gegevens om de uitgevoerde stappen betrouwbaar te vergelijken.</p>"
    )
    return page(
        f'<h1>{verbatim(item["name"])}</h1><section class="panel"><h2>Uitvoering</h2>{candidates}{form}<p>{execution["matched_work_intervals"]} van {execution["planned_work_intervals"]} werkblokken gekoppeld.</p>{summary}</section>',
        "Workoutuitvoering",
    )


def handle_get(service: WorkoutManager, path: str, raw_query: str, csrf: str) -> str:
    if not service.cfg.workouts.enabled or service.cfg.workouts.error:
        return page(f"<h1>Agenda</h1>{status_panel(service.status())}")
    query = parse_qs(raw_query, max_num_fields=12)
    if path == "/planner/preferences":
        return preferences_page(service, csrf, query.get("exception", [""])[0])
    if path == "/planner/events":
        return events_page(service, query, csrf)
    if path == "/planner/reconcile":
        return reconciliation_page(service, csrf)
    if path == "/planner/library" or path == "/planner" and query.get("library") == ["1"]:
        return library_page(service, query | {"live": ["1"]} if path == "/planner" else query, csrf)
    if path == "/planner/execution":
        identifier = query.get("id", ["0"])[0]
        return execution_page(
            service, identifier if len(identifier) == 32 else int(identifier), csrf
        )
    if path == "/planner/local-workout":
        local_rows = service.rows(
            """SELECT s.id,s.day,s.definition,s.state,a.activity_id
               FROM local_training_sessions s LEFT JOIN training_local_associations a ON a.session_id=s.id
               WHERE s.id=?""",
            query.get("id", [""])[0],
        )
        if not local_rows:
            raise AppError("workout_not_found")
        entry = local_rows[0]
        workout = StructuredWorkout.model_validate_json(entry["definition"])
        label = {
            "choice": "Alternatieve training",
            "cancelled": "Workout verwijderd uit agenda",
        }.get(entry["state"], "Lokaal geplande training")
        actions = ""
        if entry["state"] == "planned":
            actions = f'<p><a href="{href("/planner/execution", id=entry["id"])}">Uitvoering en koppeling bekijken</a></p>'
        if (
            entry["state"] in {"planned", "choice"}
            and entry["day"] is not None
            and entry["activity_id"] is None
        ):
            actions += removal_form(csrf, entry["id"], entry["day"], query)
        return page(f"<h1>{label}</h1>{workout_view(workout)}{actions}")
    if path == "/planner/request":
        return request_html(service, query.get("id", [""])[0], csrf)
    if path == "/planner/workout":
        ident = positive_id(int(query.get("id", ["0"])[0]))
        if ident is None:
            raise AppError("workout_id_required")
        if query.get("live") == ["1"]:
            remote = service.details(ident)
            rows = []
            for segment in remote["garmin_steps"]:
                for step in segment["steps"]:
                    label = {
                        1: "Inlopen",
                        2: "Uitlopen",
                        3: "Interval",
                        4: "Herstel",
                        5: "Rust",
                        6: "Herhaalblok",
                    }.get(step["step_type"], "Stap")
                    condition = step["end_type"]
                    amount = (
                        duration(step["duration"])
                        if condition == 2
                        else distance(step["duration"])
                        if condition == 3
                        else "Lap-knop"
                        if condition == 1
                        else "—"
                    )
                    rows.append((label, amount, text(step.get("repetitions") or "—")))
            return page(
                f"<h1>{verbatim(remote['name'] or 'Garmin-workout')}</h1><p>Garmin-workout {ident} · Alleen bekijken</p>"
                f'<section class="panel"><p class="workout-text">{verbatim(remote["description"])}</p>{table(("Stap", "Duur of afstand", "Herhalingen"), rows)}</section>'
            )
        return workout_html(service, ident, csrf, query)
    if path == "/planner/builder":
        return builder(service, query, csrf)
    date_value = query.get("date", [service.today().isoformat()])[0]
    return calendar_html(
        service,
        local_day(date_value),
        query.get("period", ["week"])[0],
        csrf,
        query.get("live") == ["1"],
    )


def handle_post(service: WorkoutManager, path: str, form: dict[str, list[str]]) -> str:
    def field(name: str) -> str:
        return form.get(name, [""])[0]

    service.enabled()
    ident = field("id")
    if path == "/planner/delete-workouts":
        selected_ids = list(dict.fromkeys(form.get("workout_id", ())))
        if not 0 < len(selected_ids) <= WORKOUT_LIBRARY_LIMIT or any(
            not value.isascii() or not value.isdecimal() or len(value) > 19
            for value in selected_ids
        ):
            return "/planner/library?delete_selection=invalid"
        ids = [positive_id(int(value)) for value in selected_ids]
        if None in ids:
            return "/planner/library?delete_selection=invalid"
        outcomes: Counter[str] = Counter()
        errors = {
            "workout_remove_occurrences_first": "scheduled",
            "workout_calendar_unresolved": "unresolved",
            "workout_not_managed": "protected",
            "workout_ownership_changed": "protected",
            "workout_definition_changed_in_garmin": "protected",
            "workout_preview_stale": "protected",
        }
        for workout_id in dict.fromkeys(ids):
            assert workout_id is not None
            try:
                result = service.delete_library_workout(workout_id)
            except AppError as error:
                result = {"error": error.code}
            status = (
                "deleted"
                if result.get("verified")
                else errors.get(result.get("error", ""), "unconfirmed")
            )
            outcomes[status] += 1
        return f"/planner/library?{urlencode(outcomes)}"
    if path == "/planner/remove-occurrence":
        selected = local_day(field("view_date"))
        period = field("period")
        if period not in PERIOD_CHOICES:
            raise AppError("invalid_workout_calendar_range")
        occurrence_id: int | str | None = (
            ident
            if len(ident) == 32 and all(char in "0123456789abcdef" for char in ident)
            else positive_id(int(ident))
        )
        if occurrence_id is None:
            raise AppError("workout_occurrence_not_removable")
        service.remove_calendar_workout(occurrence_id, field("date"))
        return f"/planner?date={selected.isoformat()}&period={period}"
    if path == "/planner/preview":
        workout = parse_model(StructuredWorkout, json.loads(field("workout")))
        edit = positive_id(int(field("edit") or "0"))
        ident = (
            service.preview_mutation("update", "website", workout_id=edit, workout=workout)[
                "preview_id"
            ]
            if edit
            else service.preview(workout, "website")["preview_id"]
        )
    elif path == "/planner/change":
        ident = service.preview_mutation(
            field("operation"),
            "website",
            workout_id=positive_id(int(field("workout_id") or "0")),
            occurrence_id=positive_id(int(field("occurrence_id") or "0")),
            day=field("date") or None,
        )["preview_id"]
    elif path == "/planner/approve":
        service.approve(ident, field("confirm"))
    elif path == "/planner/retry":
        ident = service.retry_plan(ident, "website")["preview_id"]
    elif path == "/planner/continue":
        service.continue_plan(ident)
    elif path == "/planner/replacement-retry":
        ident = service.retry_replacement(ident).get("operation_id", ident)
    elif path == "/planner/publish":
        service.publish(ident, service.inspect_request(ident)["operation"])
    else:
        return handle_planner_form(service, path, form)
    return f"/planner/request?id={ident}"
