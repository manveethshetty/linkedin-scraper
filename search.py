import csv
import json
import os
import random
import re
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from login import (
    is_captcha,
    is_phone_verification,
    login,
    wait_for_manual_verification,
)

DEFAULT_CRITERIA = {
    "technical_role": "Data Analyst",
    "minimum_experience": 2,
    "work_location": "Mangaluru",
}
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
DAILY_PROFILE_LIMIT = 50
MID_RUN_BREAK_AFTER = 24
CSV_FIELDS = (
    "Name",
    "Headline",
    "Location",
    "Profile_URL",
    "About",
    "Current_Company",
    "Current_Role",
    "Full_Experience_Chain",
    "All_Skills",
)


def profile_cooldown_seconds():
    """Pause between distinct profile visits, with occasional longer reads."""
    draw = random.random()
    if draw < 0.20:
        return random.uniform(10, 11)
    if draw < 0.85:
        return random.uniform(11, 13)
    return random.uniform(16, 18)


def pause_for_detail_action():
    time.sleep(random.uniform(2, 4))


def expand_about(page):
    button = page.locator('main section:has(#about) button:visible').filter(
        has_text=re.compile(r"see more", re.I)
    ).first
    if button.count():
        button.click()
        pause_for_detail_action()


def open_detail_page(page, url):
    pause_for_detail_action()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.locator("main").first.wait_for(state="visible", timeout=15000)


def normalize_source_url(source_url):
    try:
        parsed = urlsplit(source_url)
    except ValueError:
        return source_url
    hostname = parsed.hostname.lower() if parsed.hostname else ""
    linkedin_profile = hostname in {"linkedin.com", "www.linkedin.com"}
    if hostname == "linkedin.com":
        hostname = "www.linkedin.com"
    path = parsed.path.rstrip("/")
    if linkedin_profile and re.match(r"^/in/", path, re.IGNORECASE):
        path = path.lower()
    scheme = "https" if linkedin_profile else parsed.scheme.lower()
    return urlunsplit((scheme, hostname, path, "", ""))


def safe_text(page, selectors):
    for selector in selectors:
        locator = page.locator(selector).first
        if locator.count():
            try:
                text = locator.text_content(timeout=1500).strip()
                if text:
                    return text
            except Exception:
                pass
    return None


def month_number(value):
    month = value[:3].lower()
    return {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }.get(month, 1)


def parse_range(text):
    text = re.sub(r"\s+", " ", text or "").strip()
    date_token = (
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
        r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
        r"Nov(?:ember)?|Dec(?:ember)?|\d{4})\s+\d{4}|\d{4}"
    )
    match = re.search(
        rf"(?P<start>{date_token})\s*[-–]\s*"
        rf"(?P<end>Present|{date_token})",
        text,
        re.I,
    )
    if not match:
        return None, None
    return (
        _month_from_token(match.group("start"), is_end=False),
        _month_from_token(match.group("end"), is_end=True),
    )


def _month_from_token(token, is_end):
    if token.strip().lower() == "present":
        return date.today().strftime("%Y-%m")
    month_year = re.fullmatch(
        r"([A-Za-z]+)\s+(\d{4})",
        token.strip(),
    )
    if month_year:
        return f"{month_year.group(2)}-{month_number(month_year.group(1)):02d}"
    year = re.fullmatch(r"\d{4}", token.strip())
    if year:
        return f"{year.group(0)}-{'12' if is_end else '01'}"
    return None


def experience_from_text(text):
    date_token = (
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
        r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
        r"Nov(?:ember)?|Dec(?:ember)?|\d{4})\s+\d{4}|\d{4}"
    )
    pattern = re.compile(
        rf"({date_token})\s*[-–]\s*(Present|{date_token})",
        re.I,
    )
    ranges = []
    for match in pattern.finditer(text):
        start, end = parse_range(match.group(0))
        if start and end and end >= start:
            ranges.append((start, end))
    if not ranges:
        return None, ""

    ranges.sort()
    merged = []
    for start, end in ranges:
        start_month = int(start[:4]) * 12 + int(start[5:])
        end_month = int(end[:4]) * 12 + int(end[5:])
        if merged and start_month <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end_month)
        else:
            merged.append([start_month, end_month])
    total_months = sum(end - start for start, end in merged)
    return round(total_months / 12, 1), ranges[0][0]


def parse_experience_entry(text, parent_company=None):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or len(text) > 2500:
        return None

    dated_line = None
    for index, line in enumerate(lines):
        start_date, end_date = parse_range(line)
        if start_date and end_date:
            dated_line = index, start_date, end_date
            break
    if dated_line is None:
        return None
    date_index, start_date, end_date = dated_line
    role = re.split(r"\s*[·•]\s*", lines[0], maxsplit=1)[0].strip()
    if not role:
        return None

    company = parent_company
    if not company and date_index > 1:
        company = re.split(r"\s*[·•]\s*", lines[1], maxsplit=1)[0].strip()
    if not company:
        return None

    duration_match = re.search(r"\d+\s*(?:yr|year|yrs|years)[^\n]*", text, re.I)
    description = "\n".join(lines[date_index + 1:]) or None
    return {
        "company": company,
        "role": role,
        "start_date": start_date,
        "end_date": end_date,
        "duration": duration_match.group(0).strip() if duration_match else None,
        "description": description,
    }


def collect_profile(page, person):
    profile_url = person["url"]
    page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
    page.locator("main").first.wait_for(state="visible", timeout=15000)
    if is_phone_verification(page):
        raise RuntimeError(
            "LinkedIn requested phone verification while scraping a profile."
        )
    if is_captcha(page):
        page = wait_for_manual_verification(page.context, page)
    expand_about(page)

    about = safe_text(page, (
        'section:has(#about) div.display-flex.full-width',
        '[data-field="summary"]',
    ))
    current_role = safe_text(page, (
        "main div.text-body-medium.break-words",
        ".text-body-medium.break-words",
    ))
    location = safe_text(page, (
        "main div.text-body-small.inline.t-black--light.break-words",
        "span.text-body-small.inline.t-black--light",
    ))
    current_company = safe_text(page, (
        "main section:has(#experience) div.t-14.t-normal",
        "main section:has(#experience) span.t-14.t-normal",
    ))
    name = safe_text(page, ("main h1",))
    headline = current_role

    experience_url = profile_url.rstrip("/") + "/details/experience/"
    open_detail_page(page, experience_url)
    if is_phone_verification(page):
        raise RuntimeError(
            "LinkedIn requested phone verification while reading employment history."
        )
    if is_captcha(page):
        page = wait_for_manual_verification(page.context, page)

    history = []
    main = page.locator("main").first
    text = (
        main.text_content(timeout=3000)
        if main.count()
        else page.locator("body").text_content(timeout=3000)
    )
    experience_years, working_since = experience_from_text(text)

    items = page.locator("main li, section li")
    for index in range(items.count()):
        item = items.nth(index)
        if item.locator("li").count():
            continue
        try:
            text = item.text_content(timeout=1000)
        except Exception:
            continue
        parent = item.locator("xpath=ancestor::li[1]")
        parent_company = None
        if parent.count():
            parent_lines = [
                line.strip() for line in parent.first.text_content(timeout=1000).splitlines()
                if line.strip()
            ]
            parent_company = parent_lines[0] if parent_lines else None
        entry = parse_experience_entry(text, parent_company)
        if entry:
            history.append(entry)

    skills_url = profile_url.rstrip("/") + "/details/skills/"
    open_detail_page(page, skills_url)
    if is_phone_verification(page):
        raise RuntimeError(
            "LinkedIn requested phone verification while reading skills."
        )
    if is_captcha(page):
        page = wait_for_manual_verification(page.context, page)
    skills = page.locator("main li").evaluate_all(
        """items => items.map(item => (item.textContent || '')
          .split('\\n').map(value => value.trim()).filter(Boolean)[0])
          .filter(Boolean)"""
    )

    return {
        **person,
        "name": name or person.get("name"),
        "headline": headline or person.get("headline"),
        "skills": list(dict.fromkeys(skills)),
        "about": about,
        "source_url": person["url"],
        "consent_source": person.get("consent_source", "LinkedIn search result"),
        "current_company": current_company or (history[0]["company"] if history else None) or person.get("current"),
        "current_role": (history[0]["role"] if history else None) or current_role or person.get("headline"),
        "total_experience_years": experience_years,
        "work_location": location or person.get("location"),
        "employment_history": history,
        "experienceYears": experience_years,
        "workingSince": working_since,
    }


def apply_location_filter(page, location):
    page.get_by_text("Locations", exact=True).first.click()
    location_input = page.locator(
        'input[placeholder*="location" i]:visible, '
        'input[aria-label*="location" i]:visible'
    ).first
    location_input.wait_for(state="visible", timeout=8000)
    location_input.press_sequentially(location, delay=100)
    option = page.get_by_role("option").filter(
        has_text=re.compile(re.escape(location[:5]), re.I)
    ).first
    option.wait_for(state="visible", timeout=8000)
    option.click()
    page.get_by_text("Show results", exact=True).last.click()
    page.wait_for_url(re.compile(r"geoUrn="), timeout=15000)
    page.locator('[role="listitem"]').first.wait_for(
        state="visible",
        timeout=15000,
    )


def scrape_result_cards(page):
    items = page.locator('[role="listitem"]')
    items.first.wait_for(state="visible", timeout=15000)
    return items.evaluate_all(
        """items => items.flatMap(item => {
          const link = item.querySelector('a[href*="/in/"]');
          if (!link || !link.href) return [];
          const url = link.href.split('?')[0].replace(/\\/$/, '');
          const text = selector => {
            const element = item.querySelector(selector);
            return element ? (element.textContent || '').trim() : '';
          };
          const name = text('.entity-result__title-text') ||
            text('a[href*="/in/"] span[aria-hidden="true"]') ||
            (link.getAttribute('aria-label') || '').trim();
          if (!name) return [];
          return [{
            name,
            headline: text('.entity-result__primary-subtitle'),
            location: text('.entity-result__secondary-subtitle'),
            current: text('.entity-result__simple-insight-text'),
            url,
            source_url: url
          }];
        })"""
    )


def output_paths(criteria):
    role_slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        criteria["technical_role"].strip().lower(),
    ).strip("-")
    location_slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        criteria["work_location"].strip().lower(),
    ).strip("-")
    return {
        "all_csv": OUTPUT_DIR / f"{role_slug}-{location_slug}-all.csv",
        "matches_csv": OUTPUT_DIR / (
            f"{role_slug}-{location_slug}-"
            f"{criteria['minimum_experience']:g}yrs.csv"
        ),
        "json": OUTPUT_DIR / f"{role_slug}-{location_slug}.json",
        "progress": OUTPUT_DIR / f"{role_slug}-{location_slug}-progress.json",
        "daily": OUTPUT_DIR / "scrape-daily-limit.json",
        "daily_csv": OUTPUT_DIR / f"candidate-backup-{date.today().isoformat()}.csv",
    }


def read_json_file(path):
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as json_file:
        return json.load(json_file)


def atomic_write_json(path, payload):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with temporary_path.open("w", encoding="utf-8") as json_file:
        json.dump(payload, json_file, ensure_ascii=False, indent=2)
        json_file.flush()
    temporary_path.replace(path)


def load_daily_state(path):
    today = date.today().isoformat()
    saved = read_json_file(path)
    if saved is None or saved.get("date") != today:
        return {"date": today, "visited_urls": [], "mid_run_break_taken": False}
    urls = saved.get("visited_urls")
    if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
        raise ValueError(f"Invalid daily profile state in {path}")
    exported_urls = saved.get("exported_urls", [])
    if not isinstance(exported_urls, list) or not all(
        isinstance(url, str) for url in exported_urls
    ):
        raise ValueError(f"Invalid daily CSV state in {path}")
    mid_run_break_taken = saved.get("mid_run_break_taken", False)
    if not isinstance(mid_run_break_taken, bool):
        raise ValueError(f"Invalid daily break state in {path}")
    return {
        "date": today,
        "visited_urls": list(dict.fromkeys(urls)),
        "exported_urls": list(dict.fromkeys(exported_urls)),
        "mid_run_break_taken": mid_run_break_taken,
    }


def load_progress(path, criteria):
    saved = read_json_file(path)
    if saved is None or saved.get("criteria") != criteria:
        return {
            "date": date.today().isoformat(),
            "criteria": criteria,
            "attempted_urls": [],
            "completed_urls": [],
            "candidates": [],
            "known_profile_urls": [],
        }

    candidates = saved.get("candidates")
    completed_urls = saved.get("completed_urls")
    attempted_urls = saved.get("attempted_urls", [])
    known_profile_urls = saved.get("known_profile_urls", [])
    if (
        not isinstance(candidates, list)
        or not all(isinstance(item, dict) for item in candidates)
        or not isinstance(completed_urls, list)
        or not all(isinstance(url, str) for url in completed_urls)
        or not isinstance(attempted_urls, list)
        or not all(isinstance(url, str) for url in attempted_urls)
        or not isinstance(known_profile_urls, list)
        or not all(isinstance(url, str) for url in known_profile_urls)
    ):
        raise ValueError(f"Invalid candidate progress state in {path}")

    if saved.get("date") != date.today().isoformat():
        attempted_urls = []
    return {
        "date": date.today().isoformat(),
        "criteria": criteria,
        "attempted_urls": list(dict.fromkeys(attempted_urls)),
        "completed_urls": list(dict.fromkeys(completed_urls)),
        "known_profile_urls": list(dict.fromkeys(known_profile_urls)),
        "candidates": candidates,
    }


def write_candidates_csv(candidates, path):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with temporary_path.open("w", newline="", encoding="utf-8-sig") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for candidate in candidates:
            writer.writerow(candidate_csv_row(candidate))
        csv_file.flush()
    temporary_path.replace(path)


def candidate_csv_row(candidate):
    history = candidate.get("employment_history", [])
    skills = candidate.get("skills", [])
    if not isinstance(skills, list):
        skills = [skills] if skills else []
    return {
        "Name": candidate.get("name", ""),
        "Headline": candidate.get("headline") or candidate.get("current_role", ""),
        "Location": candidate.get("location") or candidate.get("work_location", ""),
        "Profile_URL": (
            candidate.get("source_url") or candidate.get("url", "")
        ),
        "About": candidate.get("about", ""),
        "Current_Company": candidate.get("current_company", ""),
        "Current_Role": candidate.get("current_role", ""),
        "Full_Experience_Chain": json.dumps(history, ensure_ascii=False),
        "All_Skills": "; ".join(
            str(skill).strip() for skill in skills if str(skill).strip()
        ),
    }


def append_daily_backup(candidates, path, exported_urls):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    existing_urls = set(exported_urls)
    if path.exists():
        with path.open(newline="", encoding="utf-8-sig") as csv_file:
            existing_urls.update(
                row.get("Profile_URL", "")
                for row in csv.DictReader(csv_file)
                if row.get("Profile_URL")
            )

    pending = [
        candidate
        for candidate in candidates
        if (candidate.get("source_url") or candidate.get("url"))
        not in existing_urls
    ]
    if not pending:
        return existing_urls

    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
        if write_header:
            writer.writeheader()
        for candidate in pending:
            writer.writerow(candidate_csv_row(candidate))
            profile_url = candidate.get("source_url") or candidate.get("url")
            if profile_url:
                existing_urls.add(profile_url)
        csv_file.flush()
        os.fsync(csv_file.fileno())
    return existing_urls


def save_progress(progress, daily_state, paths):
    candidates = progress["candidates"]
    daily_urls = set(daily_state.get("visited_urls", []))
    daily_candidates = [
        candidate
        for candidate in candidates
        if (candidate.get("source_url") or candidate.get("url")) in daily_urls
    ]
    minimum_experience = progress["criteria"]["minimum_experience"]
    matching_candidates = [
        candidate
        for candidate in candidates
        if candidate.get("total_experience_years") is not None
        and candidate["total_experience_years"] >= minimum_experience
    ]

    atomic_write_json(paths["progress"], progress)
    atomic_write_json(
        paths["json"],
        {"all": candidates, "matches": matching_candidates},
    )
    write_candidates_csv(candidates, paths["all_csv"])
    write_candidates_csv(matching_candidates, paths["matches_csv"])
    daily_state["exported_urls"] = sorted(
        append_daily_backup(
            daily_candidates,
            paths["daily_csv"],
            daily_state.get("exported_urls", []),
        )
    )
    atomic_write_json(paths["daily"], daily_state)


def search_candidates(
    page, criteria, progress, daily_state, paths, known_profile_urls=None
):
    role = criteria["technical_role"]
    selected_location = criteria["work_location"]
    locations = (
        ["Mangaluru", "Udupi"] if selected_location == "Both" else [selected_location]
    )
    people_by_url = {}

    if len(daily_state["visited_urls"]) >= DAILY_PROFILE_LIMIT:
        print(
            f"Daily profile limit ({DAILY_PROFILE_LIMIT}) already reached.",
            file=sys.stderr,
        )
        return progress["candidates"]

    for location in locations:
        print(f"Searching {role} in {location}...", file=sys.stderr)
        search_url = (
            "https://www.linkedin.com/search/results/people/"
            f"?keywords={quote(role)}&origin=GLOBAL_SEARCH_HEADER"
        )
        page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        if is_phone_verification(page):
            raise RuntimeError(
                "LinkedIn requested phone verification while searching."
            )
        if is_captcha(page):
            page = wait_for_manual_verification(page.context, page)

        apply_location_filter(page, location)
        filtered_url = page.url

        for page_number in range(1, 6):
            parts = urlsplit(filtered_url)
            query = dict(parse_qsl(parts.query, keep_blank_values=True))
            if page_number > 1:
                query["page"] = str(page_number)
            else:
                query.pop("page", None)
            page_url = urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
            )
            if page.url != page_url:
                page.goto(
                    page_url,
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
                if is_phone_verification(page):
                    raise RuntimeError(
                        "LinkedIn requested phone verification while paging search results."
                    )
                if is_captcha(page):
                    page = wait_for_manual_verification(page.context, page)

            results = scrape_result_cards(page)
            before = len(people_by_url)
            for person in results:
                people_by_url.setdefault(person["url"], person)
            print(
                f"Page {page_number}: {len(results)} results "
                f"({len(people_by_url)} unique total)",
                file=sys.stderr,
            )
            if not results or len(people_by_url) == before:
                break

    people = list(people_by_url.values())
    daily_urls = set(daily_state["visited_urls"])
    attempted_urls = set(progress["attempted_urls"])
    completed_urls = set(progress["completed_urls"])
    known_urls = {
        normalize_source_url(url) for url in (known_profile_urls or [])
    }
    progress["known_profile_urls"] = []

    visited_this_run = False
    for index, person in enumerate(people, start=1):
        profile_url = person["url"]
        if normalize_source_url(profile_url) in known_urls:
            progress["known_profile_urls"].append(
                normalize_source_url(profile_url)
            )
            print(f"Skipping profile already stored in PostgreSQL: {profile_url}", file=sys.stderr)
            continue
        if profile_url in completed_urls or profile_url in attempted_urls:
            continue
        if profile_url in daily_urls:
            print(f"Daily cap already counted this profile: {profile_url}", file=sys.stderr)
            continue
        if len(daily_urls) >= DAILY_PROFILE_LIMIT:
            print(
                f"Daily profile limit ({DAILY_PROFILE_LIMIT}) reached; "
                "remaining profiles will wait until tomorrow.",
                file=sys.stderr,
            )
            break

        if (
            len(daily_urls) >= MID_RUN_BREAK_AFTER
            and not daily_state.get("mid_run_break_taken", False)
        ):
            daily_state["mid_run_break_taken"] = True
            atomic_write_json(paths["daily"], daily_state)
            break_seconds = random.uniform(30, 60)
            print(
                f"Taking a {break_seconds:.0f}-second break after "
                f"{MID_RUN_BREAK_AFTER} profiles.",
                file=sys.stderr,
            )
            time.sleep(break_seconds)

        daily_state["visited_urls"].append(profile_url)
        daily_urls.add(profile_url)
        progress["attempted_urls"].append(profile_url)
        atomic_write_json(paths["daily"], daily_state)
        atomic_write_json(paths["progress"], progress)

        if visited_this_run:
            cooldown = profile_cooldown_seconds()
            time.sleep(cooldown - 2)
            time.sleep(2)
        visited_this_run = True

        try:
            candidate = collect_profile(page, person)
            existing_index = next(
                (
                    candidate_index
                    for candidate_index, existing in enumerate(progress["candidates"])
                    if existing.get("url") == profile_url
                ),
                None,
            )
            if existing_index is None:
                progress["candidates"].append(candidate)
            else:
                progress["candidates"][existing_index] = candidate
            progress["completed_urls"].append(profile_url)
            experience = candidate["total_experience_years"]
            print(
                f"[{index}/{len(people)}] {person['name']} — "
                f"{experience if experience is not None else '?'} yrs",
                file=sys.stderr,
            )
            save_progress(progress, daily_state, paths)
        except RuntimeError as error:
            print(str(error), file=sys.stderr)
            save_progress(progress, daily_state, paths)
    return progress["candidates"]


def main():
    if len(sys.argv) > 3:
        raise SystemExit(
            "Pass optional JSON criteria and known profile URLs as arguments."
        )
    if len(sys.argv) >= 2:
        try:
            criteria = json.loads(sys.argv[1])
        except json.JSONDecodeError as error:
            raise SystemExit(f"Invalid criteria JSON: {error}")
    else:
        criteria = DEFAULT_CRITERIA.copy()

    known_profile_urls = []
    if len(sys.argv) == 3:
        try:
            known_profile_urls = json.loads(sys.argv[2])
        except json.JSONDecodeError as error:
            raise SystemExit(f"Invalid known profile URL list: {error}")
        if not isinstance(known_profile_urls, list) or not all(
            isinstance(url, str) for url in known_profile_urls
        ):
            raise SystemExit("Known profile URLs must be a JSON string array.")

    paths = output_paths(criteria)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    progress = load_progress(paths["progress"], criteria)
    daily_state = load_daily_state(paths["daily"])
    save_progress(progress, daily_state, paths)

    session = None
    try:
        if len(daily_state["visited_urls"]) < DAILY_PROFILE_LIMIT:
            session = login()
            candidates = search_candidates(
                session["page"],
                criteria,
                progress,
                daily_state,
                paths,
                known_profile_urls,
            )
        else:
            print(
                f"Daily profile limit ({DAILY_PROFILE_LIMIT}) reached; "
                "returning saved progress.",
                file=sys.stderr,
            )
            candidates = progress["candidates"]

        minimum_experience = criteria["minimum_experience"]
        matching_candidates = [
            candidate
            for candidate in candidates
            if candidate["total_experience_years"] is not None
            and candidate["total_experience_years"] >= minimum_experience
        ]
        save_progress(progress, daily_state, paths)
        print(
            f"Saved {len(candidates)} candidates to "
            f"{paths['all_csv']} and {paths['json']}",
            file=sys.stderr,
        )
        print(
            f"Saved {len(matching_candidates)} matching candidates to "
            f"{paths['matches_csv']}",
            file=sys.stderr,
        )
        print(
            json.dumps(
                {
                    "candidates": candidates,
                    "known_profile_urls": progress.get("known_profile_urls", []),
                },
                ensure_ascii=False,
            )
        )
    finally:
        if session is not None:
            session["browser"].close()
            session["playwright"].stop()


if __name__ == "__main__":
    main()
