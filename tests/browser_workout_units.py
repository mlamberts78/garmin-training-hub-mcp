"""Optional offline editor regression. Run pytest tests/browser_workout_units.py with Playwright WebKit."""

import json
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright
from test_dashboard import configure, request

from garmin_run_analyzer.workout_model import StructuredWorkout


@pytest.fixture(scope="module")
def webkit():
    # Start the WebKit event loop once, before the per-test offline fixture.
    with sync_playwright() as pw:
        browser = pw.webkit.launch()
        yield browser
        browser.close()


@pytest.mark.parametrize(("width", "lang"), [(390, "nl"), (1440, "en")])
def test_workout_editor_units(tmp_path, monkeypatch, width, lang, webkit):
    with configure(tmp_path, monkeypatch, workouts=True) as server:
        definition = {
            "name": "Long run 15 km",
            "sport_type": "running",
            "classification": "long",
            "steps": [
                {
                    "kind": "run",
                    "duration": {"type": "distance", "value": 15000},
                    "target": {"type": "pace", "low": 345, "high": 365},
                }
            ],
        }
        monkeypatch.setattr(
            server.workouts, "owned", lambda _: {"definition": json.dumps(definition)}
        )
        errors = []

        def intercept(route):
            uri = urlsplit(route.request.url)
            if uri.hostname != "hub.test":
                route.abort()
                return
            status, headers, body = request(
                server,
                uri.path + ("?" + uri.query if uri.query else ""),
                request_headers=(("Cookie", f"gra_language={lang}"),),
            )
            content_type = next(
                (
                    line.split(": ", 1)[1]
                    for line in headers.splitlines()
                    if line.lower().startswith("content-type: ")
                ),
                "text/html; charset=utf-8",
            )
            route.fulfill(status=status, content_type=content_type, body=body)

        page = webkit.new_page(
            viewport={"width": width, "height": 920}, is_mobile=width < 500, has_touch=width < 500
        )
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", intercept)

        def field(key):
            return page.locator(f"[data-{key}]").first

        def go(path):
            response = page.goto("http://hub.test/planner/builder" + path)
            assert response.status == 200, response.status
            assert not errors, errors
            page.evaluate(
                """document.querySelector("form[data-workout-builder]").addEventListener("submit",e=>e.preventDefault())"""
            )

        def steps():
            assert page.locator("[data-workout-builder]").evaluate("f=>f.reportValidity()")
            page.locator("[data-workout-builder]").evaluate("f=>f.requestSubmit()")
            workout = json.loads(page.locator("input[name=workout]").input_value())
            return StructuredWorkout.model_validate(workout).model_dump()["steps"]

        go("?edit=15")
        assert field("duration-value").input_value() == "15"
        assert field("target-low").input_value() == "5:45"
        assert field("target-high").input_value() == "6:05"
        assert field("target-equivalent").inner_text().endswith("km/h")
        assert field("target-low").bounding_box()["y"] == field("target-high").bounding_box()["y"]
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert steps()[0]["target"] == definition["steps"][0]["target"]
        field("target-type").select_option("speed")
        assert steps()[0]["target"] == definition["steps"][0]["target"]
        field("target-type").select_option("pace")
        assert field("target-low").input_value() == "5:45"
        field("target-high").fill("5:66")
        assert not field("target-high").evaluate("e=>e.validity.valid")
        field("target-high").fill("6:05")
        field("duration-value").fill("0,425")
        assert steps()[0]["duration"]["value"] == 425
        field("add-repeat").click()
        assert steps()[1]["steps"][0]["duration"]["value"] == 240
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        go("")
        page.locator("[data-field=name]").fill("Ride")
        page.locator("[data-field=sport_type]").select_option("cycling")
        assert field("duration-value").input_value() == "5:00"
        field("target-type").select_option("speed")
        field("target-low").fill("27,5")
        field("target-high").fill("29.7")
        assert steps()[0]["target"] == {"type": "speed", "low": 27.5, "high": 29.7}
        page.locator("[data-field=sport_type]").select_option("walking")
        field("target-low").fill("5")
        field("target-high").fill("6")
        assert steps()[0]["target"] == {"type": "pace", "low": 600, "high": 720}
        page.locator("[data-field=sport_type]").select_option("rowing")
        field("target-type").select_option("rowing_pace")
        field("target-low").fill("1:55")
        field("target-high").fill("2:20")
        assert steps()[0]["target"] == {"type": "rowing_pace", "low": 115, "high": 140}
        assert not errors, errors
        page.close()
