from __future__ import annotations

from heapq import heappop, heappush
from math import cos, radians

MAX_ROUTE_POINTS = 1600
MAX_ROUTE_SEGMENTS = 192
MAX_SIMPLIFICATION_COMPARISONS = 2_000_000
MAX_GAP_SECONDS = 30
METRES_PER_DEGREE = 111_195
SEMICIRCLE = 180 / 2**31
MAX_SPEED_MPS = {"running": 15, "walking": 10, "hiking": 10, "cycling": 45}

type RoutePoint = tuple[float, float, int]
type Route = list[list[RoutePoint]]


def fit_position(lat: object, lon: object) -> tuple[float, float] | None:
    # FIT record positions are signed 32-bit semicircles. The SDK keeps those units.
    if type(lat) is not int or type(lon) is not int:
        return None
    if not (-(2**30) <= lat <= 2**30 and -(2**31) <= lon < 2**31 - 1) or (lat, lon) == (0, 0):
        return None
    return lat * SEMICIRCLE, lon * SEMICIRCLE


def longitude_delta(lon: float, origin: float) -> float:
    return (lon - origin + 180) % 360 - 180


def recorded_route(
    samples: list[tuple[float | None, tuple[float, float] | None]],
    start: float,
    elapsed: float,
    events: list[tuple[float, bool]],
    *,
    sport: str | None = None,
) -> Route:
    routes: Route = []
    segment: list[RoutePoint] = []
    previous: RoutePoint | None = None
    last_time: float | None = None
    timer_events = iter(sorted(events, key=lambda event: event[0]))
    timer = next(timer_events, None)
    running = True
    speed_limit = MAX_SPEED_MPS.get(sport or "", 55)

    def finish() -> None:
        if segment and any(point[:2] != segment[0][:2] for point in segment):
            routes.append(segment.copy())
        segment.clear()

    for when, position in samples:
        if when is None or not start <= when <= start + elapsed:
            finish()
            previous = None
            continue
        if last_time is not None and when < last_time:
            finish()
            previous = None
            continue
        if when == last_time:
            continue
        last_time = when
        while timer is not None and (timer[0] < when or (timer[0] == when and timer[1])):
            running = timer[1]
            if not running:
                finish()
                previous = None
            timer = next(timer_events, None)
        if position is None or not running:
            finish()
            previous = None
            continue
        lat, lon = position
        second = int(when)
        if previous is not None:
            last_lat, last_lon, last_second = previous
            gap = second - last_second
            distance_squared = (METRES_PER_DEGREE * (lat - last_lat)) ** 2 + (
                METRES_PER_DEGREE
                * longitude_delta(lon, last_lon)
                * cos(radians((lat + last_lat) / 2))
            ) ** 2
            if gap > MAX_GAP_SECONDS or distance_squared > (15 + speed_limit * gap) ** 2:
                finish()
        previous = (lat, lon, second)
        segment.append(previous)
    finish()
    if len(routes) > MAX_ROUTE_SEGMENTS:
        longest = sorted(range(1, len(routes) - 1), key=lambda index: -len(routes[index]))
        kept = sorted(longest[: MAX_ROUTE_SEGMENTS - 2])
        routes = [routes[0], *(routes[index] for index in kept), routes[-1]]
    return simplify(routes)


def simplify(routes: Route) -> Route:
    """Split the least accurate line first until it is within 3 m or the budget is used."""
    coordinates = [
        [
            (
                longitude_delta(lon, segment[0][1])
                * METRES_PER_DEGREE
                * cos(radians(segment[0][0])),
                (lat - segment[0][0]) * METRES_PER_DEGREE,
            )
            for lat, lon, _ in segment
        ]
        for segment in routes
    ]
    retained = [{0, len(segment) - 1} for segment in routes]
    queue: list[tuple[float, int, int, int, int]] = []
    comparisons = 0

    def enqueue(index: int, left: int, right: int) -> None:
        nonlocal comparisons
        if right - left < 2 or comparisons >= MAX_SIMPLIFICATION_COMPARISONS:
            return
        comparisons += right - left - 1
        points = coordinates[index]
        x, y = points[left]
        end_x, end_y = points[right]
        dx, dy = end_x - x, end_y - y
        length = dx * dx + dy * dy
        worst = 9.0
        split = left
        for point in range(left + 1, right):
            px, py = points[point]
            fraction = max(0, min(1, ((px - x) * dx + (py - y) * dy) / length)) if length else 0
            error = (px - x - fraction * dx) ** 2 + (py - y - fraction * dy) ** 2
            if error > worst:
                worst, split = error, point
        if split != left:
            heappush(queue, (-worst, index, left, right, split))

    for index, segment in enumerate(routes):
        enqueue(index, 0, len(segment) - 1)
    for _ in range(MAX_ROUTE_POINTS - 2 * len(routes)):
        if not queue:
            break
        _, index, left, right, split = heappop(queue)
        retained[index].add(split)
        enqueue(index, left, split)
        enqueue(index, split, right)

    return [
        [
            (round(lat, 6), round(lon, 6), second)
            for lat, lon, second in (segment[index] for index in sorted(indices))
        ]
        for segment, indices in zip(routes, retained, strict=True)
    ]
