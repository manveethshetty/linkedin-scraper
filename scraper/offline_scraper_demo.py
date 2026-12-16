"""Run the real scraper against 150 synthetic LinkedIn-like profiles, offline.

Run from the repository root with: python scraper/offline_scraper_demo.py
Outputs are saved in a new, ignored output/offline-demo-* directory.
"""

import contextlib
import argparse
import csv
import io
import json
import re
import sys
import time
from datetime import datetime
from html import escape
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

import search


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROFILE_COUNT = 150
RESULTS_PER_PAGE = 30


def person_name(index):
    return f"Demo Candidate {index:03d}"


def profile_url(index):
    return f"https://www.linkedin.com/in/offline-demo-{index:03d}"


def search_page(page_number, role, location):
    first = (page_number - 1) * RESULTS_PER_PAGE + 1
    last = min(page_number * RESULTS_PER_PAGE, PROFILE_COUNT)
    cards = "".join(
        f'<div role="listitem">'
        f'<a href="{profile_url(index)}"><span aria-hidden="true">'
        f'{person_name(index)}</span></a>'
        f'<div class="entity-result__title-text">{person_name(index)}</div>'
        f'<div class="entity-result__primary-subtitle">{escape(role)}</div>'
        f'<div class="entity-result__secondary-subtitle">{escape(location)}</div>'
        f'<div class="entity-result__simple-insight-text">Demo Company</div>'
        f'</div>'
        for index in range(first, last + 1)
    )
    return f"""<!doctype html><html><body>
      <button type="button">Locations</button>
      <input placeholder="Add a location" aria-label="location">
      <div role="option" onclick="document.getElementById('mock-location').value = 'Mangaluru'">Mangaluru</div>
      <div role="option" onclick="document.getElementById('mock-location').value = 'Udupi'">Udupi</div>
      <form action="https://www.linkedin.com/search/results/people/" method="get">
        <input id="mock-location" type="hidden" name="geoUrn" value="{escape(location)}">
        <button type="submit">Show results</button>
      </form>
      <p>OFFLINE DEMO — synthetic candidate data</p>
      <main>{cards}</main>
    </body></html>"""


def main_profile(index, role, location):
    name = escape(person_name(index))
    about = escape(
        f"Full About for {person_name(index)}: Python and SQL analytics.",
        quote=True,
    )
    return f"""<!doctype html><html><body><main>
      <h1>{name}</h1>
      <p>OFFLINE DEMO — synthetic candidate data</p>
      <div class="text-body-medium break-words">{escape(role)}</div>
      <div class="text-body-small inline t-black--light break-words">{escape(location)}</div>
      <section><span id="about"></span>
        <div class="display-flex full-width">
          <span id="about-text">Short About</span>
          <button type="button" data-full-about="{about}"
            onclick="document.getElementById('about-text').textContent =
              this.dataset.fullAbout; this.remove();">See more</button>
        </div>
      </section>
      <section><span id="experience"></span>
        <div class="t-14 t-normal">Demo Company</div>
      </section>
    </main></body></html>"""


def experience_page(index, role):
    dates = "Jan 2020 - Jan 2024" if index % 2 else "Jan 2025 - Jan 2026"
    if index % 10 == 5:
        return f"""<!doctype html><html><body><main>
          <p>OFFLINE DEMO — synthetic candidate data</p>
          <ul><li>Demo Company\nJan 2020 - Jan 2024
            <ul><li>Senior {escape(role)}\nJan 2022 - Jan 2024\nLed dashboards.</li>
                <li>{escape(role)}\nJan 2020 - Jan 2022\nBuilt dashboards.</li></ul>
          </li></ul>
        </main></body></html>"""
    return f"""<!doctype html><html><body><main>
      <p>OFFLINE DEMO — synthetic candidate data</p>
      <ul><li>{escape(role)}\nDemo Company\n{dates}\n
        Built reporting dashboards with SQL.</li></ul>
    </main></body></html>"""


def skills_page(index):
    return """<!doctype html><html><body><main><ul>
      <p>OFFLINE DEMO — synthetic candidate data</p>
      <li>Python</li><li>SQL</li><li>Data Analysis</li>
    </ul></main></body></html>"""


def run_demo(criteria=None, *, visible=False, full_pace=False):
    criteria = criteria or search.DEFAULT_CRITERIA.copy()
    role = criteria["technical_role"]
    selected_location = criteria["work_location"]
    output_dir = PROJECT_ROOT / "output" / (
        "offline-demo-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    )
    output_dir.mkdir(parents=True)
    requested_urls = []
    waits = []
    real_sleep = time.sleep

    def demo_sleep(seconds):
        waits.append(seconds)
        if visible:
            real_sleep(min(seconds * 0.05, 2.5))

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not visible, slow_mo=50 if visible else 0)
        context = browser.new_context()

        def respond(route):
            url = route.request.url
            requested_urls.append(url)
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.hostname != "www.linkedin.com":
                route.abort()
                raise AssertionError(f"Unexpected external request: {url}")
            if parts.path == "/search/results/people/":
                page_number = int(parse_qs(parts.query).get("page", ["1"])[0])
                location = parse_qs(parts.query).get("geoUrn", [selected_location])[0]
                if location == "Both":
                    location = "Mangaluru"
                body = search_page(page_number, role, location)
            else:
                match = re.fullmatch(
                    r"/in/offline-demo-(\d{3})(?:/details/(experience|skills)/)?",
                    parts.path,
                )
                if not match:
                    route.abort()
                    raise AssertionError(f"Unexpected mock path: {url}")
                index = int(match.group(1))
                section = match.group(2)
                location = selected_location if selected_location != "Both" else "Mangaluru"
                body = (
                    experience_page(index, role) if section == "experience" else
                    skills_page(index) if section == "skills" else
                    main_profile(index, role, location)
                )
            route.fulfill(status=200, content_type="text/html", body=body)

        context.route("**/*", respond)
        page = context.new_page()
        fake_session = {"browser": browser, "page": page, "playwright": playwright}
        stdout = io.StringIO()
        sleep_patch = (
            patch.object(search.time, "sleep", side_effect=demo_sleep)
            if not full_pace else contextlib.nullcontext()
        )
        try:
            with patch.object(search, "OUTPUT_DIR", output_dir), patch.object(
                search, "login", return_value=fake_session
            ), sleep_patch, patch.object(
                search.sys, "argv", ["search.py", json.dumps(criteria)]
            ), patch.object(
                search, "DEFAULT_CRITERIA", criteria
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(sys.__stdout__):
                paths = search.output_paths(criteria)
                search.main()
        finally:
            if browser.is_connected():
                browser.close()

    payload = json.loads(stdout.getvalue())
    candidates = payload["candidates"]
    state = json.loads(paths["daily"].read_text(encoding="utf-8"))
    with paths["daily_csv"].open(
        newline="", encoding="utf-8"
    ) as backup_file:
        backup_rows = list(csv.DictReader(backup_file))
    with paths["matches_csv"].open(
        newline="", encoding="utf-8-sig"
    ) as matches_file:
        matching_rows = list(csv.DictReader(matches_file))
    saved_results = json.loads(paths["json"].read_text(encoding="utf-8"))
    # MAX_PROFILES_PER_RUN (e.g. 5 for a live test) lowers the visit count.
    visits = search.max_profiles_per_run()
    expected_matches = sum(
        (4 if index % 2 else 1) >= criteria["minimum_experience"]
        for index in range(1, visits + 1)
    )

    profile_requests = [
        url for url in requested_urls
        if re.fullmatch(r"/in/offline-demo-\d{3}", urlsplit(url).path)
    ]
    assert len(candidates) == visits, f"Expected {visits} candidates, got {len(candidates)}"
    assert len(state["visited_urls"]) == visits
    assert state["mid_run_break_taken"] is (visits > search.MID_RUN_BREAK_AFTER)
    assert len(backup_rows) == visits
    assert len(matching_rows) == expected_matches
    assert len(saved_results["all"]) == visits
    assert len(saved_results["matches"]) == expected_matches
    assert len(profile_requests) == visits
    assert all("Full About" in candidate["about"] for candidate in candidates)
    assert all(candidate["employment_history"] for candidate in candidates)
    assert all(candidate["employment_history"][0]["company"] == "Demo Company" for candidate in candidates)
    assert all(
        len(candidate["employment_history"]) == 2
        and [entry["role"] for entry in candidate["employment_history"]]
        == [f"Senior {role}", role]
        and all(entry["company"] == "Demo Company" for entry in candidate["employment_history"])
        for candidate in candidates if int(candidate["url"].rsplit("-", 1)[1]) % 10 == 5
    )
    assert all(candidate["skills"] == ["Python", "SQL", "Data Analysis"] for candidate in candidates)
    if not full_pace:
        if visits > search.MID_RUN_BREAK_AFTER:
            assert any(30 <= seconds <= 60 for seconds in waits)
        assert len([seconds for seconds in waits if seconds == 2]) == visits - 1
    if search.save_html_enabled():
        debug_root = output_dir / search.DEBUG_HTML_DIRNAME
        saved = sorted(path for path in debug_root.iterdir() if path.name != "search-results")
        assert len(saved) == visits, f"Expected {visits} debug folders, got {len(saved)}"
        results_pages = list((debug_root / "search-results").glob("*.html"))
        assert results_pages, "Expected saved search result pages"
        assert all(
            sorted(path.name for path in folder.iterdir())
            == ["experience.html", "profile.html", "skills.html"]
            for folder in saved
        )
        print(f"Debug HTML: {output_dir / search.DEBUG_HTML_DIRNAME}")

    print(f"PASS: {PROFILE_COUNT} synthetic results, {visits} profiles visited and saved")
    print("About, experience, skills, daily cap, break, and output files verified")
    print(f"{expected_matches} of the {visits} visited profiles meet the experience filter")
    print(f"Output: {output_dir}")
    print(f"CSV: {paths['all_csv']}")
    return output_dir


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", default="Data Analyst")
    parser.add_argument("--location", choices=["Mangaluru", "Udupi", "Both"], default="Mangaluru")
    parser.add_argument("--experience", type=float, default=2)
    parser.add_argument("--visible", action="store_true")
    parser.add_argument("--full-pace", action="store_true")
    args = parser.parse_args()
    if not args.role.strip() or args.experience < 0:
        parser.error("role must be non-empty and experience must be non-negative")
    run_demo(
        {
            "technical_role": args.role.strip(),
            "work_location": args.location,
            "minimum_experience": args.experience,
        },
        visible=args.visible,
        full_pace=args.full_pace,
    )
