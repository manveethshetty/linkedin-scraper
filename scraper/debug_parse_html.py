"""Re-run the scraper's parsing on pages saved with SCRAPER_SAVE_HTML=1.

    python scraper/debug_parse_html.py output/debug-html/<url-hash>
    python scraper/debug_parse_html.py output/debug-html/search-results/<role>-<location>-p1.html

The folder holds profile.html, experience.html and skills.html as the scraper
saw them; a single .html file is a saved search result page. They are loaded into a local headless browser with JavaScript off
and every network request blocked, so nothing is fetched from LinkedIn and no
profile visit is used. The output shows what search.py extracts, to fix the
parser against real page structure.
"""

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from search import (
    experience_entries_from_items,
    experience_from_text,
    list_items,
    profile_fields,
    profile_skills,
    read_result_cards,
    read_skills,
)


def load(page, path):
    page.set_content(path.read_text(encoding="utf-8"), wait_until="domcontentloaded")


def parse_folder(page, folder):
    result = {"folder": str(folder)}
    profile = folder / "profile.html"
    if profile.exists():
        load(page, profile)
        result["profile"] = profile_fields(page)
        result["top_skills"] = profile_skills(page)

    experience = folder / "experience.html"
    if experience.exists():
        load(page, experience)
        items = list_items(page)
        main = page.locator("main").first
        text = (main if main.count() else page.locator("body")).text_content() or ""
        years, since = experience_from_text(text)
        result["experience"] = {
            "total_experience_years": years,
            "working_since": since,
            "employment_history": experience_entries_from_items(items),
            "raw_list_items": items,
        }

    skills = folder / "skills.html"
    if skills.exists():
        load(page, skills)
        history = result.get("experience", {}).get("employment_history", [])
        result["skills"] = read_skills(page, history, result.get("top_skills", []))
    return result


def parse_results_page(page, path):
    load(page, path)
    return {"file": str(path), **read_result_cards(page)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "folder", type=Path,
        help="output/debug-html/<url-hash>, or a saved search result page (.html)",
    )
    parser.add_argument(
        "--no-raw", action="store_true", help="omit the raw list items"
    )
    args = parser.parse_args()
    if not (args.folder.is_dir() or args.folder.suffix == ".html"):
        raise SystemExit(f"Not a folder or .html file: {args.folder}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        # bypass_csp: saved LinkedIn pages carry a Trusted Types policy that
        # blocks loading them with set_content.
        context = browser.new_context(java_script_enabled=False, bypass_csp=True)
        context.route("**/*", lambda route: route.abort())
        try:
            if args.folder.is_dir():
                result = parse_folder(context.new_page(), args.folder)
            else:
                result = parse_results_page(context.new_page(), args.folder)
        finally:
            browser.close()

    if args.no_raw and "experience" in result:
        result["experience"].pop("raw_list_items", None)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
