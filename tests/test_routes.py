import json
import re
from datetime import timedelta
from html import unescape
from math import sin

import pytest
from conftest import START, plain_units, synthetic_fit
from test_dashboard import configure, request
from test_worker import Clock, Source

from garmin_run_analyzer.config import AppError, Config
from garmin_run_analyzer.fit import decode
from garmin_run_analyzer.garmin import Activity, Run
from garmin_run_analyzer.mcp_server import RunReports
from garmin_run_analyzer.routes import MAX_ROUTE_POINTS, SEMICIRCLE, fit_position, recorded_route
from garmin_run_analyzer.store import open_store
from garmin_run_analyzer.web_assets import asset_url
from garmin_run_analyzer.worker import Worker


def outdoor_position(second):
    return {
        "position_lat": round((52.125 + min(second, 60) * 0.00002) / SEMICIRCLE),
        "position_long": round((-3.25 + max(0, second - 60) * 0.00003) / SEMICIRCLE),
    }


@pytest.mark.parametrize("sport", ["running", "walking", "cycling"])
def test_fit_sdk_decodes_positions_timestamps_and_corners(sport):
    fit = decode(
        synthetic_fit(sport=sport, position=outdoor_position),
        running=sport == "running",
        sport=sport,
    )
    start = int(START.timestamp())
    assert fit.route == [
        [(52.125, -3.25, start), (52.1262, -3.25, start + 60), (52.1262, -3.2482, start + 120)]
    ]
    assert "52.125" not in repr(fit)


def test_missing_invalid_out_of_session_and_interrupted_positions():
    assert fit_position(2**30, -(2**31)) == (90, -180)
    for fields in ((0, 0), (2**30 + 1, 0), (1, 2**31 - 1), (None, 450), (True, 450)):
        assert fit_position(*fields) is None
    indoor = decode(synthetic_fit(record_fields={"position_lat": None, "position_long": None}))
    assert indoor.route == []

    start = START.timestamp()
    samples = [
        (start + second, None if lat is None else (lat, 10.0))
        for second, lat in (
            (-2, 52.0),
            (0, 52.0),
            (2, 52.0001),
            (4, None),
            (6, 52.0002),
            (8, 52.0003),
            (10, 65.0),
            (12, 52.0004),
            (14, 52.0005),
            (18, 52.0006),
            (50, 52.001),
            (52, 52.0011),
            (90, 52.002),
            (92, 52.0021),
            (94, 52.0022),
        )
    ]
    fit = recorded_route(samples, start, 92, [(start + 14, False), (start + 44, True)])
    assert [[second - start for _, _, second in segment] for segment in fit] == [
        [0, 2],
        [6, 8],
        [12, 14],
        [50, 52],
        [90, 92],
    ]


def test_long_routes_are_bounded_and_keep_endpoints_and_recording_gaps():
    samples = [
        (second, (52 + 0.003 * sin(second / 100), 4 + second * 0.00007))
        for second in range(0, 36000, 2)
        if not 20000 <= second < 20200
    ]
    route = recorded_route(samples, 0, 36000, [])
    assert 20 < sum(map(len, route)) <= MAX_ROUTE_POINTS
    assert [segment[0][2] for segment in route] == [0, 20200]
    assert [segment[-1][2] for segment in route] == [19998, 35998]
    crossing = recorded_route(
        [(0, (52.0, 179.9998)), (2, (52.0, -180.0)), (4, (52.0, -179.9998))],
        0,
        4,
        [],
    )
    assert len(crossing) == 1 and crossing[0][-1][2] == 4


class RouteSource(Source):
    def download(self, activity_id):
        self.downloads.append(activity_id)
        if self.error:
            raise self.error
        activity = next(item for item in self.runs if item.id == activity_id)
        sport = activity.sport if isinstance(activity, Activity) else "running"
        return synthetic_fit(
            activity.start,
            sport=sport or "cycling",
            position=None if activity.kind == "treadmill_running" else outdoor_position,
            summary_fields={"total_calories": 122},
        )


def test_historical_routes_share_backoff_and_preserve_reports(tmp_path):
    source, clock = RouteSource(), Clock(START)
    run = Run(1, "running", START - timedelta(days=4), {})
    walk = Activity(2, "walking", START - timedelta(days=3), {}, sport="walking")
    indoor = Run(3, "treadmill_running", START - timedelta(days=2), {})
    source.runs = [run, walk, indoor]
    config = Config(data=tmp_path)
    with open_store(tmp_path, write=True) as store:
        worker = Worker(config, store, source, lambda _: None, clock)
        with store.db:
            for activity in (run, indoor):
                store.discover(activity, START.timestamp())
            store.discover_activity(walk, START.timestamp(), fetch_details=True)
        assert worker.imports(START.timestamp())
        assert sorted(source.downloads) == [1, 2, 3]
        assert store.activity_route(run.id) and store.activity_route(walk.id)
        assert store.activity_route(indoor.id) == []
        assert store.next_route(START.timestamp()) is None
        store.export_pending()
        with store.db:
            store.save_activity_analysis(run.id, "Saved coaching", START.timestamp())
            # Existing activities have no route check after upgrading from the old schema.
            store.db.execute("DELETE FROM activity_routes")
        source.downloads.clear()
        # Runs without a threshold are checked once for Friel zone time before routes follow.
        worker.backfill_analyses()
        worker.backfill_analyses()
        assert source.downloads == []
        # A previously checked run has since gained a threshold but still lacks its histogram.
        with store.db:
            legacy = store.training_analysis(indoor.id)
            legacy.pop("heart_rate_time")
            legacy["friel"] = None
            legacy["activity_lthr"] = 160
            store.save_training_analysis(indoor.id, START.timestamp(), legacy)
        original = (store.run_payload(run.id), store.training_analysis(run.id))
        source.error = AppError("garmin_http_429", status=429, retry_after=60)
        worker.backfill_analyses()
        worker.backfill_analyses()
        assert source.downloads == [indoor.id]
        assert worker.analysis_retry_at == START.timestamp() + 60
        clock.now += timedelta(minutes=2)
        source.error = None
        source.downloads.clear()
        for _ in range(4):
            worker.backfill_analyses()
        assert source.downloads == [indoor.id, walk.id, run.id]
        recovered = store.training_analysis(indoor.id)
        assert recovered["heart_rate_time"] and sum(recovered["friel"]["seconds"]) > 0
        assert "friel_backfill" not in recovered
        assert store.next_route(clock.now.timestamp()) is None
        assert store.activity_route(indoor.id) == []
        assert (store.run_payload(run.id), store.training_analysis(run.id)) == original
        assert store.activity_analysis(run.id)["markdown"] == "Saved coaching"
        store.prune(START.timestamp() + 1)
        assert store.db.execute("SELECT count(*) FROM activity_routes").fetchone()[0] == 0


def test_route_page_is_private_and_keeps_gps_out_of_exports_and_mcp(tmp_path, monkeypatch):
    source = RouteSource()
    source.runs = [
        Run(10, "running", START, {}),
        Run(11, "treadmill_running", START, {}),
        Activity(12, "cycling", START, {}, sport="cycling"),
    ]
    with configure(tmp_path, monkeypatch) as server:
        with open_store(tmp_path, write=True) as store:
            worker = Worker(server.config, store, source, lambda _: None, Clock(START))
            with store.db:
                for activity in source.runs[:2]:
                    store.discover(activity, START.timestamp())
                store.discover_activity(source.runs[-1], START.timestamp(), fetch_details=True)
            assert worker.imports(START.timestamp())
            store.export_pending()
        for path in ("/runs/10", "/activities/12"):
            status, headers, page = request(server, path + "?lang=en")
            assert status == 200 and "Open route map" in page
            assert "https://tile.openstreetmap.org" in headers
            assert (
                "Referrer-Policy: same-origin" in headers and "Cache-Control: no-store" in headers
            )
            assert "52.125" in page and f'src="{asset_url("vendor/leaflet/leaflet.js")}"' in page
            route = json.loads(unescape(re.search(r'data-activity-route="([^"]+)', page)[1]))
            assert route[0][0] == [52.125, -3.25]
            assert page.index("data-activity-route") < page.index('class="activity-kpis"')
            summary = plain_units(page.split('class="activity-kpis"', 1)[1].split("</dl>", 1)[0])
            assert "<dt>Elevation gain</dt><dd>2 m</dd>" in summary
            assert "<dt>Calories</dt><dd>122 kcal</dd>" in summary
            assert request(server, path, peer="203.0.113.42")[0] == 403
        assert "data-activity-route" not in request(server, "/runs/11")[2]
        assert "tile.openstreetmap.org" not in request(server, "/runs/11")[1]
        exported = request(server, "/runs/10.json")[2]
        mcp = json.dumps(RunReports(server.config).get_run(10))
        assert all("52.125" not in report and '"route"' not in report for report in (exported, mcp))
        assert request(server, "/vendor/leaflet/leaflet.js")[0] == 200
        assert len(source.downloads) == 3
