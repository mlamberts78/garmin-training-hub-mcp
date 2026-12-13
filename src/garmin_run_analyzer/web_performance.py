from __future__ import annotations

from collections import defaultdict, deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from math import ceil
from statistics import median
from threading import Lock
from time import perf_counter

SAMPLE_LIMIT = 128
P95_MINIMUM = 20
PAGE_LABELS = {
    "dashboard": "Dashboard",
    "activities": "Activiteiten",
    "activity": "Activiteitsdetails",
    "calendar": "Agenda",
    "training": "Training",
    "performance": "Prestaties",
    "health": "Gezondheid",
    "compare": "Vergelijken",
    "system": "Systeem",
}
PAGES = {
    "/": "dashboard",
    "/activities": "activities",
    "/planner": "calendar",
    "/summary": "training",
    "/performance": "performance",
    "/health": "health",
    "/compare": "compare",
    "/status": "system",
}


@dataclass
class PageRequest:
    category: str
    started: float = field(default_factory=perf_counter)
    queries: int = 0

    def trace(self, statement: str) -> None:
        if statement.lstrip().startswith(("SELECT", "WITH")):
            self.queries += 1


page_request: ContextVar[PageRequest | None] = ContextVar("page_request", default=None)


class PagePerformance:
    def __init__(self) -> None:
        self.lock = Lock()
        self.samples: dict[str, deque[tuple[float, int, int]]] = defaultdict(
            lambda: deque(maxlen=SAMPLE_LIMIT)
        )

    def record(self, request: PageRequest, size: int) -> None:
        elapsed_ms = (perf_counter() - request.started) * 1000
        with self.lock:
            self.samples[request.category].append((elapsed_ms, request.queries, size))

    def rows(self) -> list[tuple[str, int, float, float | None, float, float]]:
        with self.lock:
            snapshot = {category: list(samples) for category, samples in self.samples.items()}
        rows = []
        for category, samples in snapshot.items():
            elapsed, queries, sizes = zip(*samples, strict=True)
            count = len(samples)
            p95 = sorted(elapsed)[ceil(count * 0.95) - 1] if count >= P95_MINIMUM else None
            rows.append(
                (PAGE_LABELS[category], count, median(elapsed), p95, median(queries), median(sizes))
            )
        return sorted(rows)
