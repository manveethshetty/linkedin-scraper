"""Run the real scraper against 150 synthetic LinkedIn-like profiles, offline.

Run from the repository root with: python offline_scraper_demo.py
Outputs are saved in a new, ignored output/offline-demo-* directory.
"""

import contextlib
import csv
import io
import json
import re
from datetime import datetime
from html import escape
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

import search


PROJECT_ROOT = Path(__file__).resolve().parent
PROFILE_COUNT = 150
RESULTS_PER_PAGE = 30


def person_name(index):
    return f"Demo Candidate {index:03d}"


def profile_url(index):
    return f"https://www.linkedin.com/in/offline-demo-{index:03d}"


def search_page(page_number):
    first = (page_number - 1) * RESULTS_PER_PAGE + 1
    last = min(page_number * RESULTS_PER_PAGE, PROFILE_COUNT)
    cards = "".join(
        f'<div role="listitem">'
        f'<a href="{profile_url(index)}"><span aria-hidden="true">'
        f'{person_name(index)}</span></a>'
        f'<div class="entity-result__title-text">{person_name(index)}</div>'
        f'<div class="entity-result__primary-subtitle">Data Analyst</div>'
        f'<div class="entity-result__secondary-subtitle">Mangaluru</div>'
        f'<div class="entity-result__simple-insight-text">Demo Company</div>'
        f'</div>'
        for index in range(first, last + 1)
    )
    return f"""<!doctype html><html><body>
      <button type="button">Locations</button>
      <input placeholder="Add a location" aria-label="location">
      <div role="option">Mangaluru</div>
      <form action="https://www.linkedin.com/search/results/people/" method="get">
        <input type="hidden" name="geoUrn" value="mock-mangaluru">
        <button type="submit">Show results</button>
      </form>
      <main>{cards}</main>
    </body></html>"""


def main_profile(index):
    name = escape(person_name(index))
    about = escape(
        f"Full About for {person_name(index)}: Python and SQL analytics.",
        quote=True,
    )
    return f"""<!doctype html><html><body><main>
      <h1>{name}</h1>
      <div class="text-body-medium break-words">Data Analyst</div>
      <div class="text-body-small inline t-black--light break-words">Mangaluru</div>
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


def experience_page(index):
    dates = "Jan 2020 - Jan 2024" if index % 2 else "Jan 2025 - Jan 2026"
    return f"""<!doctype html><html><body><main>
      <ul><li>Data Analyst\nDemo Company\n{dates}\n
        Built reporting dashboards with SQL.</li></ul>
    </main></body></html>"""


def skills_page(index):
    return """<!doctype html><html><body><main><ul>
      <li>Python</li><li>SQL</li><li>Data Analysis</li>
    </ul></main></body></html>"""


def run_demo():
    output_dir = PROJECT_ROOT / "output" / (
        "offline-demo-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    )
    output_dir.mkdir(parents=True)
    requested_urls = []
    waits = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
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
                body = search_page(page_number)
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
                body = (
                    experience_page(index) if section == "experience" else
                    skills_page(index) if section == "skills" else
                    main_profile(index)
                )
            route.fulfill(status=200, content_type="text/html", body=body)

        context.route("**/*", respond)
        page = context.new_page()
        fake_session = {"browser": browser, "page": page, "playwright": playwright}
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with patch.object(search, "OUTPUT_DIR", output_dir), patch.object(
                search, "login", return_value=fake_session
            ), patch.object(
                search.time, "sleep", side_effect=lambda seconds: waits.append(seconds)
            ), patch.object(
                search.sys, "argv", ["search.py"]
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                search.main()
        finally:
            if browser.is_connected():
                browser.close()

    payload = json.loads(stdout.getvalue())
    candidates = payload["candidates"]
    state = json.loads((output_dir / "scrape-daily-limit.json").read_text(encoding="utf-8"))
    with next(output_dir.glob("candidate-backup-*.csv")).open(
        newline="", encoding="utf-8"
    ) as backup_file:
        backup_rows = list(csv.DictReader(backup_file))
    with next(output_dir.glob("*-2yrs.csv")).open(
        newline="", encoding="utf-8-sig"
    ) as matches_file:
        matching_rows = list(csv.DictReader(matches_file))
    saved_results = json.loads(
        (output_dir / "data-analyst-mangaluru.json").read_text(encoding="utf-8")
    )

    profile_requests = [
        url for url in requested_urls
        if re.fullmatch(r"/in/offline-demo-\d{3}", urlsplit(url).path)
    ]
    assert len(candidates) == 50, f"Expected 50 candidates, got {len(candidates)}"
    assert len(state["visited_urls"]) == 50
    assert state["mid_run_break_taken"] is True
    assert len(backup_rows) == 50
    assert len(matching_rows) == 25
    assert len(saved_results["all"]) == 50
    assert len(saved_results["matches"]) == 25
    assert len(profile_requests) == 50
    assert all("Full About" in candidate["about"] for candidate in candidates)
    assert all(candidate["employment_history"] for candidate in candidates)
    assert all(
        candidate["employment_history"][0]["role"] == "Data Analyst"
        and candidate["employment_history"][0]["company"] == "Demo Company"
        for candidate in candidates
    )
    assert all(candidate["skills"] == ["Python", "SQL", "Data Analysis"] for candidate in candidates)
    assert any(30 <= seconds <= 60 for seconds in waits)
    assert len([seconds for seconds in waits if seconds == 2]) == 49

    print(f"PASS: {PROFILE_COUNT} synthetic results, 50 profiles visited and saved")
    print("About, experience, skills, daily cap, break, and output files verified")
    print("25 of the 50 visited profiles meet the 2-year experience filter")
    print(f"Output: {output_dir}")


if __name__ == "__main__":
    run_demo()
