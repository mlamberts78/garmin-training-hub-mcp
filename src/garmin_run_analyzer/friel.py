"""Local Friel recalculation shared by imports and historical maintenance."""

import json
from datetime import datetime
from hashlib import sha256
from typing import Any
from zoneinfo import ZoneInfo

from .config import Config
from .garmin_threshold import dated_reference, saved_garmin_threshold
from .store import Store
from .training import friel_floors, select_threshold, zone_seconds
from .util import compact, iso_timestamp

METHOD_VERSION = 1
BATCH_SIZE = 32


def calculate_friel(
    store: Store,
    cfg: Config,
    start: datetime,
    report: dict[str, Any],
    snapshot: dict[str, Any] | None,
    histogram: dict[int, float],
    timer: float | None,
    points: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    local = start.astimezone(ZoneInfo(cfg.timezone))
    existing = report.get("friel") or {}
    if not histogram and any(existing.get("seconds") or ()):
        return existing
    bpm = report.get("activity_lthr")
    if not bpm and existing.get("source") == "garmin_activity":
        bpm = existing.get("lthr_bpm")
        report["activity_lthr"] = bpm
    historical = None
    if not bpm and not (cfg.athlete.threshold_from and cfg.athlete.threshold_from <= local.date()):
        historical = store.previous_threshold(start.timestamp())
        previous = None
        if historical:
            observed = datetime.fromisoformat(historical["effective"]).astimezone(local.tzinfo)
            historical["effective"] = observed.isoformat()
            previous = observed.date()
        if points is None:
            points = saved_garmin_threshold(store).get("points", {})
        if found := dated_reference(points, "threshold_hr", local.date(), previous):
            historical = {
                "lthr_bpm": found[0],
                "effective": found[1].isoformat(),
                "source": "garmin_connect",
            }
    chosen = select_threshold(local, cfg.athlete, bpm, snapshot, historical)
    # A rotating profile snapshot must not replace the original observation.
    if (
        existing.get("source") in {"garmin_profile", "garmin_history", "garmin_connect"}
        and existing.get("effective")
        and existing.get("lthr_bpm")
        and (not chosen or chosen["source"] == "garmin_profile")
    ):
        chosen = dict(existing)
        chosen["floors"] = friel_floors(existing["lthr_bpm"], {})
    if (
        chosen
        and existing.get("source") == chosen["source"]
        and existing.get("effective") == chosen["effective"]
    ):
        for key in ("max_bpm", "resting_bpm"):
            if key in existing:
                chosen[key] = existing[key]
    if chosen and histogram:
        chosen.update(seconds=zone_seconds(histogram, chosen["floors"]), timer_s=timer)
    return chosen


def refresh_zones(store: Store, cfg: Config, now: float) -> bool:
    """Resume one local batch, independent of Garmin availability and import priority."""
    state = json.loads(store.meta("friel_refresh") or "{}")
    points = saved_garmin_threshold(store).get("points", {})
    profile = cfg.athlete
    snapshot = json.loads(store.meta("heart_rate_zones_snapshot") or "null")
    signature = sha256(
        compact(
            [
                METHOD_VERSION,
                (snapshot or {}).get("running_reference", {}).get("lthr_bpm"),
                cfg.timezone,
                profile.threshold_bpm,
                str(profile.threshold_from),
                {
                    day: values["threshold_hr"]
                    for day, values in points.items()
                    if "threshold_hr" in values
                },
            ]
        ).encode()
    ).hexdigest()
    after = state.get("after", 0)
    if not after and state.get("signature") == signature and not store.meta("friel_dirty"):
        return False
    rows = store.zone_batch(after, BATCH_SIZE)
    with store.db:
        if not after:
            state = {"signature": signature}
            store.db.execute("DELETE FROM meta WHERE key='friel_dirty'")
        for row in rows:
            if not row["histogram"]:
                continue
            histogram = json.loads(row["histogram"])
            if not histogram:
                continue
            report = {
                "friel": json.loads(row["friel"] or "null"),
                "activity_lthr": row["activity_lthr"],
            }
            result = calculate_friel(
                store,
                cfg,
                datetime.fromtimestamp(row["started"], ZoneInfo(cfg.timezone)),
                report,
                snapshot,
                {int(k): v for k, v in histogram.items()},
                row["timer"],
                points,
            )
            if result != report["friel"]:
                store.db.execute(
                    """UPDATE training_analysis SET payload=json_remove(
                           json_set(payload,'$.friel',json(?),'$.activity_lthr',?),
                           '$.friel_attempts','$.friel_retry_at','$.friel_backfill')
                       WHERE activity_id=? AND fetched=?""",
                    (compact(result), report["activity_lthr"], row["id"], row["fetched"]),
                )
        state["after"] = rows[-1]["id"] if len(rows) == BATCH_SIZE else 0
        state["checked_at"] = iso_timestamp(now)
        store.set_meta("friel_refresh", compact(state))
    return bool(state["after"] or state["signature"] != signature or store.meta("friel_dirty"))
