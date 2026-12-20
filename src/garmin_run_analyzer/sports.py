from __future__ import annotations

import sqlite3

PACE_METRES = {"running": 1000, "rowing": 500, "swimming": 100}
ENVIRONMENTS = {
    "running": ("outdoor", "indoor", "trail"),
    "cycling": ("outdoor", "mountain", "indoor"),
    "rowing": ("indoor", "outdoor"),
}
SPORT_TYPES = {
    "running": frozenset(
        {
            "running",
            "road_running",
            "treadmill_running",
            "track_running",
            "indoor_track_running",
            "trail_running",
            "virtual_run",
            "ultra_run",
        }
    ),
    "cycling": frozenset(
        {
            "cycling",
            "road_biking",
            "gravel_cycling",
            "mountain_biking",
            "indoor_cycling",
            "virtual_ride",
            "e_bike_fitness",
            "e_bike_mountain",
            "cyclocross",
            "bmx",
            "downhill_biking",
            "recumbent_cycling",
            "track_cycling",
        }
    ),
    "rowing": frozenset({"rowing", "indoor_rowing", "outdoor_rowing"}),
    "walking": frozenset({"walking", "indoor_walking", "speed_walking"}),
    "hiking": frozenset({"hiking"}),
    "swimming": frozenset({"swimming", "lap_swimming", "open_water_swimming"}),
    "strength_training": frozenset({"strength_training"}),
}
SPORT_BY_TYPE = {kind: sport for sport, kinds in SPORT_TYPES.items() for kind in kinds}
ENRICHED_SPORTS = ("cycling", "rowing", "walking", "hiking")
INDOOR_TYPES = frozenset(
    {
        "treadmill_running",
        "indoor_running",
        "indoor_track_running",
        "virtual_run",
        "virtual_running",
        "indoor_cycling",
        "virtual_ride",
        "indoor_rowing",
        "indoor_walking",
    }
)


def activity_sport(kind: str, is_run: bool = False, parent: str | None = None) -> str:
    if is_run:
        return "running"
    return SPORT_BY_TYPE.get(kind) or SPORT_BY_TYPE.get(parent or "") or "other"


def stored_sport(row: sqlite3.Row, *, is_run: bool = False) -> str:
    columns = row.keys()
    running = bool(row["is_run"]) if "is_run" in columns else is_run
    sport = row["sport"] if "sport" in columns else None
    return activity_sport(row["kind"], running, parent=sport)


def sport_key(row: sqlite3.Row, *, is_run: bool = False) -> str:
    """Keep the existing individual filters for sports without a broader category."""
    sport = stored_sport(row, is_run=is_run)
    return row["kind"] if sport == "other" else sport
