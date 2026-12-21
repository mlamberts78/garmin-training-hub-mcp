from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from html import escape
from importlib.resources import files
from itertools import pairwise
from math import cos, pi, sin
from sqlite3 import Row
from statistics import median
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit
from zoneinfo import ZoneInfo

from markdown_it import MarkdownIt

from .config import AthleteProfile
from .dashboard_language import language, language_url, request_path, theme, translate
from .intelligence import Distribution, assess_distribution
from .sports import PACE_METRES
from .util import calendar_period_start, compact, iso_timestamp
from .web_assets import asset_url

NUMBER_SEPARATORS = str.maketrans(",.", ".,")
ANALYSIS_MARKDOWN = MarkdownIt("js-default").disable(["link", "autolink", "image"])
PERIOD_CHOICES = {
    "day": "Dag",
    "week": "Week",
    "month": "Maand",
    "year": "Jaar",
    "rolling7": "Laatste 7 dagen",
    "rolling30": "Laatste 30 dagen",
    "rolling90": "Laatste 90 dagen",
}
ROLLING_DAYS = {"rolling7": 7, "rolling30": 30, "rolling90": 90, "rolling28": 28, "weeks12": 84}
# Rolling periods measured in calendar months, so leap days and month lengths stay exact.
ROLLING_MONTHS = {"months6": 6, "months12": 12, "years2": 24, "years3": 36}
# Historical pages also offer longer periods; the calendar and comparison keep PERIOD_CHOICES.
HISTORY_PERIODS = {
    **PERIOD_CHOICES,
    "months6": "Laatste 6 maanden",
    "months12": "Laatste 12 maanden",
    "years2": "Laatste 2 jaar",
    "years3": "Laatste 3 jaar",
    "all": "Alle historie",
    "custom": "Aangepaste periode",
}
MAX_CUSTOM_DAYS = 7305  # Twenty years keeps a typed range bounded; "all" follows stored data.
# Inclusive period lengths up to which charts use daily, weekly and monthly resolution.
RESOLUTION_LIMITS = (("day", 370), ("week", 1100), ("month", 3700))
RESOLUTION_LABELS = {"day": "per dag", "week": "per week", "month": "per maand", "year": "per jaar"}


ZONE_NAMES = ("Herstel", "Duur", "Tempo", "Drempel", "Hoge intensiteit")


DISTRIBUTION_STATUS = {
    "insufficient": (
        "Onvoldoende gegevens voor advies",
        "unrated",
        "",
    ),
    "race": (
        "Wedstrijd in deze periode",
        "low",
        "Wedstrijdinspanning kan de verdeling van deze periode vertekenen.",
    ),
    "provisional": (
        "Voorlopige verdeling",
        "low",
        "",
    ),
    "estimated": (
        "Verdeling op basis van geschatte drempels",
        "low",
        "",
    ),
    "mostly_easy": (
        "Overwegend rustig",
        "low",
        "Het gemeten rustige aandeel ligt boven je richtbereik.",
    ),
    "balanced": (
        "In balans met je doel",
        "typical",
        "",
    ),
    "more_easy": (
        "Meer rustige training aanbevolen",
        "high",
        "Een groot deel van de intensievere tijd ligt in tempozone Z3. Houd geplande rustige lopen in Z1–Z2.",
    ),
    "higher": (
        "Intensiever dan gepland",
        "high",
        "Er is meer tijd in Z4–Z5 opgenomen. Bekijk of dat past bij je geplande kwaliteitstrainingen.",
    ),
}


def text(value: object) -> str:
    return escape(str(value))


def verbatim(value: object) -> str:
    escaped = text(value)
    return f'<span translate="no">{escaped}</span>' if language.get() == "en" else escaped


def duration(value: float | None) -> str:
    if value is None:
        return "—"
    hours, seconds = divmod(round(value), 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def format_number(value: float, decimals: int = 0) -> str:
    formatted = f"{value:,.{decimals}f}"
    return formatted.translate(NUMBER_SEPARATORS) if language.get() == "nl" else formatted


def measure(value: float | None, unit: str, decimals: int = 0) -> str:
    return "—" if value is None else f"{format_number(value, decimals)} {translate(unit)}".rstrip()


def distance(value: float | None) -> str:
    return measure(value / 1000 if value is not None else None, "km", 2)


def per_km(value: float | None) -> str:
    return "—" if value is None else f"{duration(value)} /km"


RUN_NAMES = {
    "running": "Hardlopen",
    "road_running": "Hardlopen op de weg",
    "trail_running": "Trailrun",
    "treadmill_running": "Hardlopen op de loopband",
    "track_running": "Hardlopen op de atletiekbaan",
    "indoor_track_running": "Hardlopen op een indoorbaan",
    "virtual_run": "Virtueel hardlopen",
    "ultra_run": "Ultrahardlopen",
}
ACTIVITY_NAMES = {
    "walking": "Wandelen",
    "indoor_walking": "Binnen wandelen",
    "hiking": "Trektocht",
    "cycling": "Fietsen",
    "road_biking": "Wielrennen",
    "gravel_cycling": "Gravelfietsen",
    "mountain_biking": "Mountainbiken",
    "indoor_cycling": "Binnen fietsen",
    "virtual_ride": "Virtueel fietsen",
    "e_bike_fitness": "Elektrisch fietsen",
    "e_bike_mountain": "Elektrisch mountainbiken",
    "cyclocross": "Veldrijden",
    "bmx": "BMX",
    "downhill_biking": "Downhill mountainbiken",
    "recumbent_cycling": "Ligfietsen",
    "track_cycling": "Baanwielrennen",
    "swimming": "Zwemmen",
    "lap_swimming": "Zwembadzwemmen",
    "open_water_swimming": "Openwaterzwemmen",
    "rowing": "Roeien",
    "indoor_rowing": "Binnen roeien",
    "outdoor_rowing": "Buiten roeien",
    "speed_walking": "Snelwandelen",
    "strength_training": "Krachttraining",
    "fitness_equipment": "Fitness",
    "indoor_cardio": "Cardiotraining",
    "yoga": "Yoga",
    "pilates": "Pilates",
    "elliptical": "Crosstrainer",
    "stair_climbing": "Traplopen",
    "hiit": "Intervaltraining",
    "training": "Training",
    "multisport": "Multisport",
    "triathlon": "Triatlon",
    "skiing": "Skiën",
    "resort_skiing": "Skiën op de piste",
    "snowboarding": "Snowboarden",
    "golf": "Golf",
    "tennis": "Tennis",
    "paddling": "Peddelen",
    "kayaking": "Kajakken",
    "stand_up_paddleboarding": "Suppen",
    "other": "Overige activiteit",
}


def sport_label(key: str) -> str:
    """Use a readable Garmin type name even when there is no local translation."""
    return RUN_NAMES.get(key) or ACTIVITY_NAMES.get(key) or key.replace("_", " ").capitalize()


def activity_name(kind: str) -> str:
    return sport_label(kind)


MONTHS = (
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
)
WEEKDAYS = ("maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag")
ENGLISH_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
ENGLISH_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def weekday_name(day: date) -> str:
    return (ENGLISH_WEEKDAYS if language.get() == "en" else WEEKDAYS)[day.weekday()]


def display_date(day: date, *, include_year: bool = True) -> str:
    month = ENGLISH_MONTHS if language.get() == "en" else MONTHS
    label = f"{day.day} {month[day.month - 1]}"
    return f"{label} {day.year}" if include_year else label


def short_date(day: date, reference: date) -> str:
    """Name a date without its year when it falls in the year of the reference date."""
    return display_date(day, include_year=day.year != reference.year)


def display_range(start: date, end: date) -> str:
    # A range within one month names the month once, such as "7–13 december 2026".
    if (start.year, start.month) == (end.year, end.month) and start != end:
        return f"{start.day}–{display_date(end)}"
    first = display_date(start, include_year=start.year != end.year)
    return f"{first} – {display_date(end)}"


def shift_months(day: date, months: int) -> date:
    """Move by calendar months, clamping to the last day of shorter months."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def period_bounds(period: str | int, day: date, start: date | None = None) -> tuple[date, date]:
    """Return local calendar bounds with an exclusive end date.

    ``start`` is the first day of a custom range or the earliest stored observation for "all".
    """
    days = period if isinstance(period, int) else ROLLING_DAYS.get(period)
    if days is not None:
        first = date.fromordinal(max(1, day.toordinal() - days + 1))
        return first, day + timedelta(days=1)
    if period in ROLLING_MONTHS:
        return shift_months(day, -ROLLING_MONTHS[period]) + timedelta(days=1), day + timedelta(
            days=1
        )
    if period in {"all", "custom"}:
        return min(start or day, day), day + timedelta(days=1)
    if period == "day":
        return day, day + timedelta(days=1)
    if period == "week":
        first = calendar_period_start(day, period)
        return first, first + timedelta(days=7)
    if period == "month":
        first = calendar_period_start(day, period)
        return first, (first + timedelta(days=32)).replace(day=1)
    if period == "year":
        return date(day.year, 1, 1), date(day.year + 1, 1, 1)
    raise ValueError("invalid_period")


def custom_start(period: str | int, day: date, value: str) -> date | None:
    """Validate the inclusive start of a custom range; other periods ignore it."""
    if period != "custom":
        return None
    start = date.fromisoformat(value) if value else date.fromordinal(max(1, day.toordinal() - 27))
    if (value and start.isoformat() != value) or not 0 <= (day - start).days < MAX_CUSTOM_DAYS:
        raise ValueError("invalid_custom_period")
    return start


def chart_resolution(start: date, end: date) -> str:
    """Daily points for up to a year, then weekly, monthly or yearly buckets (inclusive end)."""
    days = (end - start).days + 1
    return next((name for name, limit in RESOLUTION_LIMITS if days <= limit), "year")


def bucket_start(day: date, resolution: str) -> date:
    if resolution == "week":
        return day - timedelta(days=day.weekday())
    if resolution == "month":
        return day.replace(day=1)
    if resolution == "year":
        return day.replace(month=1, day=1)
    return day


def bucket_label(day: date, resolution: str) -> str:
    if resolution == "week":
        return f"Week {day.isocalendar().week} · {display_date(day)}"
    if resolution == "month":
        return display_month(day)
    if resolution == "year":
        return str(day.year)
    return display_date(day)


def resample(
    days: Sequence[date], values: Sequence[float | None], resolution: str, how: str = "mean"
) -> tuple[list[date], list[float | None], list[int]]:
    """Aggregate a daily series into calendar buckets without inventing missing readings.

    ``how`` is "sum", "mean", "median", "max" or "last". Buckets without a reading stay empty
    and each bucket reports how many readings it contains.
    """
    if resolution == "day":
        return list(days), list(values), [int(value is not None) for value in values]
    groups: dict[date, list[float]] = {}
    for day, value in zip(days, values, strict=True):
        readings = groups.setdefault(bucket_start(day, resolution), [])
        if value is not None:
            readings.append(value)
    combinations: dict[str, Callable[[list[float]], float]] = {
        "sum": sum,
        "mean": lambda items: sum(items) / len(items),
        "median": median,
        "max": max,
        "last": lambda items: items[-1],
    }
    combine = combinations[how]
    return (
        list(groups),
        [round(combine(items), 3) if items else None for items in groups.values()],
        [len(items) for items in groups.values()],
    )


def period_label(period: str | int, start: date, stop: date) -> str:
    """Name the selected period compactly, such as "Week 49 · 30 november – 6 december 2026"."""
    end = stop - timedelta(days=1)
    if period == "week":
        return f"Week {start.isocalendar().week} · {display_range(start, end)}"
    if period == "month":
        return display_month(start)
    if period == "year":
        return str(start.year)
    if period in ROLLING_MONTHS or period in {"all", "custom"}:
        dates = display_date(start) if start == end else display_range(start, end)
        return f"{HISTORY_PERIODS[str(period)]} · {dates}"
    if start == end:
        return f"{weekday_name(start).capitalize()} {display_date(start)}"
    return display_range(start, end)


def period_picker(
    path: str,
    period: str | int,
    selected: date,
    today: date,
    bounds: tuple[date, date] | None,
    *,
    filters: Mapping[str, str] | None = None,
    fields: Mapping[str, str] | None = None,
    actions: str = "",
    allow_future: bool = False,
    choices: Mapping[str, str] = PERIOD_CHOICES,
    coverage: date | None = None,
) -> str:
    """Period shortcuts, previous and next navigation and a date form.

    With the history choices the form selects any period or an inclusive custom range.
    ``coverage`` is the first stored observation; an earlier period start is explained.
    """
    filters = {name: value for name, value in (filters or {}).items() if value}
    fields = fields or {}
    if "custom" in choices and bounds is not None:
        return range_picker(
            path, period, selected, today, bounds, filters, fields, actions, coverage
        )

    def url(key: str | int, day: date | None, first: date | None = None) -> str:
        params = {"date": day.isoformat()} if day else {}
        params["days" if isinstance(key, int) else "period"] = str(key)
        if key == "custom" and first is not None:
            params["from"] = first.isoformat()
        params.update(filters)
        return text(f"{path}?{urlencode(params)}")

    active = next((key for key, days in ROLLING_DAYS.items() if days == period), period)
    tabs = "".join(
        f'<a href="{url(key, selected)}" data-period="{key}"{' aria-current="page"' if key == active else ""}>{label}</a>'
        for key, label in PERIOD_CHOICES.items()
    )
    line = ""
    if bounds is not None:
        start, stop = bounds
        length = stop - start
        previous = start - timedelta(days=1) if start > date.min else None
        next_day = stop
        if isinstance(period, int) or period in ROLLING_DAYS or period == "custom":
            next_day = selected + length
        elif period in ROLLING_MONTHS:
            next_day = shift_months(selected, ROLLING_MONTHS[period])
        if not allow_future and stop <= today:
            next_day = min(next_day, today)

        def link(label: str, day: date | None, *, available: bool = True) -> str:
            if not available:
                return f'<button type="button" class="secondary" disabled>{label}</button>'
            first = None
            if period == "custom":
                # A custom range keeps its length when moving to the previous or next range.
                end = day or today
                first = date.fromordinal(max(1, end.toordinal() - length.days + 1))
            return f'<a class="button secondary" href="{url(period, day, first)}">{label}</a>'

        navigation = (
            link("Vorige", previous, available=previous is not None and period != "all")
            + f'<strong class="period-current">{period_label(period, start, stop)}</strong>'
            + link(
                "Volgende", next_day, available=(allow_future or stop <= today) and period != "all"
            )
            + link("Vandaag", None)
        )
        latest = "" if allow_future else f' max="{today.isoformat()}"'
        hidden = "".join(
            f'<input type="hidden" name="{text(name)}" value="{text(value)}">'
            for name, value in filters.items()
            if name not in fields
        )
        parameter = "days" if isinstance(period, int) else "period"
        form = f"""<form class="controls" action="{text(path)}"><input type="hidden" name="{parameter}" value="{text(period)}">{hidden}
<label>Datum <input type="date" name="date" value="{selected.isoformat()}"{latest} required></label>{"".join(fields.values())}
<button class="secondary" type="submit">Tonen</button></form>"""
        line = f"""<div class="period-picker-line">
<nav class="period-navigation" aria-label="Periodenavigatie">{navigation}</nav>
{form}</div>"""
    extra = f'<div class="period-picker-actions">{actions}</div>' if actions else ""
    if bounds is not None and coverage is not None and bounds[0] < coverage:
        extra += (
            f'<p class="muted chart-note period-coverage">Opgeslagen gegevens beginnen op '
            f"{display_date(coverage)}.</p>"
        )
    return f"""<section class="panel period-picker" aria-labelledby="period-picker-title">
<h2 id="period-picker-title" class="visually-hidden">Periode en datum kiezen</h2>{line}
<nav class="tabs" aria-label="Periode">{tabs}</nav>{extra}</section>"""


RANGE_CHIPS = (
    ("rolling7", "7 d"),
    ("rolling30", "30 d"),
    ("rolling90", "90 d"),
    ("months6", "6 m"),
    ("months12", "1 j"),
    ("years2", "2 j"),
    ("years3", "3 j"),
    ("all", "Alles"),
    ("custom", "Aangepast"),
)
CALENDAR_PERIODS = ("day", "week", "month", "year")
# Ranges that phones show directly; the other periods sit behind "Meer".
QUICK_RANGES = frozenset({"rolling7", "rolling30", "rolling90", "months12"})


def range_picker(
    path: str,
    period: str | int,
    selected: date,
    today: date,
    bounds: tuple[date, date],
    filters: Mapping[str, str],
    fields: Mapping[str, str],
    actions: str,
    coverage: date | None,
) -> str:
    """Shared history shortcuts, calendar menu and whole-period navigation."""
    start, stop = bounds
    last = min(stop - timedelta(days=1), today)
    # Legacy day spans map to their shortcut; other unlisted spans count as a custom range.
    current = next((key for key, days in ROLLING_DAYS.items() if days == period), period)
    if current not in HISTORY_PERIODS:
        current = "custom"

    def url(key: str, day: date | None, first: date | None = None) -> str:
        params = {"date": day.isoformat()} if day else {}
        params["period"] = key
        if key == "custom" and first is not None:
            params["from"] = first.isoformat()
        params.update(filters)
        return text(f"{path}?{urlencode(params)}")

    def chip(key: str, label: str, href: str) -> str:
        state = ' aria-current="page"' if key == current else ""
        kind = "period-chip" if key in QUICK_RANGES else "period-chip period-extra"
        if key == "custom":
            kind += " period-custom"
        return f'<a class="{kind}" href="{href}" aria-label="{HISTORY_PERIODS[key]}"{state}>{label}</a>'

    ranges = "".join(
        chip(key, label, url(key, last, start) if key == "custom" else url(key, selected))
        for key, label in RANGE_CHIPS
    )
    other = current not in QUICK_RANGES and current not in CALENDAR_PERIODS
    description = f"Meer perioden ({HISTORY_PERIODS[str(current)]})" if other else "Meer perioden"
    toggle = (
        '<button type="button" class="period-chip period-toggle" aria-expanded="false" '
        f'aria-controls="period-picker" aria-label="{description}"'
        f"{' data-selected' if other else ''}>{dict(RANGE_CHIPS)[str(current)] if other else 'Meer'}"
        '<span class="period-toggle-mark" aria-hidden="true">▾</span></button>'
    )
    calendar = "".join(
        chip(key, PERIOD_CHOICES[key], url(key, selected)) for key in CALENDAR_PERIODS
    )
    calendar_label = PERIOD_CHOICES[str(current)] if current in CALENDAR_PERIODS else "Kalender"
    navigation = ""
    if current != "all":
        length = stop - start
        previous = start - timedelta(days=1) if start > date.min else None
        if current in CALENDAR_PERIODS:
            later = stop
        elif current in ROLLING_MONTHS:
            months = ROLLING_MONTHS[str(current)]
            later = shift_months(last, months)
            # Restore month ends after a shorter month, including leap years.
            if last.day == monthrange(last.year, last.month)[1]:
                later = later.replace(day=monthrange(later.year, later.month)[1])
        else:
            later = last + length

        def step(label: str, day: date | None, *, reset: bool = False) -> str:
            first = None
            if current == "custom" and day:
                if day.toordinal() < length.days:
                    day = None
                else:
                    first = day - timedelta(days=length.days - 1)
            if day is None or day > today:
                return f'<button type="button" class="secondary" disabled>{label}</button>'
            target = None if reset and first is None else day
            return (
                f'<a class="button secondary" href="{url(str(current), target, first)}">{label}</a>'
            )

        navigation = (
            '<span class="period-steps">'
            + step("Vorige", previous)
            + step("Volgende", later)
            + step("Vandaag", today, reset=True)
            + "</span>"
        )
    hidden = "".join(
        f'<input type="hidden" name="{text(name)}" value="{text(value)}">'
        for name, value in filters.items()
        if name not in fields
    )
    days = (stop - start).days
    label = (
        period_label(current, start, stop)
        if current in {"day", "week"}
        else display_date(start)
        if days == 1
        else display_range(start, stop - timedelta(days=1))
    )
    count = "1 dag" if days == 1 else f"{format_number(days)} dagen"
    notes = ""
    if coverage is not None and start < coverage:
        notes = (
            '<span class="muted period-coverage">Opgeslagen gegevens beginnen op '
            f"{display_date(coverage)}.</span>"
        )
    if actions or notes:
        menu_label = "Acties" if actions else "Meer"
        actions = f'<details class="planner-views period-actions"><summary>{menu_label}</summary><nav aria-label="{menu_label}">{actions}{notes}</nav></details>'
    custom = " data-custom" if current == "custom" else ""
    maximum = today.isoformat()
    dates = f'<input type="hidden" name="date" value="{selected.isoformat()}">'
    if custom:
        dates = f"""<label class="period-date">Vanaf <input type="date" name="from" value="{start.isoformat()}" max="{maximum}" required></label>
<label class="period-date">Tot en met <input type="date" name="date" value="{last.isoformat()}" max="{maximum}" required></label>
<button type="submit">Tonen</button>"""
    return f"""<section class="panel period-picker range-picker" id="period-picker" aria-labelledby="period-picker-title"{custom}>
<h2 id="period-picker-title" class="visually-hidden">Gekozen periode</h2>
<div class="period-row"><nav class="period-chips" aria-label="Periode">{ranges}{toggle}</nav>
<details class="planner-views period-calendar"><summary>{calendar_label}</summary><nav aria-label="Kalenderperiode">{calendar}</nav></details>{navigation}</div>
<div class="period-row"><p class="period-summary"><span>{label}</span> · <span>{count}</span></p>
<form class="period-form" action="{text(path)}"><input type="hidden" name="period" value="{text(current)}">{hidden}{dates}{"".join(fields.values())}</form>
{actions}</div></section>"""


def form_period(period: str, day: date, value: str, earliest: date | None = None) -> str:
    """A submitted start date that differs from the preset's own start selects a custom range."""
    if not value or period == "custom" or period not in HISTORY_PERIODS:
        return period
    try:
        start = period_bounds(period, day, earliest)[0]
    except ValueError:
        return period
    return period if start.isoformat() == value else "custom"


def display_month(day: date) -> str:
    months = ENGLISH_MONTHS if language.get() == "en" else MONTHS
    return f"{months[day.month - 1].capitalize()} {day.year}"


def clock_time(value: str | None, zone: ZoneInfo) -> str:
    if not value:
        return "—"
    when = datetime.fromisoformat(value).astimezone(zone)
    return f"{display_date(when.date())}, {when:%H:%M %Z}"


COACHING_RELATIONS = {
    "upcoming": "Komende week",
    "month": "Maandupdate",
    "previous": "Eerdere update",
}


def coaching_period(update: Row) -> str:
    """Label the training period a coaching update applies to."""
    start = date.fromisoformat(update["period_start"])
    if update["period"] == "month":
        return f"<strong>{display_month(start)}</strong>"
    end = start + timedelta(days=6)
    return (
        f"<strong>Week {start.isocalendar().week}</strong> "
        f'<span class="muted">{display_range(start, end)}</span>'
    )


def coaching_update_panel(
    update: Row | None,
    zone: ZoneInfo,
    *,
    calendar_link: bool = False,
    relation: str = "",
    collapsible: bool = False,
) -> str:
    if update is None:
        return ""
    link = ""
    if calendar_link:
        url = text(f"/planner?period={update['period']}&date={update['period_start']}")
        link = f'<a href="{url}">Volledige update in agenda</a>'
    context = COACHING_RELATIONS.get(relation, "")
    label = f'<span class="pill">{context}</span> ' if context else ""
    return update_panel(
        update,
        zone,
        "Coachupdate",
        link=link,
        label=label,
        collapsible=collapsible,
    )


def health_update_panel(update: Row | None, zone: ZoneInfo, *, collapsible: bool = False) -> str:
    if update is None:
        return ""
    link = ""
    if collapsible:
        url = text(f"/health?period=week&date={update['period_start']}#health-update")
        link = f'<a href="{url}">Naar gezondheid</a>'
    return update_panel(
        update,
        zone,
        "Gezondheidsupdate",
        link=link,
        collapsible=collapsible,
        section_id="health-update",
    )


def update_panel(
    update: Row,
    zone: ZoneInfo,
    heading: str,
    *,
    link: str = "",
    label: str = "",
    section_id: str = "",
    collapsible: bool = False,
) -> str:
    """Render an update; a collapsible one starts closed behind a "Lezen" row."""
    updated = iso_timestamp(update["updated_at"])
    anchor = f' id="{text(section_id)}"' if section_id else ""
    content = f'<div class="chatgpt-analysis-content" translate="no">{ANALYSIS_MARKDOWN.render(update["markdown"])}</div>'
    if collapsible:
        return f"""<details class="panel coaching-update" data-collapsible{anchor}>
<summary><span class="update-title"><h2>{heading}</h2><span class="coaching-period">{label}{coaching_period(update)}</span></span>
<span class="update-toggle" aria-hidden="true"><span class="when-closed">Lezen</span><span class="when-open">Verbergen</span></span></summary>
<p class="muted chart-note">Bijgewerkt <time datetime="{updated}">{clock_time(updated, zone)}</time></p>{content}{link}
</details>"""
    return f"""<section class="panel coaching-update"{anchor}>
<div class="heading"><div><h2>{heading}</h2>
<p class="coaching-period">{label}{coaching_period(update)}</p>
<p class="muted chart-note">Bijgewerkt <time datetime="{updated}">{clock_time(updated, zone)}</time></p></div>{link}</div>
{content}
</section>"""


def days_until(days: int) -> str:
    if days == 0:
        return "vandaag"
    if days == 1:
        return "morgen"
    weeks = f" · {days // 7} wk" if days >= 14 else ""
    return f"over {days} dagen{weeks}"


def activity_rate(speed: float | None, sport: str) -> str:
    if speed is None:
        return "—"
    if metres := PACE_METRES.get(sport):
        if speed < 0.1:
            return "—"
        unit = "/km" if metres == 1000 else f"/{metres} m"
        return f"{duration(metres / speed)} {unit}"
    return measure(speed * 3.6, "km/u", 1)


def activity_measurements(sport: str, metrics: dict[str, Any]) -> list[tuple[str, str]]:
    """Return the labelled summary values available for one stored activity, by sport."""
    seconds = metrics.get("timer_s")
    metres = metrics.get("distance_m")
    speed = metrics.get("speed_mps")
    if speed is None and seconds and metres:
        speed = metres / seconds
    items = [
        ("Afstand", distance(metres) if metres is not None else ""),
        ("Duur", duration(seconds) if seconds is not None else ""),
    ]
    if sport == "rowing":
        items.reverse()
    if sport != "other":
        label = "Tempo" if sport in PACE_METRES else "Snelheid"
        items.append((label, activity_rate(speed, sport)))
    heart = metrics.get("heart_rate_bpm")
    items.append(("Hartslag", measure(heart, "bpm") if heart else ""))
    if sport == "cycling":
        items.append(("Vermogen", measure(metrics.get("power_w"), "W")))
    elif sport == "rowing":
        items.append(("Slagfrequentie", measure(metrics.get("stroke_rate_spm"), "spm")))
    return [(label, value) for label, value in items if value and value != "—"]


def activity_metrics(sport: str, metrics: dict[str, Any]) -> list[str]:
    """Return the available summary values for one stored activity, by sport."""
    return [value for _, value in activity_measurements(sport, metrics)]


def analysis_link(path: str) -> str:
    return (
        f' <a class="analysis-link" href="{path}#chatgpt-analysis" '
        'title="Opgeslagen ChatGPT-analyse openen">Analyse</a>'
    )


PERIOD_PAGES = frozenset({"/summary", "/performance", "/health"})


def shared_period() -> str:
    """Carry an explicitly selected period between pages that support the same periods."""
    try:
        route = urlsplit(request_path.get())
        query = dict(parse_qsl(route.query))
    except ValueError:
        return ""
    period, day = query.get("period", ""), query.get("date", "")
    if route.path not in PERIOD_PAGES or period not in HISTORY_PERIODS:
        return ""
    try:
        selected = date.fromisoformat(day)
        if selected.isoformat() != day:
            return ""
        start = custom_start(period, selected, query.get("from", ""))
    except ValueError:
        return ""
    params = {"period": period, "date": day}
    if start is not None:
        params["from"] = start.isoformat()
    return "?" + urlencode(params)


# Lucide icons (ISC licence), inlined so the strict CSP needs no extra image requests.
ICONS = {
    "chevron-left": '<path d="m15 18-6-6 6-6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "house": '<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "calendar": '<path d="M8 2v3"/><path d="M16 2v3"/><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/><path d="M8 13h.01"/><path d="M12 13h.01"/><path d="M16 13h.01"/><path d="M8 17h.01"/><path d="M12 17h.01"/><path d="M16 17h.01"/>',
    "chart": '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
    "activity": '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
    "trophy": '<path d="M10 14.66V17a1 1 0 0 1-1 1 2 2 0 0 0-2 2v2"/><path d="M14 14.66V17a1 1 0 0 0 1 1 2 2 0 0 1 2 2v2"/><path d="M17.916 10H19.5A2.5 2.5 0 0 0 22 7.5V5a1 1 0 0 0-1-1h-3"/><path d="M4 22h16"/><path d="M6 9a6 6 0 0 0 12 0V3a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1z"/><path d="M6.084 10H4.5A2.5 2.5 0 0 1 2 7.5V5a1 1 0 0 1 1-1h3"/>',
    "heart": '<path d="M2 9.5a5.5 5.5 0 0 1 9.591-3.676.56.56 0 0 0 .818 0A5.49 5.49 0 0 1 22 9.5c0 2.29-1.5 4-3 5.5l-5.492 5.313a2 2 0 0 1-3 .019L5 15c-1.5-1.5-3-3.2-3-5.5"/><path d="M3.22 13H9.5l.5-1 2 4.5 2-7 1.5 3.5h5.27"/>',
    "database": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
    "more": '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
    "close": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    "moon": '<path d="M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401"/>',
}
# Match the shared canvas colors in dashboard.css before the stylesheet loads.
THEME_COLORS = {"light": "#f2f2f7", "dark": "#000000"}
NAVIGATION = (
    ("/", "Dashboard", "house"),
    ("/planner", "Agenda", "calendar"),
    ("/summary", "Training", "chart"),
    ("/activities", "Activiteiten", "activity"),
    ("/performance", "Prestaties", "trophy"),
    ("/health", "Gezondheid", "heart"),
    ("/status", "Systeem", "database"),
)
# Phone tab bar; "Meer" opens the full navigation as a sheet.
MOBILE_TABS = ("/", "/planner", "/activities", "/health")
history_safe_page: ContextVar[bool] = ContextVar("dashboard_history_safe_page", default=True)


# The app icon doubles as the sidebar brand mark; inline, so pages contain no image elements.
BRAND_MARK = (
    files(__package__)
    .joinpath("icon.svg")
    .read_text(encoding="utf-8")
    .strip()
    .replace("<svg ", '<svg width="38" height="38" aria-hidden="true" focusable="false" ', 1)
)


def icon(name: str, size: int = 18) -> str:
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
        f'aria-hidden="true" focusable="false">{ICONS[name]}</svg>'
    )


def layout(title: str, body: str, *, section: str = "", route_map: bool = False) -> str:
    section = section or {
        "Dashboard": "/",
        "Trainingsoverzicht": "/summary",
        "Periodes vergelijken": "/summary",
        "Activiteiten": "/activities",
        "Prestaties": "/performance",
        "Gezondheid": "/health",
        "Gezondheidsarchief": "/health",
        "Status": "/status",
    }.get(title, "/activities")
    carried = shared_period()

    def link(href: str, name: str, symbol: str, size: int = 18, tab: bool = False) -> str:
        target = href + carried if href in PERIOD_PAGES else href
        current = " aria-current=page" if href == section else ""
        # Pages in the phone tab bar are left out of the "Meer" sheet on phones.
        kind = ' class="nav-tab"' if tab and href in MOBILE_TABS else ""
        return (
            f'<a href="{text(target)}"{kind}{current}>{icon(symbol, size)}<span>{name}</span></a>'
        )

    links = "".join(link(href, name, symbol, tab=True) for href, name, symbol in NAVIGATION)
    tabs = "".join(
        link(href, name, symbol, 22) for href, name, symbol in NAVIGATION if href in MOBILE_TABS
    )
    more = "" if section in MOBILE_TABS else " aria-current=page"
    current = next((name for href, name, _ in NAVIGATION if href == section), "")
    # Keep the document heading for assistive technology and show its text in the phone header.
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", body)
    repeated = " title-in-topbar" if heading else ""
    mobile_title = heading[1] if heading else text(title)
    breadcrumb = (
        f"<strong>{current}</strong>"
        if mobile_title == current
        else f'<strong class="desktop-page-title">{current}</strong><strong class="mobile-page-title">{mobile_title}</strong>'
    )
    history_target = " data-history-target" if history_safe_page.get() else ""
    # Dark is the default; the theme button stores light as an explicit choice.
    chosen = theme.get() or "dark"
    selected = language.get()
    choices = (("nl", "Nederlands", "NLD"), ("en", "English", "ENG"))
    languages = "".join(
        f'<option value="{text(language_url(code))}" lang="{code}" aria-label="{name}"'
        f"{' selected' if code == selected else ''}>{short}</option>"
        for code, name, short in choices
    )
    # On phones the language choice lives in the "Meer" sheet instead of the top bar.
    language_links = "".join(
        f'<a href="{text(language_url(code))}" lang="{code}" hreflang="{code}"'
        f"{' aria-current=true' if code == selected else ''}>{name}</a>"
        for code, name, _ in choices
    )
    map_styles = (
        f'<link rel="stylesheet" href="{asset_url("vendor/leaflet/leaflet.css")}">'
        if route_map
        else ""
    )
    map_scripts = (
        f'<script src="{asset_url("vendor/leaflet/leaflet.js")}" defer></script><script src="{asset_url("route-map.js")}" defer></script>'
        if route_map
        else ""
    )
    return f"""<!doctype html>
<html lang="{selected}" data-theme="{chosen}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="{chosen}">
<meta name="theme-color" content="{THEME_COLORS[chosen]}">
<title>{text(translate(title))} · Garmin Training Hub</title>
<link rel="icon" type="image/svg+xml" href="{asset_url("icon.svg")}"><link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">
<link rel="apple-touch-icon" href="{asset_url("apple-touch-icon.png")}">
<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Training Hub">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
{map_styles}<link rel="stylesheet" href="{asset_url("dashboard.css")}"></head>
<body{history_target}><a class="skip" href="#main">Naar de inhoud</a><div class="workspace">
<button class="nav-scrim" type="button" data-navigation-close hidden aria-label="Navigatie sluiten"></button>
<aside id="main-navigation" class="sidebar"><div class="sidebar-head">
<a class="brand" href="/">{BRAND_MARK}<strong>Training Hub</strong></a>
<button class="icon-button sidebar-close" type="button" data-navigation-close aria-label="Navigatie sluiten">{icon("close", 20)}</button></div>
<nav aria-label="Hoofdnavigatie">{links}</nav>
<div class="sidebar-settings"><p class="nav-heading" id="language-heading">Taal</p><nav class="segmented" aria-labelledby="language-heading" translate="no">{language_links}</nav></div></aside>
<div class="workspace-body"><header class="topbar"><div class="topbar-leading">
<button class="icon-button history-back" type="button" data-history-back aria-label="Terug" title="{text(translate("Terug"))}" disabled>{icon("chevron-left", 22)}</button>
<div class="breadcrumbs"><span class="crumb-parent">Training Hub</span><span class="crumb-divider" aria-hidden="true">/</span>{breadcrumb}</div></div>
<div class="topbar-actions"><select class="language-switch" aria-label="Taal">{languages}</select>
<button class="icon-button theme-button" type="button" data-theme-toggle aria-label="Licht of donker thema kiezen">{icon("moon")}{icon("sun", 19)}</button></div></header>
<main id="main" class="content{repeated}" tabindex="-1">{body}</main>
<footer class="main-footer">Gegevens van Garmin.</footer></div>
<nav class="mobile-nav" aria-label="Snelle navigatie">{tabs}<button type="button" data-navigation-open aria-controls="main-navigation" aria-expanded="false"{more}>{icon("more", 22)}<span>Meer</span></button></nav>
</div><script src="{asset_url("dashboard.js")}" defer></script>{map_scripts}</body></html>"""


def table(headers: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> str:
    headings = "".join(f'<th scope="col">{text(label)}</th>' for label in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="table-scroll"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def health_chart(
    label: str, unit: str, data: dict[str, Any], link: str = "", *, reading: str = ""
) -> str:
    title = f'<a href="{text(link)}">{text(label)}</a>' if link else text(label)
    chart_data = {"label": translate(label), "unit": translate(unit), **data}
    if "overlayLabels" in data:
        chart_data["overlayLabels"] = [translate(item) for item in data["overlayLabels"]]
    chart = text(compact(chart_data))
    instruction = "Gebruik de pijltjestoetsen om metingen te bekijken."
    if data.get("links"):
        instruction += " Druk op Enter om de gekozen datum te openen."
    return f'''<div class="chart" data-health-chart="{chart}" hidden><h3>{title} <span class="muted">{text(unit)}</span></h3>
{reading}<div class="chart-frame"><canvas tabindex="0" aria-label="{text(label)}. {instruction}"></canvas>
<output class="chart-tooltip" aria-live="polite" hidden></output></div></div>'''


def heart_rate_ranges(floors: Sequence[int]) -> list[str]:
    return [
        f"Onder {floors[0]} bpm",
        *(f"{lo}–{hi - 1} bpm" for lo, hi in pairwise(floors)),
        f"{floors[-1]} bpm en hoger",
    ]


def running_distribution(
    data: Distribution,
    profile: AthleteProfile | None = None,
    *,
    partial: bool = False,
    race: bool = False,
    floors: Sequence[int] = (),
) -> str:
    coverage = (
        "Dekking onbekend"
        if data.coverage is None
        else f"{format_number(data.coverage, 1)}% dekking"
    )
    quality = {"high": "Hoog", "good": "Goed", "limited": "Beperkt", "missing": "Onvoldoende"}[
        data.quality
    ]
    if data.coverage is not None:
        coverage += f" · {quality}"
    easy = data.easy_pct
    intervals = heart_rate_ranges(floors[:4]) if floors else [""] * 5
    rows = "".join(
        f'<li class="zone-row z{index}" title="{text(bounds)}"><span>Z{index} {name}</span>'
        + (
            f'<meter min="0" max="100" value="{100 * elapsed / data.valid_s:.3f}" aria-label="Z{index} {name}"></meter>'
            f"<strong>{format_number(100 * elapsed / data.valid_s, 1)}%</strong><small>{duration(elapsed)}</small>"
            if easy is not None
            else '<span class="zone-missing">—</span>'
        )
        + "</li>"
        for index, (name, elapsed, bounds) in enumerate(
            zip(ZONE_NAMES, data.seconds, intervals, strict=True), 1
        )
    )
    verdict = ""
    if profile:
        assessment = assess_distribution(data, profile, partial=partial, race=race)
        status, tone, explanation = DISTRIBUTION_STATUS[assessment]
        if assessment == "provisional" and easy is not None:
            relative = (
                "onder"
                if easy < profile.easy_min
                else "boven"
                if easy > profile.easy_max
                else "binnen"
            )
            explanation = f"Het rustige aandeel ligt tot nu toe {relative} het richtbereik."
        verdict = (
            f'<p class="zone-verdict"><strong class="load-level load-{tone}">{status}</strong>{" " + explanation if explanation else ""}</p>'
            f'<p class="muted chart-note">Richtbereik {profile.easy_min}–{profile.easy_max}% rustig</p>'
        )
    share = (
        f"<p><strong>{format_number(easy, 1)}% rustig</strong> · {format_number(100 - easy, 1)}% intensiever</p>"
        if easy is not None
        else "<p>Geen gemeten zonetijd beschikbaar.</p>"
    )
    missing = (
        duration(max(0, data.eligible_s - data.valid_s)) if data.eligible_s is not None else "—"
    )
    estimated = f" · {data.estimated} met geschatte drempel" if data.estimated else ""
    return f"""<div class="zone-distribution">{verdict}{share}<ul class="zone-list">{rows}</ul>
<p class="muted chart-note">{data.included} van {data.activities} hardloopsessies · {coverage}{estimated}</p>
<details><summary>Meetdekking</summary><p class="muted">Totale hardlooptijd {duration(data.eligible_s)} · geanalyseerd {duration(data.analyzed_s) if data.included else "—"} · geldige hartslag {duration(data.valid_s) if data.included else "—"} · zonder geldige zonetijd {missing} · {data.activities - data.included} sessies zonder zonetijd.</p></details></div>"""


def chart_series(
    label: str,
    unit: str,
    days: Sequence[date],
    values: Sequence[float | None],
    *,
    overlays: Sequence[Sequence[float | None]] = (),
    overlay_labels: Sequence[str] = (),
    scatter: bool = False,
    reading: str = "",
    resolution: str = "day",
    counts: Sequence[int] = (),
    stacks: Sequence[Sequence[float | None] | None] = (),
    stack_labels: Sequence[str] = (),
    weekly_axis: str = "",
    incomplete: Sequence[int] = (),
    zone_coverage: Sequence[Sequence[float | None]] = (),
    ongoing: bool = False,
) -> str:
    """A date chart; weekly, monthly or yearly points name their bucket and reading count.

    ``zone_coverage`` holds included runs, runs and time coverage per point for zone shares.
    """
    if weekly_axis:
        reading = '<output class="week-reading" aria-live="polite"></output>'
    elif not any(value is not None for value in values):
        return ""
    dates = [day.isoformat() for day in days]
    return health_chart(
        label,
        unit,
        {
            "points": list(values),
            "start": dates[0],
            "end": dates[-1],
            "dates": dates,
            "overlays": list(overlays),
            "overlayLabels": list(overlay_labels),
            **({"scatter": True} if scatter else {}),
            **(
                {
                    "stacks": list(stacks),
                    "stackLabels": [translate(label) for label in stack_labels],
                }
                if stack_labels
                else {}
            ),
            **({"weeklyAxis": weekly_axis} if weekly_axis else {}),
            **({"incomplete": list(incomplete)} if weekly_axis or incomplete else {}),
            **(
                {"zoneCoverage": [list(item) for item in zone_coverage], "ongoing": ongoing}
                if zone_coverage
                else {}
            ),
            **bucket_data(resolution, counts),
        },
        reading=reading,
    )


def bucket_data(resolution: str, counts: Sequence[int] = ()) -> dict[str, Any]:
    """Chart fields that let the tooltip name an aggregated bucket and its reading count."""
    if resolution == "day":
        return {}
    return {"resolution": resolution, **({"counts": list(counts)} if counts else {})}


def vo2_gauge_positions(value: float, thresholds: Sequence[float]) -> tuple[list[float], float]:
    """Keep the rendered scale linear across all four classification boundaries."""
    low = thresholds[0] - (thresholds[1] - thresholds[0])
    high = thresholds[-1] + (thresholds[-1] - thresholds[-2])
    boundaries = [0.0, *((point - low) / (high - low) for point in thresholds), 1.0]
    return boundaries, max(0.0, min(1.0, (value - low) / (high - low)))


def vo2_gauge(value: float, thresholds: Sequence[float]) -> str:
    boundaries, marker = vo2_gauge_positions(value, thresholds)
    colors = ("poor", "fair", "good", "excellent", "superior")

    def point(position: float) -> tuple[float, float]:
        return 100 - 87 * cos(pi * position), 98 - 87 * sin(pi * position)

    bands = "".join(
        f'<path class="fitness-band-{category}" d="M {point(start)[0]:.3f} {point(start)[1]:.3f} '
        f'A 87 87 0 0 1 {point(stop)[0]:.3f} {point(stop)[1]:.3f}"/>'
        for category, start, stop in zip(colors, boundaries[:-1], boundaries[1:], strict=True)
    )
    x, y = point(marker)
    return (
        f'<svg class="fitness-gauge" viewBox="0 0 200 108" aria-hidden="true">{bands}'
        f'<circle class="fitness-gauge-marker" cx="{x:.3f}" cy="{y:.3f}" r="6"/></svg>'
    )


def mini_trend(values: Sequence[float | None]) -> str:
    observed = [(index, value) for index, value in enumerate(values) if value is not None]
    if len(observed) < 3:
        return ""
    low, high = min(value for _, value in observed), max(value for _, value in observed)
    span = high - low
    points = [
        (
            index,
            2 + 96 * index / (len(values) - 1),
            12 if not span else 21 - 18 * (value - low) / span,
        )
        for index, value in observed
    ]
    segments = "".join(
        f'<line class="{"trend-gap" if right != left + 1 else "trend-segment"}" '
        f'x1="{x:.1f}" y1="{y:.1f}" x2="{next_x:.1f}" y2="{next_y:.1f}"/>'
        for (left, x, y), (right, next_x, next_y) in pairwise(points)
    )
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.25"/>' for _, x, y in points)
    return f'<svg class="mini-trend" viewBox="0 0 100 24" aria-hidden="true">{segments}{dots}</svg>'


def reading_html(value: str) -> str:
    """Escape a measured value and set its units apart, so the number carries the reading.

    "52 ms" becomes "52 <span class="unit">ms</span>"; "85 / 100" keeps "/ 100" as the unit.
    Values without a digit, such as "—" or a category, stay unchanged.
    """
    # Translate the whole value first; afterwards its parts are separate text nodes.
    value = translate(value)
    if not any(character.isdigit() for character in value):
        return text(value)
    parts = value.split(" ")
    if "/" in parts:
        index = parts.index("/")
        parts[index:] = [" ".join(parts[index:])]
    return " ".join(
        text(part)
        if any(character.isdigit() for character in part) and not part.startswith("/")
        else f'<span class="unit">{text(part)}</span>'
        for part in parts
    )


def kpi_strip(
    items: Iterable[tuple[str, str, str | Sequence[str]]],
    *,
    trends: Mapping[str, str] | None = None,
) -> str:
    """Render labelled values; a sequence of notes keeps each note separately translatable."""

    def notes(note: str | Sequence[str]) -> str:
        if isinstance(note, str):
            return text(note)
        return " · ".join(f"<span>{text(item)}</span>" for item in note)

    trends = trends or {}
    return (
        '<dl class="kpi-strip">'
        + "".join(
            f"<div><dt>{text(label)}</dt><dd>{reading_html(value)}</dd>{trends.get(label, '')}"
            f"{f'<small>{notes(note)}</small>' if note else ''}</div>"
            for label, value, note in items
        )
        + "</dl>"
    )
