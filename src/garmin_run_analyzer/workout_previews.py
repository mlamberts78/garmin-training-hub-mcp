from __future__ import annotations

import json
import sqlite3
from typing import Any

from .util import compact
from .workout_model import fingerprint


def workout_key(entry: dict[str, Any]) -> str:
    return fingerprint(
        [
            entry["date"],
            entry["workout"],
            entry.get("role", "required"),
            entry.get("selected", True),
            entry.get("alternative_group"),
        ]
    )


def plan_days_key(body: dict[str, Any]) -> str:
    return fingerprint(
        [sorted(body["rest_days"]), sorted(map(fingerprint, body.get("other_sessions", [])))]
    )


def change_key(operation: str, body: dict[str, Any]) -> str:
    return fingerprint([operation, {key: value for key, value in body.items() if key != "advice"}])


def close_published_previews(
    db: sqlite3.Connection,
    now: float,
    *,
    publication_id: str | None = None,
    calendar: list[dict[str, Any]] | None = None,
) -> None:
    """Resolve technical previews using recorded, successful publication results."""
    previews = db.execute(
        "SELECT id,operation,body,created FROM workout_requests WHERE state='preview' AND expires>?",
        (now,),
    ).fetchall()
    if not previews:
        return
    active_calendar = (
        {(entry["occurrence_id"], entry["workout_id"], entry["date"]) for entry in calendar}
        if calendar is not None
        else {
            (row["id"], row["workout_id"], row["day"])
            for row in db.execute(
                "SELECT id,workout_id,day FROM workout_occurrences WHERE state='published'"
            )
        }
    )
    active_local = {
        row[0]
        for row in db.execute(
            "SELECT id FROM local_training_sessions WHERE state IN ('planned','choice')"
        )
    }
    active_library = {
        row[0] for row in db.execute("SELECT garmin_id FROM workout_library WHERE state='verified'")
    }
    receipts: dict[str, tuple[float, str]] = {}
    for row in db.execute(
        """SELECT id,operation,body,result,coalesce(completed,created) AS recorded
           FROM workout_requests WHERE state IN ('succeeded','partial','in_progress')
             AND result IS NOT NULL AND coalesce(completed,created)>=?
           ORDER BY recorded""",
        (min(preview["created"] for preview in previews),),
    ):
        operation = row["operation"]
        body, result = json.loads(row["body"]), json.loads(row["result"])
        receipt = (row["recorded"], row["id"])
        if operation not in {"create", "create_schedule", "plan"}:
            if calendar is None and result["status"] == "succeeded":
                receipts[change_key(operation, body)] = receipt
            continue
        entries = body["entries"] if operation == "plan" else [body]
        results = result["entries"] if operation == "plan" else [result]
        for entry, outcome in zip(entries, results):
            if outcome["status"] != "succeeded":
                continue
            if "local_id" in outcome:
                available = outcome["local_id"] in active_local
            elif entry["date"] is not None:
                identity = (outcome.get("occurrence_id"), outcome.get("workout_id"), entry["date"])
                available = outcome.get("calendar_verified") and (
                    identity in active_calendar
                    or (row["id"] == publication_id and not outcome.get("managed"))
                )
            else:
                available = outcome.get("verified") and outcome["workout_id"] in active_library
            if available:
                receipts[workout_key(entry)] = receipt
                if operation == "plan":
                    receipts[plan_days_key(body)] = receipt

    for preview in previews:
        operation, body = preview["operation"], json.loads(preview["body"])
        if operation == "plan":
            keys = {workout_key(entry) for entry in body["entries"]}
            if body["rest_days"] or body.get("other_sessions"):
                keys.add(plan_days_key(body))
        elif operation in {"create", "create_schedule"}:
            keys = {workout_key(body)}
        else:
            keys = {change_key(operation, body)}
        matches = [receipts[key] for key in keys if key in receipts]
        if keys and len(matches) == len(keys) and all(t >= preview["created"] for t, _ in matches):
            result = {
                "status": "superseded",
                "publication_ids": sorted({identifier for _, identifier in matches}),
            }
            db.execute(
                "UPDATE workout_requests SET state='superseded',result=?,completed=? WHERE id=? AND state='preview'",
                (compact(result), now, preview["id"]),
            )
