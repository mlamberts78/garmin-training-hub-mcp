from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import sqlite3
import threading
from bisect import bisect_left
from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv6Address, ip_address, ip_network
from itertools import pairwise
from statistics import mean, median
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from . import workout_web
from .activity_recording import recorded_kilometre_laps
from .aerobic import default_environment, environment, performance, period_rows, rolling_median
from .calendar_feed import CalendarFeed
from .config import AppError, AthleteProfile, Config
from .dashboard_language import (
    COOKIE_NAME,
    language,
    request_path,
    select_language,
    select_theme,
    theme,
    translate,
    translate_page,
)
from .fitness import (
    VO2_SPORTS,
    fitness_indicators,
    pace_zone_reference,
    primary_fitness_sport,
    save_vo2_profile,
    vo2_profile,
)
from .garmin_threshold import threshold_value
from .health import Cache, calendar_days, needs_health_check, previous_date, read_health_cache
from .health_data import (
    DATASETS,
    DETAIL_DATASETS,
    HISTORY_DATASETS,
    UNSUPPORTED_METRICS,
    WEIGH_IN_METRICS,
    WEIGH_IN_VERSION,
    metric_definitions,
    weigh_in_time,
)
from .intelligence import (
    Classification,
    Distribution,
    PersonalTrend,
    classify,
    comparable,
    distribution,
    personal_trend,
    recorded_race,
    running_surface,
    weekly_volume,
)
from .normalize import pace, rowing_pace
from .planner_preferences import training_profile
from .planner_review import review_period
from .records import EFFORTS_VERSION, garmin_records, personal_records, record_sport
from .routes import Route
from .sports import ENVIRONMENTS, INDOOR_TYPES, PACE_METRES, sport_key, stored_sport
from .store import Store, open_store
from .training import FRIEL_ZONE_LABELS, pace_zone_distribution
from .training_load import (
    ACTIVITY_LOAD_DAYS,
    MIN_ACTIVITY_SCORES,
    MIN_RECOVERY_BASELINE,
    RECOVERY_BASELINE_DAYS,
    VISIBLE_LOAD_PERIODS,
    ActivityScore,
    LoadTotal,
    LoadWindow,
    compare_activity_load,
    compare_recovery,
    load_advice,
    load_change_percent,
    load_level,
    load_total,
    load_windows,
)
from .training_trends import (
    PERFORMANCE_SPORTS,
    available_sports,
    ordered_sports,
    sport_charts,
    week_buckets,
    week_covered,
)
from .util import (
    ARCHIVE_REQUEST,
    ENRICHMENT_CLAIM,
    ENRICHMENT_REQUEST,
    HEALTH_WINDOWS,
    HISTORY_WINDOWS,
    RECENT_HEALTH_DAYS,
    SYNC_CLAIM,
    SYNC_REQUEST,
    TRAINING_REQUEST_PREFIX,
    ZONE_REQUEST_PREFIX,
    activity_requests,
    atomic_write,
    calendar_period_start,
    compact,
    health_request_path,
    history_request_path,
    next_health_request,
    operational_error_code,
    parse_time,
    run_retry_path,
    training_request_path,
    utcnow,
    zone_request_path,
)
from .web_assets import ASSETS
from .web_components import (
    ANALYSIS_MARKDOWN,
    HISTORY_PERIODS,
    PERIOD_CHOICES,
    RESOLUTION_LABELS,
    ROLLING_DAYS,
    ROLLING_MONTHS,
    RUN_NAMES,
    activity_measurements,
    activity_name,
    activity_rate,
    analysis_link,
    bucket_data,
    bucket_label,
    bucket_start,
    chart_resolution,
    chart_series,
    clock_time,
    coaching_update_panel,
    custom_start,
    display_date,
    display_month,
    display_range,
    distance,
    duration,
    form_period,
    format_number,
    health_chart,
    health_update_panel,
    heart_rate_ranges,
    history_safe_page,
    icon,
    kpi_strip,
    layout,
    measure,
    mini_trend,
    per_km,
    period_bounds,
    period_label,
    period_picker,
    reading_html,
    resample,
    running_distribution,
    short_date,
    sport_label,
    table,
    text,
    verbatim,
    vo2_gauge,
    weekday_name,
)
from .web_performance import (
    P95_MINIMUM,
    PAGES,
    SAMPLE_LIMIT,
    PagePerformance,
    PageRequest,
    page_request,
)
from .workout_completion import compare_period
from .workout_service import WorkoutManager

LOG = logging.getLogger(__name__)
PAGE_SIZES = (15, 30, 60)
DATA_FILTERS = {
    "all": "Alles",
    "full": "Volledig",
    "summary": "Alleen samenvatting",
    "partial": "Gedeeltelijk",
    "queued": "Details in wachtrij",
}
TUNNEL_STATES = {
    "ready": ("Gereed", "good"),
    "not_ready": ("Nog niet gereed", "caution"),
    "unavailable": ("Onbereikbaar", "caution"),
    "stale": ("Status verlopen", "caution"),
    "unknown": ("Nog niet gecontroleerd", ""),
}
FORM_BYTES = 1024
LAN_NETWORKS = tuple(
    ip_network(value)
    for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "fe80::/10")
)
RUN_PATH = re.compile(r"/runs/([1-9][0-9]{0,18})(\.json)?")
ACTIVITY_PATH = re.compile(r"/activities/([1-9][0-9]{0,18})")
RETRY_PATH = re.compile(r"/(runs|activities)/([1-9][0-9]{0,18})/retry")
ANALYSIS_PATH = re.compile(r"/(runs|activities)/([1-9][0-9]{0,18})/analysis")
REMOVE_CHATGPT_ANALYSIS_PATH = re.compile(
    r"/(runs|activities)/([1-9][0-9]{0,18})/chatgpt-analysis/remove"
)
WEEK_PATH = re.compile(r"/weeks/([0-9]{4}-[0-9]{2}-[0-9]{2})")
CALENDAR_PERIODS = ("day", "week", "month")
SUMMARY_PERIODS = {*HISTORY_PERIODS, *ROLLING_DAYS}
# Longer periods skip comparisons with earlier periods and bulk Garmin refresh actions.
COMPARABLE_DAYS = 366
ACTIVITY_TABLE_LIMIT = 100
FRIEL_REFERENCE_LIMIT = 30
# Periods longer than twelve weeks chart their own range instead of the last twelve weeks.
DEVELOPMENT_DAYS = 84
COMPARISON_COLUMNS = 6
COMPARISON_HEALTH = (
    ("Slaap totaal", "sleep_duration", sum),
    ("Gem. slaap per meetdag", "sleep_duration", mean),
    ("Gem. slaapscore", "sleep_score", mean),
    ("Gem. gewicht", "weight_kg", mean),
    ("Gem. vetpercentage", "body_fat_pct", mean),
    ("Gem. spiermassa", "muscle_mass_kg", mean),
    ("Gem. nachtelijke HRV", "hrv_nightly_average", mean),
    ("Gem. rusthartslag", "resting_heart_rate", mean),
    ("Gem. rusthartslag of laagste hartslag", "resting_or_min_heart_rate", mean),
    ("Gem. stress", "stress_average", mean),
    ("Stappen totaal", "steps", sum),
    ("Gem. stappen per meetdag", "steps", mean),
)
ZONE_LABELS = ("Onder zone 1", "Zone 1", "Zone 2", "Zone 3", "Zone 4", "Zone 5")
FRIEL_SOURCES = {
    "garmin_connect": "Garmin Connect-schatting",
    "garmin_profile": "Garmin-hardloopprofiel (schatting)",
    "garmin_activity": "Garmin-activiteit",
    "garmin_history": "Eerdere Garmin-activiteit (schatting)",
    "manual": "Ingestelde drempel",
}
CLASSIFICATIONS = {
    "unknown": "Type onbekend",
    "race": "Wedstrijd",
    "interval": "Intervaltraining",
    "recovery": "Herstelloop",
    "easy": "Rustige duurloop",
    "long": "Lange duurloop",
    "threshold": "Drempeltraining",
    "tempo": "Tempoloop",
}
HOST = re.compile(r"(?:[a-z0-9.-]{1,253}|\[[0-9a-f:.]{2,45}\])(?::[0-9]{1,5})?", re.IGNORECASE)
SPORT_LABELS = {
    "DEFAULT": "Standaard",
    "RUNNING": "Hardlopen",
    "CYCLING": "Fietsen",
    "SWIMMING": "Zwemmen",
    "ROWING": "Roeien",
}
WORKOUT_INTENSITIES = {
    "ACTIVE": "Actief",
    "WARMUP": "Warming-up",
    "COOLDOWN": "Cooling-down",
    "REST": "Rust",
    "RECOVERY": "Herstel",
    "INTERVAL": "Interval",
    "OTHER": "Overig",
}
WORKOUT_TARGETS = {
    "SPEED": "Snelheid",
    "POWER": "Vermogen",
    "HEART_RATE": "Hartslag",
    "CADENCE": "Cadans",
    "SWIM_STROKE": "Zwemslag",
}
RUN_WARNINGS = {
    "core_measurements_missing": "Belangrijke metingen ontbreken.",
    "duration_inconsistent": "De tijdmetingen komen niet overeen.",
    "details_unavailable": "Garmin-details zijn niet beschikbaar.",
    "fit_unavailable": "Het FIT-bestand is niet beschikbaar.",
    "no_fit_records": "Er zijn geen bruikbare FIT-meetpunten gevonden.",
    "timer_events_missing": "De tijdstippen van timerwisselingen ontbreken.",
    "limited_record_coverage": "Een deel van de opname mist meetgegevens.",
    "decoupling_ineligible": "Deze opname is niet geschikt om hartslagontkoppeling te berekenen.",
}
HRV_LABELS = {
    "POOR": "Slecht",
    "LOW": "Laag",
    "UNBALANCED": "Uit balans",
    "BALANCED": "In balans",
}
DISPLAY_UNITS = {"steps": "stappen", "points": "punten", "breaths/min": "ademh./min"}
UNSUPPORTED_LABELS = {
    "training_readiness": "trainingsgereedheid",
    "training_status": "trainingsstatus",
    "acute_training_load": "acute trainingsbelasting",
    "load_focus": "focus trainingsbelasting",
    "recovery_time": "hersteltijd",
}
WEIGH_IN_LABELS = {
    "weight_kg": "Gewicht",
    "body_fat_pct": "Vetpercentage",
    "muscle_mass_kg": "Spiermassa",
}
BODY_COMPOSITION_VIEW = "body_composition"
BODY_COMPOSITION_LABEL = "Lichaamssamenstelling"
HEALTH_SYNC_DATASETS = {
    "weight": "Wegingen",
    "daily_summary": "Dagelijkse gezondheidsgegevens",
    "hrv": "HRV-geschiedenis",
    "sleep": "Slaap",
    "vo2_max": "VO₂max",
    "hrv_night": "Tijdstip nachtelijke HRV",
    "heart_rate": "Hartslag",
    "body_battery": "Body Battery",
    "pulse_ox": "SpO₂",
    "fitness_age": "Fitnessleeftijd",
}
HEALTH_SECTIONS = {
    BODY_COMPOSITION_LABEL: tuple(WEIGH_IN_LABELS.items()),
    "HRV": (
        ("hrv_nightly_average", "Nachtelijke HRV"),
        ("hrv_status", "Garmin HRV-status"),
        ("hrv_7_day_average", "7-daagse HRV"),
        ("hrv_baseline_balanced_low", "Ondergrens Garmin HRV"),
        ("hrv_baseline_balanced_high", "Bovengrens Garmin HRV"),
    ),
    "Rusthartslag": (
        ("resting_heart_rate", "Rusthartslag"),
        ("resting_or_min_heart_rate", "Rusthartslag of laagste hartslag"),
        ("resting_heart_rate_7_day_average", "7-daags gemiddelde rusthartslag"),
    ),
    "Body Battery en stress": (
        ("body_battery_latest", "Laatste Body Battery"),
        ("stress_average", "Gemiddelde stress"),
    ),
    "Slaap": (
        ("sleep_duration", "Slaapduur"),
        ("sleep_score", "Slaapscore"),
        ("sleep_deep", "Diepe slaap"),
        ("sleep_light", "Lichte slaap"),
        ("sleep_rem", "REM-slaap"),
        ("sleep_awake", "Wakker"),
        ("nap_duration", "Dutjes"),
        ("sleep_respiration_average", "Ademhaling tijdens slaap"),
        ("sleep_spo2_average", "SpO₂ tijdens slaap"),
    ),
    "Dagelijkse activiteit en metingen": (
        ("steps", "Stappen"),
        ("step_goal", "Stappendoel"),
        ("step_distance", "Stapafstand"),
        ("moderate_intensity", "Matige intensiteit"),
        ("vigorous_intensity", "Hoge intensiteit"),
        ("min_heart_rate", "Laagste hartslag"),
        ("max_heart_rate", "Hoogste hartslag"),
        ("respiration_average", "Gemiddelde ademhaling"),
        ("spo2_average", "Gemiddelde SpO₂"),
        ("vo2_max_generic", "VO₂max"),
        ("vo2_max_cycling", "VO₂max voor fietsen"),
        ("vo2_max_rowing", "VO₂max voor roeien"),
    ),
}
# The most relevant value(s) per section stay visible; the rest is in an expandable list.
PRIMARY_HEALTH_METRICS = frozenset(
    {
        *WEIGH_IN_LABELS,
        "hrv_nightly_average",
        "hrv_status",
        "resting_heart_rate",
        "sleep_duration",
        "sleep_score",
        "body_battery_latest",
        "stress_average",
        "steps",
    }
)
HEALTH_TRENDS = (
    ("hrv_nightly_average", "Nachtelijke HRV", "ms", 1),
    ("resting_or_min_heart_rate", "Rusthartslag of laagste hartslag", "bpm", 1),
    ("sleep_duration", "Slaapduur", "h", 3600),
    ("body_battery_latest", "Body Battery", "", 1),
    *((key, label, WEIGH_IN_METRICS[key].unit, 1) for key, label in WEIGH_IN_LABELS.items()),
)
HEALTH_LABELS = {key: label for fields in HEALTH_SECTIONS.values() for key, label in fields}
HEALTH_LABELS.update({"bmi": "BMI", "fat_mass_kg": "Berekende vetmassa"})
HEALTH_PAGE_DATASETS = tuple(dataset for dataset in DATASETS if dataset != "fitness_age")
HEALTH_LABELS.update(
    {
        "hrv_baseline_low_upper": "Bovengrens lage HRV",
        "active_energy": "Actieve calorieën",
        "stress_max": "Hoogste stress",
        "stress_high_duration": "Duur hoge stress",
        "body_battery_min": "Laagste Body Battery",
        "body_battery_max": "Hoogste Body Battery",
        "body_battery_charged": "Opgeladen Body Battery",
        "body_battery_drained": "Verbruikte Body Battery",
        "respiration_min": "Laagste ademhalingsfrequentie",
        "respiration_max": "Hoogste ademhalingsfrequentie",
        "respiration_latest": "Laatste ademhalingsfrequentie",
        "spo2_min": "Laagste SpO₂",
        "spo2_latest": "Laatste SpO₂",
        "heart_rate_daily_min": "Laagste gemeten hartslag",
        "heart_rate_daily_max": "Hoogste gemeten hartslag",
        "body_battery_report_charged": "Opgeladen Body Battery volgens dagrapport",
        "body_battery_report_drained": "Verbruikte Body Battery volgens dagrapport",
        "spo2_report_average": "Gemiddelde SpO₂ volgens dagrapport",
        "spo2_report_min": "Laagste SpO₂ volgens dagrapport",
        "spo2_report_latest": "Laatste SpO₂ volgens dagrapport",
        "spo2_7_day_average": "7-daags SpO₂-gemiddelde",
    }
)
CONDITIONS = {
    "healthy": "Werkt normaal",
    "upstream_degraded": "Garmin-verbinding beperkt",
    "stale_listing": "Garmin-controle te laat",
    "worker_cycle_failed": "Verwerkingsronde mislukt",
    "worker_stalled_or_stopped": "Verwerking gestopt of vastgelopen",
    "bootstrap_required": "Eerste import vereist",
}
LOAD_LABELS = {
    "Low": ("Laag", "low"),
    "Typical": ("Gemiddeld", "typical"),
    "High": ("Hoog", "high"),
    "Very high": ("Zeer hoog", "very-high"),
}
EFFECT_LABELS = {
    "aerobic_training_effect": "Aeroob trainingseffect",
    "anaerobic_training_effect": "Anaeroob trainingseffect",
}
ADVICE_LABELS = {
    "prioritize": (
        "Geef herstel voorrang",
        "Je hogere weekbelasting valt samen met afwijkende herstelsignalen. Stel je volgende zware training uit en kies voor rust of een korte, rustige training. Zo geef je vermoeidheid minder kans om zich op te stapelen. Kijk morgen opnieuw hoe je je voelt en hoe je herstelmetingen eruitzien.",
    ),
    "monitor": (
        "Let op je herstel",
        "Plan eerst een rustige training of rustdag. Houd bij hoe je je voelt en kijk naar je volgende metingen voordat je opnieuw intensief traint.",
    ),
    "unknown": (
        "Beperkt inzicht in belasting of herstel",
        "Gebruik je trainingsplan en hoe je je voelt. Vul ontbrekende gegevens aan via Activiteiten en Gezondheid voor een beter beeld.",
    ),
    "steady": (
        "Binnen je gebruikelijke bandbreedte",
        "Je weekbelasting en de beschikbare herstelsignalen passen bij je recente patroon. Volg je trainingsplan als je je goed voelt.",
    ),
    "light": (
        "Lager dan gebruikelijk",
        "Een rustige week kan goed passen bij herstel of taperen. Je hoeft de lagere belasting niet in te halen.",
    ),
}


def same_dashboard_origin(host: str, origins: list[str]) -> bool:
    if len(origins) != 1:
        return False
    origin = origins[0].lower()
    host = host.lower()
    for scheme, default_port in (("http", ":80"), ("https", ":443")):
        if origin in {f"{scheme}://{host}", f"{scheme}://{host.removesuffix(default_port)}"}:
            return True
    return False


def private_peer(peer: str) -> bool:
    try:
        address = ip_address(peer)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback or any(address in network for network in LAN_NETWORKS)


def retry_time(timestamp: float, zone: ZoneInfo) -> str:
    if timestamp <= datetime.now(UTC).timestamp():
        return ""
    return clock_time(datetime.fromtimestamp(timestamp, UTC).isoformat(), zone)


def system_status(
    config: Config,
    status: dict[str, Any],
    csrf: str,
    feedback: str,
    workouts: str = "",
    performance: PagePerformance | None = None,
) -> str:
    zone = ZoneInfo(config.timezone)
    progress = ""
    if status["initialized"]:
        with open_store(config.data) as store:
            progress = analysis_progress(store.analysis_progress(), store.garmin_retry_at(), zone)
            refresh = json.loads(store.meta("friel_refresh") or "{}")
            if refresh.get("after") or store.meta("friel_dirty"):
                progress += '<p role="status">Friel-herberekening in behandeling</p>'
            elif checked := refresh.get("checked_at"):
                progress += f'<p class="muted"><span>Gecontroleerd op</span> {text(clock_time(checked, zone))}</p>'
    condition = status["worker"] if status["initialized"] else "bootstrap_required"
    tone = "good" if condition == "healthy" else "caution"
    counts, requests = status["counts"], status["requests"]
    tunnel = status["tunnel"]
    tunnel_label, tunnel_tone = TUNNEL_STATES[tunnel["state"]]
    queue_note = f"{counts['awaiting_import']} wachten op import · {counts['awaiting_export']} wachten op export"
    cards = [
        (
            "Verwerking",
            CONDITIONS.get(condition, "Onbekend"),
            f"Laatste activiteitencontrole {clock_time(status['last_successful_poll'], zone)}",
            tone,
        ),
        (
            "Opgeslagen activiteiten",
            counts["stored"] + counts.get("stored_other", 0),
            f"{translate('Hardlopen')} · {translate(queue_note)}",
            "",
        ),
        (
            "MCP-tunnel",
            tunnel_label,
            f"Laatste controle {clock_time(tunnel['checked_at'], zone)}"
            if tunnel["checked_at"]
            else "",
            tunnel_tone,
        ),
    ]
    last_report = f"Laatste succesvolle MCP-rapport {clock_time(tunnel['last_report_at'], zone)}"
    if tunnel["last_report_at"] is None:
        last_report = "Er is nog geen MCP-rapport opgevraagd."
    report_note = f'<p class="muted mcp-report">{text(last_report)}</p>'
    summary = "".join(
        f'<article class="panel"><p class="label">{text(label)}</p>'
        f'<p class="card-value {card_tone}">{text(value)}</p>'
        f"{f'<p class=muted>{text(note)}</p>' if note else ''}{report_note if label == 'MCP-tunnel' else ''}</article>"
        for label, value, note, card_tone in cards
    )
    problems = ""
    if status["lookback_gap"]:
        gap = status["lookback_gap"]
        problems += f'<p class="message">Gemiste periode van {text(clock_time(gap["from"], zone))} tot {text(clock_time(gap["to"], zone))}.</p>'
    if status["recent_errors"]:
        errors = [
            (text(clock_time(item["at"], zone)), text(item["stage"]), text(item["code"]))
            for item in status["recent_errors"]
        ]
        problems += f'<details class="panel errors"><summary>Recente fouten ({len(errors)})</summary>{table(("Tijd", "Fase", "Fout"), errors)}</details>'
    action = progress
    if requests["details"]:
        action += '<p class="muted" role="status">Details in wachtrij.</p>'
    if counts["awaiting_details"]:
        action += f'<p class="muted" role="status">Oudere hardloopactiviteiten die wachten op details: {counts["awaiting_details"]}.</p>'
    message = f'<p class="message" role="status">{text(feedback)}</p>' if feedback else ""
    timings = ""
    if performance is not None:
        rows = [
            (
                text(label),
                str(count),
                measure(typical, "ms", 1),
                measure(p95, "ms", 1),
                format_number(queries, 1),
                measure(size / 1024, "KiB", 1),
            )
            for label, count, typical, p95, queries, size in performance.rows()
        ]
        content = (
            table(
                ("Pagina", "Verzoeken", "Mediaan", "P95", "Mediaan SQL-query’s", "Mediane grootte"),
                rows,
            )
            if rows
            else "<p>Nog geen paginametingen.</p>"
        )
        timings = (
            '<section class="panel" id="page-performance"><h2>Paginaprestaties</h2>'
            f'<p class="muted">Laatste {SAMPLE_LIMIT} geslaagde verzoeken per pagina sinds herstart. '
            f"P95 vanaf {P95_MINIMUM} metingen.</p>{content}</section>"
        )
    return layout(
        "Status",
        '<div class="heading"><h1>Status en imports</h1><a class="button secondary" href="/status">Vernieuwen</a></div>'
        f'{message}<section class="cards" aria-label="Status van de verwerking">{summary}</section>{sync_panel(status, csrf, zone)}{workouts}{problems}'
        f"{history_panel(status, csrf, zone, action)}{timings}",
    )


def overview(
    config: Config,
    page: int,
    csrf: str,
    feedback: str,
    *,
    page_size: int,
    data_quality: str,
    sport: str = "",
    kind: str = "",
    sports: dict[str, tuple[str, ...]] | None = None,
) -> str:
    zone = ZoneInfo(config.timezone)
    sports = sports or {}
    types, kind, matches = activity_type_filter(sport, sports.get(sport, ()), kind)
    runs = []
    analysis_ids: set[int] = set()
    if (config.data / "analyzer.sqlite3").is_file():
        with open_store(config.data) as store:
            if store.meta("initialized") is not None:
                runs = store.recent_activities(
                    page_size + 1,
                    (page - 1) * page_size,
                    data_quality,
                    include_other=True,
                    kinds=matches,
                )
                analysis_ids = store.activity_analysis_ids({run["id"] for run in runs[:page_size]})
    rows = []
    for run in runs[:page_size]:
        data = json.loads(run["metrics"])
        start = datetime.fromtimestamp(run["started"], UTC).isoformat()
        rate = activity_rate(lap_speed(data), stored_sport(run))
        name = activity_name(run["kind"])
        path = "runs" if run["is_run"] else "activities"
        quality = "Volledig"
        if run["enriching"]:
            quality = "Details in wachtrij"
        elif run["summary_only"]:
            quality = "Alleen samenvatting"
        elif run["partial"]:
            quality = "Gedeeltelijk"
        rows.append(
            (
                f'<a class="run-link" href="/{path}/{run["id"]}">{text(name)}</a>'
                + (analysis_link(f"/{path}/{run['id']}") if run["id"] in analysis_ids else ""),
                text(clock_time(start, zone)),
                distance(data.get("distance_m")),
                duration(data.get("timer_s")),
                rate,
                f'<span class="pill">{quality}</span>'
                if quality != "Volledig"
                else f'<span class="quality-full">{quality}</span>',
            )
        )
    rate_label = ("Tempo" if sport in PACE_METRES else "Snelheid") if sport else "Tempo / snelheid"
    headers, shown = relevant_columns(
        ("Activiteit", "Start", "Afstand", "Tijd", rate_label, "Gegevens"), rows
    )
    # Phones show each table row as one tappable row and leave out readings that are missing.
    shown = [
        tuple('<span class="no-reading">—</span>' if cell == "—" else cell for cell in row)
        for row in shown
    ]
    recent = (
        f'<div class="activity-rows">{table(headers, shown)}</div>'
        if rows
        else '<p class="empty muted">Geen activiteiten op deze pagina.</p>'
    )
    params = {"size": str(page_size), "quality": data_quality}
    if sport:
        params["sport"] = sport
    if kind:
        params["type"] = kind
    view = text(urlencode(params))
    previous = f'<a href="/activities?page={page - 1}&amp;{view}">Vorige</a>' if page > 1 else ""
    following = (
        f'<a href="/activities?page={page + 1}&amp;{view}">Volgende</a>'
        if len(runs) > page_size and page < 10000
        else ""
    )
    pagination = (
        f'<nav class="pagination" aria-label="Activiteitspagina’s">{previous}<span>Pagina {page}</span>{following}</nav>'
        if previous or following
        else ""
    )
    message = f'<p class="message" role="status">{text(feedback)}</p>' if feedback else ""
    quality_options = select_options(DATA_FILTERS.items(), data_quality)
    size_options = select_options(((size, str(size)) for size in PAGE_SIZES), page_size)
    return layout(
        "Activiteiten",
        f"""<div class="heading"><h1>Activiteiten</h1><a class="button secondary" href="/activities?page={page}&amp;{view}">Vernieuwen</a></div>
{message}
<section class="panel activity"><div class="heading"><h2>Recente activiteiten</h2>
<form class="controls activity-filters" method="get" action="/activities" data-autosubmit>{sport_filters(sports, sport, types, kind)}<label>Gegevens <select name="quality">{quality_options}</select></label>
<label>Rijen <select name="size">{size_options}</select></label><noscript><button class="secondary" type="submit">Toepassen</button></noscript></form></div>
{recent}{pagination}<p class="muted"><a href="/status#garmin-imports">Geschiedenis importeren en analysevoortgang</a></p></section>""",
    )


def select_options(choices: Iterable[tuple[str | int, str]], selected: str | int) -> str:
    return "".join(
        f'<option value="{text(value)}"{" selected" if value == selected else ""}>{text(label)}</option>'
        for value, label in choices
    )


def health_window(
    value: str, period: str, today: date, *, allow_any_window: bool = False
) -> tuple[date, int]:
    end = date.fromisoformat(value)
    days = int(period)
    allowed = 1 <= days <= 366 if allow_any_window else days in HEALTH_WINDOWS
    if value != end.isoformat() or end > today or str(days) != period or not allowed:
        raise ValueError("invalid_health_window")
    return end, days


def health_value(value: object, unit: str) -> str:
    if isinstance(value, str):
        return text(HRV_LABELS.get(value, value))
    if not isinstance(value, int | float):
        return "—"
    if unit == "s":
        hours, minutes = divmod(round(value / 60), 60)
        unit = "h" if language.get() == "en" else "u"
        return f"{hours} {unit} {minutes:02d} min"
    if unit == "m":
        return distance(value)
    if unit == "score_0_100":
        return f"{value:.0f} / 100"
    if unit == "steps":
        return measure(value, "stappen")
    return measure(value, DISPLAY_UNITS.get(unit, unit), 0 if value == int(value) else 1)


def steps_average_note(values: Sequence[float]) -> str:
    average = health_value(mean(values), "steps")
    return (
        '<span class="muted summary-note"><span>Gemiddeld per meetdag</span>'
        f" · {text(average)}</span>"
    )


def health_url(day: date, period: str | int, metric: str = "", start: date | None = None) -> str:
    parameter = "days" if isinstance(period, int) else "period"
    return (
        f"/health?date={day.isoformat()}&{parameter}={period}"
        + range_start(period, start)
        + (f"&metric={metric}" if metric else "")
    )


def range_start(period: str | int, start: date | None) -> str:
    """The start parameter that keeps a custom range in links."""
    return f"&from={start.isoformat()}" if period == "custom" and start is not None else ""


def health_history_start(config: Config, metric: str = "") -> date | None:
    """First stored health day, limited to the metric or body composition when one is shown."""
    if not (config.data / "analyzer.sqlite3").is_file():
        return None
    composition = metric == BODY_COMPOSITION_VIEW
    with open_store(config.data) as store:
        first = store.health_history_start(
            config.timezone, "" if composition else metric, "weight" if composition else ""
        )
    return date.fromisoformat(first) if first else None


def activity_history_start(config: Config, sport: str = "") -> date | None:
    """First local day with a stored activity, optionally limited to one sport."""
    if not (config.data / "analyzer.sqlite3").is_file():
        return None
    with open_store(config.data) as store:
        rows = store.activity_kinds()
    return first_activity_day(config, rows, sport)


def first_activity_day(config: Config, rows: list[sqlite3.Row], sport: str) -> date | None:
    starts = [row["first_started"] for row in rows if in_sport(row, sport)]
    if not starts:
        return None
    return datetime.fromtimestamp(min(starts), ZoneInfo(config.timezone)).date()


def health_archive(config: Config, selected: date, today: date, metric: str) -> str:
    months = []
    composition = metric == BODY_COMPOSITION_VIEW
    if (config.data / "analyzer.sqlite3").is_file():
        with open_store(config.data) as store:
            months = store.health_months(
                config.timezone,
                today.isoformat(),
                "" if composition else metric,
                dataset="weight" if composition else "",
            )
    if months:
        rows = []
        for row in months:
            month = date.fromisoformat(row["month"] + "-01")
            rows.append(
                (
                    f'<a href="{text(health_url(month, "month", metric))}">{display_month(month)}</a>',
                    str(row["measured_days"]),
                    display_date(date.fromisoformat(row["first_day"])),
                    display_date(date.fromisoformat(row["last_day"])),
                )
            )
        content = table(("Maand", "Meetdagen", "Eerste meetdag", "Laatste meetdag"), rows)
    else:
        content = '<p class="muted">Er zijn nog geen metingen opgeslagen. <a href="/status#archive">Bekijk de geschiedenisimport</a>.</p>'
    context = ""
    if metric:
        label = BODY_COMPOSITION_LABEL if composition else HEALTH_LABELS[metric]
        context = f'<p class="muted">{text(label)} · <a href="{text(health_url(selected, "archive"))}">Alle metingen</a></p>'
    return layout(
        "Gezondheidsarchief",
        f'<h1 class="heading">Gezondheidsarchief</h1>{period_picker("/health", "archive", selected, today, None, filters={"metric": metric})}'
        f'<section class="panel" id="health-archive"><h2>Opgeslagen maanden</h2>{context}{content}</section>',
    )


def body_composition_detail(
    history: dict[date, dict[str, Any]],
    selected: date,
    period: str | int,
    reference: dict[date, dict[str, Any]],
    cache: Cache,
    resolution: str = "day",
    first: date | None = None,
) -> str:
    link_period = "day" if resolution == "day" else resolution
    charts = []
    for metric, label in WEIGH_IN_LABELS.items():
        data = history_chart_data(
            history,
            metric,
            resolution,
            lambda day: health_url(day, link_period, BODY_COMPOSITION_VIEW),
        )
        data["compositionMetric"] = metric
        if resolution == "day":
            # Daily charts keep the exact stored readings.
            data["points"] = [values.get(metric) for values in history.values()]
        charts.append(
            health_chart(
                label,
                WEIGH_IN_METRICS[metric].unit,
                data,
                health_url(selected, period, metric, first),
            )
        )
    readings = history_table(
        history,
        resolution,
        link_period,
        tuple(WEIGH_IN_LABELS),
        tuple(WEIGH_IN_LABELS.values()),
        {key: {"unit": WEIGH_IN_METRICS[key].unit} for key in WEIGH_IN_LABELS},
        BODY_COMPOSITION_VIEW,
    )
    changes = []
    for metric, label in WEIGH_IN_LABELS.items():
        unit = WEIGH_IN_METRICS[metric].unit
        measured = [
            (day, values[metric]) for day, values in sorted(reference.items()) if metric in values
        ]
        if not measured:
            continue
        day, value = measured[-1]
        prior = []
        for days in (30, 90):
            anchor = previous_date(day, days)
            earlier = next(
                (
                    reading
                    for dated, reading in reversed(measured)
                    if dated <= anchor and (anchor - dated).days <= 14
                ),
                None,
            )
            prior.append(
                f"{format_number(value - earlier, 1)} {'procentpunt' if unit == '%' else unit}"
                if earlier is not None
                else "—"
            )
        recent = [number for dated, number in measured if dated >= previous_date(day, 29)]
        changes.append(
            (
                label,
                display_date(day),
                health_value(value, unit),
                health_value(mean(recent), unit),
                *prior,
            )
        )
    comparison = (
        table(
            (
                "Meting",
                "Datum",
                "Laatste waarde",
                "Gemiddeld over 30 dagen",
                "Verschil na 30 dagen",
                "Verschil na 90 dagen",
            ),
            changes,
        )
        if changes
        else ""
    )
    fat_mass: list[float | None] = []
    for day in history:
        entry = cache.get((day, "weight"))
        row = entry[1] if entry else None
        weight_at = weigh_in_time(row, "weight_kg") if row else None
        values = row["values"] if row else {}
        fat_mass.append(
            values["weight_kg"] * values["body_fat_pct"] / 100
            if row
            and weight_at
            and weight_at == weigh_in_time(row, "body_fat_pct")
            and "weight_kg" in values
            and "body_fat_pct" in values
            else None
        )
    buckets, fat_points, fat_counts = resample(list(history), fat_mass, resolution, "mean")
    fat_chart = chart_series(
        "Afgeleide vetmassa",
        "kg",
        buckets,
        fat_points,
        resolution=resolution,
        counts=fat_counts,
    )
    if fat_chart:
        fat_chart = f"<details><summary>Afgeleide vetmassa</summary>{fat_chart}</details>"
    selected_values = "".join(
        f'<div><dt>{label}</dt><dd data-composition-value="{key}">—</dd></div>'
        for key, label in WEIGH_IN_LABELS.items()
    )
    return f"""<section class="panel">
{comparison}
<div class="composition-charts" data-linked-health-charts>
<div class="composition-reading" role="status" aria-atomic="true" hidden>
<strong data-composition-date></strong><dl>{selected_values}</dl></div>{"".join(charts)}</div>
<details><summary>{history_summary(resolution)}</summary>{readings}</details>{fat_chart}</section>"""


def history_axis(buckets: Sequence[date], resolution: str, counts: Sequence[int]) -> dict[str, Any]:
    """Chart fields for weekly, monthly or yearly health points; daily charts need none."""
    if resolution == "day":
        return {}
    return {"dates": [day.isoformat() for day in buckets], **bucket_data(resolution, counts)}


def history_chart_data(
    history: dict[date, dict[str, Any]],
    key: str,
    resolution: str,
    link: Callable[[date], str],
    divisor: float = 1,
) -> dict[str, Any]:
    """Daily readings, or their mean per week, month or year with the number of measured days."""
    days = list(history)
    values = [
        round(row[key] / divisor, 2) if isinstance(row.get(key), int | float) else None
        for row in history.values()
    ]
    buckets, points, counts = resample(days, values, resolution, "mean")
    if resolution != "day":
        points = [round(value, 2) if value is not None else None for value in points]
    data: dict[str, Any] = {
        "points": points,
        "start": buckets[0].isoformat(),
        "end": days[-1].isoformat(),
        "links": [link(day) for day in buckets],
        **history_axis(buckets, resolution, counts),
    }
    if key in {"hrv_nightly_average", "hrv_7_day_average"}:
        weekly = "hrv_7_day_average"
        averages = points
        if key != weekly:
            _, averages, _ = resample(
                days, [row.get(weekly) for row in history.values()], resolution, "mean"
            )
            averages = [round(value, 2) if value is not None else None for value in averages]
        band = hrv_band(history, resolution, buckets)
        if any(band) or any(value is not None for value in averages):
            data["hrvBand"] = band
            if key != weekly:
                data["overlays"] = [averages]
                data["overlayLabels"] = ["7-daags HRV-gemiddelde"]
    return data


def hrv_band(
    history: dict[date, dict[str, Any]], resolution: str, buckets: Sequence[date]
) -> list[tuple[float, float] | None]:
    """Compare bucket means only when every contributing HRV average has paired limits."""
    ranges: dict[date, list[tuple[float, float]]] = {}
    incomplete = set()
    for day, row in history.items():
        bucket = bucket_start(day, resolution)
        low = row.get("hrv_baseline_balanced_low")
        high = row.get("hrv_baseline_balanced_high")
        if resolution != "day" and row.get("hrv_7_day_average") is None:
            continue
        if low is not None and high is not None and low <= high:
            ranges.setdefault(bucket, []).append((low, high))
        else:
            incomplete.add(bucket)
    return [
        (round(mean(low for low, _ in pairs), 2), round(mean(high for _, high in pairs), 2))
        if bucket not in incomplete and (pairs := ranges.get(bucket))
        else None
        for bucket in buckets
    ]


def bucket_history(
    history: dict[date, dict[str, Any]], resolution: str, keys: Sequence[str]
) -> list[tuple[date, dict[str, Any], int]]:
    """Newest first: readings per day, or per bucket the mean of numeric readings, the latest
    category and the number of days with any reading."""
    if resolution == "day":
        return [(day, values, int(bool(values))) for day, values in reversed(history.items())]
    requested = set(keys)
    grouped: dict[date, list[dict[str, Any]]] = {}
    for day, values in history.items():
        grouped.setdefault(bucket_start(day, resolution), []).append(values)
    result = []
    for bucket, rows in grouped.items():
        readings: dict[str, list[Any]] = {}
        for values in rows:
            for key, value in values.items():
                if key in requested:
                    readings.setdefault(key, []).append(value)
        combined = {
            key: mean(items) if all(isinstance(item, int | float) for item in items) else items[-1]
            for key, items in readings.items()
        }
        result.append((bucket, combined, sum(bool(values) for values in rows)))
    return list(reversed(result))


def history_table(
    history: dict[date, dict[str, Any]],
    resolution: str,
    link_period: str | int,
    keys: Sequence[str],
    labels: Sequence[str],
    definitions: dict[str, dict[str, str]],
    metric: str = "",
) -> str:
    """Daily readings, or per bucket the averages and the number of measured days."""
    daily = resolution == "day"
    rows = [
        (
            (
                f'<a href="{text(health_url(day, link_period, metric))}">'
                f"{display_date(day) if daily else text(bucket_label(day, resolution))}</a>"
            ),
            *(() if daily else (str(measured),)),
            *(health_value(values.get(key), definitions[key]["unit"]) for key in keys),
        )
        for day, values, measured in bucket_history(history, resolution, keys)
    ]
    headers = ("Datum",) if daily else ("Periode", "Meetdagen")
    return table((*headers, *labels), rows)


def history_summary(resolution: str) -> str:
    return (
        "Dagelijkse metingen"
        if resolution == "day"
        else f"Gemiddelden {RESOLUTION_LABELS[resolution]}"
    )


def daily_timeline(
    day: date, zone: ZoneInfo, cache: Cache, dataset: str, sessions: list[sqlite3.Row]
) -> str:
    entry = cache.get((day, dataset))
    readings = entry[1]["series"].get(dataset) if entry and entry[1] else None
    if not readings:
        return '<p class="muted">Voor deze datum zijn geen metingen met tijdstip opgeslagen.</p>'
    start = datetime.combine(day, time.min, zone).timestamp()
    bins = int(
        (datetime.combine(day + timedelta(days=1), time.min, zone).timestamp() - start) // 300
    )
    points: list[float | None] = [None] * bins
    timestamps: list[str | None] = [None] * bins
    for when, value in readings["points"]:
        index = int((parse_time(when).timestamp() - start) // 300)
        if 0 <= index < bins:
            points[index] = value
            timestamps[index] = when
    if not any(point is not None for point in points):
        return '<p class="muted">Voor deze datum zijn geen metingen met tijdstip opgeslagen.</p>'
    markers = [
        [
            (row["started"] - start) / 300,
            f"/{'runs' if row['is_run'] else 'activities'}/{row['id']}",
        ]
        for row in sessions
    ]
    return health_chart(
        "Gemeten gedurende de dag",
        "bpm" if dataset == "heart_rate" else "score / 100",
        {
            "points": points,
            "start": "00:00",
            "end": "24:00",
            "timestamps": timestamps,
            "timezone": zone.key,
            "markers": markers,
        },
    )


def health_metric_detail(
    metric: str,
    end: date,
    period: str | int,
    zone: ZoneInfo,
    cache: Cache,
    history: dict[date, dict[str, Any]],
    sessions: list[sqlite3.Row],
    definitions: dict[str, dict[str, str]],
    resolution: str = "day",
) -> str:
    label = HEALTH_LABELS[metric]
    key_unit = definitions[metric]["unit"]
    divisor = 3600 if key_unit == "s" else 1
    day_period = period if isinstance(period, int) else "day"
    link_period = day_period if resolution == "day" else resolution
    unit = {"s": "h", "category": "", "score_0_100": "score / 100"}.get(
        key_unit, DISPLAY_UNITS.get(key_unit, key_unit)
    )

    def link(day: date) -> str:
        return health_url(day, link_period, metric)

    daily_points = [
        round(row[metric] / divisor, 2) if isinstance(row.get(metric), int | float) else None
        for row in history.values()
    ]
    data: dict[str, Any] = history_chart_data(history, metric, resolution, link, divisor)
    points = data["points"]
    chart = ""
    if any(point is not None for point in points):
        chart = health_chart(label, unit, data)
    summary = ""
    if metric == "steps" and len(history) > 1:
        # Totals always use the daily readings, also when the chart shows averages.
        steps = [point for point in daily_points if point is not None]
        if steps:
            coverage = f"{len(steps)} van {len(history)} meetdagen"
            summary = kpi_strip(
                (
                    ("Stappen totaal", health_value(sum(steps), key_unit), coverage),
                    ("Gem. stappen per meetdag", health_value(mean(steps), key_unit), coverage),
                )
            )
    keys = [metric]
    if metric == "resting_heart_rate":
        summary_key = "resting_or_min_heart_rate"
        keys.append(summary_key)
        summary_data = history_chart_data(history, summary_key, resolution, link)
        if resolution == "day":
            summary_data["points"] = [row.get(summary_key) for row in history.values()]
        summary_points = summary_data["points"]
        if any(value is not None for value in summary_points):
            chart += health_chart(HEALTH_LABELS[summary_key], "bpm", summary_data)
    if metric.startswith("hrv_"):
        keys += [
            key
            for key in (
                "hrv_7_day_average",
                "hrv_baseline_balanced_low",
                "hrv_baseline_balanced_high",
            )
            if key != metric
        ]
    if metric.startswith("sleep_"):
        keys += [
            key
            for key in (
                "sleep_duration",
                "sleep_score",
                "sleep_deep",
                "sleep_light",
                "sleep_rem",
                "sleep_awake",
            )
            if key != metric
        ]
        phases = ("sleep_deep", "sleep_light", "sleep_rem", "sleep_awake")
        stages = [
            [round(row[key] / 3600, 3) for key in phases]
            if all(key in row for key in phases)
            else None
            for row in history.values()
        ]
        days = list(history)
        buckets = days
        nights: list[int] = []
        if resolution != "day":
            # Average complete nights per bucket; incomplete nights stay out of every phase.
            phase_means = [
                resample(days, [stage[index] if stage else None for stage in stages], resolution)
                for index in range(len(phases))
            ]
            buckets = phase_means[0][0]
            stages = [
                [round(value, 3) for value in stage] if None not in stage else None
                for stage in zip(*(values for _, values, _ in phase_means), strict=True)
            ]
            nights = phase_means[0][2]
        if any(stage is not None for stage in stages):
            chart += health_chart(
                "Slaapfasen",
                "h",
                {
                    "points": [sum(stage) if stage is not None else None for stage in stages],
                    "stacks": stages,
                    "start": buckets[0].isoformat(),
                    "end": end.isoformat(),
                    "links": [link(day) for day in buckets],
                    **history_axis(buckets, resolution, nights),
                },
            )
    content = history_table(
        history,
        resolution,
        link_period,
        keys,
        [HEALTH_LABELS[key] for key in keys],
        definitions,
        metric,
    )
    timeline = ""
    if (period == "day" or isinstance(period, int)) and (
        metric.startswith("resting_")
        or metric in {"min_heart_rate", "max_heart_rate", "body_battery_latest"}
    ):
        dataset = "body_battery" if metric == "body_battery_latest" else "heart_rate"
        timeline = daily_timeline(end, zone, cache, dataset, sessions)
        if sessions:
            links = [
                (
                    activity_link(row, activity_name(row["kind"])),
                    text(clock_time(datetime.fromtimestamp(row["started"], UTC).isoformat(), zone)),
                )
                for row in sessions
            ]
            timeline += table(("Activiteit op deze dag", "Start"), links)
    return f'<section class="panel" id="metric-history"><h2>{text(label)} door de tijd</h2>{summary}{chart}{timeline}{content}</section>'


def health_sync_panel(
    cache: Cache,
    start: date,
    end: date,
    now: datetime,
    zone: ZoneInfo,
    pending: bool,
    summary: dict[str, Any],
    backoff: str,
) -> str:
    today = now.astimezone(zone).date()
    days = calendar_days(start, end)
    state = summary.get("state", "")
    if pending:
        message = {
            "running": "Gezondheidssynchronisatie bezig.",
            "waiting": "Gezondheidssynchronisatie gepauzeerd. Deze wordt automatisch hervat.",
        }.get(state, "Gezondheidssynchronisatie staat in de wachtrij.")
        if retry := retry_time(summary.get("retry_at", 0), zone) or backoff:
            message += f" Volgende poging na {retry}."
    elif state == "partial" or summary.get("warnings"):
        message = "Gezondheidssynchronisatie afgerond met waarschuwingen."
    elif summary:
        message = "Gezondheidssynchronisatie voltooid."
    else:
        message = ""
    if summary.get("at"):
        message += f" Laatste controle {clock_time(summary['at'], zone)}."
    elif last_fetch := max((entry[0] for entry in cache.values()), default=0):
        checked_at = datetime.fromtimestamp(last_fetch, UTC).isoformat()
        message += f" Laatste controle in dit overzicht {clock_time(checked_at, zone)}."
    warnings = ", ".join(summary.get("warnings", []))
    rows = []
    fields = [("weight", key, label) for key, label in WEIGH_IN_LABELS.items()]
    fields += [(dataset, "", label) for dataset, label in HEALTH_SYNC_DATASETS.items()]
    sync_started = summary.get("started_at", now.timestamp()) if pending else None
    for dataset, key, label in fields:
        checked_days = days if dataset in HISTORY_DATASETS else [end]
        errors = summary.get("errors", {}).get(dataset, {})
        counts = dict.fromkeys(
            ("Opgeslagen", "Geen gegevens ontvangen", "In wachtrij", "Ongecontroleerd", "Fout"), 0
        )
        selected = ""
        last_saved = ""
        for day in checked_days:
            entry = cache.get((day, dataset))
            payload = entry[1] if entry else None
            needs_check = needs_health_check(
                entry, dataset, day, today, now.timestamp(), sync_started
            )
            if payload and (not key or key in payload["values"]):
                status = "Opgeslagen"
                last_saved = display_date(day)
            elif pending and needs_check:
                status = "In wachtrij"
            elif day.isoformat() in errors:
                status = "Fout"
            elif entry is None or (
                key and payload and payload.get("weigh_in_version") != WEIGH_IN_VERSION
            ):
                status = "Ongecontroleerd"
            else:
                status = "Geen gegevens ontvangen"
            counts[status] += 1
            if day == end:
                selected = status
        rows.append(
            (
                text(label),
                str(len(checked_days)),
                *(str(count) for count in counts.values()),
                selected,
                last_saved or "—",
            )
        )
    coverage = table(
        (
            "Meting of gegevenssoort",
            "Dagen",
            "Opgeslagen",
            "Geen gegevens ontvangen",
            "In wachtrij",
            "Ongecontroleerd",
            "Fout",
            "Gekozen datum",
            "Laatst opgeslagen",
        ),
        rows,
    )
    warning_view = f'<p class="muted">{text(warnings)}</p>' if warnings else ""
    expanded = " open" if pending or warnings else ""
    sentences = re.split(r"(?<=\.) ", message.strip()) if message else []
    status_view = (
        f'<p role="status">{" ".join(f"<span>{text(sentence)}</span>" for sentence in sentences)}</p>'
        if sentences
        else ""
    )
    return f"""<section class="panel" id="health-sync"><h2>Status gezondheidssynchronisatie</h2>
{status_view}{warning_view}
<details{expanded}><summary>Dekking per gegevenssoort</summary>{coverage}</details></section>"""


def period_health_value(
    key: str, unit: str, readings: list[tuple[date, Any]], *, daily: bool
) -> tuple[Any, str]:
    latest = readings[-1][1]
    if daily:
        return latest, "Gemeten"
    if (
        key in WEIGH_IN_METRICS
        or key.startswith(("vo2_max_", "hrv_baseline_"))
        or unit == "category"
    ):
        return latest, "Laatste"
    values = [value for _, value in readings]
    if key in {
        "steps",
        "step_distance",
        "moderate_intensity",
        "vigorous_intensity",
        "active_energy",
    }:
        return sum(values), "Totaal"
    return mean(values), "Gemiddelde"


def health_measurements(
    history: dict[date, dict[str, Any]],
    selected: date,
    period: str | int,
    ready: bool,
    definitions: dict[str, dict[str, str]],
    first: date | None = None,
) -> str:
    daily = period == "day" or isinstance(period, int)
    window = {selected: history[selected]} if daily else history
    available = {key for values in window.values() for key in values}
    composition_period = "month" if period == "day" else period
    composition_link = (
        f'<a href="{text(health_url(selected, composition_period, BODY_COMPOSITION_VIEW, first))}">'
        f"{BODY_COMPOSITION_LABEL}</a>"
    )
    if not available:
        if not ready:
            message = "Na de eerste Garmin-import kun je gezondheidsgegevens synchroniseren."
        elif daily:
            message = "Voor deze datum zijn geen Garmin-metingen opgeslagen."
        else:
            message = "Voor deze periode zijn geen Garmin-metingen opgeslagen."
        return f'<div class="panel empty"><p>{message}</p><p>{composition_link}</p></div>'

    def summary(key: str) -> tuple[str, str]:
        readings = [(day, values[key]) for day, values in window.items() if key in values]
        if not readings:
            return "—", ""
        unit = definitions[key]["unit"]
        value, basis = period_health_value(key, unit, readings, daily=daily)
        if daily:
            return health_value(value, unit), ""
        note = f"{basis} · {len(readings)} meetdagen"
        if basis == "Laatste":
            note += f" · {short_date(readings[-1][0], selected)}"
        notes = f'<span class="muted summary-note">{text(note)}</span>'
        if key == "steps":
            notes += steps_average_note([reading for _, reading in readings])
        return health_value(value, unit), notes

    panels = []
    unmeasured = []
    for title, fields in HEALTH_SECTIONS.items():
        primary: list[str] = []
        secondary: list[str] = []
        missing: list[str] = []
        for key, label in fields:
            link = f'<a href="{text(health_url(selected, period, key, first))}">{text(label)}</a>'
            if key not in available:
                missing.append(link)
                continue
            value, note = summary(key)
            item = f"<div><dt>{link}</dt><dd>{reading_html(value)}{note}</dd></div>"
            (primary if key in PRIMARY_HEALTH_METRICS else secondary).append(item)
        heading = composition_link if title == BODY_COMPOSITION_LABEL else text(title)
        if not primary and not secondary:
            section = text(health_url(selected, period, fields[0][0], first))
            unmeasured.append(
                heading if title == BODY_COMPOSITION_LABEL else f'<a href="{section}">{heading}</a>'
            )
            continue
        if not primary:
            primary, secondary = secondary, []
        details = (
            '<details class="health-secondary"><summary>Meer details en referentiewaarden</summary>'
            f'<dl class="metrics health-metric-grid">{"".join(secondary)}</dl></details>'
            if secondary
            else ""
        )
        absent = (
            '<details class="health-missing"><summary>Ontbrekende metingen</summary>'
            f'<p class="muted chart-note">{" · ".join(missing)}</p></details>'
            if missing
            else ""
        )
        panels.append(
            f'<section class="panel"><h2>{heading}</h2><dl class="metrics health-metric-grid">{"".join(primary)}</dl>{details}{absent}</section>'
        )
    panels = [f'<div class="health-sections">{"".join(panels)}</div>'] if panels else []
    if unmeasured:
        panels.append(
            '<details class="panel health-missing"><summary>Rubrieken zonder metingen</summary>'
            f'<p class="muted chart-note">{" · ".join(unmeasured)}</p></details>'
        )
    shown = {key for fields in HEALTH_SECTIONS.values() for key, _ in fields}
    other = []
    for key in definitions:
        if key in available and key not in shown:
            value, note = summary(key)
            other.append(
                (
                    f'<a href="{text(health_url(selected, period, key, first))}">{text(HEALTH_LABELS[key])}</a>',
                    f"{value}{note}",
                )
            )
    if other:
        panels.append(
            f'<details class="panel"><summary>Meer opgeslagen metingen</summary>{table(("Meting", "Waarde"), other)}</details>'
        )
    return "".join(panels)


def applicable_health_update(
    store: Store, period: str | int, start: date, stop: date, today: date
) -> sqlite3.Row | None:
    """Select the weekly health update that belongs to the selected period.

    Current periods show the latest saved week. A historical day or week shows its own week.
    Broader historical periods only show a week that lies completely within the period.
    """
    if start <= today < stop:
        return store.latest_health_update(today)
    if period in {"day", "week"}:
        return store.health_update(calendar_period_start(start, "week"))
    update = store.latest_health_update(previous_date(stop, 7))
    if update is None or date.fromisoformat(update["period_start"]) < start:
        return None
    return update


def health_overview(
    config: Config,
    selected_date: date,
    period: str | int,
    csrf: str,
    metric: str = "",
    view: str = "",
    *,
    first: date | None = None,
    coverage: date | None = None,
) -> str:
    zone = ZoneInfo(config.timezone)
    now = utcnow()
    today = now.astimezone(zone).date()
    composition = metric == BODY_COMPOSITION_VIEW
    legacy = isinstance(period, int)
    start, stop = period_bounds(period, selected_date, first)
    end = min(today, stop - timedelta(days=1))
    title = period_title(period, start, stop)
    day_period = period if legacy else "day"
    days = (end - start).days + 1
    # Long periods chart weekly, monthly or yearly means; links keep a custom range.
    resolution = chart_resolution(start, end)
    link_period = day_period if resolution == "day" else resolution
    here = start if period == "custom" else None
    cache: Cache = {}
    context: Cache = {}
    summary: dict[str, Any] = {}
    backoff = ""
    ready = False
    latest_weight = None
    update = None
    sessions: list[sqlite3.Row] = []
    if (config.data / "analyzer.sqlite3").is_file():
        with open_store(config.data) as store:
            ready = store.meta("initialized") is not None
            intraday = (period == "day" or legacy) and (
                metric.startswith("resting_")
                or metric in {"min_heart_rate", "max_heart_rate", "body_battery_latest"}
            )
            cache = read_health_cache(store, config.timezone, start, end, series=intraday)
            context_start = previous_date(end, 120 if composition else 45)
            context = (
                cache
                if start <= context_start
                else {
                    **read_health_cache(
                        store, config.timezone, context_start, previous_date(start, 1), series=False
                    ),
                    **cache,
                }
            )
            if metric in ("", "weight_kg"):
                latest_weight = store.latest_weight(config.timezone, end.isoformat())
            if not (metric or view):
                update = applicable_health_update(store, period, start, stop, today)
            summary = json.loads(store.meta("health_sync_result") or "{}")
            backoff = retry_time(store.garmin_retry_at(), zone)
            if metric and not composition and (period == "day" or legacy):
                sessions = store.activities_between(
                    datetime.combine(end, time.min, zone).timestamp(),
                    datetime.combine(end + timedelta(days=1), time.min, zone).timestamp(),
                )

    history: dict[date, dict[str, Any]] = {day: {} for day in calendar_days(start, end)}
    for (day, _dataset), (_, recorded) in cache.items():
        if recorded:
            history[day].update(recorded["values"])
    definitions = metric_definitions(HEALTH_PAGE_DATASETS)
    has_day_details = (
        ready
        and (period == "day" or legacy)
        and end < today
        and definitions.get(metric, {}).get("dataset") in DETAIL_DATASETS
    )
    detail_pending = has_day_details and health_request_path(config.data, end, 1).is_file()
    status_days = (
        1
        if has_day_details
        and (
            detail_pending or (summary.get("days") == 1 and summary.get("date") == end.isoformat())
        )
        else days
    )
    try:
        request_id = health_request_path(config.data, end, status_days).stat().st_mtime_ns
    except FileNotFoundError:
        request_id = None
    pending = request_id is not None
    if (
        summary.get("date") != end.isoformat()
        or summary.get("days") != status_days
        or (pending and summary.get("request_id") != request_id)
    ):
        summary = {}
    status = (
        health_sync_panel(
            cache, previous_date(end, status_days - 1), end, now, zone, pending, summary, backoff
        )
        if ready and status_days <= max(HEALTH_WINDOWS)
        else ""
    )
    other_sync = ""
    if ready and not pending and (request := next_health_request(config.data)):
        _, request_day, request_days = request
        request_url = text(health_url(request_day, request_days))
        other_sync = (
            '<p class="muted chart-note" role="status">Gezondheidssynchronisatie staat in de wachtrij '
            f'voor een andere periode. <a href="{request_url}#health-sync">Bekijk de voortgang</a>.</p>'
        )

    weight = ""
    if metric in ("", "weight_kg"):
        weight_link = text(health_url(selected_date, period, "weight_kg", here))
        heading = "Laatst opgeslagen weging"
        if not metric:
            heading = f'<a href="{weight_link}">{heading}</a>'
        if latest_weight is not None:
            reading_data = json.loads(latest_weight["payload"])
            weigh_in = reading_data["values"]
            reading = health_value(weigh_in["weight_kg"], "kg")
            measured_day = date.fromisoformat(latest_weight["day"])
            reading_url = text(health_url(measured_day, day_period, "weight_kg"))
            weight_note = ""
            if legacy or period == "day":
                if measured_day != end:
                    weight_note = "Voor deze datum is geen weging opgeslagen."
            elif measured_day < start:
                weight_note = "Deze weging valt vóór de gekozen periode."
            composition_metrics = "".join(
                f'<div><dt><a href="{text(health_url(measured_day, day_period, key))}">{label}</a></dt>'
                f"<dd>{health_value(weigh_in[key], definitions[key]['unit'])}"
                f'<span class="muted summary-note">{text(clock_time(weigh_in_time(reading_data, key), zone))}</span></dd></div>'
                for key, label in WEIGH_IN_LABELS.items()
                if key != "weight_kg" and key in weigh_in
            )
            metrics_view = (
                f'<dl class="metrics">{composition_metrics}</dl>' if composition_metrics else ""
            )
            weight = f'<section class="panel"><h2>{heading}</h2><p class="card-value">{reading}</p><p class="muted"><a href="{reading_url}">{display_date(measured_day)}</a> {weight_note}</p>{metrics_view}</section>'
        else:
            weight = f'<section class="panel"><h2>{heading}</h2><p class="muted">Tot en met de gekozen datum is geen weging opgeslagen.</p></section>'

    panels = (
        health_measurements(history, selected_date, period, ready, definitions, here)
        if not metric
        else ""
    )
    if not metric and any("weight_kg" in row for row in history.values()):
        # The body composition section already shows the weigh-ins of this period.
        weight = ""

    charts = ""
    for key, label, unit, divisor in HEALTH_TRENDS:
        data = history_chart_data(
            history,
            key,
            resolution,
            partial(health_url, period=link_period, metric=key),
            divisor,
        )
        points = data["points"]
        # A single reading is already shown as a value; a chart adds nothing.
        if sum(value is not None for value in points) >= 2:
            charts += health_chart(label, unit, data, health_url(selected_date, period, key, here))
    trends = ""
    if any(history.values()):
        readings = history_table(
            history,
            resolution,
            link_period,
            (
                "hrv_nightly_average",
                "resting_or_min_heart_rate",
                "sleep_duration",
                "sleep_score",
                "stress_average",
                "steps",
                *WEIGH_IN_LABELS,
            ),
            (
                "HRV",
                "Rusthartslag of laagste hartslag",
                "Slaap",
                "Slaapscore",
                "Stress",
                "Stappen",
                *WEIGH_IN_LABELS.values(),
            ),
            definitions,
        )
        # Phones start with the trends closed; each metric's own detail view has its chart.
        trends = f"""<details class="panel health-trend-panel" open data-phone-closed><summary>Trends</summary><div class="health-charts health-trends">{charts}</div>
<details{" open" if not charts else ""}><summary>{history_summary(resolution)}</summary>{readings}</details></details>
"""

    recent_pending = health_request_path(config.data, today, RECENT_HEALTH_DAYS).is_file()
    recent_link = text(health_url(today, RECENT_HEALTH_DAYS))
    sync = (
        f'''<form method="post" action="/health/update"><input type="hidden" name="csrf" value="{text(csrf)}">
<button type="submit"{" disabled" if recent_pending else ""}>Nu bijwerken</button></form>'''
        if ready
        else ""
    )
    sync_note = (
        f'<p class="muted chart-note"><a href="{recent_link}#health-sync">Recente synchronisatie</a> · '
        '<a href="/status#archive">Geschiedenis importeren</a></p>'
        if ready
        else ""
    )
    day_detail = (
        f'''<form class="form-actions" method="post" action="/health/sync"><input type="hidden" name="csrf" value="{text(csrf)}">
<input type="hidden" name="date" value="{end.isoformat()}"><input type="hidden" name="days" value="1">
<input type="hidden" name="metric" value="{text(metric)}">
<button class="secondary" type="submit"{" disabled" if detail_pending else ""}>Dagdetails ophalen</button></form>'''
        if has_day_details
        else ""
    )
    unsupported = ", ".join(UNSUPPORTED_LABELS[name] for name in UNSUPPORTED_METRICS)
    overview = text(health_url(selected_date, period, start=here))
    groups = (
        '<nav class="tabs health-groups" aria-label="Gezondheidsweergaven">'
        + "".join(
            (
                f'<a href="{overview}"{" aria-current=page" if not view and not metric else ""}>Overzicht</a>',
                f'<a href="{overview}&amp;view=recovery"{" aria-current=page" if view == "recovery" else ""}>Herstel</a>',
                f'<a href="{overview}&amp;view=sleep"{" aria-current=page" if view == "sleep" else ""}>Slaap</a>',
                f'<a href="{text(health_url(selected_date, period, BODY_COMPOSITION_VIEW, here))}"{" aria-current=page" if composition else ""}>Lichaamssamenstelling</a>',
            )
        )
        + "</nav>"
    )
    context_days = health_days(context)
    recovery = f'<section class="panel athlete-recovery"><h2>Herstel rond de gekozen datum</h2>{recovery_overview(context_days, end, expanded=view == "recovery", show_trends=True)}</section>'
    if panels:
        # Separate the current readings above from the values of the selected period.
        panels = (
            f'<h2 class="group-label"><span>Gekozen periode</span> · <span class="muted">{text(title)}</span></h2>'
            + panels
        )
    # Current readings and the measurements come first; the weekly health update follows them.
    content = f"{recovery}{weight}{panels}{health_update_panel(update, zone)}{trends}"
    if view == "recovery":
        content = recovery + health_group_charts(
            history,
            (
                ("hrv_nightly_average", "Nachtelijke HRV", "ms", 1),
                ("resting_heart_rate", "Rusthartslag", "bpm", 1),
                ("stress_average", "Stress", "", 1),
                ("body_battery_latest", "Body Battery", "", 1),
            ),
            resolution,
        )
    if view == "sleep":
        content = sleep_overview(history, context, zone) + health_group_charts(
            history,
            (
                ("sleep_duration", "Slaapduur", "h", 3600),
                ("sleep_score", "Slaapscore", "", 1),
                ("sleep_deep", "Diepe slaap", "h", 3600),
                ("sleep_rem", "REM-slaap", "h", 3600),
            ),
            resolution,
        )
    if composition:
        content = body_composition_detail(
            history, selected_date, period, context_days, cache, resolution, here
        )
    elif metric:
        content = weight + health_metric_detail(
            metric, end, period, zone, cache, history, sessions, definitions, resolution
        )
    back = (
        f'<a href="{text(health_url(selected_date, period, start=here))}">Alle gezondheidsmetingen</a>'
        if metric
        else ""
    )
    controls = period_picker(
        "/health",
        period,
        selected_date,
        today,
        (start, stop),
        filters={"metric": metric, "view": view},
        actions=(
            f'{back}<a href="{text(comparison_url(period, selected_date))}">Periodes vergelijken</a>'
            f'<a href="{text(health_url(selected_date, "archive", metric))}">Opgeslagen maanden</a>'
        ),
        choices=HISTORY_PERIODS,
        coverage=coverage,
    )
    heading = BODY_COMPOSITION_LABEL if composition else "Gezondheid en herstel"
    main = f"{content}{status}"
    return layout(
        "Gezondheid",
        f'''<div class="heading"><div><h1>{heading}</h1><p class="muted period-title">{text(title)}</p></div><a class="button secondary" href="{text(health_url(selected_date, period, metric, here))}">Vernieuwen</a></div>
{groups}{controls}
{main}<details class="panel"><summary>Synchronisatie en beschikbare gegevens</summary>{sync}{sync_note}{other_sync}{day_detail}
<p class="muted">De Garmin Personal API levert geen gegevens voor {text(unsupported)}.</p></details>''',
    )


def health_group_charts(
    history: dict[date, dict[str, Any]],
    metrics: Sequence[tuple[str, str, str, int]],
    resolution: str = "day",
) -> str:
    dates = list(history)
    charts = "".join(
        chart_series(
            label,
            unit,
            *resample(
                dates,
                [history[day][key] / divisor if key in history[day] else None for day in dates],
                resolution,
            )[:2],
            resolution=resolution,
            counts=resample(dates, [history[day].get(key) for day in dates], resolution)[2],
        )
        for key, label, unit, divisor in metrics
    )
    return (
        f'<section class="panel"><div class="health-charts health-trends">{charts}</div></section>'
        if charts
        else '<p class="panel muted">Geen metingen in deze periode.</p>'
    )


def sleep_overview(history: dict[date, dict[str, Any]], context: Cache, zone: ZoneInfo) -> str:
    durations = [row["sleep_duration"] for row in history.values() if "sleep_duration" in row]
    scores = [row["sleep_score"] for row in history.values() if "sleep_score" in row]
    timings = []
    for day in history:
        entry = context.get((day, "sleep"))
        if entry and entry[1]:
            ordered = entry[1].get("timestamps", {})
            if ordered.get("sleep_start") and ordered.get("sleep_end"):
                begin, end = [
                    parse_time(ordered[key]).astimezone(zone)
                    for key in ("sleep_start", "sleep_end")
                ]
                timings.append((day, begin, end))
    variation = None
    if len(durations) >= 5:
        middle = median(durations)
        variation = median(abs(value - middle) for value in durations)
    stats = kpi_strip(
        (
            (
                "Gemiddelde slaap",
                health_value(mean(durations) if durations else None, "s"),
                f"{len(durations)} nachten",
            ),
            (
                "Gemiddelde score",
                health_value(mean(scores) if scores else None, "score_0_100"),
                "Garmin",
            ),
            (
                "Gebruikelijk verschil in duur",
                health_value(variation, "s"),
                "Mediaan t.o.v. gebruikelijke nachtlengte",
            ),
            (
                "Laatste slaaptijden",
                f"{timings[-1][1]:%H:%M}–{timings[-1][2]:%H:%M}" if timings else "—",
                "Lokale tijd",
            ),
        )
    )
    schedule = ""
    if timings:
        schedule = (
            "<details><summary>Slaaptijden</summary>"
            + table(
                ("Datum", "Naar bed", "Wakker"),
                [
                    (display_date(day), f"{begin:%H:%M}", f"{end:%H:%M}")
                    for day, begin, end in reversed(timings)
                ],
            )
            + "</details>"
        )
    return f'<section class="panel"><h2>Slaapduur en regelmaat</h2>{stats}{schedule}</section>'


def archive_panel(status: dict[str, Any], csrf: str, zone: ZoneInfo) -> str:
    report = status.get("archive_result") or {}
    queued = status.get("archive_queued", False)
    state = str(report.get("state", ""))
    activity_and_health = ""
    message = "Importeer eenmalig activiteitssamenvattingen en dagelijkse gezondheidsmetingen van de afgelopen drie jaar."
    button = "3 jaar importeren"
    if report:
        start, end = (date.fromisoformat(report[key]) for key in ("start", "end"))
        count = (end - start).days + 1
        checked = count - (date.fromisoformat(report["activities_until"]) - start).days
        rows = [
            (
                text(HEALTH_SYNC_DATASETS[dataset]),
                format_number(values["saved"]),
                format_number(values["empty"]),
                format_number(values["unchecked"]),
            )
            for dataset, values in report["health"].items()
        ]
        activity_and_health = (
            f"<p>{display_date(start)} t/m {display_date(end)}</p>"
            f"<p>Activiteiten · {format_number(checked)} van {format_number(count)} kalenderdagen gecontroleerd. "
            f"{format_number(report['activities_added'])} samenvattingen toegevoegd.</p>"
            + table(("Gegevenssoort", "Opgeslagen", "Geen meting", "Te controleren"), rows)
        )
        errors = [
            f"{HEALTH_SYNC_DATASETS[dataset]} · {code}"
            for dataset, code in report.get("health_errors", {}).items()
            if report["health"][dataset]["unchecked"]
        ]
        if errors:
            activity_and_health += f'<p class="muted">{text(", ".join(errors))}</p>'
        if error := report.get("activities_error"):
            activity_and_health += f'<p class="muted">Activiteiten · {text(error)}</p>'
        if warnings := ", ".join(report["warnings"]):
            activity_and_health += f'<p class="muted">Garmin-melding · {text(warnings)}</p>'
        message = {
            "running": "De geschiedenis wordt opgehaald.",
            "waiting": "De import is gepauzeerd en gaat automatisch verder.",
            "partial": "De import is afgerond met openstaande gegevens.",
            "complete": "De import is voltooid.",
        }.get(state, message)
        if state == "waiting" and (retry := retry_time(report["retry_at"], zone)):
            message += f" Volgende poging na {retry}."
        if state == "partial":
            button = "Ontbrekende gegevens opnieuw proberen"
    if queued and state in {"", "partial"}:
        message = "De geschiedenisimport staat in de wachtrij."
    form = (
        f'<form class="form-actions" method="post" action="/archive">'
        f'<input type="hidden" name="csrf" value="{text(csrf)}"><button type="submit">{button}</button></form>'
        if not queued and state != "complete"
        else ""
    )
    return f"""<div id="archive"><h3>Geschiedenis importeren</h3><p role="status">{text(message)}</p>
{activity_and_health}{form}</div>"""


def analysis_progress(progress: dict[str, Any], garmin_retry_at: float, zone: ZoneInfo) -> str:
    if not progress["total"]:
        return '<p class="muted">Er zijn nog geen activiteiten om te analyseren.</p>'
    message = (
        "Alle activiteiten hebben een trainingsanalyse."
        if not progress["remaining"]
        else "Ontbrekende trainingsanalyses worden automatisch aangevuld, nieuwste activiteiten eerst."
    )
    if not progress["remaining"] and progress.get("zones_missing"):
        message = "Ontbrekende Friel-zonetijd van eerdere hardloopactiviteiten wordt automatisch aangevuld."
    notes = []
    if progress["failed"] and (retry := retry_time(progress["retry_at"] or 0, zone)):
        notes.append(f"Tijdelijk mislukte analyses worden opnieuw geprobeerd na {retry}.")
    if (progress["remaining"] or progress["zones_missing"]) and (
        retry := retry_time(garmin_retry_at, zone)
    ):
        notes.append(f"Garmin-aanvragen worden hervat na {retry}.")
    rows = [
        tuple(
            format_number(value)
            for value in (
                progress["total"],
                progress["complete"],
                progress["remaining"] - progress["failed"],
                progress["failed"],
            )
        )
    ]
    zones = ""
    if runs := progress.get("runs"):
        missing, unavailable = progress["zones_missing"], progress["zones_unavailable"]
        if missing and (retry := retry_time(progress["zones_retry_at"] or 0, zone)):
            notes.append(f"Tijdelijk mislukte zoneanalyses worden opnieuw geprobeerd na {retry}.")
        estimated = progress["zones_estimated"]
        threshold = progress["zones_without_threshold"]
        values = (
            runs,
            progress["zones_complete"] - estimated,
            estimated,
            progress["zones_pending"],
            threshold,
            missing + unavailable - threshold,
        )
        zones = "<h4>Friel</h4>" + table(
            (
                "Hardloopactiviteiten",
                "Berekend",
                "Geschat",
                "In afwachting",
                "Zonder drempel",
                "Zonder hartslagreeks",
            ),
            [tuple(format_number(value) for value in values)],
        )
    return (
        f'<p role="status">{text(message)}</p>'
        + table(("Activiteiten", "Verwerkt", "Te gaan", "Tijdelijk mislukt"), rows)
        + zones
        + "".join(f'<p class="muted">{text(note)}</p>' for note in notes)
    )


def history_panel(status: dict[str, Any], csrf: str, zone: ZoneInfo, details: str) -> str:
    if not status["initialized"]:
        return ""
    waiting = status["requests"]["history"]
    last = status["history_request_result"]
    note = ""
    if waiting:
        note = f"Een import van {max(waiting)} dagen staat in de wachtrij."
    if last is not None:
        when = clock_time(last["at"], zone)
        unit = "activiteit" if last["added"] == 1 else "activiteiten"
        outcome = (
            f"Importfout {last['error']}"
            if last["error"]
            else f"{last['added']} {unit} toegevoegd uit {last['days']} dagen"
        )
        note = f"{note} {outcome} · {when}".strip()
    return f"""<section class="panel" id="garmin-imports"><h2>Garmin-imports</h2>
{archive_panel(status, csrf, zone)}<div class="import-tools">
<div><h3>Trainingsanalyse</h3>{details or '<p class="muted">Er staan geen oudere activiteiten in de wachtrij voor details.</p>'}</div>
<p class="muted" role="status">{text(note)}</p>
</div></section>"""


def run_quality(run: sqlite3.Row) -> str:
    if run["completed"] is None:
        return "Details in wachtrij" if run["exported"] else "Import in wachtrij"
    if not run["exported"]:
        return "Rapport wordt gepubliceerd"
    if run["summary_only"]:
        return "Alleen samenvatting"
    return "Gedeeltelijke gegevens" if run["partial"] else "Volledig rapport"


def sync_panel(status: dict[str, Any], csrf: str, zone: ZoneInfo) -> str:
    action = ""
    if status["initialized"]:
        busy = status["requests"]["sync"]
        action = f'''<form method="post" action="/sync"><input type="hidden" name="csrf" value="{text(csrf)}">
<button type="submit"{" disabled" if busy else ""}>Nu synchroniseren</button></form>'''
    result = status["sync_request_result"]
    notes = []
    if status["requests"]["sync"]:
        notes.append("Garmin-synchronisatie staat in de wachtrij.")
    if result:
        when = clock_time(result["at"], zone)
        notes.append(
            f"Synchronisatiefout {result['error']} · {when}"
            if result["error"]
            else f"Garmin gecontroleerd op {when}."
        )
    if status["garmin_retry_at"] and parse_time(status["garmin_retry_at"]) > utcnow():
        notes.append(
            f"Garmin-aanvragen worden hervat na {clock_time(status['garmin_retry_at'], zone)}."
        )
    note = (
        f'<p class="muted sync-result" role="status">{text(" ".join(notes))}</p>' if notes else ""
    )
    health = status.get("automatic_health_sync") or {}
    last = clock_time(health.get("last_success_at"), zone)
    health_note = (
        f"<p><span>Laatste succesvolle automatische gezondheidscontrole</span> · {text(last)}</p>"
    )
    if health.get("checked_at"):
        health_note += f'<p class="muted"><span>Laatst gecontroleerd</span> · {text(clock_time(health["checked_at"], zone))}</p>'
    errors = health.get("errors", {})
    problems = [
        f"<span>{text(HEALTH_SYNC_DATASETS.get(dataset, dataset))}</span> · {text(error)}"
        for dataset, error in errors.items()
    ]
    problems.extend(
        text(code) for code in health.get("warnings", []) if code not in errors.values()
    )
    if problems:
        health_note += (
            '<ul class="muted">' + "".join(f"<li>{problem}</li>" for problem in problems) + "</ul>"
        )
    if health_retry := health.get("retry_at"):
        resume_time = datetime.fromtimestamp(health_retry, UTC)
        health_note += (
            f'<p class="muted"><span>Gezondheidscontrole hervat na</span> {text(clock_time(resume_time.isoformat(), zone))}</p>'
            if resume_time > utcnow()
            else '<p class="muted">Gezondheidscontrole wacht op de worker.</p>'
        )
    return (
        f'<section class="panel"><div class="heading"><h2>Synchronisatie</h2>{action}</div>{note}'
        f'{health_note}<p><a href="/health#health-sync">Gezondheidssynchronisatie en meetdekking</a></p></section>'
    )


def activity_link(row: sqlite3.Row, label: str) -> str:
    section = "runs" if row["is_run"] else "activities"
    return f'<a href="/{section}/{row["id"]}">{text(label)}</a>'


def training_totals(
    group: list[dict[str, Any]], *, include_distance: bool = True
) -> tuple[str, str, str]:
    distances = (
        [row["distance_m"] for row in group if row.get("distance_m") is not None]
        if include_distance
        else []
    )
    timers = [row["timer_s"] for row in group if row.get("timer_s") is not None]
    load = load_total(row.get("activity_training_load") for row in group)
    return (
        distance(sum(distances) if distances else None),
        duration(sum(timers) if timers else None),
        f"{format_number(load.points, 1)} punten · {load.scored} van {load.activities} met score"
        if load.points is not None
        else "—",
    )


def in_sport(row: sqlite3.Row, sport: str) -> bool:
    return not sport or sport_key(row) == sport


def history_sports(config: Config) -> dict[str, tuple[str, ...]]:
    """Return the sports found in the stored history, most frequent first, with their types."""
    if not (config.data / "analyzer.sqlite3").is_file():
        return {}
    with open_store(config.data) as store:
        rows = store.activity_kinds()
    counts: dict[str, int] = {}
    kinds: dict[str, list[str]] = {}
    for row in rows:
        key = sport_key(row)
        counts[key] = counts.get(key, 0) + row["activities"]
        kinds.setdefault(key, []).append(row["kind"])
    ordered = sorted(counts, key=lambda key: (-counts[key], sport_label(key)))
    return {key: tuple(sorted(kinds[key])) for key in ordered}


# The sport is already visible next to this selector.
TYPE_LABELS = {
    "outdoor": "Buiten",
    "indoor": "Binnen",
    "indoor_walking": "Binnen",
    "indoor_rowing": "Binnen",
    "outdoor_rowing": "Buiten",
    "open_water_swimming": "Open water",
    "lap_swimming": "Zwembad",
}


def activity_type_filter(
    sport: str, kinds: Collection[str], selected: str
) -> tuple[list[str], str, tuple[str, ...]]:
    """Group runs and rides for browsing without changing the recorded Garmin types."""
    if sport in {"running", "cycling"}:
        groups = {key: "indoor" if key in INDOOR_TYPES else "outdoor" for key in kinds}
        options = [key for key in ("outdoor", "indoor") if key in groups.values()]
        selected = groups.get(selected, selected)
        if len(options) > 1 and selected in options:
            return options, selected, tuple(key for key in kinds if groups[key] == selected)
    else:
        options = sorted(kinds, key=sport_label)
        if len(options) > 1 and selected in options:
            return options, selected, (selected,)
    return options, "", tuple(kinds)


def sport_filters(
    sports: Collection[str], sport: str, types: Sequence[str] = (), kind: str = ""
) -> str:
    if not sports:
        return ""
    choices = (("", "Alle sporten"), *((key, sport_label(key)) for key in sports))
    fields = f'<label><span>Sport</span><select name="sport">{select_options(choices, sport)}</select></label>'
    if len(types) > 1:
        choices = (
            ("", "Alle typen"),
            *((key, TYPE_LABELS.get(key) or sport_label(key)) for key in types),
        )
        fields += f'<label><span>Activiteitstype</span><select name="type">{select_options(choices, kind)}</select></label>'
    return fields


def relevant_columns(
    headers: tuple[str, ...], rows: Sequence[tuple[str, ...]]
) -> tuple[tuple[str, ...], Sequence[tuple[str, ...]]]:
    """Leave out columns without any measured value in the shown rows."""
    keep = [index for index in range(len(headers)) if any(row[index] != "—" for row in rows)]
    if not rows:
        return headers, rows
    return tuple(headers[index] for index in keep), [
        tuple(row[index] for index in keep) for row in rows
    ]


def activity_scores(rows: list[sqlite3.Row]) -> list[ActivityScore]:
    return [
        (row["started"], row["activity_training_load"])
        for row in rows
        if row["activity_training_load"] is not None
    ]


def load_difference(points: float, reference: float) -> str:
    if points == reference:
        return "gelijk aan je gebruikelijke belasting"
    direction = "boven" if points > reference else "onder"
    percentage = load_change_percent(points, reference)
    if percentage is None:
        return f"{format_number(abs(points - reference), 1)} punten {direction} je gebruikelijke belasting"
    if not percentage:
        return "vrijwel gelijk aan je gebruikelijke belasting"
    return f"{format_number(abs(percentage), 1)}% {direction} je gebruikelijke belasting"


def load_badge(level: str) -> str:
    label, color = LOAD_LABELS[level]
    return f'<span class="load-level load-{color}">{label}</span>'


def activity_load_reading(
    value: float | None, started: float, history: list[ActivityScore], *, detail: bool = False
) -> str:
    if value is None:
        return "—"
    load = health_value(value, "punten")
    comparison = compare_activity_load(value, started, history)
    if comparison.typical is None:
        load += ' <span class="load-level load-unrated">Te weinig historie</span>'
        note = f"{comparison.count} eerdere activiteiten met een score in {ACTIVITY_LOAD_DAYS} dagen. Voor een niveau zijn er minstens {MIN_ACTIVITY_SCORES} nodig."
    else:
        badge = (
            load_badge(comparison.level)
            if comparison.level is not None
            else '<span class="load-level load-unrated">Referentie 0</span>'
        )
        load += f" {badge}"
        note = (
            f"{load_difference(value, comparison.typical).capitalize()} van "
            f"{format_number(comparison.typical, 1)} punten, gebaseerd op {comparison.count} eerdere activiteiten in {ACTIVITY_LOAD_DAYS} dagen."
        )
    return f'{load}<span class="muted summary-note">{text(note)}</span>' if detail else load


def recovery_advice(
    today: date,
    cache: Cache,
    current: LoadTotal,
    typical: float | None,
    level: str | None,
) -> str:
    def value(day: date, dataset: str, key: str) -> Any:
        _, payload = cache.get((day, dataset), (0, None))
        return payload["values"].get(key) if payload else None

    hrv = value(today, "hrv", "hrv_status")
    readings = []
    if hrv is not None:
        label = health_value(hrv, "category")
        readings.append((hrv != "BALANCED", f"HRV-status volgens Garmin · {label}"))

    for dataset, key, label, difference, unit in (
        ("heart_rate", "resting_heart_rate", "Rusthartslag", 5, "bpm"),
        ("sleep", "sleep_duration", "Slaapduur", -1800, "s"),
    ):
        prior = [
            reading
            for day in calendar_days(previous_date(today, RECOVERY_BASELINE_DAYS), today)
            if day < today and (reading := value(day, dataset, key)) is not None
        ]
        reading = compare_recovery(value(today, dataset, key), prior)
        if reading is None:
            continue
        change = reading.value - reading.typical
        flagged = change >= difference if difference > 0 else change <= difference
        description = (
            f"{label} · {health_value(reading.value, unit)} tegenover "
            f"{health_value(reading.typical, unit)} gebruikelijk ({reading.samples} metingen)"
        )
        readings.append((flagged, description))

    state = load_advice(level, sum(flagged for flagged, _ in readings), len(readings))
    heading, advice = ADVICE_LABELS[state]
    points = (
        f"Deze week · {format_number(current.points, 1)} punten"
        if current.points is not None
        else "Deze week · Geen belastingsscores"
    )
    badge = f" {load_badge(level)}" if level else ""
    if typical is not None and typical > 0:
        comparison = (
            f"Je gebruikelijke bandbreedte op dit moment in de week is "
            f"{format_number(typical * 0.75, 1)}–{format_number(typical * 1.25, 1)} punten."
        )
    elif typical == 0:
        comparison = "De mediaan op dit moment in eerdere weken is 0 punten."
    else:
        comparison = (
            "Voor een bandbreedte zijn minstens twee eerdere weken met volledige scores nodig."
        )
    if current.activities and not current.complete:
        comparison += " Bij sommige activiteiten deze week ontbreekt een Garmin-score."
    signals = "".join(
        f"<li>{text(label)}{(' · Wijkt af' if flagged else '')}</li>" for flagged, label in readings
    )
    unchecked = 3 - len(readings)
    if unchecked:
        signals += f"<li>{unchecked} van de 3 herstelsignalen zonder voldoende gegevens</li>"
    return f"""<section class="panel load-advice advice-{state}" id="hersteladvies">
<h2>Belasting en herstel</h2><p class="advice-status">{heading}</p><p>{advice}</p>
<p><strong>{text(points)}</strong>{badge}</p><p class="muted">{text(comparison)}</p>
<p class="muted">Herstelgegevens op {display_date(today)}</p><ul>{signals}</ul>
<details><summary>Waar komt dit advies vandaan?</summary>
<p>Hartslag en slaap worden vergeleken met je eigen mediaan over de {RECOVERY_BASELINE_DAYS} voorafgaande dagen met minstens {MIN_RECOVERY_BASELINE} metingen. Vanaf 5 slagen per minuut hoger of 30 minuten minder slaap telt het mee als afwijking. De HRV-status komt van Garmin.</p>
<p>De bandbreedte beschrijft je trainingshistorie. Gebruik het advies samen met je eigen gevoel, zeker als je pijn hebt of ongewoon moe bent.</p>
<p><a href="{text(health_url(today, RECOVERY_BASELINE_DAYS))}">Bekijk je gezondheidsgegevens</a></p>
</details></section>"""


def training_load_panel(
    period: str,
    selected: LoadWindow,
    previous: list[LoadWindow],
    rows: list[sqlite3.Row],
    history_start: date | None,
    ongoing: bool,
    recovery: Cache | None = None,
    sport: str = "",
    *,
    comparable: bool = True,
) -> str:
    ordered = sorted(rows, key=lambda row: row["started"])
    starts = [row["started"] for row in ordered]

    def total(window: LoadWindow) -> LoadTotal:
        first = bisect_left(starts, window.start.timestamp())
        stop = bisect_left(starts, window.end.timestamp())
        return load_total(row["activity_training_load"] for row in ordered[first:stop])

    def limitation(window: LoadWindow, load: LoadTotal) -> str:
        if not window.matches_elapsed:
            return "Kortere periode"
        if history_start is None or window.start.date() < history_start:
            return "Beperkte historie"
        if load.activities == 0:
            return "Geen activiteiten"
        return "" if load.complete else "Scores ontbreken"

    current = total(selected)
    past = [(window, total(window)) for window in previous]
    reference = [
        load.points
        for window, load in past
        if not limitation(window, load) and load.points is not None
    ]
    typical = median(reference) if len(reference) >= 2 else None
    current_level = (
        load_level(current.points, typical)
        if not limitation(selected, current) and current.points is not None and typical is not None
        else None
    )
    if current.points is None:
        summary = "Er zijn geen belastingsscores voor deze periode."
    elif not current.complete:
        summary = (
            "Sommige activiteiten missen een score. Het totaal bevat de scores die Garmin leverde."
        )
    elif not comparable:
        summary = "Periodes langer dan een jaar worden niet met eerdere periodes vergeleken."
    elif typical is None:
        summary = "Voor je gebruikelijke belasting zijn minstens twee eerdere periodes met volledige scores nodig."
    else:
        summary = f"{load_difference(current.points, typical).capitalize()} van {format_number(typical, 1)} punten, gebaseerd op {len(reference)} eerdere periodes."
    time_note = (
        ""
        if not comparable
        else f"De vergelijking loopt tot dag {(selected.end.date() - selected.start.date()).days + 1} om {selected.end:%H:%M} in elke periode."
        if ongoing
        else "De vergelijking gebruikt de volledige kalenderperiodes."
    )
    maximum = max((load.points or 0 for _, load in [(selected, current), *past]), default=0) or 1
    history = []
    for window, load in [(selected, current), *past]:
        day = window.start.date()
        name = display_month(day) if period == "month" else display_date(day)
        current_row = window is selected
        label = (
            f"<strong>{text(name)} · Gekozen periode</strong>"
            if current_row
            else (f'<a href="{text(summary_url(period, day, sport))}">{text(name)}</a>')
        )
        coverage = (
            f"{load.scored} van {load.activities} met score"
            if load.activities
            else "Geen opgeslagen activiteiten"
        )
        result = "—"
        problem = limitation(window, load)
        grade = (
            load_level(load.points, typical)
            if not problem and load.points is not None and typical is not None
            else None
        )
        if load.points is not None:
            amount = f"{format_number(load.points, 1)} punten"
            title = text(f"{name} · {amount} · {coverage}")
            color = f' class="load-{LOAD_LABELS[grade][1]}"' if grade is not None else ""
            result = f'<meter{color} min="0" max="{maximum}" value="{load.points}" title="{title}" aria-label="{title}"></meter> {amount}'
        level = load_badge(grade) if grade is not None else text(problem or "—")
        history.append((label, result, text(coverage), level))
    headers = ("Periode", "Trainingsbelasting", "Dekking", "Belastingniveau")
    cutoff = VISIBLE_LOAD_PERIODS.get(period, 6) + 1
    content = table(headers, history[:cutoff])
    if older := history[cutoff:]:
        content += f"<details><summary>Meer periodes ({len(older)})</summary>{table(headers, older)}</details>"
    advice = (
        recovery_advice(selected.end.date(), recovery, current, typical, current_level)
        if recovery is not None
        else ""
    )
    advice_link = (
        f'<p class="chart-note"><a href="{text(summary_url("week", selected.end.date()))}#hersteladvies">Bekijk belasting en herstel voor deze week</a></p>'
        if ongoing and period != "week"
        else ""
    )
    return f"""{advice}<section class="panel load-comparison"><h2>Vergelijking trainingsbelasting</h2><p>{text(summary)}</p>{advice_link}
{content}<details><summary>Hoe wordt het niveau bepaald?</summary>
<p>{text(time_note)} Een periode telt mee als alle opgeslagen activiteiten een Garmin-score hebben.</p>
<p>Laag is meer dan 25% onder je gebruikelijke belasting. Gemiddeld loopt van 25% eronder tot minder dan 25% erboven. Hoog is 25% tot minder dan 60% erboven. Zeer hoog begint bij 60% erboven.</p>
</details></section>"""


def activity_zones(row: sqlite3.Row) -> dict[str, Any] | None:
    if not row["zones"]:
        return None
    result = json.loads(row["zones"])
    return result if result["seconds"] and sum(result["seconds"]) > 0 else None


def summary_window(
    period: str, value: str, today: date, from_value: str = "", earliest: date | None = None
) -> tuple[date, date]:
    """Validate a training period; "all" starts at the earliest stored activity."""
    selected = date.fromisoformat(value)
    if value != selected.isoformat() or selected > today or period not in SUMMARY_PERIODS:
        raise ValueError("invalid_summary_window")
    first = custom_start(period, selected, from_value)
    return period_bounds(period, selected, first if period == "custom" else earliest)


def summary_url(period: str, day: date, sport: str = "", start: date | None = None) -> str:
    return (
        f"/summary?period={period}&date={day.isoformat()}"
        + range_start(period, start)
        + (f"&sport={sport}" if sport else "")
    )


def period_title(period: str | int, start: date, stop: date) -> str:
    if period in ROLLING_MONTHS or period in {"all", "custom"}:
        return period_label(period, start, stop)
    if period == "month":
        return display_month(start)
    if period == "year":
        return str(start.year)
    if period == "day" or stop == start + timedelta(days=1):
        return display_date(start)
    dates = display_range(start, stop - timedelta(days=1))
    return f"{translate('Week van')} {dates}" if period == "week" else dates


def comparison_url(period: str | int, day: date) -> str:
    if isinstance(period, int):
        period = f"rolling{period}"
    if period not in PERIOD_CHOICES:
        period = "week"
    return f"/compare?period={period}&date={day.isoformat()}"


def comparison_cell(value: str, count: int, total: int, unit: str) -> str:
    return f'{value}<span class="muted summary-note">{count}/{total} {unit}</span>'


def comparison_training(rows: list[sqlite3.Row], sports: list[str]) -> tuple[str, ...]:
    def total(entries: list[sqlite3.Row], key: str, format_value: Callable[[float], str]) -> str:
        values = [row[key] for row in entries if row[key] is not None]
        if not values:
            return "—"
        return comparison_cell(format_value(sum(values)), len(values), len(entries), "met meting")

    groups: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        groups.setdefault(sport_key(row), []).append(row)
    values: list[str] = []
    for key in sports:
        group = groups.get(key, [])
        values.extend(
            (
                str(len(group)),
                total(group, "distance_m", distance),
                total(group, "timer_s", duration),
            )
        )
    return (
        *values,
        str(len(rows)),
        total(rows, "timer_s", duration),
        total(rows, "activity_training_load", lambda value: measure(value, "punten", 1)),
    )


def comparison_health(daily: list[dict[str, Any]], days: int) -> tuple[str, ...]:
    definitions = metric_definitions(tuple(DATASETS))
    result = []
    for _, key, aggregate in COMPARISON_HEALTH:
        values = [row[key] for row in daily if key in row]
        value = health_value(aggregate(values), definitions[key]["unit"]) if values else "—"
        result.append(comparison_cell(value, len(values), days, "meetdagen"))
    return tuple(result)


def comparison_group(title: str, labels: Sequence[str], columns: list[tuple[str, ...]]) -> str:
    width = len(columns) + 1
    heading = f'<tr class="comparison-section"><th colspan="{width}" scope="rowgroup">{text(title)}</th></tr>'
    rows = []
    for label, *values in zip(labels, *columns, strict=True):
        cells = "".join(f"<td>{value}</td>" for value in values)
        rows.append(f'<tr><th scope="row">{text(label)}</th>{cells}</tr>')
    return f"<tbody>{heading}{''.join(rows)}</tbody>"


def period_comparison(config: Config, period: str, value: str) -> str:
    zone = ZoneInfo(config.timezone)
    now = utcnow().astimezone(zone)
    today = now.date()
    if period not in PERIOD_CHOICES:
        raise ValueError("invalid_comparison_period")
    start, stop = summary_window(period, value, today)
    selected = date.fromisoformat(value)
    profile = training_profile(config)
    windows = [(start, stop)]
    while len(windows) < COMPARISON_COLUMNS and windows[-1][0] > date.min:
        earlier = previous_date(windows[-1][0], 1)
        windows.append(summary_window(period, earlier.isoformat(), today))
    first = windows[-1][0]
    last = min(today, stop - timedelta(days=1))
    activities: list[sqlite3.Row] = []
    zone_rows: list[sqlite3.Row] = []
    daily: dict[date, dict[str, Any]] = {}
    if (config.data / "analyzer.sqlite3").is_file():
        with open_store(config.data) as store:
            zone_rows = store.activities_between(
                datetime.combine(first, time.min, zone).timestamp(),
                min(now, datetime.combine(stop, time.min, zone)).timestamp(),
            )
            activities = store.training_activities(
                datetime.combine(first, time.min, zone).timestamp(),
                min(now, datetime.combine(stop, time.min, zone)).timestamp(),
            )
            for row in store.health_values_between(
                config.timezone, first.isoformat(), last.isoformat()
            ):
                daily.setdefault(date.fromisoformat(row["day"]), {}).update(
                    json.loads(row["metrics"])
                )

    labels = {
        "running": ("Hardloopsessies", "Hardloopafstand", "Hardlooptijd"),
        "cycling": ("Fietssessies", "Fietsafstand", "Fietstijd"),
        "rowing": ("Roeisessies", "Roeiafstand", "Roeitijd"),
    }
    sports = available_sports(activities)
    for key in sports:
        if key not in labels:
            name = translate(sport_label(key))
            labels[key] = (
                f"{name} · {translate('Sessies')}",
                f"{name} · {translate('Afstand')}",
                f"{name} · {translate('Tijd')}",
            )
    headings = []
    training = []
    health = []
    intensities = []
    for begin, end in windows:
        ongoing = begin <= today < end
        period_end = min(today, end - timedelta(days=1))
        start_s = datetime.combine(begin, time.min, zone).timestamp()
        stop_s = min(now, datetime.combine(end, time.min, zone)).timestamp()
        training.append(
            comparison_training(
                [row for row in activities if start_s <= row["started"] < stop_s], sports
            )
        )
        health.append(
            comparison_health(
                [daily[day] for day in calendar_days(begin, period_end) if day in daily],
                (period_end - begin).days + 1,
            )
        )
        ongoing_label = '<span class="muted summary-note">Lopende periode</span>' if ongoing else ""
        label = display_date(begin) if period == "week" else period_title(period, begin, end)
        anchor = period_end if period in ROLLING_DAYS else begin
        runs = [row for row in zone_rows if row["is_run"] and start_s <= row["started"] < stop_s]
        if runs:
            intensity = running_distribution(
                distribution_for_rows(runs),
                profile,
                partial=ongoing,
                race=any(recorded_race(row["kind"], bool(row["race"])) for row in runs),
            )
            intensities.append(f"<section><h3>{text(label)}</h3>{intensity}</section>")
        headings.append(
            f'<th scope="col"><a href="{text(summary_url(period, anchor))}">{text(label)}</a>'
            f'{ongoing_label}<a class="comparison-health-link" href="{text(health_url(anchor, period))}">Gezondheid</a></th>'
        )

    tables = comparison_group(
        "Training",
        (
            *(label for key in sports for label in labels[key]),
            "Alle activiteiten",
            "Totale trainingstijd",
            "Trainingsbelasting",
        ),
        training,
    )
    tables += comparison_group("Gezondheid", [row[0] for row in COMPARISON_HEALTH], health)
    controls = period_picker("/compare", period, selected, today, (start, stop))
    zone_comparison = (
        f'<details class="panel"><summary>Hardloopintensiteit per periode</summary><div class="compare-zones">{"".join(intensities)}</div></details>'
        if intensities
        else ""
    )
    return layout(
        "Periodes vergelijken",
        f"""<h1 class="heading">Periodes vergelijken</h1>
{controls}
<section class="panel">
<div class="table-scroll" tabindex="0" role="region" aria-label="Vergelijking van training en gezondheid">
<table class="comparison-table"><thead><tr><th scope="col">Meting</th>{"".join(headings)}</tr></thead>{tables}</table>
</div></section>{zone_comparison}""",
    )


def weekly_overview(store: Store, zone: ZoneInfo, sport: str) -> str:
    now = utcnow()
    today = now.astimezone(zone).date()
    week = today - timedelta(days=today.weekday())
    first = week - timedelta(weeks=7)
    start = datetime.combine(first, time.min, zone)
    query = "?" + urlencode({"sport": sport}) if sport else ""
    groups: list[list[sqlite3.Row]] = [[] for _ in range(8)]
    for row in store.activities_between(start.timestamp(), now.timestamp()):
        if not in_sport(row, sport) or not row["report_ready"]:
            continue
        day = datetime.fromtimestamp(row["started"], zone).date()
        groups[(day - first).days // 7].append(row)
    rows = []
    show_distance = bool(sport) or len({sport_key(row) for group in groups for row in group}) == 1
    for index, group in reversed(list(enumerate(groups))):
        monday = first + timedelta(weeks=index)
        metrics = [json.loads(row["metrics"] or "{}") for row in group]
        metres, elapsed, load = training_totals(metrics, include_distance=show_distance)
        analyses = [zones for row in group if (zones := activity_zones(row)) is not None]
        coverage = (
            f"{duration(sum(sum(zone['seconds']) for zone in analyses))} ({len(analyses)}/{len(group)})"
            if analyses
            else "—"
        )
        label = display_date(monday) + (" · Deze week" if monday == week else "")
        rows.append(
            (
                f'<a href="/weeks/{monday.isoformat()}{text(query)}">{text(label)}</a>',
                str(len(group)),
                *([metres] if show_distance else []),
                elapsed,
                load,
                coverage,
            )
        )
    return f"""<section class="panel"><h2>Weekoverzicht</h2>
{table(("Week van", "Activiteiten", *(["Afstand"] if show_distance else []), "Trainingstijd", "Trainingsbelasting", "Zonetijd (dekking)"), rows)}</section>"""


def zone_meter(index: int, label: str, seconds: float, total: float) -> str:
    share = 100 * seconds / total
    description = text(
        f"{label} · {duration(seconds)} · {format_number(share, 1)}% van de opgenomen tijd"
    )
    return f'<meter class="recorded-zone-meter z{index}" min="0" max="100" value="{share:.2f}" aria-label="{description}" title="{description}"></meter> {share:.0f}%'


def saved_friel(row: sqlite3.Row) -> dict[str, Any] | None:
    return json.loads(row["friel"]) if row["friel"] else None


def has_friel_time(report: dict[str, Any] | None) -> bool:
    return bool(report and any(report["seconds"] or ()))


def friel_references(reports: list[dict[str, Any]]) -> str:
    references = {
        (
            report["lthr_bpm"],
            report["source"],
            tuple(report["floors"]),
            report.get("max_bpm"),
            report.get("resting_bpm"),
            report.get("effective", ""),
        )
        for report in reports
    }
    note = ""
    if len(references) > FRIEL_REFERENCE_LIMIT:
        # Long periods keep the most recent references; each run can report its own date.
        total = len(references)
        references = set(sorted(references, key=lambda row: row[5])[-FRIEL_REFERENCE_LIMIT:])
        note = f'<p class="muted chart-note">De nieuwste {FRIEL_REFERENCE_LIMIT} van {total} drempelreferenties.</p>'
    rows = [
        (
            health_value(lthr, "bpm"),
            heart_rate_ranges(floors)[1],
            FRIEL_SOURCES[source],
            health_value(maximum, "bpm"),
            health_value(resting, "bpm"),
            text(effective.split("T")[0]) if effective else "—",
        )
        for lthr, source, floors, maximum, resting, effective in sorted(
            references, key=lambda row: (row[0], row[1], row[3] or 0, row[4] or 0, row[5])
        )
    ]
    return note + table(
        (
            "Drempel",
            "Friel-zone 2",
            "Bron",
            "Max. hartslag",
            "Rusthartslag",
            "Geldig of gemeten op",
        ),
        rows,
    )


def row_run_analysis(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "friel": saved_friel(row),
        "workouts": json.loads(row["workouts"] or "[]"),
        "race": bool(row["race"]),
        "interval_workout": bool(row["interval_workout"]),
    }


def row_classification(row: sqlite3.Row) -> Classification:
    return classify(row["kind"], json.loads(row["metrics"] or "{}"), row_run_analysis(row))


def distribution_for_rows(rows: list[sqlite3.Row]) -> Distribution:
    return distribution(
        (saved_friel(row), json.loads(row["metrics"] or "{}").get("timer_s"))
        for row in rows
        if row["is_run"]
    )


def health_days(cache: Cache) -> dict[date, dict[str, Any]]:
    entries: dict[date, dict[str, Any]] = {}
    for (day, _), (_, saved) in cache.items():
        if saved:
            entries.setdefault(day, {}).update(saved["values"])
    return entries


def metric_trend(daily: dict[date, dict[str, Any]], key: str, until: date) -> PersonalTrend | None:
    return personal_trend({day: row[key] for day, row in daily.items() if key in row}, until)


CHANGE_WINDOW_DAYS = 14
CHANGE_GAP_DAYS = 28
CHANGE_NOTE = (
    "Verschillen vergelijken de mediaan van de laatste 14 dagen met 14 dagen vier weken eerder."
)


def signed(value: float, unit: str, decimals: int) -> str:
    """Format a change with an explicit sign and without implying good or bad."""
    rounded = round(value, decimals)
    sign = "+" if rounded > 0 else "−" if rounded < 0 else ""
    return sign + measure(abs(rounded), unit, decimals)


def change_line(change: str) -> str:
    return (
        f'<small class="kpi-change" title="{text(translate(CHANGE_NOTE))}">{text(change)}</small>'
        if change
        else ""
    )


def median_change(
    daily: dict[date, dict[str, Any]], key: str, today: date, minimum: int
) -> float | None:
    """Compare recent and earlier medians so single noisy readings do not define a trend."""

    def window(end: date) -> list[float]:
        first = previous_date(end, CHANGE_WINDOW_DAYS - 1)
        return [
            row[key]
            for day, row in daily.items()
            if first <= day <= end and isinstance(row.get(key), int | float)
        ]

    recent, earlier = window(today), window(previous_date(today, CHANGE_GAP_DAYS))
    if len(recent) < minimum or len(earlier) < minimum:
        return None
    return median(recent) - median(earlier)


def change_note(
    daily: dict[date, dict[str, Any]],
    key: str,
    today: date,
    unit: str,
    *,
    decimals: int,
    minimum: int,
) -> str:
    change = median_change(daily, key, today, minimum)
    return "" if change is None else f"{signed(change, unit, decimals)} t.o.v. 4 weken eerder"


def observed_change(points: dict[str, float], latest: str, value: float, decimals: int) -> str:
    """Difference with the latest dated estimate at least four weeks before the current one."""
    cutoff = (date.fromisoformat(latest) - timedelta(days=CHANGE_GAP_DAYS)).isoformat()
    earlier = max((day for day in points if day <= cutoff), default=None)
    if earlier is None:
        return ""
    return (
        f'<p class="muted chart-note"><span>{signed(value - points[earlier], "", decimals)}</span> '
        f"<span>t.o.v. meting van</span> {fitness_date(earlier)}</p>"
    )


RECOVERY_METRICS = (
    ("hrv_nightly_average", "Nachtelijke HRV", "ms"),
    ("resting_heart_rate", "Rusthartslag", "bpm"),
    ("sleep_duration", "Slaap", "s"),
)


def recovery_overview(
    daily: dict[date, dict[str, Any]],
    today: date,
    *,
    expanded: bool = False,
    show_trends: bool = False,
    compact: bool = False,
) -> str:
    cards = []
    trends = {}
    compact_readings = []
    sleep_day = None
    sleep_score = ""
    signals = 0
    flags = []
    selected: tuple[tuple[str, str, str], ...] = (
        *RECOVERY_METRICS,
        ("sleep_score", "Slaapscore", "score_0_100"),
        ("body_battery_latest", "Body Battery", "score_0_100"),
    )
    if expanded:
        selected += (("stress_average", "Stress", "score_0_100"),)
    for key, label, unit in selected:
        reading = metric_trend(daily, key, today)
        if reading is None and key in {"body_battery_latest", "stress_average"}:
            continue  # Optional device measurements: omit instead of showing an empty card.
        value = health_value(reading.latest, unit) if reading else "—"
        context = "Geen meting"
        if reading:
            context = short_date(reading.day, today)
            if reading.baseline is not None:
                context += f" · normaal {health_value(reading.baseline, unit)}"
                if expanded:
                    context += f" · 7 dagen {health_value(reading.recent, unit)} · middelste helft {health_value(reading.low, unit)}–{health_value(reading.high, unit)}"
            if (
                key in {item[0] for item in RECOVERY_METRICS}
                and reading.day >= previous_date(today, 1)
                and reading.count >= 7
            ):
                signals += 1
                span = (reading.high or 0) - (reading.low or 0)
                adverse = (
                    reading.latest > (reading.high or 0) + max(3, span * 0.5)
                    if key == "resting_heart_rate"
                    else reading.latest
                    < (reading.low or 0) - max(1800 if key == "sleep_duration" else 3, span * 0.5)
                )
                if adverse:
                    flags.append(label)
                    context += " · wijkt af"
        if not compact:
            cards.append((label, value, context))
        sparkline = ""
        if show_trends and key in {"hrv_nightly_average", "resting_heart_rate"}:
            sparkline = mini_trend(
                [
                    daily.get(day, {}).get(key)
                    for day in calendar_days(previous_date(today, 20), today)
                ]
            )
            if not compact:
                change = change_note(daily, key, today, unit, decimals=0, minimum=5)
                trends[label] = sparkline + change_line(change)
        if compact:
            if key == "sleep_score":
                if reading and reading.day == sleep_day:
                    sleep_score = f"<small>{text(f'Slaapscore {reading.latest:.0f}')}</small>"
                continue
            if key == "sleep_duration" and reading:
                sleep_day = reading.day
            if key == "body_battery_latest" and reading and 0 <= reading.latest <= 100:
                sparkline = (
                    f'<meter min="0" max="100" value="{reading.latest:g}" '
                    'aria-label="Body Battery"></meter>'
                )
            stale = (
                f"<small>{short_date(reading.day, today)}</small>"
                if reading and reading.day < today
                else ""
            )
            compact_readings.append((key, label, value, sparkline + stale))
    if flags:
        verdict = f"Afwijkende signalen bij {', '.join(flags).lower()}."
    elif signals >= 2:
        verdict = "De recente metingen liggen rond je gebruikelijke waarden."
    else:
        verdict = (
            "Er zijn te weinig recente metingen of eerdere meetdagen om herstel te beoordelen."
        )
    if not compact:
        return f'<p class="insight">{text(verdict)}</p>{kpi_strip(cards, trends=trends)}'
    tone, status = (
        ("warning", "Afwijkende metingen")
        if flags
        else ("normal", "Rond normaal")
        if signals >= 2
        else ("unknown", "Weinig gegevens")
    )
    readings = "".join(
        f"<div><dt>{label}</dt><dd>{reading_html(value)}{chart}"
        f"{sleep_score if key == 'sleep_duration' else ''}</dd></div>"
        for key, label, value, chart in compact_readings
    )
    return (
        '<div class="recovery-overview">'
        f'<p class="recovery-status recovery-{tone}" title="{text(verdict)}">{status}</p>'
        f"<dl>{readings}</dl></div>"
    )


def recent_composition(daily: dict[date, dict[str, Any]], today: date) -> str:
    days = list(calendar_days(previous_date(today, 41), today))
    cards = []
    trends = {}
    for key, label in WEIGH_IN_LABELS.items():
        if reading := metric_trend(daily, key, today):
            unit = WEIGH_IN_METRICS[key].unit
            # Body fat changes are differences between percentages: percentage points.
            change_unit = "procentpunt" if unit == "%" else unit
            change = change_note(daily, key, today, change_unit, decimals=1, minimum=2)
            cards.append(
                (label, health_value(reading.latest, unit), short_date(reading.day, today))
            )
            trends[label] = mini_trend([daily.get(day, {}).get(key) for day in days])
            trends[label] += change_line(change)
    if not cards:
        return ""
    link = health_url(today, "month", BODY_COMPOSITION_VIEW)
    return f'<section class="panel dashboard-composition"><h2><a href="{text(link)}">{BODY_COMPOSITION_LABEL}</a></h2>{kpi_strip(cards, trends=trends)}</section>'


def running_totals(
    rows: list[sqlite3.Row],
) -> tuple[list[dict[str, Any]], float | None, float | None]:
    runs = [json.loads(row["metrics"] or "{}") for row in rows if row["is_run"]]
    return runs, sum_recorded(runs, "distance_m"), sum_recorded(runs, "timer_s")


def sum_recorded(runs: list[dict[str, Any]], key: str) -> float | None:
    values = [run[key] for run in runs if key in run]
    return sum(values) if values else None


def volume_summary(
    rows: list[sqlite3.Row], profile: AthleteProfile, period_days: int, *, partial: bool
) -> str:
    runs, metres, timer = running_totals(rows)
    longest = max((run["distance_m"] for run in runs if "distance_m" in run), default=None)
    weekly = metres * 7 / period_days if metres is not None and period_days >= 7 else None
    return kpi_strip(
        (
            ("Hardloopafstand", distance(metres), ""),
            ("Hardlooptijd", duration(timer), ""),
            ("Hardloopsessies", str(len(runs)), f"Voorkeur {profile.weekly_runs} per week"),
            ("Gem. per 7 dagen", distance(weekly), "Tot nu toe" if partial else ""),
            ("Langste loop", distance(longest), ""),
        )
    )


def week_volume_view(
    anchor: date,
    zone: ZoneInfo,
    history: list[sqlite3.Row],
    profile: AthleteProfile,
    current: list[dict[str, Any]],
    *,
    partial: bool,
) -> str:
    reference = weekly_volume(
        anchor,
        (
            (
                datetime.fromtimestamp(row["started"], zone).date(),
                json.loads(row["metrics"] or "{}").get("distance_m"),
            )
            for row in history
            if row["is_run"]
        ),
        profile,
    )
    low, high = reference.low_m, reference.high_m
    title = "<h3>Persoonlijke weekbandbreedte</h3>"
    if low is None or high is None:
        return (
            f'{title}<p class="muted chart-note">Er zijn {reference.used_weeks} bruikbare eerdere loopweken. '
            f"Voor een bandbreedte zijn er minstens {profile.volume_min_weeks} nodig.</p>"
        )
    band = f"{format_number(low / 1000, 1)}–{format_number(high / 1000, 1)} km"
    expected = f'<p class="volume-reference"><strong>{band}</strong> <span class="muted">uit {reference.used_weeks} eerdere loopweken</span></p>'
    result = ""
    if current and all("distance_m" in run for run in current):
        distance_m = sum(run["distance_m"] for run in current)
        if distance_m > high:
            label, tone = "Boven je gebruikelijke weekvolume", "high"
        elif distance_m >= low:
            label, tone = "Binnen je gebruikelijke weekvolume", "typical"
        else:
            label, tone = (
                (
                    "Tot nu toe onder je gebruikelijke weekvolume"
                    if partial
                    else "Onder je gebruikelijke weekvolume"
                ),
                "low",
            )
        maximum = max(high * 1.15, distance_m, 1)
        result = (
            f'<meter class="volume-meter load-{tone}" min="0" max="{maximum}" value="{distance_m}" '
            f'aria-label="{text(f"{distance(distance_m)} gelopen · gebruikelijk {band}")}"></meter>'
            f'<p class="chart-note"><strong>{label}</strong> · {distance(distance_m)} gelopen</p>'
        )
    elif current:
        result = '<p class="muted chart-note">Bij één of meer runs ontbreekt de afstand. Vergelijking nog niet mogelijk.</p>'
    target = profile.distance_target()
    goal = ""
    if target is not None:
        low_km, high_km = (format_number(value) for value in target)
        goal = f" Voorkeur {low_km if low_km == high_km else f'{low_km}–{high_km}'} km per week."
    details = (
        f'<details><summary>Hoe de bandbreedte ontstaat</summary><p class="muted">We nemen de middelste helft van je weektotalen '
        f"uit de {profile.volume_weeks} voorafgaande kalenderweken met opgeslagen runs en bekende afstanden. "
        f"De gekozen week telt niet mee. De band is gebaseerd op afstand.{goal}</p></details>"
    )
    return f'<div class="weekly-volume">{title}{expected}{result}{details}</div>'


def sport_volume(rows: list[sqlite3.Row], period_days: int, *, partial: bool) -> str:
    """Totals for one non-running sport, leaving out values Garmin did not measure."""
    if not rows:
        return '<p class="muted">Geen activiteiten van deze sport in deze periode.</p>'
    group = [json.loads(row["metrics"] or "{}") for row in rows]

    def total(key: str) -> float | None:
        values = [metrics[key] for metrics in group if key in metrics]
        return sum(values) if values else None

    seconds = total("timer_s")
    weekly = seconds * 7 / period_days if seconds is not None and period_days >= 7 else None
    longest = max((metrics["timer_s"] for metrics in group if "timer_s" in metrics), default=None)
    load = load_total(metrics.get("activity_training_load") for metrics in group)
    items = (
        ("Sessies", str(len(rows)), ""),
        ("Afstand", distance(total("distance_m")), ""),
        ("Tijd", duration(seconds), ""),
        ("Gem. tijd per 7 dagen", duration(weekly), "Tot nu toe" if partial else ""),
        ("Langste sessie", duration(longest), ""),
        ("Hoogtemeters stijgen", measure(total("elevation_gain_m"), "m"), ""),
        (
            "Garmin-belasting",
            measure(load.points, "punten", 1),
            f"{load.scored} van {load.activities} met score",
        ),
    )
    return kpi_strip(item for item in items if item[1] != "—")


def weekly_charts(
    rows: list[sqlite3.Row],
    now: datetime,
    start: date | None = None,
    *,
    ongoing: bool = True,
    resolution: str = "week",
    coverage: list[tuple[float, float]] | None = None,
) -> str:
    """Only the fixed dashboard series includes import coverage and a current week."""
    resolution = "week" if resolution in {"day", "week"} else resolution
    per = RESOLUTION_LABELS[resolution]
    weeks, bucket = week_buckets(rows, now, start, resolution)
    dashboard = coverage is not None
    distances: list[float | None] = []
    running_load: list[float | None] = []
    all_load: list[float | None] = []
    zone_share: list[float | None] = []
    zone_coverage: list[list[float | None]] = []
    active_days: list[float | None] = []
    unverified = []
    partial_load = []
    partial_zones = []
    for index, week in enumerate(weeks):
        group = bucket[week]
        metrics = [json.loads(row["metrics"] or "{}") for row in group]
        run_rows = [(row, data) for row, data in zip(group, metrics) if row["is_run"]]
        runs = [data for _, data in run_rows]
        metres = sum_recorded(runs, "distance_m")
        total = load_total(data.get("activity_training_load") for data in metrics)
        running = load_total(run.get("activity_training_load") for run in runs)
        zones = distribution((saved_friel(row), data.get("timer_s")) for row, data in run_rows)
        days = {
            datetime.fromtimestamp(row["started"], now.tzinfo).date()
            for row in group
            if row["is_run"]
        }
        covered = False
        if coverage is not None:
            covered = week_covered(week, now, coverage)
            if not covered:
                unverified.append(index)
            if total.scored < total.activities:
                partial_load.append(index)
            if any("distance_m" not in run for run in runs):
                metres = None
            if not runs and covered:
                metres = 0
        distances.append(metres / 1000 if metres is not None else None)
        all_load.append(0 if covered and not group else total.points)
        running_load.append(0 if covered and not runs else running.points)
        share = round(zones.coverage, 1) if zones.coverage is not None else None
        zone_coverage.append([zones.included, zones.activities, share])
        zone_share.append(zones.easy_pct)
        if zones.included and (
            zones.included < zones.activities
            or (zones.coverage is not None and zones.quality != "high")
        ):
            partial_zones.append(index)
        active_days.append(float(len(days)) if days or covered or not dashboard else None)

    counts = [len(bucket[week]) for week in weeks] if resolution != "week" else []

    def series(
        label: str,
        unit: str,
        values: list[float | None],
        axis: str,
        partial: list[int] | None = None,
        zone_coverage: list[list[float | None]] | None = None,
    ) -> str:
        return chart_series(
            f"{label} {per}",
            unit,
            weeks,
            values,
            overlays=[running_load] if axis == "load" and running_load != all_load else [],
            overlay_labels=["Hardlopen"] if axis == "load" and running_load != all_load else [],
            resolution=resolution,
            counts=counts,
            weekly_axis=axis if dashboard else "",
            ongoing=ongoing,
            incomplete=sorted(set(unverified + (partial or []))),
            zone_coverage=zone_coverage or (),
        )

    charts = "".join(
        (
            series("Hardloopafstand", "km", distances, "distance"),
            series("Garmin-belasting", "punten", all_load, "load", partial_load),
            series(
                "Rustige hardlooptijd",
                "%",
                zone_share,
                "percent",
                partial_zones,
                zone_coverage=zone_coverage,
            ),
            series("Loopdagen", "dagen", active_days, "days") if rows or dashboard else "",
        )
    )
    if dashboard:
        return f'<div class="health-charts">{charts}</div>'
    if not charts:
        return '<p class="muted">Na de eerste import verschijnen hier je trainingstrends.</p>'
    partial = (
        {
            "week": "De laatste week loopt nog.",
            "month": "De laatste maand loopt nog.",
            "year": "Het laatste jaar loopt nog.",
        }[resolution]
        if ongoing
        else ""
    )
    partial_note = f'<p class="muted chart-note">{partial}</p>' if partial else ""
    return f'<div class="health-charts">{charts}</div>{partial_note}'


def workload_charts(
    rows: list[sqlite3.Row], cutoff: datetime, scope: str = "Alle sporten samen."
) -> str:
    today = cutoff.date()
    days = list(calendar_days(previous_date(today, 27), today))
    dated: dict[date, list[float | None]] = {}
    for row in rows:
        day = datetime.fromtimestamp(row["started"], cutoff.tzinfo).date()
        dated.setdefault(day, []).append(row["activity_training_load"])

    def total(day: date, length: int) -> float | None:
        candidates = [
            score
            for when in calendar_days(previous_date(day, length - 1), day)
            for score in dated.get(when, [])
        ]
        return (
            sum(score for score in candidates if score is not None)
            if candidates and all(score is not None for score in candidates)
            else None
        )

    daily = [total(day, 1) for day in days]
    weekly = [total(day, 7) for day in days]
    normalized = [value / 4 if (value := total(day, 28)) is not None else None for day in days]
    charts = chart_series("Dagbelasting", "Garmin-punten", days, daily) + chart_series(
        "Voortschrijdende weekbelasting",
        "Garmin-punten per week",
        days,
        weekly,
        overlays=[normalized],
        overlay_labels=["28 dagen omgerekend per week"],
    )
    if not charts:
        return ""
    return f'<details class="panel"><summary>Dagelijkse en voortschrijdende belasting</summary><p class="muted">{text(scope)}</p><div class="health-charts">{charts}</div></details>'


def volume_comparison(
    rows: list[sqlite3.Row], current: LoadWindow, earlier: list[LoadWindow], sport: str
) -> str:
    if not earlier or not earlier[0].matches_elapsed:
        return ""

    def total(window: LoadWindow) -> float | None:
        distances = [
            row["distance_m"]
            for row in rows
            if in_sport(row, sport or "running")
            and window.start.timestamp() <= row["started"] < window.end.timestamp()
        ]
        return (
            sum(distances) if distances and all(value is not None for value in distances) else None
        )

    previous, actual = total(earlier[0]), total(current)
    if previous is None or actual is None:
        return ""
    delta = (actual - previous) / 1000
    change = (
        f"{format_number(abs(delta), 1)} km {'meer' if delta > 0 else 'minder'}"
        if delta
        else "Dezelfde afstand"
    )
    return f'<p class="insight">{change} dan in de voorafgaande vergelijkbare periode.</p>'


def dashboard_readings(sport: str, metrics: dict[str, Any]) -> str:
    values = activity_measurements(sport, metrics)
    if sport in {"running", "rowing"} and (power := metrics.get("power_w")) is not None:
        values.append(("Vermogen", measure(power, "W")))
    if sport in {"cycling", "running"}:
        cadence_key, unit = (
            ("cycling_cadence_rpm", "rpm") if sport == "cycling" else ("cadence_spm", "spm")
        )
        if (cadence := metrics.get(cadence_key)) is not None:
            values.append(("Cadans", measure(cadence, unit)))
    if (load := metrics.get("activity_training_load")) is not None:
        values.append(("Belasting", measure(load, "", 1)))
    return " ".join(
        f"<span><small>{label}</small> {reading_html(value)}</span>" for label, value in values
    )


def dashboard_activities(
    store: Store,
    recent: list[sqlite3.Row],
    plans: list[workout_web.DashboardWorkout],
    zone: ZoneInfo,
    today: date,
    report: dict[str, Any] | None,
) -> tuple[dict[int, str], str]:
    """Render each recorded activity once, including sessions linked across midnight."""
    linked = {
        plan.activity_id
        for plan in plans
        if plan.day == today.isoformat() and plan.activity_id is not None
    }
    midnight = datetime.combine(today, time.min, zone).timestamp()
    latest = (
        recent[0] if recent else next(iter(store.recent_activities(1, 0, include_other=True)), None)
    )
    selected = {
        row["id"]: row for row in recent if row["started"] >= midnight or row["id"] in linked
    }
    if latest is not None:
        selected.setdefault(latest["id"], latest)
    for identifier in linked - selected.keys():
        row = store.run_state(identifier) or store.activity_summary(identifier)
        if row is not None:
            selected[identifier] = row
    analysed = store.activity_analysis_ids(set(selected))
    additional = {key for key, row in selected.items() if row["started"] >= midnight} - linked
    if report and additional:
        additional.difference_update(item["activity_id"] for item in report["workouts"])
        marks = ",".join("?" for _ in additional)
        if marks:
            reserved = store.db.execute(
                f"""SELECT activity_id FROM training_associations WHERE activity_id IN ({marks})
                    UNION SELECT activity_id FROM training_local_associations WHERE activity_id IN ({marks})""",
                (*additional, *additional),
            )
            additional.difference_update(row[0] for row in reserved)

    results = {}
    previous = ""
    for identifier, row in selected.items():
        columns = row.keys()
        running = bool(row["is_run"]) if "is_run" in columns else "exported" in columns
        sport = stored_sport(row, is_run=running)
        metrics = json.loads(row["metrics"] or "{}")
        when = datetime.fromtimestamp(row["started"], zone).date()
        earlier = when != today and identifier not in linked
        path = f"/{'runs' if running else 'activities'}/{identifier}"
        title = text(activity_name(row["kind"]))
        summary = f'<a href="{path}">{title}</a>'
        if identifier in analysed:
            summary += analysis_link(path)
        if when != today:
            summary += f" · {short_date(when, today)}"
        if identifier not in linked and not earlier:
            label = (
                "Uitgevoerd · extra activiteit"
                if report and identifier in additional
                else "Uitgevoerd"
            )
            summary += " " + workout_web.status_label("completed", label)
        if running:
            if identifier not in linked:
                training = (
                    row_run_analysis(row)
                    if "workouts" in columns
                    else store.training_analysis(identifier)
                )
                category = classify(row["kind"], metrics, training)
                summary += f" · <span>{CLASSIFICATIONS[category.kind]}</span>"
            state = row if "exported" in columns else store.run_state(identifier)
            if state is not None and (quality := run_quality(state)) != "Volledig rapport":
                summary += f' · <span class="muted">{quality}</span>'
        readings = dashboard_readings(sport, metrics)
        if earlier:
            previous = f'<div class="previous-activity"><h3>Laatste activiteit</h3><p>{summary}</p><p>{readings or "Geen metingen beschikbaar."}</p></div>'
        else:
            results[identifier] = (
                f'<p class="recorded">{summary}</p><p class="recorded-values">{readings or "Geen metingen beschikbaar."}</p>'
            )
    return results, previous


def athlete_dashboard(
    config: Config,
    calendar: CalendarFeed,
    queued: bool,
    workouts: WorkoutManager,
    *,
    csrf: str,
    sport: str = "",
    kind: str = "",
) -> str:
    zone = ZoneInfo(config.timezone)
    now = utcnow().astimezone(zone)
    today = now.date()
    start_of_week = today - timedelta(days=today.weekday())
    history_start = datetime.combine(start_of_week - timedelta(weeks=11), time.min, zone)
    coverage: list[tuple[float, float]] = []
    recent: list[sqlite3.Row] = []
    daily: dict[date, dict[str, Any]] = {}
    enabled = config.workouts.enabled and not config.workouts.error
    plan_day = workouts.today() if enabled else today
    report = None
    plans: list[workout_web.DashboardWorkout] = []
    results: dict[int, str] = {}
    previous = week_view = events_view = notices = state = ""
    unavailable = '<p class="muted">De training van vandaag kan nu niet worden geladen.</p>'
    if enabled:
        try:
            notices, events_view = workout_web.dashboard_events(workouts)
        except (AppError, OSError, sqlite3.Error, ValueError) as exc:
            LOG.warning("dashboard events unavailable (%s)", operational_error_code(exc))
            events_view = '<p class="muted"><a href="/planner/events">Alle evenementen</a></p>'
        try:
            start, stop = period_bounds("week", plan_day)
            report = review_period(workouts, start, stop - timedelta(days=1))
            week_view = workout_web.dashboard_training_week(plan_day, report)
        except (AppError, OSError, sqlite3.Error, ValueError) as exc:
            LOG.warning("dashboard training unavailable (%s)", operational_error_code(exc))
            state = unavailable
        try:
            plans = workout_web.dashboard_workouts(workouts, plan_day, report)
        except (AppError, OSError, sqlite3.Error, ValueError) as exc:
            LOG.warning(
                "dashboard workout definitions unavailable (%s)", operational_error_code(exc)
            )
            state = unavailable
    update, relation = None, ""
    health_update = None
    fitness = ""
    available: list[str] = []
    if (config.data / "analyzer.sqlite3").is_file():
        with open_store(config.data) as store:
            recent = store.activities_between(history_start.timestamp(), now.timestamp())
            coverage = store.activity_windows(config.timezone)
            daily = health_days(
                read_health_cache(
                    store, config.timezone, previous_date(today, 41), today, series=False
                )
            )
            results, previous = dashboard_activities(
                store, recent, plans, workouts.zone if enabled else zone, plan_day, report
            )
            update, relation = store.applicable_coaching_update(today)
            health_update = store.latest_health_update(today)
            available = available_sports(recent)
            primary = sport if sport in available else primary_fitness_sport(store)
            if available and primary not in available:
                primary = available[0]
            if primary in VO2_SPORTS:
                fitness = current_fitness_panel(
                    fitness_indicators(
                        config, store, primary, today, previous_date(today, 41), today
                    ),
                    primary,
                    zone,
                    csrf=csrf,
                    profile=vo2_profile(config, store),
                    dashboard=True,
                )
    if not week_view and recent:
        monday = datetime.combine(start_of_week, time.min, zone).timestamp()
        items: list[tuple[str, str, list[str]]] = []
        for key in available:
            group = [
                json.loads(row["metrics"] or "{}")
                for row in recent
                if row["started"] >= monday and in_sport(row, key)
            ]
            if group:
                metres, elapsed, _ = training_totals(group)
                value = (
                    metres
                    if key == "running" and all(m.get("distance_m") is not None for m in group)
                    else elapsed
                )
                items.append((sport_label(key), value, []))
        if items:
            week_view = workout_web.training_week_panel(today, items, planned=False)
    if sport not in available:
        sport = ""
    filtered = [row for row in recent if in_sport(row, sport)]
    kinds, kind, matches = activity_type_filter(
        sport, {row["kind"] for row in filtered} if sport else (), kind
    )
    if kind:
        filtered = [row for row in filtered if row["kind"] in matches]
    development = (
        weekly_charts(filtered, now, coverage=coverage)
        if sport == "running"
        else sport_charts(filtered, now, sport=sport, coverage=coverage)
    )

    switch = ""
    if available:
        switch = f"""<form class="sport-filters" method="get" action="/#development" data-autosubmit>
{sport_filters(available, sport, kinds, kind)}
<noscript><button type="submit">Toepassen</button></noscript></form>"""
    target = "/performance"
    if sport:
        target += "?" + urlencode({"sport": sport})
    if enabled and not state:
        try:
            state = workout_web.today_state(
                workouts,
                plan_day,
                bool(results) or any(plan.day == plan_day.isoformat() for plan in plans),
            )
        except (AppError, OSError, sqlite3.Error, ValueError) as exc:
            LOG.warning("dashboard preferences unavailable (%s)", operational_error_code(exc))
            state = unavailable
    today_view = workout_web.today_panel(
        plan_day, plans, results, previous, state, notices, enabled
    )
    upcoming = workout_web.upcoming_panel(plans, plan_day)
    if config.calendar_url and (plans or notices):
        # The legacy calendar has titles and dates only. Keep it accessible separately
        # rather than guessing which records match a managed workout or event.
        upcoming += '<p class="feed-link"><a href="/summary#garmin-calendar">Geplande Garmin-trainingen</a></p>'
    elif config.calendar_url:
        feed = calendar.upcoming()
        if feed["entries"] or feed["status"] in {"stale", "unavailable"}:
            upcoming = planned_workouts(feed)
    updates = coaching_update_panel(
        update, zone, calendar_link=True, relation=relation, collapsible=True
    )
    updates += health_update_panel(health_update, zone, collapsible=True)
    if updates:
        updates = f'<div class="updates-grid">{updates}</div>'
    queued = queued or any((config.data / name).is_file() for name in (SYNC_REQUEST, SYNC_CLAIM))
    feedback = (
        '<p class="message" role="status">Garmin-synchronisatie staat in de wachtrij.</p>'
        if queued
        else ""
    )
    fitness_row = fitness + recent_composition(daily, today)
    if fitness_row:
        fitness_row = f'<div class="dashboard-fitness-grid">{fitness_row}</div>'
    return layout(
        "Dashboard",
        f"""<div class="heading page-intro"><div><h1>Dashboard</h1>
<p class="muted">{text(weekday_name(today).capitalize())} {display_date(today)}</p></div></div>{feedback}
<div class="dashboard-overview">{today_view}
<section class="panel athlete-recovery"><div class="heading"><h2>Herstel</h2><a href="/health">Naar gezondheid</a></div>{recovery_overview(daily, today, show_trends=True, compact=True)}</section>
{week_view}</div>
<section class="panel development"><div id="development" class="heading"><h2>Trainingsontwikkeling <span class="muted">· afgelopen 12 weken</span></h2>
{switch}<a href="{text(target)}">Naar prestaties</a></div>{development}</section>
{fitness_row}{upcoming}{updates}{events_view}""",
    )


AEROBIC_STATUS = {
    "improving": "verbetert",
    "stable": "stabiel",
    "declining": "neemt af",
    "mixed": "wisselend",
    "higher": "hoger",
    "lower": "lager",
    "insufficient": "onvoldoende gegevens voor een betrouwbare trend",
}
AEROBIC_EXCLUSIONS = {
    "no_recording": "geen opgeslagen meetreeks",
    "not_aerobic": "geen aerobe inspanning (wedstrijd, tempo of intervallen)",
    "terrain": "te veel hoogteverschil of onbekend hoogteprofiel",
    "heart_rate_coverage": "onvoldoende hartslagmetingen",
    "no_steady_segment": "geen constant deel van minstens 15 minuten",
}


def aerobic_value(metric: str, value: float) -> str:
    if metric == "pace":
        return per_km(value)
    if metric == "decoupling":
        return measure(value, "%", 1)
    return measure(value, "W" if metric == "power" else "bpm")


def observation_chart(
    values: list[tuple[date, float]],
    trend_report: dict[str, Any],
    dates: list[date],
    title: str,
    unit: str,
    note: str,
    digits: int,
    noun: str,
    resolution: str = "day",
) -> str:
    """Individual observations as points with a rolling median when a trend can be assessed.

    Longer periods show the median observation per week, month or year with its count.
    """
    grouped: dict[date, list[float]] = {}
    for day, value in values:
        grouped.setdefault(bucket_start(day, resolution), []).append(value)
    # Without a reliable trend assessment only the measured activities are shown.
    daily_trend = rolling_median(values, dates) if trend_report["status"] != "insufficient" else []
    buckets, trend, _ = resample(dates, daily_trend or [None] * len(dates), resolution, "mean")
    points = [round(median(grouped[day]), digits) if day in grouped else None for day in buckets]
    trend = [round(value, digits + 1) if value is not None else None for value in trend]
    chart = chart_series(
        title,
        unit,
        buckets,
        points,
        overlays=[trend] if any(value is not None for value in trend) else [],
        overlay_labels=["Trend (lopende mediaan)"],
        scatter=True,
        resolution=resolution,
        counts=[len(grouped.get(day, [])) for day in buckets],
    )
    if not chart:
        return ""
    status = AEROBIC_STATUS[trend_report["status"]]
    return (
        f'<div>{chart}<p class="muted chart-note">'
        f"<span>{len(values)} {noun}</span> · <span>{note}</span> · <span>Trend: {status}</span></p></div>"
    )


def aerobic_section(report: dict[str, Any], dates: list[date], resolution: str = "day") -> str:
    """Aerobic efficiency charts with individual observations, a rolling median and counts."""
    counts, trends, basis = report["counts"], report["trends"], report["comparison_basis"]
    heart, pace_basis = basis["heart_rate_bpm"], basis["pace_s_per_km"]
    charts = [
        chart
        for metric, title, unit, note, digits in (
            ("pace", "Tempo bij vergelijkbare hartslag", "min/km", "lager is sneller", 0),
            ("heart_rate", "Hartslag bij vergelijkbaar tempo", "bpm", "lager is efficiënter", 0),
            (
                "power",
                "Vermogen bij vergelijkbaar tempo",
                "W",
                "gemeten belasting, geen efficiëntie",
                0,
            ),
            ("decoupling", "Aerobe ontkoppeling", "%", "lager is beter vol te houden", 1),
        )
        if (
            chart := observation_chart(
                report["series"][metric],
                trends[metric],
                dates,
                title,
                unit,
                note,
                digits,
                "lopen",
                resolution,
            )
        )
    ]
    status = AEROBIC_STATUS[report["assessment"]]
    lines = []
    for metric, label in (
        ("pace", f"Tempo bij {heart} bpm"),
        ("heart_rate", f"Hartslag bij {per_km(pace_basis)}" if pace_basis else ""),
    ):
        item = trends[metric]
        if item["status"] != "insufficient":
            lines.append(
                f"<li>{text(label)}: {aerobic_value(metric, item['earlier']['median'])} → "
                f"{aerobic_value(metric, item['recent']['median'])}</li>"
            )
    period = ""
    if lines:
        item = next(
            trends[key] for key in ("pace", "heart_rate") if trends[key]["status"] != "insufficient"
        )
        period = (
            f'<p class="muted chart-note">Eerste derde ({display_date(date.fromisoformat(item["earlier"]["from"]))} – '
            f"{display_date(date.fromisoformat(item['earlier']['to']))}) tegenover laatste derde "
            f"({display_date(date.fromisoformat(item['recent']['from']))} – "
            f"{display_date(date.fromisoformat(item['recent']['to']))}) van de gemeten lopen.</p>"
        )
    metric_counts = (
        f"<li>Tempo bij vergelijkbare hartslag: {counts['pace']}</li>"
        f"<li>Hartslag bij vergelijkbaar tempo: {counts['heart_rate']}</li>"
        f"<li>Vermogen bij vergelijkbaar tempo: {counts['power']}</li>"
        f"<li>Aerobe ontkoppeling: {counts['decoupling']}</li>"
    )
    exclusions = "".join(
        f"<li>{AEROBIC_EXCLUSIONS[reason]}: {count}</li>"
        for reason, count in sorted(report["exclusions"].items(), key=lambda item: -item[1])
    )
    summary = (
        f"<p>{counts['eligible_efficiency_activities']} vergelijkbare aerobe lopen"
        + (f" · vergeleken bij {heart} bpm en {per_km(pace_basis)}" if heart else "")
        + "</p>"
    )
    if reference := report.get("endurance_reference"):
        observed = reference["observed_ranges"]
        ranges = []
        for field, metric in (
            ("heart_rate_bpm", "heart_rate"),
            ("pace_s_per_km", "pace"),
            ("power_w", "power"),
        ):
            if field in observed:
                readings = [aerobic_value(metric, value) for value in observed[field]]
                ranges.append("–".join(dict.fromkeys(readings)))
        summary += (
            '<p class="muted chart-note"><strong>Aerobe duurloopreferentie</strong> · '
            f"{' · '.join(ranges)} · <span>Activiteiten</span> {reference['activity_count']}</p>"
        )
    empty = (
        '<p class="muted">Nog geen vergelijkbare aerobe lopen in deze periode.</p>'
        if not charts
        else ""
    )
    return f"""<section class="panel"><h2>Aerobe efficiëntie</h2>
<p class="insight">Trend: {status}</p>{summary}{f'<ul class="aerobic-changes">{"".join(lines)}</ul>' if lines else ""}{period}
<div class="health-charts performance-charts">{"".join(charts)}</div>{empty}
<details><summary>Hoe de vergelijking werkt</summary>
<p>Lopen beoordeeld: {counts["activities_evaluated"]} · geschikt voor aerobe efficiëntie: {counts["eligible_efficiency_activities"]}</p>
<ul>{metric_counts}</ul>
{f"<p>Niet meegeteld:</p><ul>{exclusions}</ul>" if exclusions else ""}
<p>Per loop telt één meting: het eerste constante, aerobe deel van 15 tot 30 minuten na de eerste 6 minuten. Korte stops tellen niet mee, net als de minuut erna. Lopen met veel hoogteverschil, wedstrijden, tempo- en intervaldelen vallen af. Buiten, binnen en trail worden apart vergeleken.</p>
<p>Tempo wordt vergeleken met de mediane hartslag van de periode (±7 bpm), hartslag en vermogen met het mediane tempo (±5%). Kleine verschillen binnen die marge worden omgerekend met de verhouding tussen snelheid en hartslag. Ontkoppeling gebruikt alleen ononderbroken, constante lopen van minstens 40 minuten.</p>
<p>De trend vergelijkt de mediaan van het eerste en laatste derde van de lopen. Daarvoor zijn minstens 8 lopen over 4 weken nodig. Een verschil kleiner dan de normale spreiding geldt als stabiel. Weer, terrein, vermoeidheid en materiaal kunnen meespelen. Vermogen toont gemeten belasting, geen fysiologische efficiëntie.</p>
</details></section>"""


FITNESS_LABELS = {
    "vo2_max": "Garmin VO₂max-schatting",
    "threshold_hr": "Drempelhartslag",
    "threshold_pace": "Drempeltempo",
    "threshold_power": "Drempelvermogen",
    "threshold_power_per_kg": "Relatief drempelvermogen",
    "ftp": "Vastgelegde FTP",
    "fitness_age": "Fitnessleeftijd",
}
FITNESS_RATINGS = {
    "poor": "Zwak",
    "fair": "Redelijk",
    "good": "Goed",
    "excellent": "Uitstekend",
    "superior": "Superieur",
}


def fitness_date(day: str) -> str:
    return f'<time datetime="{text(day)}">{display_date(date.fromisoformat(day))}</time>'


def vo2_profile_dialog(
    csrf: str, profile: tuple[date | None, str], today: str, *, missing: bool
) -> str:
    birth, sex = profile
    fields = select_options((("", "Kies geslacht"), ("male", "Man"), ("female", "Vrouw")), sex)
    action = "Geboortedatum en geslacht invullen" if missing else "VO₂max-profiel aanpassen"
    return f"""<button type="button" class="vo2-profile-link" data-vo2-profile-open
aria-haspopup="dialog" aria-controls="vo2-profile">{action}</button>
<dialog id="vo2-profile" class="vo2-profile-dialog" aria-labelledby="vo2-profile-title">
<h2 id="vo2-profile-title">VO₂max-profiel</h2>
<p class="muted">Garmin gebruikt je leeftijd op de meetdatum en je geslacht voor de VO₂max-zones.</p>
<form action="/fitness/profile" method="post">
<input type="hidden" name="csrf" value="{text(csrf)}">
<input type="hidden" name="return_to" value="{text(request_path.get())}">
<label>Geboortedatum <input type="date" name="birth_date" value="{birth.isoformat() if birth else ""}"
min="1900-01-01" max="{text(today)}" required></label>
<label>Geslacht <select name="sex" required>{fields}</select></label>
<div class="form-actions"><button type="submit">Profiel opslaan</button>
<button type="button" class="secondary" data-vo2-profile-close>Afbreken</button></div>
</form></dialog>"""


def current_fitness_panel(
    report: dict[str, Any],
    sport: str,
    zone: ZoneInfo,
    *,
    csrf: str,
    profile: tuple[date | None, str],
    dashboard: bool = False,
) -> str:
    current, references = report.get("current", {}), report.get("references", {})
    sources = {
        "garmin_connect": "Garmin Connect-schatting",
        "garmin_activity": "Uit Garmin-activiteit",
        "garmin_hr_zones": "Volgens Garmin-zoneprofiel",
    }
    performance = {
        key: current[key]
        for key in ("threshold_pace", "threshold_hr", "threshold_power", "ftp")
        if key in current
    }
    zone_threshold = references.get("threshold_hr")
    if zone_threshold and "threshold_hr" not in performance:
        performance["threshold_hr"] = zone_threshold
    relative = current.get("threshold_power_per_kg")
    if relative and not threshold_value("threshold_power_per_kg", relative.get("value")):
        relative = None
    power = performance.get("threshold_power")
    # An independent W/kg estimate only belongs to the absolute power of the same day.
    relative_matches = bool(relative and power and relative.get("date") == power.get("date"))
    power_ratio = (power or {}).get("relative_power")
    if not power_ratio or not threshold_value("threshold_power_per_kg", power_ratio.get("value")):
        power_ratio = relative if relative_matches else None
    common_sources = {item.get("input_source", item["source"]) for item in performance.values()}
    common_source = next(iter(common_sources)) if len(common_sources) == 1 else None
    measurements = []
    for key, item in performance.items():
        label = {
            "threshold_pace": "Tempo",
            "threshold_hr": "Hartslag" if sport == "running" else FITNESS_LABELS["threshold_hr"],
            "threshold_power": "Vermogen",
            "ftp": "Vastgelegde FTP",
        }[key]
        if key == "threshold_pace":
            url = f"/performance?period=rolling90&date={item['date']}#threshold-pace-history"
            value = f'<a href="{text(url)}">{reading_html(per_km(item["value"]))}</a>'
        else:
            value = reading_html(measure(item["value"], item["unit"]))
        details = []
        source = item.get("input_source", item["source"])
        if source != common_source:
            details.append(f"<span>{sources[source]}</span>")
        if item.get("date"):
            details.append(fitness_date(item["date"]))
        elif checked := item.get("checked_at"):
            details.append(f"<span>Gecontroleerd op</span> {text(clock_time(checked, zone))}")
        ratio_value = ""
        ratio = power_ratio if key == "threshold_power" else None
        if ratio:
            ratio_value = (
                f'<span class="fitness-relative">{measure(ratio["value"], "W/kg", 2)}</span>'
            )
            ratio_date = ratio.get("date")
            ratio_note = []
            if ratio["source"] != source:
                ratio_source = sources.get(ratio["source"], "Berekend met opgeslagen weging")
                ratio_note.append(f"<span>{ratio_source}</span>")
            if ratio_date and ratio_date != item.get("date"):
                ratio_note.append(f"<span>W/kg gemeten op</span> {fitness_date(ratio_date)}")
            if weight_date := ratio.get("weight_date"):
                ratio_note.append(f"<span>Weging</span> {fitness_date(weight_date)}")
        note = f'<span class="fitness-detail">{" · ".join(details)}</span>' if details else ""
        if ratio and ratio_note:
            note += f'<span class="fitness-detail">{" · ".join(ratio_note)}</span>'
        measurements.append(f"<div><dt>{label}</dt><dd>{value}{ratio_value}{note}</dd></div>")
    athlete_references: list[str] = []
    same_ratio = (
        relative_matches
        and power_ratio
        and all(
            relative.get(key) == power_ratio.get(key) for key in ("value", "source", "weight_date")
        )
    )
    if relative and not same_ratio:
        note = fitness_date(relative["date"])
        if weighed := relative.get("weight_date"):
            note += f" · <span>Weging</span> {fitness_date(weighed)}"
        destination = athlete_references if power_ratio else measurements
        destination.append(
            f"<div><dt>Relatief drempelvermogen</dt><dd>{measure(relative['value'], 'W/kg', 2)}"
            f'<span class="fitness-detail"><span>{sources[relative["source"]]}</span> · {note}</span></dd></div>'
        )
    performance_view = ""
    if measurements:
        label = "Lactaatdrempel" if sport == "running" else "Prestatiereferenties"
        provenance = (
            f'<p class="muted fitness-source">{sources[common_source]}</p>' if common_source else ""
        )
        # Four values fit two balanced rows instead of a row of three and a lone tile.
        count = 2 if len(measurements) == 4 else min(3, len(measurements))
        performance_view = (
            f'<div class="fitness-performance"><h3>{label}</h3>{provenance}'
            f'<dl class="fitness-kpis fitness-cols-{count}">{"".join(measurements)}</dl></div>'
        )

    for key, label in (
        ("threshold_hr", "Lactaatdrempel volgens Garmin-zoneprofiel"),
        ("max_hr", "Maximale hartslag volgens Garmin-zoneprofiel"),
        ("threshold_override", "Zelf ingestelde lactaatdrempel"),
    ):
        item = references.get(key)
        if not item or (
            key == "threshold_hr"
            and ("threshold_hr" not in current or current["threshold_hr"]["value"] == item["value"])
        ):
            continue
        checked = item.get("checked_at")
        dated = (
            f"<span>Gecontroleerd op</span> {text(clock_time(checked, zone))}"
            if checked
            else f"<span>Geldig vanaf</span> {fitness_date(item['effective_date'])}"
        )
        athlete_references.append(
            f"<div><dt>{label}</dt><dd>{measure(item['value'], item['unit'])}"
            f'<span class="fitness-detail">{dated}</span></dd></div>'
        )
    if age := current.get("fitness_age"):
        athlete_references.append(
            f"<div><dt>Fitnessleeftijd</dt><dd>{measure(age['value'], 'jaar', 1)}"
            f'<span class="fitness-detail"><span>Garmin-schatting</span> · {fitness_date(age["date"])}</span></dd></div>'
        )

    vo2_view = edit_profile = ""
    if vo2 := current.get("vo2_max"):
        arc = category = hint = action = ""
        if rating := vo2.get("rating"):
            category = (
                f'<strong class="fitness-category">{FITNESS_RATINGS[rating["category"]]}</strong>'
            )
            arc = vo2_gauge(vo2["value"], rating["thresholds"])
        elif vo2.get("rating_unavailable") == "age_outside_published_reference":
            hint = '<p class="muted chart-note">Garmin geeft VO₂max-zones voor leeftijden van 20 tot en met 79 jaar.</p>'
        if sport in {"running", "cycling"}:
            missing = vo2.get("rating_unavailable") == "athlete_profile_incomplete"
            edit_profile = vo2_profile_dialog(csrf, profile, report["as_of_date"], missing=missing)
            if missing:
                hint = '<p class="muted chart-note">Voor de VO₂max-zones zijn je geboortedatum en geslacht nodig.</p>'
                action, edit_profile = edit_profile, ""
        number = format_number(vo2["value"], 1)
        value = f'<p class="fitness-vo2-value">{number} <small>{text(vo2["unit"])}</small></p>'
        face = f'<div class="fitness-dial">{arc}{value}</div>' if arc else value
        vo2_view = (
            '<div class="fitness-vo2"><h3>Garmin VO₂max-schatting</h3>'
            f'{face}<div class="fitness-caption">{category}{fitness_date(vo2["date"])}</div>{hint}{action}'
        )
        if dashboard:
            end = date.fromisoformat(report["as_of_date"])
            points = {
                point["date"]: point["value"]
                for point in report.get("history", {}).get("vo2_max", [])
            }
            vo2_view += mini_trend(
                [points.get(day.isoformat()) for day in calendar_days(previous_date(end, 41), end)]
            )
            vo2_view += observed_change(points, vo2["date"], vo2["value"], 1)
        vo2_view += "</div>"

    threshold = report.get("garmin_threshold", {})
    synced = max(
        (
            threshold[key]
            for key in ("history_fetched_at", "latest_fetched_at")
            if threshold.get(key)
        ),
        default=None,
    )
    freshness = warning = ""
    if synced:
        freshness = (
            '<p class="muted chart-note"><span>Garmin-drempels laatst gesynchroniseerd op</span> '
            f"{text(clock_time(synced, zone))}</p>"
        )
    if threshold.get("history_error"):
        warning = "De laatste synchronisatie van de Garmin-drempelhistorie is mislukt."
    elif synced and datetime.fromisoformat(synced).astimezone(zone).date() < date.fromisoformat(
        report["as_of_date"]
    ) - timedelta(days=2):
        warning = "De Garmin-drempels zijn al meer dan twee dagen niet bijgewerkt."
    details_view = ""
    if athlete_references or freshness or edit_profile:
        metrics = (
            f'<dl class="metrics">{"".join(athlete_references)}</dl>' if athlete_references else ""
        )
        details_view = (
            '<details class="fitness-secondary"><summary>Profiel en gegevensbron</summary>'
            f"{metrics}{freshness}{edit_profile}</details>"
        )
    if not (vo2_view or performance_view or details_view or warning):
        return ""
    warning_view = f'<p class="fitness-warning" role="status">{warning}</p>' if warning else ""
    link = f'<a href="/performance?sport={sport}">Naar prestaties</a>' if dashboard else ""
    return f"""<section class="panel fitness-current" id="current-fitness">
<div class="heading"><div><h2>Actuele conditie</h2><p class="muted">{PERFORMANCE_SPORTS[sport]}</p></div>{link}</div>
<div class="fitness-grid">{vo2_view}{performance_view}</div>{warning_view}{details_view}</section>"""


def fitness_history_panel(
    report: dict[str, Any], dates: list[date], resolution: str = "day"
) -> str:
    """Charts for enough observations; one or two dated readings stay compact values.

    Longer periods chart the last genuine Garmin observation per bucket and list dated changes.
    """
    charts = []
    readings = []
    paired = False
    history = report.get("history", {})
    garmin = report.get("garmin_threshold", {}).get("history", {})
    for key, label in FITNESS_LABELS.items():
        if key == "fitness_age":
            continue
        observations = garmin.get(key) or history.get(key, [])
        if not observations:
            continue
        points = {point["date"]: point["value"] for point in observations}
        unit = "min/km" if key == "threshold_pace" else observations[0]["unit"]
        values = [points.get(day.isoformat()) for day in dates]
        observed = [(day, points[day.isoformat()]) for day in dates if day.isoformat() in points]
        if not observed:
            continue
        digits = 2 if unit == "W/kg" else 1 if key == "vo2_max" else 0

        def reading(value: float, unit: str = unit, digits: int = digits) -> str:
            return per_km(value) if unit == "min/km" else measure(value, unit, digits)

        latest_day, latest_value = observed[-1]
        identifier = ' id="threshold-pace-history"' if key == "threshold_pace" else ""
        if len(observed) < 3:
            notes = [fitness_date(latest_day.isoformat())]
            if len(observed) == 2:
                paired = True
                first_day, first_value = observed[0]
                change = (
                    signed(latest_value - first_value, "s/km", 0)
                    if unit == "min/km"
                    else signed(latest_value - first_value, unit, digits)
                )
                notes = [
                    f"<span>{reading(first_value)}</span> <span>op</span> "
                    + fitness_date(first_day.isoformat()),
                    f"<span>Verschil</span> <span>{change}</span>",
                    *notes,
                ]
            readings.append(
                f"<div{identifier}><dt>{text(label)}</dt><dd>{reading(latest_value)}</dd>"
                f"<small>{' · '.join(notes)}</small></div>"
            )
            continue
        # The current fitness panel already shows a latest reading that is also the current one.
        current = report.get("current", {}).get(key) or {}
        context = (
            ""
            if current.get("date") == latest_day.isoformat()
            else f'<p class="muted chart-reading"><span>Laatste in deze periode</span> · <strong>{reading(latest_value)}</strong> · {display_date(latest_day)}</p>'
        )
        buckets, latest, counts = resample(dates, values, resolution, "last")
        chart = chart_series(
            label,
            unit,
            buckets,
            latest,
            reading=context,
            resolution=resolution,
            counts=counts,
        )
        changes = ""
        if resolution != "day" and key != "vo2_max":
            # Thresholds keep their exact dates when the chart shows one value per bucket.
            dated = [
                (day, value)
                for index, (day, value) in enumerate(observed)
                if index == 0 or value != observed[index - 1][1]
            ]
            rows = [(display_date(day), reading(value)) for day, value in reversed(dated)]
            more = (
                f'<p class="muted chart-note">De nieuwste 50 van {len(rows)} wijzigingen.</p>'
                if len(rows) > 50
                else ""
            )
            changes = f"<details><summary>Gedateerde wijzigingen</summary>{table(('Datum', 'Waarde'), rows[:50])}{more}</details>"
        charts.append(f"<div{identifier}>{chart}{changes}</div>")
    if not charts and not readings:
        return ""
    sparse = (
        f'<dl class="kpi-strip fitness-readings">{"".join(readings)}</dl>'
        '<p class="muted chart-note">Te weinig metingen in deze periode voor een grafiek.'
        + (" Twee metingen tonen alleen het waargenomen verschil, geen trend." if paired else "")
        + "</p>"
        if readings
        else ""
    )
    graphs = (
        f'<div class="health-charts performance-charts">{"".join(charts)}</div>' if charts else ""
    )
    return f"""<section class="panel" id="fitness-history"><h2>Conditieontwikkeling in gekozen periode</h2>
{graphs}{sparse}</section>"""


ENVIRONMENT_LABELS = {
    "running": (("outdoor", "Buiten"), ("indoor", "Binnen"), ("trail", "Trail")),
    "cycling": (
        ("outdoor", "Buiten"),
        ("mountain", "Mountainbike en veld"),
        ("indoor", "Binnen"),
    ),
    "rowing": (("indoor", "Roeimachine"), ("outdoor", "Op het water")),
}
SPORT_CHARTS = {
    "cycling": (
        ("power_at_heart_rate", "Vermogen bij vergelijkbare hartslag", "W", "hoger is beter", 0),
        (
            "heart_rate_at_power",
            "Hartslag bij vergelijkbaar vermogen",
            "bpm",
            "lager is efficiënter",
            0,
        ),
        ("decoupling", "Aerobe ontkoppeling", "%", "lager is beter vol te houden", 1),
    ),
    "rowing": (
        ("power_at_heart_rate", "Vermogen bij vergelijkbare hartslag", "W", "hoger is beter", 0),
        (
            "heart_rate_at_power",
            "Hartslag bij vergelijkbaar vermogen",
            "bpm",
            "lager is efficiënter",
            0,
        ),
        (
            "pace_at_heart_rate",
            "Tempo bij vergelijkbare hartslag",
            "min/500 m",
            "lager is sneller",
            0,
        ),
        (
            "heart_rate_at_pace",
            "Hartslag bij vergelijkbaar tempo",
            "bpm",
            "lager is efficiënter",
            0,
        ),
        (
            "pace_at_stroke_rate",
            "Tempo bij vergelijkbare slagfrequentie",
            "min/500 m",
            "lager is sneller",
            0,
        ),
        ("decoupling", "Aerobe ontkoppeling", "%", "lager is beter vol te houden", 1),
    ),
}
RECORD_SOURCES = {
    "garmin_record": "Garmin-record",
    "race_result": "Wedstrijd",
    "best_effort": "Berekend uit activiteit",
    "garmin_summary": "Garmin-activiteit",
}


def sport_value(metric: str, value: float) -> str:
    if metric.startswith("pace"):
        return f"{duration(value)} /500 m"
    if metric == "decoupling":
        return measure(value, "%", 1)
    return measure(value, "bpm" if metric.startswith("heart_rate") else "W")


def sport_section(
    report: dict[str, Any],
    dates: list[date],
    sport: str,
    extra: str = "",
    resolution: str = "day",
) -> str:
    """Cycling or rowing development with the same charts and trend rules as running."""
    trends, counts, basis = report["trends"], report["counts"], report["comparison_basis"]
    charts = "".join(
        observation_chart(
            report["series"][metric],
            trends[metric],
            dates,
            title,
            unit,
            note,
            digits,
            "activiteiten",
            resolution,
        )
        for metric, title, unit, note, digits in SPORT_CHARTS[sport]
        if metric in report["series"]
    )
    lines = "".join(
        f"<li>{text(title)}: {sport_value(metric, trends[metric]['earlier']['median'])} → "
        f"{sport_value(metric, trends[metric]['recent']['median'])}</li>"
        for metric, title, *_ in SPORT_CHARTS[sport]
        if metric in trends
        and metric != "decoupling"
        and trends[metric]["status"] != "insufficient"
    )
    compared = [
        f"{basis['heart_rate_bpm']} bpm" if basis.get("heart_rate_bpm") else "",
        f"{basis['power_w']} W" if basis.get("power_w") else "",
        f"{duration(basis['pace_s_per_500_m'])} /500 m" if basis.get("pace_s_per_500_m") else "",
        f"{basis['stroke_rate_spm']} spm" if basis.get("stroke_rate_spm") else "",
    ]
    exclusions = "".join(
        f"<li>{AEROBIC_EXCLUSIONS[reason]}: {count}</li>"
        for reason, count in sorted(report["exclusions"].items(), key=lambda item: -item[1])
    )
    metric_counts = "".join(
        f"<li>{text(title)}: {counts[metric]}</li>"
        for metric, title, *_ in SPORT_CHARTS[sport]
        if metric in counts
    )
    source = (
        "<p>De roeimachine of app die de meting vastlegde is niet bekend. Afstand, tempo en vermogen kunnen per machine verschillen; vergelijk daarom bij voorkeur sessies op dezelfde machine.</p>"
        if sport == "rowing"
        else "<p>Snelheid buiten wordt niet vergeleken, omdat terrein, wind en verkeer die sterk bepalen. Elektrisch ondersteunde ritten tellen niet mee.</p>"
    )
    return f"""<section class="panel"><h2>Prestatieontwikkeling</h2>
<p class="insight">Trend: {AEROBIC_STATUS[report["assessment"]]}</p>
<p>{counts["eligible_efficiency_activities"]} vergelijkbare activiteiten{" · vergeleken bij " + " · ".join(part for part in compared if part) if any(compared) else ""}</p>
{f'<ul class="aerobic-changes">{lines}</ul>' if lines else ""}
<div class="health-charts performance-charts">{charts}{extra}</div>{'<p class="muted">Nog geen vergelijkbare activiteiten in deze periode.</p>' if not charts and not extra else ""}
<details><summary>Hoe de vergelijking werkt</summary>
<p>Activiteiten beoordeeld: {counts["activities_evaluated"]} · geschikt: {counts["eligible_efficiency_activities"]}</p>
<ul>{metric_counts}</ul>{f"<p>Niet meegeteld:</p><ul>{exclusions}</ul>" if exclusions else ""}
<p>Per activiteit telt het eerste constante deel van 15 tot 30 minuten na de eerste 6 minuten, met hetzelfde trendcriterium als bij hardlopen. Vermogen en hartslag worden vergeleken met de mediane waarden van de periode (±7 bpm of ±10% vermogen). Ontkoppeling gebruikt alleen ononderbroken, constante delen van minstens 40 minuten.</p>{source}
</details></section>"""


def record_value(key: str, value: float) -> str:
    if key.startswith("distance_in") or key == "longest_distance":
        return distance(value)
    if key.startswith("distance_") or key == "longest_duration":
        return duration(value)
    if key == "elevation_gain":
        return measure(value, "m")
    return measure(value, "W")


def record_cell(key: str, item: dict[str, Any] | None) -> str:
    if not item:
        return "—"
    value = record_value(key, item["value"])
    if item.get("activity_id") and item.get("linked", True) and item.get("date"):
        path = f"/{'runs' if item['running'] else 'activities'}/{item['activity_id']}"
        return f'<a href="{path}">{value}</a> <span class="muted">· {display_date(date.fromisoformat(item["date"]))}</span>'
    return value


def records_section(records: dict[str, Any]) -> str:
    """Compact all-time and selected-period records with their source."""
    rows = []
    for entry in records["records"]:
        best = entry["all_time"]
        source = RECORD_SOURCES[best["source"]]
        calculated = entry.get("calculated")
        if calculated and (
            calculated["value"] < best["value"]
            if entry["lower_is_better"]
            else calculated["value"] > best["value"]
        ):
            source += f" · berekend {record_value(entry['key'], calculated['value'])}"
        rows.append(
            (
                text(entry["label"]),
                record_cell(entry["key"], best),
                record_cell(entry["key"], entry.get("period")),
                text(source),
            )
        )
    since = records.get("history_since")
    pending = records.get("pending_calculations")
    notes = []
    if since:
        notes.append(
            f"Gebaseerd op de geïmporteerde historie vanaf {display_date(date.fromisoformat(since))}."
        )
    if pending:
        notes.append(f"Records voor {pending} activiteiten worden nog berekend.")
    body = (
        table(("Record", "Beste ooit", "In gekozen periode", "Bron"), rows)
        if rows
        else '<p class="muted">Nog geen records voor deze sport en omgeving.</p>'
    )
    if records["method"] == "activity_summaries":
        return f'<section class="panel"><h2>Persoonlijke records</h2>{body}</section>'
    return f"""<section class="panel"><h2>Persoonlijke records</h2>{body}
<p class="muted chart-note">{" ".join(f"<span>{text(note)}</span>" for note in notes)}</p>
<details><summary>Hoe records worden bepaald</summary>
<p>Garmin-records komen uit Garmin Connect en gaan altijd voor. Overige records worden berekend uit de opgeslagen minuutgegevens van aaneengesloten delen zonder pauze van minstens 5 minuten; kortere afstanden zoals 1 km zijn daarmee niet betrouwbaar te bepalen. Een wedstrijd telt als wedstrijdresultaat wanneer de gemeten afstand binnen 1,5% van de standaardafstand ligt. Langste afstand, duur, hoogtemeters en FTP komen uit de Garmin-samenvatting van de activiteit. Records zijn historische referenties, geen maat voor je huidige vorm.</p>
</details></section>"""


def performance_view(
    config: Config,
    period: str | int,
    selected: date,
    surface: str,
    sport: str = "running",
    *,
    csrf: str,
    first: date | None = None,
    coverage: date | None = None,
    available: list[str],
) -> str:
    zone = ZoneInfo(config.timezone)
    now = utcnow().astimezone(zone)
    today = now.date()
    start, stop = period_bounds(period, selected, first)
    end = min(today, stop - timedelta(days=1))
    resolution = chart_resolution(start, end)
    period_end = datetime.combine(stop, time.min, zone)
    cutoff = min(now, period_end)
    local_start = datetime.combine(start, time.min, zone)
    rows: list[sqlite3.Row] = []
    aerobic_rows: list[sqlite3.Row] = []
    record_rows: list[sqlite3.Row] = []
    specialized = sport in ENVIRONMENTS
    present = set(available) | {sport}
    garmin: dict[str, Any] = {}
    fitness_report: dict[str, Any] = {}
    profile: tuple[date | None, str] = (None, "")
    if (config.data / "analyzer.sqlite3").is_file():
        with open_store(config.data) as store:
            if sport == "running":
                rows = store.activities_between(
                    local_start.timestamp(), cutoff.timestamp(), running_only=True
                )
            record_rows = store.record_rows(sport)
            if specialized:
                aerobic_rows = period_rows(store, zone, start, end, sport, only_sport=True)
                garmin = garmin_records(store)
                fitness_report = fitness_indicators(config, store, sport, today, start, end)
                profile = vo2_profile(config, store)
    present.update(fitness_report.get("sports_with_vo2_max", []))
    ordered = ordered_sports(present)
    sports = select_options(((key, sport_label(key)) for key in ordered), sport)
    fields = {"sport": f'<label>Sport <select name="sport">{sports}</select></label>'}
    if specialized:
        surface = surface or default_environment(sport, aerobic_rows or record_rows)
        surfaces = select_options(ENVIRONMENT_LABELS[sport], surface)
        fields["surface"] = f'<label>Omgeving <select name="surface">{surfaces}</select></label>'
    else:
        surface = ""
    controls = period_picker(
        "/performance",
        period,
        selected,
        today,
        (start, stop),
        filters={
            "sport": ""
            if sport == "running" and (not available or "running" in available)
            else sport,
            "surface": surface,
        },
        fields=fields,
        choices=HISTORY_PERIODS,
        coverage=coverage,
    )
    records = personal_records(record_rows, zone, sport, surface or "all", start, end, garmin)
    if not specialized:
        rows = [
            row
            for row in record_rows
            if local_start.timestamp() <= row["started"] < cutoff.timestamp()
        ]
        volume = sport_volume(rows, (end - start).days + 1, partial=stop > today)
        trends = (
            sport_charts(rows, cutoff - timedelta(microseconds=1), start, resolution, sport=sport)
            if rows
            else ""
        )
        return layout(
            "Prestaties",
            f"""<div class="heading page-intro"><div><h1>Prestaties</h1><p class="muted period-title"><span>{text(sport_label(sport))}</span> · <span>{text(period_title(period, start, stop))}</span></p></div></div>{controls}
<section class="panel"><h2>Volume en regelmaat</h2>{volume}{trends}</section>{records_section(records)}""",
        )
    dates = list(calendar_days(start, end))
    report = performance(aerobic_rows, zone, sport, surface)
    fitness = current_fitness_panel(fitness_report, sport, zone, csrf=csrf, profile=profile)
    fitness += fitness_history_panel(fitness_report, dates, resolution)
    if sport != "running":
        extra = ""
        if sport == "cycling":
            best: dict[date, float] = {}
            for row in record_rows:
                day = datetime.fromtimestamp(row["started"], zone).date()
                if (
                    start <= day <= end
                    and record_sport(row) == "cycling"
                    and environment("cycling", row["kind"]) == surface
                    and row["efforts_version"] == EFFORTS_VERSION
                    and (watts := json.loads(row["efforts"]).get("power_w", {}).get("1200"))
                ):
                    best[day] = max(watts, best.get(day, 0))
            if best:
                buckets, watts, counts = resample(
                    dates,
                    [round(best[day]) if day in best else None for day in dates],
                    resolution,
                    "max",
                )
                chart = chart_series(
                    "Beste 20 minuten vermogen per rit"
                    if resolution == "day"
                    else f"Beste 20 minuten vermogen {RESOLUTION_LABELS[resolution]}",
                    "W",
                    buckets,
                    watts,
                    scatter=True,
                    resolution=resolution,
                    counts=counts,
                )
                extra += (
                    f'<div>{chart}<p class="muted chart-note"><span>{len(best)} ritten</span> · '
                    "<span>alleen aaneengesloten vermogensmetingen</span> · "
                    "<span>hangt af van de inspanning van de rit</span></p></div>"
                )
        return layout(
            "Prestaties",
            f"""<div class="heading page-intro"><div><h1>Prestaties</h1><p class="muted period-title"><span>{text(PERFORMANCE_SPORTS[sport])}</span> · <span>{text(period_title(period, start, stop))}</span></p></div></div>{controls}
{fitness}{sport_section(report, dates, sport, extra, resolution)}{records_section(records)}""",
        )
    runs = [row for row in rows if row["is_run"] and running_surface(row["kind"]) == surface]
    efficiency_view = aerobic_section(report, dates, resolution) + records_section(records)
    distances: dict[date, float] = {}
    race_rows = []
    for row in reversed(runs):
        when = datetime.fromtimestamp(row["started"], zone)
        metrics = json.loads(row["metrics"] or "{}")
        if (value := metrics.get("distance_m")) is not None:
            distances[when.date()] = max(value / 1000, distances.get(when.date(), 0))
        if recorded_race(row["kind"], bool(row["race"])):
            race_rows.append(
                (
                    activity_link(row, display_date(when.date())),
                    distance(metrics.get("distance_m")),
                    duration(metrics.get("timer_s")),
                )
            )
    buckets, longest, counts = resample(
        dates, [distances.get(day) for day in dates], resolution, "max"
    )
    distance_chart = chart_series(
        f"Langste loop {RESOLUTION_LABELS[resolution]}",
        "km",
        buckets,
        longest,
        resolution=resolution,
        counts=counts,
    )
    trends = weekly_charts(
        runs,
        min(now, period_end - timedelta(microseconds=1)),
        start,
        ongoing=stop > today,
        resolution=resolution,
    )
    races = '<p class="muted">Geen expliciet gemarkeerde wedstrijden in deze selectie.</p>'
    if race_rows:
        races = table(("Datum", "Afstand", "Tijd"), race_rows[-15:])
        if len(race_rows) > 15:
            races += (
                f'<p class="muted chart-note">De nieuwste 15 van {len(race_rows)} wedstrijden.</p>'
            )
    return layout(
        "Prestaties",
        f"""<div class="heading page-intro"><div><h1>Prestaties</h1><p class="muted period-title">{text(period_title(period, start, stop))}</p></div></div>{controls}
{fitness}{efficiency_view}
<section class="panel"><h2>Afstand en wedstrijden</h2><div class="health-charts performance-charts">{distance_chart}</div>
<details><summary>Wedstrijden</summary>{races}</details></section>
<details class="panel"><summary>Loopvolume en regelmaat</summary>{trends}</details>""",
    )


def zone_summary(
    activities: list[sqlite3.Row],
    pending: int,
    csrf: str,
    period: str,
    start: date,
    backoff: str,
    initialized: bool,
    profile: AthleteProfile,
    partial: bool,
    selected_day: date,
    *,
    running: bool = True,
    refreshable: bool = True,
) -> str:
    groups: dict[tuple[str, tuple[int, ...]], list[float]] = {}
    total = [0.0] * len(ZONE_LABELS)
    covered = 0
    runs = [row for row in activities if row["is_run"]]
    refresh_needed = False
    for row in activities:
        result = activity_zones(row)
        if row["is_run"]:
            refresh_needed |= not has_friel_time(saved_friel(row))
        if result is None:
            refresh_needed = True
            continue
        covered += 1
        key = (result["sport"], tuple(result["floors"]))
        group = groups.setdefault(key, [0.0] * len(ZONE_LABELS))
        for index, seconds in enumerate(result["seconds"]):
            group[index] += seconds
            total[index] += seconds
    action = ""
    if initialized and not pending and refresh_needed and refreshable:
        action = f'''<form method="post" action="/summary/zones"><input type="hidden" name="csrf" value="{text(csrf)}">
<input type="hidden" name="period" value="{period}"><input type="hidden" name="date" value="{selected_day.isoformat()}"><input type="hidden" name="from" value="{start.isoformat()}">
<button type="submit">Zonetijd ophalen</button></form>'''
    status = f"{covered} van {len(activities)} activiteiten met gemeten zonetijd · {duration(sum(total) if covered else None)} opgenomen."
    if pending:
        status += f" {pending} in de wachtrij."
        if backoff:
            status += f" Garmin-aanvragen worden hervat na {backoff}."
    coached = distribution_for_rows(runs)
    coach = (
        running_distribution(
            coached,
            profile if period != "day" else None,
            partial=partial,
            race=any(recorded_race(row["kind"], bool(row["race"])) for row in runs),
        )
        if running
        else ""
    )
    references = [report for row in runs if (report := saved_friel(row))]
    if references:
        coach += f"<details><summary>Gebruikte drempels en herkomst</summary>{friel_references(references)}</details>"

    rows = (
        [
            (
                label,
                duration(seconds),
                zone_meter(index, label, seconds, sum(total)),
            )
            for index, (label, seconds) in enumerate(zip(ZONE_LABELS, total))
        ]
        if covered
        else []
    )
    breakdown = (
        '<p class="muted">Een Garmin-zoneprofiel en een activiteitsopname met hartslag zijn nodig.</p>'
        if activities
        else ""
    )
    if covered:
        profiles = [
            (
                text(SPORT_LABELS.get(sport, sport)),
                text(" / ".join(map(str, floors))),
                *(duration(seconds) for seconds in times),
            )
            for (sport, floors), times in sorted(groups.items())
        ]
        breakdown = f"""{table(("Zone", "Opgenomen tijd", "Aandeel"), rows)}
<details><summary>Per Garmin-zoneprofiel</summary>{table(("Profiel", "Zonegrenzen (bpm)", "Onder Z1", "Z1", "Z2", "Z3", "Z4", "Z5"), profiles)}</details>
<p class="muted">De totale zonetijd gebruikt de zonenummers uit het opgeslagen profiel per activiteit.</p>"""
    return f'<section class="panel" id="zone-time"><h2>Tijd per hartslagzone</h2>{coach}<details{" open" if covered and not running else ""}><summary>Garmin-zones en historische verwerking</summary>{action}<p class="muted" role="status">{text(status)}</p>{breakdown}</details></section>'


def summary_health(
    cache: Cache,
    period: str,
    start: date,
    end: date,
    csrf: str,
    initialized: bool,
    pending: bool,
    backoff: str,
    sync_result: dict[str, Any] | None,
) -> str:
    daily: dict[date, dict[str, Any]] = {}
    for (day, _), (_, saved) in sorted(cache.items()):
        if saved:
            daily.setdefault(day, {}).update(saved["values"])
    definitions = metric_definitions(HEALTH_PAGE_DATASETS)
    featured = (
        "hrv_nightly_average",
        "resting_heart_rate",
        "resting_or_min_heart_rate",
        "sleep_duration",
        "sleep_score",
        "body_battery_latest",
        "stress_average",
        "steps",
        "respiration_average",
        "spo2_average",
        *WEIGH_IN_METRICS,
        "vo2_max_generic",
    )
    items = []
    details = []
    for key in (*featured, *(key for key in definitions if key not in featured)):
        measured = [(day, values[key]) for day, values in daily.items() if key in values]
        if not measured:
            continue
        unit = definitions[key]["unit"]
        label = HEALTH_LABELS[key]
        if key == "body_battery_latest":
            label = (
                "Body Battery (laatste waarde per dag)"
                if period != "day"
                else "Laatste Body Battery"
            )
        last = measured[-1][0]
        value, basis = period_health_value(key, unit, measured, daily=period == "day")
        formatted = health_value(value, unit)
        details.append(
            (text(label), text(basis), formatted, str(len(measured)), display_date(last))
        )
        step_note = ""
        if key == "steps" and period != "day":
            steps = [value for _, value in measured]
            details.append(
                (
                    text(label),
                    "Gemiddeld per meetdag",
                    health_value(mean(steps), unit),
                    str(len(measured)),
                    display_date(last),
                )
            )
            step_note = steps_average_note(steps)
        if key not in featured:
            continue
        label = f"{label} ({basis.lower()})" if basis != "Gemeten" else label
        note = f"{len(measured)} dagen met metingen" if period != "day" else ""
        if basis == "Laatste":
            note = f"{display_date(last)} · {note}"
        note_html = f'<span class="muted summary-note">{text(note)}</span>' if note else ""
        items.append(f"<div><dt>{text(label)}</dt><dd>{formatted}{note_html}{step_note}</dd></div>")
    content = f'<dl class="metrics">{"".join(items)}</dl>' if items else ""
    if details:
        content += f'<details class="summary-details"><summary>Alle gezondheidsmetingen</summary>{table(("Meting", "Berekening", "Waarde", "Meetdagen", "Laatste meetdag"), details)}</details>'
    else:
        content = '<p class="muted">Voor deze periode zijn geen gezondheidsmetingen opgeslagen.</p>'
    action = ""
    missing = any(
        (day, dataset) not in cache
        for day in calendar_days(start, end)
        for dataset in HISTORY_DATASETS
    ) or (period == "day" and any((end, dataset) not in cache for dataset in DATASETS))
    if (
        initialized
        and (missing or pending)
        and (end - start).days < max(HEALTH_WINDOWS)
        and period in CALENDAR_PERIODS
    ):
        action = f'''<form method="post" action="/summary/health"><input type="hidden" name="csrf" value="{text(csrf)}">
<input type="hidden" name="period" value="{period}"><input type="hidden" name="date" value="{start.isoformat()}">
<button type="submit"{" disabled" if pending else ""}>Gezondheidsgegevens aanvullen</button></form>'''
    status = "Gezondheidssynchronisatie staat in de wachtrij." if pending else ""
    if pending and backoff:
        status += f" Garmin-aanvragen worden hervat na {backoff}."
    if (
        sync_result
        and sync_result["date"] == end.isoformat()
        and sync_result["days"] == (end - start).days + 1
        and sync_result["warnings"]
    ):
        status += " Garmin-synchronisatie gaf " + ", ".join(sync_result["warnings"]) + "."
    status_view = f'<p class="muted" role="status">{text(status.strip())}</p>' if status else ""
    return f"""<section class="panel" id="period-health"><div class="heading"><h2>Gezondheid en herstel</h2>
<div class="summary-actions"><a href="{text(health_url(end, period, start=start))}">Gezondheidsdetails</a>{action}</div></div>{status_view}{content}</section>"""


def planned_workouts(report: dict[str, Any]) -> str:
    status = report["status"]
    notes = []
    if status == "unavailable":
        details = ", ".join(report["warnings"])
        notes.append(
            f"De Garmin-agenda kon niet worden opgehaald{f' ({details})' if details else ''}."
        )
    elif status == "stale":
        notes.append("Het verversen is mislukt. De laatst opgehaalde agenda wordt getoond.")
    if report["fetched_at"] and status in {"available", "stale"}:
        checked = clock_time(report["fetched_at"], ZoneInfo(report["timezone"]))
        notes.append(f"Agenda gecontroleerd op {checked}.")
    rows = []
    for entry in report["entries"]:
        day = date.fromisoformat(entry["date"])
        label = f"{weekday_name(day)} {display_date(day)}"
        rows.append((label, verbatim(entry["title"])))
    if not rows and status in {"available", "stale"}:
        notes.append("Garmin heeft voor deze periode niets gepubliceerd.")
    note = f'<p class="muted">{text(" ".join(notes))}</p>' if notes else ""
    first, last = (
        display_date(date.fromisoformat(report[key])) for key in ("start_date", "end_date")
    )
    dates = f"{first} t/m {last}"
    entries = table(("Datum", "Training of evenement"), rows) if rows else ""
    return f'<section class="panel" id="garmin-calendar"><div class="heading"><h2>Geplande Garmin-trainingen</h2><a href="/planner">Naar agenda</a></div><p class="muted">{text(dates)}</p>{entries}{note}</section>'


def period_detail(
    period: str,
    start: date,
    end: date,
    selected: date,
    today: date,
    activities: list[sqlite3.Row],
    zone: ZoneInfo,
    cache: Cache,
    csrf: str,
    pending: int,
    backoff: str,
    initialized: bool,
    health_pending: bool,
    sync_result: dict[str, Any] | None,
    weeks: str,
    planned: str,
    load_history: list[ActivityScore],
    run_load_history: list[ActivityScore],
    load_view: str,
    profile: AthleteProfile,
    development: str,
    workload: str,
    volume_change: str,
    volume_reference: str,
    *,
    sport: str = "",
    sports: dict[str, tuple[str, ...]] | None = None,
    coverage: date | None = None,
) -> str:
    running_view = sport == "running" or (
        not sport and (not activities or any(row["is_run"] for row in activities))
    )
    groups: dict[str, list[dict[str, Any]]] = {}
    sessions = []
    by_day: dict[date, list[dict[str, Any]]] = {}
    run_days: dict[date, list[dict[str, Any]]] = {}
    running_metrics = []
    kinds: dict[str, int] = {}
    for index, row in enumerate(activities):
        metrics = json.loads(row["metrics"] or "{}")
        groups.setdefault(sport_key(row), []).append(metrics)
        if row["is_run"]:
            running_metrics.append(metrics)
            category = classify(row["kind"], metrics, row_run_analysis(row)).kind
            kinds[category] = kinds.get(category, 0) + 1
        when = datetime.fromtimestamp(row["started"], zone)
        by_day.setdefault(when.date(), []).append(metrics)
        if row["is_run"]:
            run_days.setdefault(when.date(), []).append(metrics)
        if index >= ACTIVITY_TABLE_LIMIT:
            continue
        load = metrics.get("activity_training_load")
        sessions.append(
            (
                activity_link(row, activity_name(row["kind"])),
                text(clock_time(when.isoformat(), zone)),
                distance(metrics.get("distance_m")),
                duration(metrics.get("timer_s")),
                activity_load_reading(
                    load, row["started"], run_load_history if row["is_run"] else load_history
                ),
                *(measure(metrics.get(key), "", 1) for key in EFFECT_LABELS),
            )
        )
    sport_rows = [
        (
            f'<a href="{text(summary_url(period, selected, key, start))}">{text(sport_label(key))}</a>',
            str(len(group)),
            *training_totals(group),
        )
        for key, group in sorted(groups.items(), key=lambda item: sport_label(item[0]))
    ]
    summary = table(("Sport", "Activiteiten", "Afstand", "Tijd", "Trainingsbelasting"), sport_rows)
    details = table(
        *relevant_columns(
            (
                "Activiteit",
                "Start",
                "Afstand",
                "Tijd",
                "Trainingsbelasting",
                *EFFECT_LABELS.values(),
            ),
            sessions,
        )
    )
    if len(activities) > ACTIVITY_TABLE_LIMIT:
        # Long periods list the newest activities; the totals above include all of them.
        details += f'<p class="muted chart-note">De nieuwste {ACTIVITY_TABLE_LIMIT} van {len(activities)} activiteiten.</p>'
    all_metrics = [metrics for group in groups.values() for metrics in group]
    _, total_time, load = training_totals(all_metrics, include_distance=False)
    running_distance, _, _ = training_totals(running_metrics)
    elevation = [
        metrics["elevation_gain_m"] for metrics in all_metrics if "elevation_gain_m" in metrics
    ]
    headline = (
        ("Activiteiten", len(activities)),
        *([("Hardloopafstand", running_distance)] if running_metrics else []),
        ("Trainingstijd", total_time),
        ("Hoogtemeters stijgen", measure(sum(elevation) if elevation else None, "m")),
        ("Trainingsbelasting", load),
    )
    totals = "".join(
        f"<div><dt>{text(label)}</dt><dd>{text(value)}</dd></div>" for label, value in headline
    )
    by_sport = (
        f'<section class="panel"><h2>Alle sporten en trainingstotalen</h2><dl class="metrics">{totals}</dl>{summary}</section>'
        if sessions and not sport
        else ""
    )
    activity_details = (
        f'<section class="panel"><h2>Activiteiten</h2>{details}</section>' if sessions else ""
    )
    effects = ""
    if sessions:
        effect_rows = []
        for key, label in EFFECT_LABELS.items():
            values = [metrics[key] for metrics in all_metrics if key in metrics]
            effect_rows.append(
                (
                    label,
                    measure(mean(values), "/ 5", 1) if values else "—",
                    measure(max(values), "/ 5", 1) if values else "—",
                    f"{len(values)} van {len(activities)}",
                )
            )
        effects = (
            '<section class="panel"><h2>Trainingseffect</h2>'
            + table(("Garmin-score", "Gemiddeld", "Hoogste", "Activiteiten met score"), effect_rows)
            + "</section>"
        )
    by_date = ""
    if period != "day":
        # Long periods total per week, month or year instead of listing every day.
        last_day = min(today, end - timedelta(days=1))
        resolution = chart_resolution(start, last_day)
        buckets: dict[date, list[dict[str, Any]]] = {}
        bucket_runs: dict[date, list[dict[str, Any]]] = {}
        for day in calendar_days(start, last_day):
            buckets.setdefault(bucket_start(day, resolution), []).extend(by_day.get(day, []))
            bucket_runs.setdefault(bucket_start(day, resolution), []).extend(run_days.get(day, []))
        # Only a single sport can supply the distance column.
        show_distance = bool(sport or running_metrics)
        daily = [
            (
                (
                    f'<a href="{text(summary_url(resolution, day, sport))}">'
                    f"{text(bucket_label(day, resolution))}</a>"
                ),
                str(len(metrics)),
                *(
                    [training_totals(metrics if sport else bucket_runs[day])[0]]
                    if show_distance
                    else []
                ),
                *training_totals(metrics, include_distance=False)[1:],
            )
            for day, metrics in buckets.items()
        ]
        heading = (
            "Dagelijkse trainingstotalen"
            if resolution == "day"
            else f"Trainingstotalen {RESOLUTION_LABELS[resolution]}"
        )
        by_date = f'<details class="panel"><summary>{heading}</summary>{table(("Datum" if resolution == "day" else "Periode", "Activiteiten", *(["Afstand" if sport else "Hardloopafstand"] if show_distance else []), "Tijd", "Trainingsbelasting"), daily)}</details>'
    period_label = period_title(period, start, end)
    partial = start <= today < end
    latest = min(today, end - timedelta(days=1))
    selected_days = (latest - start).days + 1
    controls = period_picker(
        "/summary",
        period,
        selected,
        today,
        (start, end),
        filters={"sport": sport},
        fields={
            "sport": sport_filters(sports or {}, sport) if sport or len(sports or {}) > 1 else ""
        },
        actions=f'<a href="{text(comparison_url(period, selected))}">Periodes vergelijken</a>',
        choices=HISTORY_PERIODS,
        coverage=coverage,
    )
    types = (
        '<section class="panel"><h2>Trainingstypen</h2>'
        + kpi_strip(
            (CLASSIFICATIONS[key], str(count), "")
            for key, count in sorted(kinds.items(), key=lambda item: -item[1])
        )
        + "</section>"
        if kinds
        else ""
    )
    advanced = (
        f'<details class="panel"><summary>Gezondheid, trainingseffect en dagelijkse details</summary>{effects}'
        f"{summary_health(cache, period, start, latest, csrf, initialized, health_pending, backoff, sync_result)}{by_date}{weeks}</details>"
    )
    label = sport_label(sport) if sport else ""
    volume = (
        f'<section class="panel"><h2>Hardloopvolume</h2>{volume_change}{volume_summary(activities, profile, selected_days, partial=partial)}{volume_reference}</section>'
        if running_view
        else f'<section class="panel"><h2>Volume {text(label.lower())}</h2>{volume_change}{sport_volume(activities, selected_days, partial=partial)}</section>'
        if sport
        else ""
    )
    return layout(
        "Trainingsoverzicht",
        f'<div class="heading"><div><h1>Training</h1><p class="muted"><span>{text(period_label)}</span>{f" · <span>{text(label)}</span>" if label else ""}{" · <span>Lopende periode</span>" if partial else ""}</p></div><a href="/planner">Naar agenda</a></div>{controls}'
        f"{by_sport}{volume}"
        f"{zone_summary(activities, pending, csrf, period, start, backoff, initialized, profile, partial, selected, running=running_view, refreshable=(end - start).days <= COMPARABLE_DAYS)}"
        f'{load_view}{workload}<section class="panel"><h2>Volume en regelmaat</h2>{development}</section>'
        f"{types}{activity_details}{planned}{advanced}",
    )


def similar_runs(
    payload: dict[str, Any],
    entries: list[sqlite3.Row],
    zone: ZoneInfo,
    classification: Classification,
) -> str:
    target = {
        key: item["value"] for key, item in payload["metrics"].items() if item["value"] is not None
    }
    match_rows = []
    for row in reversed(entries):
        if not row["is_run"] or not row["report_ready"]:
            continue
        metrics = json.loads(row["metrics"] or "{}")
        if row_classification(row).kind != classification.kind or not comparable(
            target, metrics, payload["activity_type"], row["kind"]
        ):
            continue
        when = datetime.fromtimestamp(row["started"], zone)
        match_rows.append(
            (
                activity_link(row, clock_time(when.isoformat(), zone)),
                distance(metrics.get("distance_m")),
                per_km(pace(metrics.get("speed_mps"))),
                measure(metrics.get("heart_rate_bpm"), "bpm"),
                measure(metrics.get("elevation_gain_m"), "m"),
                f'<a href="/health?date={when.date().isoformat()}">Gezondheid</a>',
            )
        )
    current = f'<p class="muted">Deze hardlooptraining {per_km(payload["average_pace_s_per_km"]["value"])} · {measure(target.get("heart_rate_bpm"), "bpm")}</p>'
    content = (
        table(
            (
                "Datum hardlooptraining",
                "Afstand",
                "Tempo",
                "Gem. hartslag",
                "Hoogtemeters stijgen",
                "Herstel",
            ),
            match_rows,
        )
        if match_rows
        else '<p class="muted">Geen vergelijkbare hardlooptrainingen in de afgelopen 42 dagen.</p>'
    )
    return f'<section class="panel" id="similar-runs"><h2>Vergelijkbare hardlooptrainingen</h2>{current}{content}</section>'


def planned_duration(step: dict[str, Any]) -> str:
    value = step["duration"]
    match step["duration_type"]:
        case "TIME":
            return duration(value)
        case "DISTANCE":
            return measure(value, "m")
        case "REPS":
            return health_value(value, "herhalingen")
        case "REPEAT_UNTIL_STEPS_CMPLT" if value is not None and step["target"] is not None:
            return f"Herhaal vanaf stap {int(value) + 1} × {int(step['target'])}"
        case _:
            return "—"


def planned_target(step: dict[str, Any], sport: str) -> str:
    low, high = step["low"], step["high"]
    target = step["target"]
    label = step["target_type"]
    if not label or label == "OPEN" or step["duration_type"] == "REPEAT_UNTIL_STEPS_CMPLT":
        return "—"
    target_label = WORKOUT_TARGETS.get(label, "Overig doel")
    if target:
        return f"{target_label} zone {int(target)}"
    if label == "SPEED" and low is not None and high is not None and 0.1 <= low <= high <= 20:
        if sport == "rowing":
            return f"{duration(500 / high)} – {duration(500 / low)} /500 m"
        if sport == "running":
            return f"{duration(1000 / high)} – {duration(1000 / low)} /km"
        return f"{format_number(low * 3.6, 1)} – {format_number(high * 3.6, 1)} km/h"
    return target_label


def friel_detail(report: dict[str, Any] | None) -> str:
    heading = "<h2>Tijd per hartslagzone</h2>"
    if report is None:
        return ""
    seconds = report["seconds"] if has_friel_time(report) else [None] * len(FRIEL_ZONE_LABELS)
    rows = [
        (label, bounds, duration(time_s))
        for label, bounds, time_s in zip(
            FRIEL_ZONE_LABELS, heart_rate_ranges(report["floors"]), seconds, strict=True
        )
    ]
    primary = activity_zone_bars(
        FRIEL_ZONE_LABELS, heart_rate_ranges(report["floors"]), report["seconds"], friel=True
    )
    coverage = (
        f'<p class="muted">Hartslag gemeten tijdens {duration(sum(report["seconds"]))} van {duration(report["timer_s"])} timertijd.</p>'
        if has_friel_time(report)
        else ""
    )
    return (
        '<section class="activity-zone-section">'
        + heading
        + primary
        + "<details><summary>Drempel en Friel-subzones</summary>"
        + coverage
        + friel_references([report])
        + table(("Zone", "Bereik", "Gemeten tijd"), rows)
        + "</details></section>"
    )


def activity_zone_bars(
    labels: Iterable[str], ranges: list[str], seconds: list[float] | None, *, friel: bool = False
) -> str:
    if not seconds or not (total := sum(seconds)):
        return ""
    rows = []
    for index, (label, bounds, time_s) in enumerate(zip(labels, ranges, seconds, strict=True)):
        zone_class = ("z1", "z2", "z3", "z4", "z5", "z5b", "z5c")[index] if friel else f"z{index}"
        share = 100 * time_s / total
        rows.append(
            f'<li class="{zone_class}"><span>{text(label)} <small>{text(bounds)}</small></span>'
            f'<meter min="0" max="100" value="{share:.4f}" aria-label="{text(label)}"></meter>'
            f"<span><strong>{format_number(share, 1)}%</strong> <small>{duration(time_s)}</small></span></li>"
        )
    return f'<ul class="activity-zone-bars">{"".join(rows)}</ul>'


def activity_zone_section(report: dict[str, Any] | None, *, running: bool) -> str:
    if not report:
        return ""
    if running and has_friel_time(report.get("friel")):
        return friel_detail(report["friel"])
    zones = report.get("zones")
    if zones and zones["seconds"] and sum(zones["seconds"]):
        labels = ["Onder zone 1", *(f"Zone {index}" for index in range(1, len(zones["seconds"])))]
        return (
            '<section class="activity-zone-section"><h2>Garmin-hartslagzones</h2>'
            + activity_zone_bars(labels, heart_rate_ranges(zones["floors"]), zones["seconds"])
            + "</section>"
        )
    return friel_detail(report.get("friel")) if running else ""


def activity_pace_zones(payload: dict[str, Any], reference: tuple[float, date, str] | None) -> str:
    series = payload["time_series"]
    samples = [
        (speed, covered)
        for row in series["bins"]
        if (speed := row["values"].get("speed_mps", 0)) >= 0.1
        and (covered := row.get("covered_s", {}).get("speed_mps", 0)) > 0
    ]
    if not samples:
        return ""
    heading = '<section class="activity-zone-section pace-zone-section"><h2>Tempozones</h2>'
    if reference is None:
        return (
            heading
            + '<p class="muted">Geen Garmin-drempeltempo beschikbaar op of vóór de activiteitsdatum.</p></section>'
        )
    speed, observed, source = reference
    boundaries, seconds = pace_zone_distribution(samples, speed)
    limits = [duration(value) for value in boundaries]
    ranges = [
        f"> {limits[0]}",
        *(f"{fast}–{slow}" for slow, fast in pairwise(limits)),
        f"≤ {limits[-1]}",
    ]
    chart = activity_zone_bars(FRIEL_ZONE_LABELS, ranges, seconds, friel=True)
    origin = "Garmin Connect-schatting" if source == "garmin_connect" else "Uit Garmin-activiteit"
    return (
        heading
        + f'<p class="muted"><span>Friel-zones in min/km</span> · <span>Drempeltempo</span> '
        f"{per_km(1000 / speed)} · <span>{origin}</span> · {text(display_date(observed))}</p>"
        + chart
        + '<p class="muted chart-note"><span>Geschat uit gemiddeld tempo per meetinterval.</span> '
        f"<span>Tijd met bruikbaar tempo</span> {duration(sum(seconds))} · {series['bin_s']} "
        "<span>seconden per meetinterval</span>.</p></section>"
    )


def effort_chart(steps: dict[int, dict[str, Any]], laps: list[dict[str, Any]], sport: str) -> str:
    rows = []
    for lap in laps:
        step = steps[lap["step"]]
        power_target = step["target_type"] == "POWER"
        actual = lap["power_w"] if power_target else lap["speed_mps"]
        rows.append((step, lap, actual, power_target))
    top_speed = max((actual for _, _, actual, power in rows if actual and not power), default=1)
    top_power = max((actual for _, _, actual, power in rows if actual and power), default=1)
    items = []
    for step, lap, actual, power in rows:
        intensity = step["intensity"]
        label = WORKOUT_INTENSITIES.get(intensity, "—")
        observed = measure(actual, "W") if power else activity_rate(actual, sport)
        fill = actual / (top_power if power else top_speed) if actual is not None else None
        meter = (
            f'<meter min="0" max="1" value="{fill:.5f}" aria-hidden="true"></meter>'
            if fill is not None
            else ""
        )
        items.append(
            f'<li data-intensity="{text(intensity)}"><div><strong>{text(label)}</strong> '
            f"<small>{duration(lap['timer_s'])}</small></div>"
            f'<div class="effort-observed"><strong>{text(observed)}</strong>{meter}</div>'
            f"<small>Trainingsdoel <strong>{planned_target(step, sport)}</strong></small></li>"
        )
    return f'<ol class="activity-efforts">{"".join(items)}</ol>'


def lap_speed(lap: dict[str, Any]) -> float | None:
    speed = lap.get("speed_mps")
    if speed is None and lap.get("timer_s") and lap.get("distance_m"):
        speed = lap["distance_m"] / lap["timer_s"]
    return speed


def running_pace_chart(
    entries: list[tuple[int, dict[str, Any]]], steps: dict[int, dict[str, Any]] | None = None
) -> str:
    bars = []
    measured_seconds = measured_distance = 0.0
    for index, lap in entries:
        seconds = lap.get("timer_s", lap.get("elapsed_s"))
        speed = lap_speed(lap)
        pace = 1000 / speed if speed is not None and speed >= 0.1 else None
        if speed is not None and pace is not None and seconds:
            measured_seconds += seconds
            measured_distance += seconds * speed
        intensity = steps[lap["step"]]["intensity"] if steps else None
        bars.append(
            {
                "number": index,
                "distance": lap.get("distance_m"),
                "seconds": seconds,
                "pace": pace,
                "label": translate(WORKOUT_INTENSITIES.get(intensity, "")) if intensity else "",
            }
        )
    if not any(bar["pace"] is not None for bar in bars):
        return ""
    average = 1000 * measured_seconds / measured_distance if measured_distance else None
    data = text(compact({"bars": bars, "average": average}))
    reference = (
        f'<p class="workout-pace-reference"><span>Gemiddeld over gemeten rondes</span> <strong>{per_km(average)}</strong></p>'
        if average is not None
        else ""
    )
    return f'''<figure class="chart workout-pace-chart" data-workout-pace="{data}">
<figcaption><span>Tempo</span> <small>min/km</small></figcaption>
<div class="chart-frame"><canvas tabindex="0" aria-label="Tempo per ronde"></canvas>
<output class="chart-tooltip" aria-live="polite" hidden></output></div>
<p class="workout-pace-key muted"><span>Langzamer</span><span aria-hidden="true"></span><span>Sneller</span></p>
{reference}</figure>'''


def workout_execution(steps: dict[int, dict[str, Any]], laps: list[dict[str, Any]]) -> str:
    work = [
        (steps[lap["step"]], lap)
        for lap in laps
        if steps[lap["step"]]["intensity"] in {"ACTIVE", "INTERVAL"}
    ]
    speed_targets = [
        (step, lap)
        for step, lap in work
        if step["target_type"] == "SPEED"
        and step["low"]
        and step["high"]
        and step["low"] <= step["high"]
        and lap["speed_mps"] is not None
    ]
    findings = []
    if speed_targets:
        hits = sum(step["low"] <= lap["speed_mps"] <= step["high"] for step, lap in speed_targets)
        findings.append(
            f"{hits} van {len(speed_targets)} gekoppelde werkintervallen met expliciete tempoband haalden hun doel"
        )
    for step_index in {lap["step"] for _, lap in work}:
        repeated = [lap for _, lap in work if lap["step"] == step_index and lap["pace_s_per_km"]]
        if len(repeated) < 3:
            continue
        speeds = [lap["pace_s_per_km"] for lap in repeated]
        findings.append(
            f"stap {step_index + 1} had {format_number(max(speeds) - min(speeds), 0)} s/km tempospreiding"
        )
        first, last = repeated[0], repeated[-1]
        pace_delta = last["pace_s_per_km"] - first["pace_s_per_km"]
        findings.append(f"laatste t.o.v. eerste herhaling {pace_delta:+.0f} s/km")
        if first["heart_rate_bpm"] is not None and last["heart_rate_bpm"] is not None:
            findings.append(f"hartslag {last['heart_rate_bpm'] - first['heart_rate_bpm']:+.0f} bpm")
    recoveries = [lap for lap in laps if steps[lap["step"]]["intensity"] in {"RECOVERY", "REST"}]
    recovery_timer = [lap["timer_s"] for lap in recoveries if lap["timer_s"] is not None]
    if recovery_timer:
        findings.append(
            f"{len(recoveries)} herstelrondes · mediaan {duration(median(recovery_timer))}"
        )
    if not findings:
        return ""
    return f'<p class="insight">{text(" · ".join(findings))}.</p>'


def training_panel(
    activity_id: int,
    report: dict[str, Any] | None,
    pending: bool,
    csrf: str,
    zone: ZoneInfo,
    *,
    running: bool,
    retry_at: float = 0,
    sport: str = "running",
    fallback_pace: str = "",
    recorded_laps: str = "",
) -> str:
    base = "runs" if running else "activities"
    state = (report or {}).get("status")
    action = ""
    notes = []
    if pending:
        notes.append("Analyse wordt verwerkt.")
    elif state == "retry" and report:
        notes.append("Garmin-gegevens konden tijdelijk niet worden opgehaald.")
        if retry := retry_time(report["retry_at"], zone):
            notes.append(f"Automatische nieuwe poging na {retry}.")
        action = f'''<form method="post" action="/{base}/{activity_id}/analysis">
<input type="hidden" name="csrf" value="{text(csrf)}"><button class="secondary" type="submit">Nu opnieuw proberen</button></form>'''
    elif state != "complete":
        notes.append("Analyse wacht op automatische verwerking.")
    elif report and report["errors"]:
        notes.append("Niet alle gegevens zijn beschikbaar bij Garmin.")
    if state != "complete" and (retry := retry_time(retry_at, zone)):
        notes.append(f"Garmin-aanvragen worden hervat na {retry}.")
    header = f'<div class="heading"><h2>Trainingsanalyse</h2>{action}</div>'
    if notes:
        header += f'<p class="muted" role="status">{text(" ".join(notes))}</p>'
    if not report:
        execution = (
            f"<details><summary>Gepland en uitgevoerd</summary><h3>Opgenomen FIT-rondes</h3>{recorded_laps}</details>"
            if recorded_laps
            else ""
        )
        return f'<section class="panel" id="training-analysis">{header}{fallback_pace}{execution}</section>'
    body = ""
    zones = report["zones"]
    if zones and zones["seconds"] is not None and sum(zones["seconds"]) > 0:
        floors, seconds = zones["floors"], zones["seconds"]
        total = sum(seconds)
        labels = heart_rate_ranges(floors)
        rows = [
            (
                "Onder zone 1" if index == 0 else f"Zone {index}",
                text(label),
                duration(seconds[index]),
                zone_meter(
                    index, "Onder zone 1" if index == 0 else f"Zone {index}", seconds[index], total
                ),
            )
            for index, label in enumerate(labels)
        ]
        as_of = clock_time(datetime.fromtimestamp(zones["fetched"], UTC).isoformat(), zone)
        zone_sport = SPORT_LABELS.get(zones["sport"], "Overig")
        body += f'<h3>Garmin-hartslagzones</h3><p class="muted">Zoneprofiel {text(zone_sport)} gecontroleerd op {text(as_of)}. Hartslag gemeten tijdens {duration(total)} van {duration(zones["timer_s"])} timertijd.</p>'
        body += table(("Zone", "Bereik", "Opgenomen tijd", "Aandeel van de opgenomen tijd"), rows)
    else:
        body += '<h3>Garmin-hartslagzones</h3><p class="muted">Garmin-zone-instellingen of bruikbare hartslagmetingen ontbreken.</p>'
    zone_details = body
    body = ""
    pace_chart = fallback_pace
    execution_tables = []
    matched_recording = False
    for workout in report["workouts"]:
        steps = workout["steps"]
        plan = {step["index"]: step for step in steps}
        rows = [
            (
                str(step["index"] + 1),
                WORKOUT_INTENSITIES.get(step["intensity"], "—"),
                planned_duration(step),
                planned_target(step, sport),
            )
            for step in steps
        ]
        detail = table(("Stap", "Inspanning", "Geplande duur", "Doel"), rows)
        matches = (
            [lap for lap in report["matched_laps"] if lap["step"] in plan]
            if len(report["workouts"]) == 1
            else []
        )
        if matches:
            matched_recording = True
            if running:
                pace_chart = (
                    running_pace_chart([(lap["lap"], lap) for lap in matches], plan) or pace_chart
                )
            else:
                body += effort_chart(plan, matches, sport)
            body += workout_execution(plan, matches)
            actual = []
            for lap in matches:
                step = plan[lap["step"]]
                pace_or_speed = activity_rate(lap["speed_mps"], sport)
                actual.append(
                    (
                        str(lap["lap"]),
                        str(lap["step"] + 1),
                        planned_duration(step),
                        planned_target(step, sport),
                        duration(lap["timer_s"]),
                        distance(lap["distance_m"]),
                        pace_or_speed,
                        measure(lap["heart_rate_bpm"], "bpm"),
                        measure(lap["power_w"], "W"),
                        "Binnen bereik"
                        if step["target_type"] == "SPEED"
                        and step["low"]
                        and step["high"]
                        and step["low"] <= step["high"]
                        and lap["speed_mps"] is not None
                        and step["low"] <= lap["speed_mps"] <= step["high"]
                        else "Buiten bereik"
                        if step["target_type"] == "SPEED"
                        and step["low"]
                        and step["high"]
                        and step["low"] <= step["high"]
                        and lap["speed_mps"] is not None
                        else "—",
                    )
                )
            detail += table(
                (
                    "FIT-ronde",
                    "Trainingsstap",
                    "Geplande duur",
                    "Doel",
                    "Werkelijke tijd",
                    "Afstand",
                    "Werkelijk tempo" if sport in {"running", "rowing"} else "Werkelijke snelheid",
                    "Gem. hartslag",
                    "Gem. vermogen",
                    "Tempodoel",
                ),
                actual,
            )
        else:
            detail += '<p class="muted">De FIT-rondes konden niet worden gekoppeld aan deze trainingsstappen.</p>'
        execution_tables.append(detail)
    if recorded_laps:
        execution_tables.append(
            f"<details><summary>Alle opgenomen FIT-rondes</summary>{recorded_laps}</details>"
            if matched_recording
            else f"<h3>Opgenomen FIT-rondes</h3>{recorded_laps}"
        )
    if execution_tables:
        body += f"<details><summary>Gepland en uitgevoerd</summary>{''.join(execution_tables)}</details>"
    if report["errors"]:
        zone_details += (
            '<p class="muted">Importdiagnose '
            + text(", ".join(f"{key} {code}" for key, code in report["errors"].items()))
            + ".</p>"
        )
    body += f'<details><summary>Garmin-zones en diagnose</summary>{zone_details}<p class="muted">Gecontroleerd op {text(clock_time(report["checked_at"], zone))}.</p></details>'
    if state == "complete" and not notes and not execution_tables and not pace_chart:
        return f'<details class="panel" id="training-analysis"><summary>Trainingsanalyse</summary>{body}</details>'
    return f'<section class="panel" id="training-analysis">{header}{pace_chart}{body}</section>'


def chatgpt_analysis_panel(
    analysis: sqlite3.Row | None, zone: ZoneInfo, csrf: str, *, running: bool
) -> str:
    if analysis is None:
        return ""
    saved_at = datetime.fromtimestamp(analysis["updated_at"], UTC).isoformat()
    path = f"/{'runs' if running else 'activities'}/{analysis['activity_id']}"
    tokens = ANALYSIS_MARKDOWN.parse(analysis["markdown"])
    inline = next(
        (tokens[index + 1] for index, token in enumerate(tokens) if token.type == "paragraph_open"),
        next((token for token in tokens if token.type == "inline"), None),
    )
    preview = (
        "".join(
            " " if child.type in {"softbreak", "hardbreak"} else child.content
            for child in (inline.children or [])
            if child.type in {"text", "code_inline", "softbreak", "hardbreak"}
        )
        if inline
        else ""
    )
    if len(preview) > 250:
        preview = preview[:250].rsplit(" ", 1)[0] + "…"
    preview_html = (
        f'<p class="activity-analysis-preview" translate="no">{text(preview)}</p>'
        if preview
        else ""
    )
    return f"""<section class="panel activity-analysis-card" id="chatgpt-analysis"><h2>ChatGPT-analyse</h2>
<p class="muted">Laatst opgeslagen <time datetime="{saved_at}">{text(clock_time(saved_at, zone))}</time></p>
{preview_html}
<details><summary>Volledige analyse lezen</summary>
<div class="chatgpt-analysis-content" translate="no">{ANALYSIS_MARKDOWN.render(analysis["markdown"])}</div>
<form method="post" action="{path}/chatgpt-analysis/remove">
<input type="hidden" name="csrf" value="{text(csrf)}">
<button class="secondary" data-confirm="Deze ChatGPT-analyse verwijderen?">Analyse verwijderen</button></form></details></section>"""


def analysis_shortcut(analysis: sqlite3.Row | None, zone: ZoneInfo) -> str:
    if analysis is None:
        return ""
    saved_at = datetime.fromtimestamp(analysis["updated_at"], UTC).isoformat()
    return (
        '<p class="analysis-shortcut"><a href="#chatgpt-analysis">ChatGPT-analyse lezen</a> '
        f'<span class="muted">· opgeslagen {text(clock_time(saved_at, zone))}</span></p>'
    )


# Essential measurements per sport; other available values stay under "Meer metingen".
PRIMARY_MEASUREMENTS = {
    "cycling": frozenset(
        {
            "distance_m",
            "timer_s",
            "speed_mps",
            "heart_rate_bpm",
            "cycling_cadence_rpm",
            "power_w",
            "normalized_power_w",
            "activity_training_load",
        }
    ),
    "rowing": frozenset(
        {
            "distance_m",
            "timer_s",
            "rowing_pace_s_per_500_m",
            "stroke_rate_spm",
            "heart_rate_bpm",
            "power_w",
            "activity_training_load",
        }
    ),
    "walking": frozenset(
        {
            "distance_m",
            "timer_s",
            "speed_mps",
            "heart_rate_bpm",
            "activity_training_load",
        }
    ),
    "other": frozenset(
        {
            "distance_m",
            "timer_s",
            "speed_mps",
            "heart_rate_bpm",
            "power_w",
            "activity_training_load",
        }
    ),
}
PRIMARY_MEASUREMENTS["hiking"] = PRIMARY_MEASUREMENTS["walking"]


ACTIVITY_TRACK_FIELDS = {
    1: {
        "speed_mps",
        "max_speed_mps",
        "pace_s_per_km",
        "rowing_pace_s_per_500_m",
        "moving_s",
        "timer_s",
        "elapsed_s",
    },
    2: {"heart_rate_bpm", "max_heart_rate_bpm"},
    3: {
        "power_w",
        "max_power_w",
        "normalized_power_w",
        "ftp_w",
        "total_work_kj",
        "left_power_balance_pct",
        "intensity_factor",
        "training_stress_score",
    },
    4: {"elevation_gain_m", "elevation_loss_m"},
    5: {
        "cycling_cadence_rpm",
        "max_cycling_cadence_rpm",
        "cadence_spm",
        "max_cadence_spm",
        "stroke_rate_spm",
        "max_stroke_rate_spm",
        "stroke_count",
        "distance_per_stroke_m",
    },
    6: {"step_length_m"},
    7: {"ground_contact_ms"},
    8: {"vertical_oscillation_mm"},
    9: {"vertical_ratio_pct"},
}
ACTIVITY_LOAD_FIELDS = {*EFFECT_LABELS, "activity_training_load"}


def activity_stat_list(readings: dict[str, tuple[str, str]], keys: Iterable[str]) -> str:
    return "".join(
        f"<div><dt>{text(label)}</dt><dd>{value}</dd></div>"
        for key in keys
        if key in readings
        for label, value in (readings[key],)
    )


def activity_sections(
    payload: dict[str, Any] | None,
    start: str,
    zone: ZoneInfo,
    sport: str,
    analysis: dict[str, Any] | None,
    readings: dict[str, tuple[str, str]],
    primary_keys: Iterable[str],
    pace_reference: tuple[float, date, str] | None = None,
) -> tuple[str, str, str]:
    primary = (*primary_keys, "elevation_gain_m", "calories_kcal")
    summary = activity_stat_list(readings, primary)
    summary = (
        f'<section><h2 class="visually-hidden">Metingen</h2><dl class="activity-kpis">{summary}</dl></section>'
        if summary
        else '<p class="muted">Geen metingen beschikbaar.</p>'
    )
    zones = activity_zone_section(analysis, running=sport == "running")
    pace_zones = (
        activity_pace_zones(payload, pace_reference) if sport == "running" and payload else ""
    )
    charts, chart_keys = (
        timeline(
            payload,
            start,
            zone,
            sport=sport,
            analysis=analysis,
            readings=readings,
            zones=zones,
            pace_zones=pace_zones,
        )
        if payload
        else ("", set())
    )
    load = activity_stat_list(readings, (key for key in readings if key in ACTIVITY_LOAD_FIELDS))
    rest = activity_stat_list(
        readings,
        (
            key
            for key in readings
            if key not in chart_keys | ACTIVITY_LOAD_FIELDS and key not in primary
        ),
    )
    tail = (
        f'<section class="activity-detail-section"><h2>Trainingseffect en belasting</h2><dl class="activity-stats">{load}</dl></section>'
        if load
        else ""
    )
    if rest:
        tail += f'<details class="panel more-measurements"><summary>Meer metingen</summary><dl class="activity-stats">{rest}</dl></details>'
    return summary, charts, ("" if charts else pace_zones + zones) + tail


def activity_split_entries(
    payload: dict[str, Any], sport: str, analysis: dict[str, Any] | None
) -> list[tuple[int, dict[str, Any]]]:
    if sport != "running":
        return [(lap["index"], lap["metrics"]) for lap in payload["laps"]]
    splits = (analysis or {}).get("distance_recording", {}).get(
        "splits"
    ) or recorded_kilometre_laps(
        payload["laps"], payload.get("metrics", {}).get("distance_m", {}).get("value")
    )
    return list(enumerate(splits, 1))


def activity_split_section(
    entries: list[tuple[int, dict[str, Any]]], sport: str, *, refresh: str = ""
) -> str:
    running = sport == "running"
    heading = "Tussentijden" if running else "Opgenomen rondes"
    if not entries:
        if not running:
            return ""
        return f"""<section class="activity-detail-section"><h2>{heading}</h2>
<p class="muted">Er zijn geen betrouwbare tussentijden per kilometer beschikbaar.</p>{refresh}</section>"""
    rows = []
    for index, measures in entries:
        speed = lap_speed(measures)
        altitude = measures.get("elevation_m")
        if altitude is None and "elevation_gain_m" in measures and "elevation_loss_m" in measures:
            altitude = measures["elevation_gain_m"] - measures["elevation_loss_m"]
        rows.append((index, measures, speed, altitude))
    speeds = [speed for _, _, speed, _ in rows if speed is not None and speed >= 0.1]
    top_speed = max(speeds, default=0.0)
    fastest_pace = pace_span = 0
    if running and speeds:
        fastest_pace = round(1000 / top_speed)
        # Match the displayed seconds and keep near-identical splits close together.
        pace_span = max(10, round(1000 / min(speeds)) - fastest_pace)
    items = []
    for index, measures, speed, altitude in rows:
        heart = measures.get("heart_rate_bpm")
        fill = None
        if speed is not None and speed >= 0.1:
            fill = (
                1 - (2 / 3) * (round(1000 / speed) - fastest_pace) / pace_span
                if pace_span
                else speed / top_speed
            )
        meter = (
            f'<meter min="0" max="1" value="{fill:.5f}" aria-hidden="true"></meter>'
            if fill is not None
            else ""
        )
        if running:
            metres = measures.get("distance_m")
            km = round(metres / 1000, 2) if metres is not None else None
            kilometre = str(index) if km in {None, 1} else format_number(km, 2)
            items.append(
                f'<tr><th scope="row" title="{text(distance(metres))}">{kilometre}</th>'
                f"<td>{duration(1000 / speed) if speed is not None and speed >= 0.1 else '—'}</td>"
                f'<td class="split-bar">{meter}</td>'
                f"<td>{measure(heart, '')}</td><td>{measure(altitude, '')}</td></tr>"
            )
            continue
        height = f"{format_number(altitude, 0)} m" if altitude is not None else ""
        items.append(
            f"<li><span><strong>{text(index)}</strong> <small>{distance(measures.get('distance_m'))}</small></span>"
            f"<span><strong>{activity_rate(speed, sport)}</strong>{meter}</span>"
            f'<span class="split-heart">{measure(heart, "bpm") if heart is not None else ""}</span>'
            f'<span class="split-elevation">{height}</span></li>'
        )
    if running:
        listing = f"""<table class="activity-splits running-splits" aria-label="Tussentijden">
<thead><tr><th scope="col">Km</th><th scope="col">Tempo <span class="muted">/km</span></th>
<th scope="col"><span class="visually-hidden">Relatief tempo</span></th>
<th scope="col" aria-label="Hartslag">bpm</th><th scope="col" aria-label="Hoogte">m</th></tr></thead>
<tbody>{"".join(items)}</tbody></table>"""
    else:
        listing = f'<ol class="activity-splits">{"".join(items)}</ol>'
    return f'<section class="activity-detail-section"><h2>{heading}</h2>{listing}</section>'


def activity_route_card(route: Route) -> str:
    if not route:
        return ""
    coordinates = text(compact([[(lat, lon) for lat, lon, _ in segment] for segment in route]))
    return f"""<section class="activity-route" data-activity-route="{coordinates}" aria-label="GPS-route" hidden>
<div class="route-preview"></div>
<button type="button" class="secondary route-open" data-route-open aria-haspopup="dialog"
aria-controls="activity-route-dialog" aria-label="Routekaart openen">⤢</button>
<dialog class="route-dialog" id="activity-route-dialog" aria-labelledby="activity-route-title">
<header class="route-controls"><h2 id="activity-route-title">GPS-route</h2>
<button type="button" class="secondary" data-route-reset>Hele route</button>
<form method="dialog"><button class="secondary" aria-label="Sluiten" autofocus>{icon("close", 20)}</button></form></header>
<div class="route-interactive" role="region" aria-label="Interactieve routekaart"
data-zoom-in="{text(translate("Inzoomen"))}" data-zoom-out="{text(translate("Uitzoomen"))}"></div>
<div class="route-legend"><span>Start</span><span>Finish</span></div>
</dialog></section>"""


def activity_detail(
    activity: sqlite3.Row,
    zone: ZoneInfo,
    import_status: str,
    training: str,
    load_history: list[ActivityScore],
    shortcut: str = "",
    analysis: dict[str, Any] | None = None,
    saved_analysis: str = "",
    route: str = "",
) -> str:
    activity_id = activity["id"]
    title = activity_name(activity["kind"])
    sport = stored_sport(activity)
    start = datetime.fromtimestamp(activity["started"], UTC).isoformat()
    report = json.loads(activity["payload"]) if activity["payload"] else None
    metrics = (
        {**json.loads(activity["metrics"]), **report["metrics"]}
        if report
        else json.loads(activity["metrics"])
    )
    if report:
        metrics.update(report.get("derived_metrics", {}))
    if (
        sport == "rowing"
        and "rowing_pace_s_per_500_m" not in metrics
        and (split := rowing_pace(metrics)) is not None
    ):
        metrics["rowing_pace_s_per_500_m"] = split
    if "speed_mps" not in metrics and (speed := lap_speed(metrics)) is not None:
        metrics["speed_mps"] = speed
    if activity["kind"] in INDOOR_TYPES:
        metrics = {
            key: value
            for key, value in metrics.items()
            if value or key not in {"elevation_gain_m", "elevation_loss_m"}
        }
    fields = (
        ("Afstand", "distance_m", distance),
        ("Timertijd", "timer_s", duration),
        ("Tijd in beweging", "moving_s", duration),
        ("Verstreken tijd", "elapsed_s", duration),
        *(
            (
                ("Gemiddelde snelheid", "speed_mps", lambda n: activity_rate(n, sport)),
                ("Hoogste snelheid", "max_speed_mps", lambda n: activity_rate(n, sport)),
                ("Gemiddelde cadans", "cycling_cadence_rpm", lambda n: measure(n, "rpm")),
                ("Hoogste cadans", "max_cycling_cadence_rpm", lambda n: measure(n, "rpm")),
                ("Genormaliseerd vermogen", "normalized_power_w", lambda n: measure(n, "W")),
                ("FTP bij activiteit", "ftp_w", lambda n: measure(n, "W")),
                ("Intensiteitsfactor", "intensity_factor", lambda n: measure(n, "", 2)),
                ("Trainingsstress (TSS)", "training_stress_score", lambda n: measure(n, "", 1)),
                ("Geleverd werk", "total_work_kj", lambda n: measure(n, "kJ", 1)),
                (
                    "Vermogensbalans links / rechts",
                    "left_power_balance_pct",
                    lambda n: f"{measure(n, '%', 1)} / {measure(100 - n, '%', 1)}",
                ),
            )
            if sport == "cycling"
            else (
                ("Gemiddeld tempo", "rowing_pace_s_per_500_m", lambda n: f"{duration(n)} /500 m"),
                ("Slagfrequentie", "stroke_rate_spm", lambda n: measure(n, "spm")),
                ("Hoogste slagfrequentie", "max_stroke_rate_spm", lambda n: measure(n, "spm")),
                ("Aantal slagen", "stroke_count", lambda n: measure(n, "")),
                ("Afstand per slag", "distance_per_stroke_m", lambda n: measure(n, "m", 2)),
            )
            if sport == "rowing"
            else (
                ("Gemiddelde snelheid", "speed_mps", lambda n: activity_rate(n, sport)),
                ("Stappen", "steps", lambda n: measure(n, "")),
                ("Cadans", "cadence_spm", lambda n: measure(n, "spm")),
            )
            if sport in {"walking", "hiking"}
            else (
                (
                    "Gemiddeld tempo" if sport in PACE_METRES else "Gemiddelde snelheid",
                    "speed_mps",
                    lambda n: activity_rate(n, sport),
                ),
            )
        ),
        ("Gemiddelde hartslag", "heart_rate_bpm", lambda n: measure(n, "bpm")),
        ("Hoogste hartslag", "max_heart_rate_bpm", lambda n: measure(n, "bpm")),
        ("Gemiddeld vermogen", "power_w", lambda n: measure(n, "W")),
        ("Hoogste vermogen", "max_power_w", lambda n: measure(n, "W")),
        ("Hoogtemeters stijgen", "elevation_gain_m", lambda n: measure(n, "m")),
        ("Hoogtemeters dalen", "elevation_loss_m", lambda n: measure(n, "m")),
        ("Calorieën", "calories_kcal", lambda n: measure(n, "kcal")),
        (
            "Trainingsbelasting",
            "activity_training_load",
            lambda value: activity_load_reading(
                value, activity["started"], load_history, detail=True
            ),
        ),
        *((label, key, lambda n: measure(n, "/ 5", 1)) for key, label in EFFECT_LABELS.items()),
    )
    available = [
        (label, key, formatter)
        for label, key, formatter in fields
        if key in metrics and (key not in {"speed_mps", "max_speed_mps"} or metrics[key] >= 0.1)
    ]
    primary_keys = PRIMARY_MEASUREMENTS.get(sport, PRIMARY_MEASUREMENTS["other"])

    def value(formatter: Callable[[Any], str], key: str) -> str:
        formatted = formatter(metrics[key])
        # Readings with markup, such as the training load rating, keep their own structure.
        return formatted if "<" in formatted else reading_html(formatted)

    readings = {key: (label, value(formatter, key)) for label, key, formatter in available}
    primary = tuple(
        key for key in readings if key in primary_keys and key not in ACTIVITY_LOAD_FIELDS
    )
    if report and report["time_series"]["bins"]:
        primary = tuple(key for key in primary if key != "normalized_power_w")
    if "moving_s" in readings and metrics["moving_s"] > 0:
        primary = tuple("moving_s" if key == "timer_s" else key for key in primary)
    measurements, charts, secondary = activity_sections(
        report, start, zone, sport, analysis, readings, primary
    )
    recordings = splits = warning = ""
    if report:
        splits = activity_split_section(activity_split_entries(report, sport, analysis), sport)
        recordings = lap_panel(report, sport=sport) + recording_table(report, sport=sport)
        if "no_fit_records" in report["warnings"]:
            warning = (
                '<p class="message">Het FIT-bestand bevat geen bruikbare rondes of meetpunten.</p>'
            )
    technical = f'<p class="muted">Garmin-activiteit {activity_id}</p>'
    top_status, bottom_status = (
        (
            "",
            f'<details class="panel"><summary>Importstatus</summary>{import_status}{technical}</details>',
        )
        if report
        else (import_status, technical)
    )
    return layout(
        title,
        f"""<article class="activity-detail"><div class="heading activity-hero"><div><h1>{text(title)}</h1>
<p class="muted">{text(clock_time(start, zone))}</p>{shortcut}</div></div>
{route}{measurements}{saved_analysis}
<details class="activity-actions"><summary>Activiteitopties</summary><div class="form-actions">
<a class="button secondary" href="/activities/{activity_id}">Vernieuwen</a>
<a class="button secondary" href="/health?date={parse_time(start).astimezone(zone).date().isoformat()}">Gezondheid op deze dag</a>{timeline_link(charts)}</div></details>
{top_status}{warning}{training}{splits}{charts}{secondary}{recordings}{bottom_status}</article>""",
        route_map=bool(route),
    )


def timeline_link(charts: str) -> str:
    return (
        '<a class="button secondary" href="#activity-timeline">Naar grafieken</a>' if charts else ""
    )


def timeline(
    payload: dict[str, Any],
    start: str,
    zone: ZoneInfo,
    *,
    sport: str = "running",
    analysis: dict[str, Any] | None = None,
    readings: dict[str, tuple[str, str]] | None = None,
    zones: str = "",
    pace_zones: str = "",
) -> tuple[str, set[str]]:
    series = payload["time_series"]
    analysis = analysis or {}
    elevation = (
        analysis.get("elevation", {}) if analysis.get("elevation_bin_s") == series["bin_s"] else {}
    )
    pace_axis = sport in PACE_METRES
    pace_unit = "/km" if sport == "running" else f"/{PACE_METRES[sport]} m" if pace_axis else ""
    cadence = (
        ("Slagfrequentie", "spm", 0)
        if sport == "rowing"
        else ("Cadans", "rpm" if sport == "cycling" else "spm", 0)
    )
    cadence_key = cadence_metric(sport) if sport in {"running", "cycling", "rowing"} else None
    dynamics = (
        (
            ("step_length_m", "Paslengte", "m", 2),
            ("ground_contact_ms", "Grondcontacttijd", "ms", 0),
            ("vertical_oscillation_mm", "Verticale oscillatie", "mm", 1),
            ("vertical_ratio_pct", "Verticale ratio", "%", 1),
        )
        if sport == "running"
        else ()
    )
    points = []
    for row in series["bins"]:
        values = row["values"]
        speed = values.get("speed_mps")
        rate = None
        if speed is not None:
            if pace_axis and speed >= 0.1:
                rate = PACE_METRES[sport] / speed
            elif not pace_axis:
                rate = speed * 3.6
        points.append(
            [
                row["offset_s"],
                rate,
                values.get("heart_rate_bpm"),
                values.get("power_w"),
                values.get("elevation_m", elevation.get(str(int(row["offset_s"])))),
                values.get(cadence_key) if cadence_key else None,
                *(values.get(key) for key, *_ in dynamics),
            ]
        )
    tracks = (
        (
            "Tempo" if pace_axis else "Snelheid",
            pace_unit if pace_axis else "km/u",
            0 if pace_axis else 1,
        ),
        ("Hartslag", "bpm", 0),
        ("Vermogen", "W", 0),
        ("Hoogte", "m", 0),
        cadence,
    )
    plots: dict[int, str] = {}
    chart_keys: set[str] = set()
    for index, (label, unit, decimals) in enumerate(
        (*tracks, *(entry[1:] for entry in dynamics)), 1
    ):
        if index == 3 and sport in {"walking", "hiking"}:
            continue
        minimum = 1 if sport == "running" and index < 5 else 2
        if sum(point[index] is not None for point in points) < minimum:
            continue
        keys = ACTIVITY_TRACK_FIELDS[index]
        stats = activity_stat_list(readings or {}, (key for key in readings or {} if key in keys))
        chart_keys.update(keys)
        plots[index] = (
            f'<section class="chart activity-track"><h3>{label} <span class="muted">{unit}</span></h3><div class="chart-frame">'
            f'<canvas data-track="{index}" data-label="{label}" data-unit="{unit}" data-decimals="{decimals}" tabindex="0" aria-label="{label} · Gebruik de pijltjestoetsen"></canvas>'
            '<output class="chart-tooltip" aria-hidden="true" hidden></output></div>'
            + (f'<dl class="activity-stats">{stats}</dl>' if stats else "")
            + "</section>"
        )
    if not plots:
        return "", set()
    dynamics_plots = [plot for index, plot in plots.items() if index > len(tracks)]
    dynamics_group = (
        f'<section class="activity-dynamics"><h2>Loopdynamiek</h2>{"".join(dynamics_plots)}</section>'
        if dynamics_plots
        else ""
    )
    intervals = []
    workouts = analysis.get("workouts", [])
    if len(workouts) == 1:
        steps = {step["index"]: step["intensity"] for step in workouts[0]["steps"]}
        for lap in analysis.get("matched_laps", []):
            effort = steps.get(lap["step"])
            if (
                effort in {"INTERVAL", "ACTIVE", "RECOVERY", "REST"}
                and lap.get("offset_s") is not None
                and lap.get("elapsed_s")
            ):
                intervals.append(
                    (
                        lap["offset_s"],
                        lap["offset_s"] + lap["elapsed_s"],
                        effort in {"INTERVAL", "ACTIVE"},
                    )
                )
    recording = analysis.get("distance_recording", {})
    positions = (
        [recording["points"].get(str(int(point[0]))) for point in points]
        if recording.get("bin_s") == series["bin_s"]
        else []
    )
    if None in positions or len(set(positions)) < 3:
        positions = []
    data = text(
        compact(
            {
                "interval": series["bin_s"],
                "start": start,
                "timezone": zone.key,
                "points": points,
                "laps": [lap["offset_s"] for lap in payload["laps"]],
                "intervals": intervals,
                "distance": positions,
                "length": recording["total_m"] if positions else None,
            }
        )
    )
    overlay = (
        '<label class="activity-elevation-toggle"><input type="checkbox" data-elevation-overlay> Hoogteprofiel op grafieken</label>'
        if 4 in plots
        and sum(point[4] is not None for point in points) >= 2
        and any(index in plots for index in (1, 2, 3, 5))
        else ""
    )
    title = "Tijdlijn hardlooptraining" if sport == "running" else "Tijdlijn activiteit"
    return (
        f'''<section class="timeline activity-timeline" id="activity-timeline" data-timeline="{data}" hidden>
<h2 class="visually-hidden">{title}</h2>
<output class="timeline-value" aria-live="polite"></output>
{overlay}{plots.get(1, "")}{pace_zones}{plots.get(2, "")}{zones}{plots.get(3, "")}{plots.get(5, "")}{dynamics_group}{plots.get(4, "")}
<details class="timeline-coverage"><summary>Meetpunten en grafiekdetails</summary><p class="muted">Meetintervallen van {series["bin_s"]} seconden.</p></details></section>''',
        chart_keys,
    )


def import_panel(
    run: sqlite3.Row,
    zone: ZoneInfo,
    csrf: str,
    *,
    requested: bool,
    garmin_retry_at: float,
    listing_error: str | None,
    running: bool = True,
) -> str:
    pending = run["completed"] is None if running else run["details_retry_at"] is not None
    if running:
        status = run_quality(run)
    elif pending:
        status = "Details in wachtrij"
    elif run["payload"] is None:
        status = "Alleen samenvatting"
    else:
        status = "Gedeeltelijke gegevens" if run["retryable"] else "Volledig rapport"
    notes = []
    if requested:
        status = "Nieuwe poging aangevraagd"
    elif pending and (not running or run["exported"]):
        notes.append(
            "Oudere details staan in de wachtrij. De samenvatting blijft beschikbaar tijdens de import."
        )
    if run["import_error"]:
        stage = {"fit": "FIT", "details": "Garmin-details"}.get(run["import_stage"], "Import")
        notes.append(f"Fout bij {stage}: {run['import_error']}.")
    if requested or pending:
        if retry := retry_time(max(run["details_retry_at"] or 0, garmin_retry_at), zone):
            notes.append(f"Volgende poging na {retry}.")
        if listing_error and listing_error != run["import_error"]:
            notes.append(f"Laatste fout bij het ophalen van Garmin-activiteiten {listing_error}.")
    action = ""
    if run["retryable"] and not requested and (running or not pending):
        path = "runs" if running else "activities"
        label = "Loopimport opnieuw proberen" if running else "Activiteitsdetails ophalen"
        action = f'''<form method="post" action="/{path}/{run["id"]}/retry">
<input type="hidden" name="csrf" value="{text(csrf)}"><button type="submit">{label}</button></form>'''
    return f"""<section class="panel import-state"><div class="heading"><div><h2>Importstatus</h2>
<p>{text(status)}</p></div>{action}</div><p class="muted">{text(" ".join(notes))}</p></section>"""


def lap_table(payload: dict[str, Any], *, sport: str = "running") -> str:
    rate, cadence, unit = recording_columns(sport)
    headers = ("Ronde", "Start", "Afstand", "Tijd", rate, "Hartslag", "Vermogen", cadence)
    laps = []
    for lap in payload["laps"]:
        metrics = lap["metrics"]
        speed = lap_speed(metrics)
        laps.append(
            (
                text(lap["index"]),
                duration(lap["offset_s"]),
                distance(metrics.get("distance_m")),
                duration(metrics.get("timer_s")),
                activity_rate(speed, sport),
                measure(metrics.get("heart_rate_bpm"), "bpm"),
                measure(metrics.get("power_w"), "W"),
                measure(metrics.get(cadence_metric(sport)), unit),
            )
        )
    return table(*relevant_columns(headers, laps)) if laps else ""


def lap_panel(payload: dict[str, Any], *, sport: str) -> str:
    laps = lap_table(payload, sport=sport) or '<p class="muted">Geen rondegegevens.</p>'
    return (
        f'<details class="panel"><summary>Rondes ({len(payload["laps"])})</summary>{laps}</details>'
    )


def cadence_metric(sport: str) -> str:
    return {"cycling": "cycling_cadence_rpm", "rowing": "stroke_rate_spm"}.get(sport, "cadence_spm")


def recording_columns(sport: str) -> tuple[str, str, str]:
    rate = "Tempo" if sport in PACE_METRES else "Snelheid"
    cadence = "Slagfrequentie" if sport == "rowing" else "Cadans"
    return rate, cadence, "rpm" if sport == "cycling" else "spm"


def recording_table(payload: dict[str, Any], *, sport: str = "running") -> str:
    series = payload["time_series"]["bins"]
    rate, cadence, unit = recording_columns(sport)
    fields = ("Verstreken tijd", rate, "Hartslag", "Vermogen", cadence)
    bins = []
    for row in series[:300]:
        values = row["values"]
        bins.append(
            (
                duration(row["offset_s"]),
                activity_rate(values.get("speed_mps"), sport),
                measure(values.get("heart_rate_bpm"), "bpm"),
                measure(values.get("power_w"), "W"),
                measure(values.get(cadence_metric(sport)), unit),
            )
        )
    view = (
        table(*relevant_columns(fields, bins)) if bins else '<p class="muted">Geen meetpunten.</p>'
    )
    if len(series) > len(bins):
        note = (
            " Download het JSON-bestand voor de volledige meetreeks." if sport == "running" else ""
        )
        view += f'<p class="muted">{len(bins)} van {len(series)} meetintervallen getoond.{note}</p>'
    return f'<details class="panel"><summary>Meetreeks ({len(series)} intervallen)</summary>{view}</details>'


def running_readings(
    values: dict[str, float], pace: float | None, load: str
) -> tuple[dict[str, tuple[str, str]], tuple[str, ...]]:
    specifications = (
        ("Afstand", "distance_m", distance),
        ("Gemiddeld tempo", "pace_s_per_km", per_km),
        ("Timertijd", "timer_s", duration),
        ("Tijd in beweging", "moving_s", duration),
        ("Verstreken tijd", "elapsed_s", duration),
        ("Gemiddelde hartslag", "heart_rate_bpm", lambda n: measure(n, "bpm")),
        ("Hoogste hartslag", "max_heart_rate_bpm", lambda n: measure(n, "bpm")),
        ("Gemiddeld vermogen", "power_w", lambda n: measure(n, "W")),
        ("Hoogste vermogen", "max_power_w", lambda n: measure(n, "W")),
        ("Cadans", "cadence_spm", lambda n: measure(n, "spm")),
        ("Hoogste cadans", "max_cadence_spm", lambda n: measure(n, "spm")),
        ("Hoogtemeters stijgen", "elevation_gain_m", lambda n: measure(n, "m")),
        ("Hoogtemeters dalen", "elevation_loss_m", lambda n: measure(n, "m")),
        ("Calorieën", "calories_kcal", lambda n: measure(n, "kcal")),
        ("Paslengte", "step_length_m", lambda n: measure(n, "m", 2)),
        ("Grondcontacttijd", "ground_contact_ms", lambda n: measure(n, "ms")),
        ("Verticale oscillatie", "vertical_oscillation_mm", lambda n: measure(n, "mm", 1)),
        ("Verticale ratio", "vertical_ratio_pct", lambda n: measure(n, "%", 1)),
        ("Aeroob trainingseffect", "aerobic_training_effect", lambda n: measure(n, "", 1)),
        ("Anaeroob trainingseffect", "anaerobic_training_effect", lambda n: measure(n, "", 1)),
    )
    if pace is not None:
        values = {**values, "pace_s_per_km": pace}
    readings = {
        key: (label, reading_html(formatter(values[key])))
        for label, key, formatter in specifications
        if key in values
    }
    if load:
        readings["activity_training_load"] = ("Trainingsbelasting", load)
    primary = (
        "distance_m",
        "pace_s_per_km",
        "moving_s" if values.get("moving_s") else "timer_s",
        "heart_rate_bpm",
        "power_w",
        "cadence_spm",
    )
    return readings, primary


def run_detail(
    payload: dict[str, Any],
    zone: ZoneInfo,
    import_status: str,
    comparisons: str = "",
    training: str = "",
    load: str = "",
    classification: Classification | None = None,
    analysis: dict[str, Any] | None = None,
    shortcut: str = "",
    saved_analysis: str = "",
    pace_reference: tuple[float, date, str] | None = None,
    splits: str = "",
    route: str = "",
) -> str:
    run_id = payload["activity_id"]
    classification = classification or Classification()
    title = RUN_NAMES.get(payload["activity_type"], "Hardlopen")
    start = payload["start_time"]
    readings, primary = running_readings(
        {
            key: entry["value"]
            for key, entry in payload["metrics"].items()
            if entry["value"] is not None
        },
        payload["average_pace_s_per_km"]["value"],
        load,
    )
    summary, charts, secondary = activity_sections(
        payload,
        start,
        zone,
        "running",
        analysis,
        readings,
        primary,
        pace_reference,
    )
    confidence = {
        "recorded": "Uit Garmin",
        "inferred": "Afgeleid uit de opname",
        "unknown": "Te weinig aanwijzingen voor een type",
    }[classification.confidence]
    classification_html = (
        f'<p class="insight">{text(CLASSIFICATIONS[classification.kind])} <span class="muted">· <span>{text(confidence)}</span></span></p>'
        if classification.confidence != "unknown"
        else ""
    )
    notes = []
    if "bootstrap_summary" in payload["warnings"]:
        notes.append(
            "Deze oudere hardlooptraining is opgeslagen als samenvatting. Start de import opnieuw om beschikbare rondes en meetpunten op te halen."
        )
    elif payload["partial"]:
        notes.append("Voor deze hardlooptraining zijn deels gegevens beschikbaar.")
    notes.extend(
        text(RUN_WARNINGS.get(warning, f"Waarschuwing: {warning}"))
        for warning in payload["warnings"]
        if warning not in {"bootstrap_summary", "decoupling_ineligible"}
    )
    warnings = (
        f'<ul class="message">{"".join(f"<li>{note}</li>" for note in notes)}</ul>' if notes else ""
    )
    trend_note = (
        f'<p class="muted">{text(RUN_WARNINGS["decoupling_ineligible"])}</p>'
        if "decoupling_ineligible" in payload["warnings"]
        else ""
    )
    history = [
        (
            text(row["days"]),
            text(row["run_count"]),
            distance(row["distance_m"]),
            duration(row["timer_s"]),
        )
        for row in payload["history"]["windows"]
    ]
    trend = payload["trend"]
    trend_view = ""
    if trend:
        halves = [
            (
                label,
                per_km(trend[key]["pace_s_per_km"]),
                measure(trend[key]["heart_rate_bpm"], "bpm"),
            )
            for label, key in (("Eerste helft", "first_half"), ("Tweede helft", "second_half"))
        ]
        trend_view = f'<section class="panel"><h2>Tempo en hartslag</h2>{table(("Segment", "Tempo", "Hartslag"), halves)}'
        trend_view += f'<p class="muted">Ontkoppeling snelheid en hartslag {measure(trend["speed_hr_decoupling_pct"], "%", 1)} · Ontkoppeling vermogen en hartslag {measure(trend["power_hr_decoupling_pct"], "%", 1)}</p></section>'
    comparison = payload["history"]["comparison"]
    comparison_view = ""
    if comparison and comparison["sample_count"]:
        comparison_view = f'<p class="muted">{text(comparison["sample_count"])} vergelijkbare hardlooptrainingen · Mediaan tempo {per_km(comparison["median_pace_s_per_km"])} · Mediaan hartslag {measure(comparison["median_hr_bpm"], "bpm")}</p>'
    return layout(
        title,
        f"""<article class="activity-detail"><div class="heading activity-hero"><div><h1>{text(title)}</h1>
<p class="muted">{text(clock_time(start, zone))}</p>{classification_html}{shortcut}</div></div>
{route}{summary}{saved_analysis}
<details class="activity-actions"><summary>Activiteitopties</summary>
<div class="form-actions"><a class="button secondary" href="/runs/{run_id}">Vernieuwen</a>
<a class="button secondary" href="/health?date={parse_time(start).astimezone(zone).date().isoformat()}">Gezondheid op deze dag</a>
<a class="button secondary" href="/runs/{run_id}.json">JSON downloaden</a>{timeline_link(charts)}</div></details>
{warnings}{training}{splits}{charts}{secondary}{trend_view}{comparisons}{recording_table(payload)}
<details class="panel"><summary>Importstatus en eerder trainingsvolume</summary>{import_status}{trend_note}{table(("Dagen", "Hardlooptrainingen", "Afstand", "Tijd"), history)}{comparison_view}<p class="muted">Garmin-activiteit {text(run_id)}</p></details></article>""",
        route_map=bool(route),
    )


# Files served from the package; the icons and manifest let iOS add the hub to the home screen.
class Dashboard(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self, address: tuple[str, int], config: Config, status: Callable[[], dict[str, Any]]
    ):
        self.config = config
        self.status = status
        self.calendar = CalendarFeed(config, utcnow)
        self.workouts = WorkoutManager(config, lambda: utcnow())
        self.csrf = secrets.token_hex(32)
        self.performance = PagePerformance()
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server: Dashboard

    def handle_one_request(self) -> None:
        token = language.set("nl")
        path_token = request_path.set("/")
        history_token = history_safe_page.set(True)
        theme_token = theme.set("")
        measurement_token = page_request.set(None)
        self.saved_language: str | None = None
        try:
            super().handle_one_request()
        finally:
            page_request.reset(measurement_token)
            theme.reset(theme_token)
            request_path.reset(path_token)
            history_safe_page.reset(history_token)
            language.reset(token)

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        selected, self.saved_language = select_language(
            self.path, self.headers.get("Cookie", ""), get=self.command == "GET"
        )
        language.set(selected)
        request_path.set(self.path)
        history_safe_page.set(self.command == "GET")
        theme.set(select_theme(self.headers.get("Cookie", "")))
        return True

    def setup(self) -> None:
        self.request.settimeout(5)
        super().setup()

    def log_message(self, format: str, *args: object) -> None:
        pass

    def reply(
        self,
        body: bytes | str,
        *,
        status: HTTPStatus = HTTPStatus.OK,
        content_type: str = "text/html; charset=utf-8",
        headers: dict[str, str] | None = None,
        route_tiles: bool = False,
        cache_control: str = "no-store",
    ) -> None:
        html = content_type.startswith("text/html")
        if isinstance(body, str):
            if html:
                body = translate_page(body)
            body = body.encode("utf-8")
        self.send_response_only(status)
        self.send_header("Content-Type", content_type)
        if status != HTTPStatus.NOT_MODIFIED:
            self.send_header("Content-Length", str(len(body)))
        if html:
            self.send_header("Content-Language", language.get())
            if self.saved_language:
                self.send_header(
                    "Set-Cookie",
                    f"{COOKIE_NAME}={self.saved_language}; Path=/; Max-Age=31536000; SameSite=Lax; HttpOnly",
                )
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        # Browsers send a null Origin for form POSTs under no-referrer.
        self.send_header("Referrer-Policy", "same-origin")
        images = "'self' https://tile.openstreetmap.org" if route_tiles else "'self'"
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; style-src 'self'; script-src 'self'; img-src {images}; "
            "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)
        if html and status == HTTPStatus.OK and (request := page_request.get()):
            self.server.performance.record(request, len(body))

    def serve_asset(self, asset: tuple[bytes, str, str, str]) -> None:
        body, content_type, etag, cache_control = asset
        matches = self.headers.get("If-None-Match", "").split(",")
        unchanged = any(value.strip().removeprefix("W/") in {"*", etag} for value in matches)
        self.reply(
            b"" if unchanged else body,
            status=HTTPStatus.NOT_MODIFIED if unchanged else HTTPStatus.OK,
            content_type=content_type,
            headers={"ETag": etag},
            cache_control=cache_control,
        )

    def valid_request(self) -> bool:
        if not HOST.fullmatch(self.headers.get("Host", "")):
            self.reply("Ongeldige dashboardhost.", status=HTTPStatus.BAD_REQUEST)
            return False
        # A local reverse proxy can forward a public hostname and client IP.
        if not private_peer(self.client_address[0]):
            self.reply(HTTPStatus.FORBIDDEN.phrase, status=HTTPStatus.FORBIDDEN)
            return False
        return True

    def do_GET(self) -> None:
        if not self.valid_request():
            return
        if not self.path.startswith("/") or self.path.startswith("//"):
            self.not_found()
            return
        route = urlsplit(self.path)
        category = PAGES.get(route.path)
        if route.path == "/" and {"page", "size", "quality"}.intersection(parse_qs(route.query)):
            category = "activities"
        elif (
            ACTIVITY_PATH.fullmatch(route.path)
            or (run := RUN_PATH.fullmatch(route.path))
            and not run[2]
        ):
            category = "activity"
        if category:
            page_request.set(PageRequest(category))
        try:
            if asset := ASSETS.get(route.path):
                self.serve_asset(asset)
            elif route.path == "/health":
                query = parse_qs(route.query, keep_blank_values=True)
                config = self.server.config
                today = self.summary_today()
                day_value = query.get("date", [today.isoformat()])[0]
                metric = query.get("metric", [""])[0]
                view = query.get("view", [""])[0]
                period: str | int
                first: date | None = None
                coverage: date | None = None
                try:
                    if metric and metric != BODY_COMPOSITION_VIEW and metric not in HEALTH_LABELS:
                        raise ValueError("invalid_health_metric")
                    if view not in {"", "recovery", "sleep"} or (metric and view):
                        raise ValueError("invalid_health_view")
                    if "days" in query and "period" not in query:
                        day, period = health_window(
                            day_value, query["days"][0], today, allow_any_window=True
                        )
                    else:
                        day = date.fromisoformat(day_value)
                        default = "day" if "date" in query or metric else "week"
                        period = query.get("period", [default])[0]
                        if (
                            day.isoformat() != day_value
                            or day > today
                            or period not in {*HISTORY_PERIODS, *ROLLING_DAYS, "archive"}
                        ):
                            raise ValueError("invalid_health_period")
                        coverage = health_history_start(config, metric)
                        start_value = query.get("from", [""])[0]
                        if isinstance(period, str):
                            period = form_period(period, day, start_value, coverage)
                        first = custom_start(period, day, start_value)
                        if period == "all":
                            first = coverage
                except ValueError:
                    self.reply("Kies een geldige datum en periode.", status=HTTPStatus.BAD_REQUEST)
                    return
                self.reply(
                    health_archive(config, day, today, metric)
                    if period == "archive"
                    else health_overview(
                        config,
                        day,
                        period,
                        self.server.csrf,
                        metric,
                        view,
                        first=first,
                        coverage=coverage,
                    )
                )
            elif match := WEEK_PATH.fullmatch(route.path):
                self.show_week(match[1], parse_qs(route.query).get("sport", [""])[0])
            elif route.path == "/summary":
                query = parse_qs(route.query, keep_blank_values=True)
                today = self.summary_today()
                self.show_summary(
                    query.get("period", ["week"])[0],
                    query.get("date", [today.isoformat()])[0],
                    query.get("from", [""])[0],
                    query.get("sport", [""])[0],
                )
            elif route.path == "/performance":
                query = parse_qs(route.query)
                today = self.summary_today()
                day_value = query.get("date", [today.isoformat()])[0]
                config = self.server.config
                kinds: list[sqlite3.Row] = []
                if (config.data / "analyzer.sqlite3").is_file():
                    with open_store(config.data) as store:
                        kinds = store.activity_kinds()
                available = available_sports(kinds)
                default = available[0] if available else "running"
                sport = query.get("sport", [default])[0]
                surface = query.get("surface", [""])[0]
                try:
                    performance_day = date.fromisoformat(day_value)
                    if sport not in ENVIRONMENTS and sport not in available:
                        raise ValueError("invalid_performance_sport")
                    if surface not in ENVIRONMENTS.get(sport, ()):
                        if surface and "sport" not in query:
                            raise ValueError("invalid_performance_view")
                        surface = ""
                    if performance_day.isoformat() != day_value or performance_day > today:
                        raise ValueError("invalid_performance_view")
                    performance_period: str | int = query.get("period", ["rolling90"])[0]
                    if "days" in query and "period" not in query:
                        span = query["days"][0]
                        if span not in {"90", "180", "365", "1096"}:
                            raise ValueError("invalid_performance_period")
                        performance_period = int(span)
                    if (
                        isinstance(performance_period, str)
                        and performance_period not in HISTORY_PERIODS
                    ):
                        raise ValueError("invalid_performance_period")
                    performance_coverage = first_activity_day(config, kinds, sport)
                    start_value = query.get("from", [""])[0]
                    if isinstance(performance_period, str):
                        performance_period = form_period(
                            performance_period, performance_day, start_value, performance_coverage
                        )
                    performance_first = custom_start(
                        performance_period, performance_day, start_value
                    )
                    if performance_period == "all":
                        performance_first = performance_coverage
                except ValueError:
                    self.reply(
                        "Kies een geldige periode en omgeving.", status=HTTPStatus.BAD_REQUEST
                    )
                    return
                self.reply(
                    performance_view(
                        self.server.config,
                        performance_period,
                        performance_day,
                        surface,
                        sport,
                        csrf=self.server.csrf,
                        first=performance_first,
                        coverage=performance_coverage,
                        available=available,
                    )
                )
            elif route.path == "/compare":
                query = parse_qs(route.query, keep_blank_values=True)
                try:
                    view = period_comparison(
                        self.server.config,
                        query.get("period", ["week"])[0],
                        query.get("date", [self.summary_today().isoformat()])[0],
                    )
                except ValueError:
                    self.reply("Kies een geldige datum en periode.", status=HTTPStatus.BAD_REQUEST)
                    return
                self.reply(view)
            elif route.path in {
                "/planner",
                "/planner/request",
                "/planner/workout",
                "/planner/builder",
                "/planner/preferences",
                "/planner/events",
                "/planner/library",
                "/planner/local-workout",
                "/planner/reconcile",
                "/planner/execution",
            }:
                try:
                    self.reply(
                        workout_web.handle_get(
                            self.server.workouts, route.path, route.query, self.server.csrf
                        )
                    )
                except (AppError, ValueError) as exc:
                    self.planner_error(exc)
            elif route.path == "/status":
                query = parse_qs(route.query)
                feedback = ""
                if query.get("details") == ["queued"]:
                    feedback = "Details in wachtrij."
                elif query.get("history") == ["queued"]:
                    feedback = "Import van geschiedenis aangevraagd."
                self.reply(
                    system_status(
                        self.server.config,
                        self.server.status(),
                        self.server.csrf,
                        feedback,
                        workout_web.status_panel(self.server.workouts.status()),
                        self.server.performance,
                    )
                )
            elif route.path in {"/", "/activities"}:
                query = parse_qs(route.query)
                if route.path == "/" and not {"page", "size", "quality"}.intersection(query):
                    config = self.server.config
                    self.reply(
                        athlete_dashboard(
                            config,
                            self.server.calendar,
                            query.get("sync") == ["queued"],
                            self.server.workouts,
                            sport=query.get("sport", [""])[0],
                            kind=query.get("type", [""])[0],
                            csrf=self.server.csrf,
                        )
                    )
                    return
                page = query.get("page", ["1"])[0]
                size = query.get("size", [str(PAGE_SIZES[0])])[0]
                quality = query.get("quality", ["all"])[0]
                sport = query.get("sport", [""])[0]
                sports = history_sports(self.server.config)
                if (
                    not re.fullmatch(r"[1-9][0-9]{0,4}", page)
                    or int(page) > 10000
                    or size not in {str(value) for value in PAGE_SIZES}
                    or quality not in DATA_FILTERS
                    or (sport and sport not in sports)
                ):
                    self.not_found()
                    return
                feedback = (
                    "Garmin-synchronisatie aangevraagd." if query.get("sync") == ["queued"] else ""
                )
                self.reply(
                    overview(
                        self.server.config,
                        int(page),
                        self.server.csrf,
                        feedback,
                        page_size=int(size),
                        data_quality=quality,
                        sport=sport,
                        kind=query.get("type", [""])[0],
                        sports=sports,
                    )
                )
            elif match := RUN_PATH.fullmatch(route.path):
                self.show_run(int(match[1]), download=match[2] == ".json")
            elif match := ACTIVITY_PATH.fullmatch(route.path):
                self.show_activity(int(match[1]))
            else:
                self.not_found()
        except (AppError, OSError, sqlite3.Error, ValueError) as exc:
            self.unavailable(exc)

    def show_run(self, activity_id: int, *, download: bool) -> None:
        data = self.server.config.data
        if activity_id >= 2**63 or not (data / "analyzer.sqlite3").exists():
            self.not_found()
            return
        zone = ZoneInfo(self.server.config.timezone)
        with open_store(data) as store:
            run = store.run_state(activity_id)
            planned_match = ""
            if run is not None and not download and self.server.config.workouts.enabled:
                coach = self.server.workouts
                day = datetime.fromtimestamp(run["started"], coach.zone).date()
                planned_match = workout_web.comparisons(
                    compare_period(store, coach.zone, day, day, utcnow()),
                    activity_id=activity_id,
                )
            listing_error = store.meta("listing_error")
            garmin_retry_at = store.garmin_retry_at()
            analyses = (
                store.training_analysis(activity_id) if run is not None and not download else None
            )
            pace_reference = (
                pace_zone_reference(store, run["started"], zone, analyses)
                if run is not None and run["exported"] and not download
                else None
            )
            chatgpt_analysis = (
                store.activity_analysis(activity_id) if run is not None and not download else None
            )
            route = (
                activity_route_card(store.activity_route(activity_id))
                if run is not None and not download
                else ""
            )
            previous = (
                store.activities_between(run["started"] - 42 * 86400, run["started"])
                if run is not None and not download
                else []
            )
            load = (
                json.loads(run["metrics"] or "{}").get("activity_training_load")
                if run is not None and not download
                else None
            )
            scores = (
                activity_scores(
                    [
                        row
                        for row in store.training_activities(
                            run["started"] - ACTIVITY_LOAD_DAYS * 86400, run["started"]
                        )
                        if row["is_run"]
                    ]
                )
                if run is not None and not download and load is not None
                else []
            )
        if run is None or (download and not run["exported"]):
            self.not_found()
            return
        payload = json.loads(run["payload"]) if run["exported"] else None
        if download:
            self.reply(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                content_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="garmin-run-{activity_id}.json"'
                },
            )
        else:
            load_summary = (
                activity_load_reading(load, run["started"], scores, detail=True)
                if load is not None
                else ""
            )
            now = utcnow().astimezone(zone).date()
            monday = now - timedelta(days=now.weekday())
            if load_summary and datetime.fromtimestamp(run["started"], zone).date() >= monday:
                load_summary += (
                    f'<span class="summary-note"><a href="{text(summary_url("week", now))}#hersteladvies">'
                    "Bekijk je weekbelasting en hersteladvies</a></span>"
                )
            stored_analysis = chatgpt_analysis_panel(
                chatgpt_analysis, zone, self.server.csrf, running=True
            )
            training_pending = (
                training_request_path(data, activity_id).is_file()
                or zone_request_path(data, activity_id).is_file()
            )
            split_entries = activity_split_entries(payload, "running", analyses) if payload else []
            split_view = ""
            if payload and (payload["metrics"]["distance_m"]["value"] or 0) >= 1000:
                refresh = ""
                if (
                    not split_entries
                    and not training_pending
                    and "distance_recording" not in (analyses or {})
                    and (payload["laps"] or payload["time_series"]["bins"])
                ):
                    refresh = f'''<form method="post" action="/runs/{activity_id}/analysis">
<input type="hidden" name="csrf" value="{text(self.server.csrf)}"><button class="secondary" type="submit">Afstandsgegevens ophalen</button></form>'''
                split_view = activity_split_section(split_entries, "running", refresh=refresh)
            training = training_panel(
                activity_id,
                analyses,
                training_pending,
                self.server.csrf,
                zone,
                running=True,
                retry_at=garmin_retry_at,
                fallback_pace=running_pace_chart(split_entries),
                recorded_laps=lap_table(payload) if payload is not None else "",
            )
            status = import_panel(
                run,
                zone,
                self.server.csrf,
                requested=run_retry_path(data, activity_id).is_file(),
                garmin_retry_at=garmin_retry_at,
                listing_error=listing_error,
            )
            if payload is not None:
                classification = classify(
                    run["kind"],
                    {
                        key: item["value"]
                        for key, item in payload["metrics"].items()
                        if item["value"] is not None
                    },
                    analyses,
                )
                self.reply(
                    run_detail(
                        payload,
                        zone,
                        status,
                        similar_runs(payload, previous, zone, classification),
                        planned_match + training,
                        load_summary,
                        classification,
                        analyses,
                        analysis_shortcut(chatgpt_analysis, zone),
                        stored_analysis,
                        pace_reference,
                        split_view,
                        route,
                    ),
                    route_tiles=bool(route),
                )
            else:
                title = RUN_NAMES.get(run["kind"], "Hardlopen")
                started = datetime.fromtimestamp(run["started"], UTC).isoformat()
                metrics = json.loads(run["metrics"] or "{}")
                speed = metrics.get("speed_mps", 0)
                readings, primary = running_readings(
                    metrics, 1000 / speed if speed >= 0.1 else None, load_summary
                )
                summary, _, secondary = activity_sections(
                    None, started, zone, "running", analyses, readings, primary
                )
                self.reply(
                    layout(
                        title,
                        f"""<article class="activity-detail"><div class="heading activity-hero">
<div><h1>{text(title)}</h1><p class="muted">{text(clock_time(started, zone))} · Garmin-activiteit {activity_id}</p>{analysis_shortcut(chatgpt_analysis, zone)}</div>
<a class="button secondary" href="/runs/{activity_id}">Vernieuwen</a></div>{route}{summary}{stored_analysis}{status}{training}{secondary}</article>""",
                        route_map=bool(route),
                    ),
                    route_tiles=bool(route),
                )

    def show_week(self, value: str, sport: str = "") -> None:
        try:
            monday = date.fromisoformat(value)
        except ValueError:
            self.not_found()
            return
        if monday.weekday() != 0 or monday > self.summary_today():
            self.not_found()
            return
        self.show_summary("week", value, sport=sport)

    def summary_today(self) -> date:
        return utcnow().astimezone(ZoneInfo(self.server.config.timezone)).date()

    def show_summary(
        self, period: str, selected: str, from_value: str = "", sport: str = ""
    ) -> None:
        config = self.server.config
        zone = ZoneInfo(config.timezone)
        now = utcnow().astimezone(zone)
        today = now.date()
        sports = history_sports(config)
        if sport and sport not in sports:
            self.not_found()
            return
        earliest = activity_history_start(config, sport)
        try:
            period = form_period(period, date.fromisoformat(selected), from_value, earliest)
            start, end = summary_window(period, selected, today, from_value, earliest)
        except ValueError:
            self.reply("Kies een geldige datum en periode.", status=HTTPStatus.BAD_REQUEST)
            return
        comparable = (end - start).days <= COMPARABLE_DAYS
        long_view = (end - start).days > DEVELOPMENT_DAYS
        rows = []
        cache: Cache = {}
        recovery_cache: Cache | None = {} if period == "week" and start <= today < end else None
        backoff = ""
        sync_result = None
        initialized = False
        weeks = ""
        planned_match = ""
        development_rows: list[sqlite3.Row] = []
        loads: list[sqlite3.Row] = []
        history_start: date | None = None
        current_window, previous_windows = load_windows(period, start, end, now)
        last_day = min(today, end - timedelta(days=1))
        profile = config.athlete
        if (config.data / "analyzer.sqlite3").is_file():
            with open_store(config.data) as store:
                profile = training_profile(config, store)
                first_activity = store.training_history_start()
                if first_activity is not None:
                    history_start = datetime.fromtimestamp(first_activity, zone).date()
                    # Periods longer than a year are not compared with earlier periods.
                    current_window, previous_windows = load_windows(
                        period, start, end, now, history_start if comparable else None
                    )
                rows = store.activities_between(
                    current_window.start.timestamp(),
                    current_window.end.timestamp(),
                )
                if config.workouts.enabled and period in {"week", "month"}:
                    coach = self.server.workouts
                    planned_match = workout_web.comparisons(
                        compare_period(store, coach.zone, start, end - timedelta(days=1), now)
                    )
                if recovery_cache is None:
                    # The period summary only needs daily values, not intraday series.
                    cache = read_health_cache(store, config.timezone, start, last_day, series=False)
                else:
                    recovery_cache = read_health_cache(
                        store,
                        config.timezone,
                        previous_date(today, RECOVERY_BASELINE_DAYS),
                        today,
                        series=False,
                    )
                    cache = {key: entry for key, entry in recovery_cache.items() if key[0] >= start}
                backoff = retry_time(store.garmin_retry_at(), zone)
                sync_result = json.loads(store.meta("health_sync_result") or "null")
                initialized = store.meta("initialized") is not None
                first = current_window.start.timestamp() - ACTIVITY_LOAD_DAYS * 86400
                if previous_windows:
                    first = min(first, previous_windows[-1].start.timestamp())
                loads = store.training_activities(first, current_window.end.timestamp())
                if initialized and period == "week":
                    weeks = weekly_overview(store, zone, sport)
                development_end = current_window.end - timedelta(microseconds=1)
                monday = development_end.date() - timedelta(days=development_end.weekday())
                development_rows = (
                    rows
                    if long_view
                    else store.activities_between(
                        datetime.combine(previous_date(monday, 77), time.min, zone).timestamp(),
                        current_window.end.timestamp(),
                    )
                )
        # Personal load references keep all sports; the selected sport limits the shown totals.
        load_history = activity_scores(loads)
        run_load_history = activity_scores([row for row in loads if row["is_run"]])
        if sport:
            rows = [row for row in rows if in_sport(row, sport)]
            development_rows = [row for row in development_rows if in_sport(row, sport)]
            loads = [row for row in loads if in_sport(row, sport)]
            recovery_cache = None
        development_end = current_window.end - timedelta(microseconds=1)
        queued = {
            activity_id
            for prefix in (ZONE_REQUEST_PREFIX, TRAINING_REQUEST_PREFIX)
            for activity_id, marker in activity_requests(config.data, prefix)
            if marker.is_file()
        }
        pending = sum(row["id"] in queued for row in rows)
        health_pending = health_request_path(
            config.data, last_day, (last_day - start).days + 1
        ).is_file()
        planned = (
            planned_workouts(self.server.calendar.upcoming())
            if config.calendar_url and start <= today < end
            else ""
        )
        planned += planned_match
        self.reply(
            period_detail(
                period,
                start,
                end,
                date.fromisoformat(selected),
                today,
                rows,
                zone,
                cache,
                self.server.csrf,
                pending,
                backoff,
                initialized,
                health_pending,
                sync_result,
                weeks,
                planned,
                load_history,
                run_load_history,
                training_load_panel(
                    period,
                    current_window,
                    previous_windows,
                    loads,
                    history_start,
                    start <= today < end,
                    recovery_cache,
                    sport,
                    comparable=comparable,
                ),
                profile,
                (
                    weekly_charts(
                        development_rows,
                        development_end,
                        start,
                        ongoing=start <= today < end,
                        resolution=chart_resolution(start, last_day),
                    )
                    if long_view
                    else weekly_charts(development_rows, development_end)
                )
                if sport == "running"
                or (not sport and all(row["is_run"] for row in development_rows))
                else sport_charts(
                    development_rows,
                    development_end,
                    start if long_view else None,
                    chart_resolution(start, last_day) if long_view else "week",
                    sport=sport,
                ),
                workload_charts(
                    loads,
                    development_end,
                    f"Alleen {sport_label(sport).lower()}." if sport else "Alle sporten samen.",
                ),
                volume_comparison(loads, current_window, previous_windows, sport),
                week_volume_view(
                    start,
                    zone,
                    development_rows,
                    profile,
                    running_totals(rows)[0],
                    partial=start <= today < end,
                )
                if period == "week" and sport in {"", "running"}
                else "",
                sport=sport,
                sports=sports,
                coverage=earliest,
            )
        )

    def show_activity(self, activity_id: int) -> None:
        config = self.server.config
        if activity_id >= 2**63 or not (config.data / "analyzer.sqlite3").exists():
            self.not_found()
            return
        with open_store(config.data) as store:
            activity = store.activity_summary(activity_id)
            listing_error = store.meta("listing_error")
            garmin_retry_at = store.garmin_retry_at()
            analyses = store.training_analysis(activity_id) if activity is not None else None
            route = (
                activity_route_card(store.activity_route(activity_id))
                if activity is not None
                else ""
            )
            chatgpt_analysis = (
                store.activity_analysis(activity_id) if activity is not None else None
            )
            scores = (
                activity_scores(
                    store.training_activities(
                        activity["started"] - ACTIVITY_LOAD_DAYS * 86400, activity["started"]
                    )
                )
                if activity is not None
                else []
            )
        if activity is None:
            self.not_found()
            return
        zone = ZoneInfo(config.timezone)
        status = import_panel(
            activity,
            zone,
            self.server.csrf,
            requested=run_retry_path(config.data, activity_id).is_file(),
            garmin_retry_at=garmin_retry_at,
            listing_error=listing_error,
            running=False,
        )
        saved_analysis = chatgpt_analysis_panel(
            chatgpt_analysis, zone, self.server.csrf, running=False
        )
        training = training_panel(
            activity_id,
            analyses,
            training_request_path(config.data, activity_id).is_file()
            or zone_request_path(config.data, activity_id).is_file(),
            self.server.csrf,
            zone,
            running=False,
            retry_at=garmin_retry_at,
            sport=stored_sport(activity),
        )
        self.reply(
            activity_detail(
                activity,
                zone,
                status,
                training,
                scores,
                analysis_shortcut(chatgpt_analysis, zone),
                analyses,
                saved_analysis,
                route,
            ),
            route_tiles=bool(route),
        )

    def do_POST(self) -> None:
        if not self.valid_request():
            return
        retry = RETRY_PATH.fullmatch(self.path)
        analysis = ANALYSIS_PATH.fullmatch(self.path)
        remove_analysis = REMOVE_CHATGPT_ANALYSIS_PATH.fullmatch(self.path)
        planner = self.path in {
            "/planner/preview",
            "/planner/change",
            "/planner/approve",
            "/planner/publish",
            "/planner/retry",
            "/planner/replacement-retry",
            "/planner/continue",
            "/planner/preferences",
            "/planner/weekday",
            "/planner/availability",
            "/planner/events-refresh",
            "/planner/calendar-reconcile",
            "/planner/calendar-accept",
            "/planner/association",
            "/planner/remove-occurrence",
            "/planner/delete-workouts",
        }
        if (
            self.path
            not in {
                "/sync",
                "/enrich",
                "/history",
                "/archive",
                "/fitness/profile",
                "/health/update",
                "/health/sync",
                "/summary/zones",
                "/summary/health",
            }
            and retry is None
            and analysis is None
            and remove_analysis is None
            and not planner
        ):
            self.not_found()
            return
        # A reverse proxy can terminate HTTPS before reaching the local HTTP dashboard.
        if not same_dashboard_origin(self.headers["Host"], self.headers.get_all("Origin", [])):
            self.reply("Het verzoek komt niet van dit dashboard.", status=HTTPStatus.FORBIDDEN)
            return
        if (
            self.headers.get_content_type() != "application/x-www-form-urlencoded"
            or self.headers.get("Transfer-Encoding")
        ):
            self.reply(
                "Verstuur het formulier vanaf het dashboard.",
                status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            )
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= (80 * 1024 if planner else FORM_BYTES):
                self.reply(
                    "Het formulier is te groot of leeg.",
                    status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return
            form = parse_qs(
                self.rfile.read(length).decode("ascii"),
                strict_parsing=True,
                max_num_fields=48
                if self.path in {"/planner/preferences", "/planner/weekday"}
                else workout_web.WORKOUT_LIBRARY_LIMIT + 1
                if self.path == "/planner/delete-workouts"
                else 12
                if planner
                else 4
                if self.path in {"/fitness/profile", "/health/sync", "/summary/zones"}
                else 3
                if self.path.startswith("/summary/")
                else 2,
                errors="strict",
                keep_blank_values=True,
            )
            if not hmac.compare_digest(
                form.get("csrf", [""])[0].encode("utf-8"), self.server.csrf.encode("ascii")
            ):
                self.reply(
                    "Vernieuw de pagina voordat je het formulier verstuurt.",
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            if planner:
                try:
                    destination = workout_web.handle_post(self.server.workouts, self.path, form)
                except (AppError, ValueError) as exc:
                    self.planner_error(exc)
                else:
                    self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": destination})
                return
            if self.path == "/enrich":
                self.enrich()
                return
            if self.path == "/history":
                self.request_history(form.get("days", [""])[0])
                return
            if self.path == "/archive":
                self.request_archive()
                return
            if self.path == "/fitness/profile":
                route = urlsplit(form["return_to"][0])
                if route.scheme or route.netloc or route.path not in {"/", "/performance"}:
                    raise ValueError("invalid_fitness_return_url")
                query = urlencode(parse_qsl(route.query, keep_blank_values=True))
                destination = urlunsplit(("", "", route.path, query, "current-fitness"))
                with open_store(self.server.config.data, write=True) as store, store.db:
                    save_vo2_profile(
                        store, form["birth_date"][0], form["sex"][0], self.summary_today()
                    )
                self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": destination})
                return
            if self.path == "/health/update":
                self.request_health(self.summary_today().isoformat(), str(RECENT_HEALTH_DAYS), "")
                return
            if self.path == "/health/sync":
                self.request_health(
                    form.get("date", [""])[0],
                    form.get("days", [""])[0],
                    form.get("metric", [""])[0],
                )
                return
            if self.path in {"/summary/zones", "/summary/health"}:
                self.request_period(
                    form.get("period", [""])[0],
                    form.get("date", [""])[0],
                    zones=self.path == "/summary/zones",
                    from_value=form.get("from", [""])[0],
                )
                return
            if analysis:
                self.request_analysis(int(analysis[2]), running=analysis[1] == "runs")
                return
            if remove_analysis:
                self.remove_chatgpt_analysis(
                    int(remove_analysis[2]), running=remove_analysis[1] == "runs"
                )
                return
            if retry:
                self.request_retry(int(retry[2]), running=retry[1] == "runs")
            else:
                self.request_sync()
        except (KeyError, UnicodeError, ValueError):
            self.reply("Ongeldig formulier.", status=HTTPStatus.BAD_REQUEST)
        except (AppError, OSError, sqlite3.Error) as exc:
            self.unavailable(exc)

    def planner_error(self, error: Exception) -> None:
        code = error.code if isinstance(error, AppError) else "invalid_workout_definition"
        message = text(code)
        if self.path == "/planner/remove-occurrence":
            message = (
                "Deze geplande workout kan niet worden verwijderd."
                if code in {"workout_occurrence_not_managed", "workout_occurrence_not_removable"}
                else f"Verwijderen uit de agenda kon niet worden bevestigd ({text(code)})."
            )
        self.reply(
            workout_web.page(
                f'<h1>Agenda</h1><p class="message" role="alert">{message}</p><a href="/planner">Terug naar de agenda</a>'
            ),
            status=HTTPStatus.BAD_REQUEST,
        )

    def remove_chatgpt_analysis(self, activity_id: int, *, running: bool) -> None:
        data = self.server.config.data
        if activity_id >= 2**63 or not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(data, write=True) as store, store.db:
            activity = (
                store.run_state(activity_id) if running else store.activity_summary(activity_id)
            )
            if activity is None:
                self.not_found()
                return
            store.remove_activity_analysis(activity_id)
        self.reply(
            "",
            status=HTTPStatus.SEE_OTHER,
            headers={"Location": f"/{'runs' if running else 'activities'}/{activity_id}"},
        )

    def enrich(self) -> None:
        data = self.server.config.data
        if not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        if not any((data / name).is_file() for name in (ENRICHMENT_REQUEST, ENRICHMENT_CLAIM)):
            atomic_write(data / ENRICHMENT_REQUEST, "")
        self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": "/status?details=queued"})

    def request_history(self, days: str) -> None:
        if days not in {str(period) for period in HISTORY_WINDOWS}:
            self.reply("Kies een beschikbare periode.", status=HTTPStatus.BAD_REQUEST)
            return
        data = self.server.config.data
        if not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(data) as store:
            if store.meta("initialized") is None:
                self.reply("Wacht tot de eerste import klaar is.", status=HTTPStatus.CONFLICT)
                return
        request = history_request_path(data, int(days))
        if not request.is_file():
            atomic_write(request, "")
        self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": "/status?history=queued"})

    def request_archive(self) -> None:
        data = self.server.config.data
        if not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(data) as store:
            if store.meta("initialized") is None:
                self.reply("Wacht tot de eerste import klaar is.", status=HTTPStatus.CONFLICT)
                return
            finished = json.loads(store.meta("archive_result") or "{}").get("state") == "complete"
        if not finished:
            try:
                (data / ARCHIVE_REQUEST).touch(exist_ok=False)
            except FileExistsError:
                pass
        self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": "/status#archive"})

    def request_sync(self) -> None:
        data = self.server.config.data
        if not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(data) as store:
            if store.meta("initialized") is None:
                self.reply("Wacht tot de eerste import klaar is.", status=HTTPStatus.CONFLICT)
                return
        if not any((data / name).is_file() for name in (SYNC_REQUEST, SYNC_CLAIM)):
            atomic_write(data / SYNC_REQUEST, "")
        self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": "/?sync=queued"})

    def request_health(self, day: str, period: str, metric: str) -> None:
        config = self.server.config
        today = utcnow().astimezone(ZoneInfo(config.timezone)).date()
        end, view_days = health_window(
            day, str(RECENT_HEALTH_DAYS) if period == "1" else period, today
        )
        if metric and metric not in HEALTH_LABELS:
            raise ValueError("invalid_health_metric")
        days = 1 if period == "1" else view_days
        if not (config.data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(config.data) as store:
            if store.meta("initialized") is None:
                self.reply("Wacht tot de eerste import klaar is.", status=HTTPStatus.CONFLICT)
                return
        marker = health_request_path(config.data, end, days)
        if not marker.is_file():
            atomic_write(marker, "")
        self.reply(
            "",
            status=HTTPStatus.SEE_OTHER,
            headers={"Location": health_url(end, "day" if days == 1 else view_days, metric)},
        )

    def request_analysis(self, activity_id: int, *, running: bool) -> None:
        data = self.server.config.data
        if activity_id >= 2**63 or not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(data) as store:
            row = store.run_state(activity_id) if running else store.activity_summary(activity_id)
        if row is None:
            self.not_found()
            return
        marker = training_request_path(data, activity_id)
        if not marker.is_file():
            atomic_write(marker, "")
        path = "runs" if running else "activities"
        self.reply(
            "",
            status=HTTPStatus.SEE_OTHER,
            headers={"Location": f"/{path}/{activity_id}#training-analysis"},
        )

    def request_period(
        self, period: str, selected: str, *, zones: bool, from_value: str = ""
    ) -> None:
        today = self.summary_today()
        config = self.server.config
        earliest = activity_history_start(config) if period == "all" else None
        start, end = summary_window(period, selected, today, from_value, earliest)
        if zones and (end - start).days > COMPARABLE_DAYS:
            # Bulk zone refreshes stay limited to a year of activities.
            raise ValueError("invalid_zone_window")
        if not (config.data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(config.data) as store:
            if store.meta("initialized") is None:
                self.reply("Wacht tot de eerste import klaar is.", status=HTTPStatus.CONFLICT)
                return
            if zones:
                zone = ZoneInfo(config.timezone)
                rows = store.activities_between(
                    datetime.combine(start, time.min, zone).timestamp(),
                    datetime.combine(end, time.min, zone).timestamp(),
                )
        if zones:
            for row in rows:
                marker = zone_request_path(config.data, row["id"])
                missing_friel = row["is_run"] and not has_friel_time(saved_friel(row))
                if (
                    (activity_zones(row) is None or missing_friel)
                    and not marker.exists()
                    and not training_request_path(config.data, row["id"]).exists()
                ):
                    atomic_write(marker, "")
        else:
            last_day = min(today, end - timedelta(days=1))
            if (last_day - start).days + 1 > max(HEALTH_WINDOWS):
                raise ValueError("invalid_health_window")
            marker = health_request_path(config.data, last_day, (last_day - start).days + 1)
            if not marker.is_file():
                atomic_write(marker, "missing")
        fragment = "#zone-time" if zones else "#period-health"
        self.reply(
            "",
            status=HTTPStatus.SEE_OTHER,
            headers={
                "Location": summary_url(
                    period,
                    start if period in CALENDAR_PERIODS else date.fromisoformat(selected),
                    start=start,
                )
                + fragment
            },
        )

    def request_retry(self, activity_id: int, *, running: bool) -> None:
        data = self.server.config.data
        if activity_id >= 2**63 or not (data / "analyzer.sqlite3").is_file():
            self.not_found()
            return
        with open_store(data) as store:
            activity = (
                store.run_state(activity_id) if running else store.activity_summary(activity_id)
            )
        if activity is None or not activity["retryable"]:
            self.not_found()
            return
        marker = run_retry_path(data, activity_id)
        if not marker.is_file():
            atomic_write(marker, "")
        path = "runs" if running else "activities"
        self.reply("", status=HTTPStatus.SEE_OTHER, headers={"Location": f"/{path}/{activity_id}"})

    def not_found(self) -> None:
        self.reply(
            layout(
                "Pagina niet gevonden",
                '<h1>Pagina niet gevonden</h1><a href="/">Terug naar het overzicht</a>',
            ),
            status=HTTPStatus.NOT_FOUND,
        )

    def unavailable(self, error: Exception) -> None:
        code = operational_error_code(error)
        LOG.warning("dashboard %s data unavailable (%s)", self.command, code)
        self.reply(
            layout(
                "Gegevens niet beschikbaar",
                f'<h1>Gegevens tijdelijk niet beschikbaar</h1><p>Fout <code>{text(code)}</code></p><a href="/">Terug naar het overzicht</a>',
            ),
            status=HTTPStatus.SERVICE_UNAVAILABLE,
        )


def serve(
    config: Config,
    port: int,
    container: bool,
    stop: threading.Event,
    status: Callable[[], dict[str, Any]],
) -> None:
    if not 1 <= port <= 65535:
        raise AppError("invalid_dashboard_port")
    with Dashboard(("0.0.0.0" if container else "127.0.0.1", port), config, status) as server:
        server.timeout = 0.25
        print(f"Dashboard listening on port {port}", flush=True)
        while not stop.is_set():
            server.handle_request()
