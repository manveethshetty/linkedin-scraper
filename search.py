import csv
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from login import (
    is_captcha,
    is_phone_verification,
    login,
    pause,
    wait_for_manual_verification,
)

DEFAULT_CRITERIA = {
    "technical_role": "Data Analyst",
    "minimum_experience": 2,
    "work_location": "Mangaluru",
}
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
CSV_FIELDS = (
    "name",
    "headline",
    "location",
    "current",
    "experienceYears",
    "workingSince",
    "url",
    "about",
    "source_url",
    "current_company",
    "current_role",
    "total_experience_years",
    "work_location",
    "employment_history",
)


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
                text = locator.inner_text(timeout=1500).strip()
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


def collect_profile(page, person):
    profile_url = person["url"]
    page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
    pause(page, 1200, 2200)
    if is_phone_verification(page):
        raise RuntimeError(
            "LinkedIn requested phone verification while scraping a profile."
        )
    if is_captcha(page):
        page = wait_for_manual_verification(page.context, page)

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

    experience_url = profile_url.rstrip("/") + "/details/experience/"
    page.goto(experience_url, wait_until="domcontentloaded", timeout=30000)
    pause(page, 1300, 2300)
    if is_phone_verification(page):
        raise RuntimeError(
            "LinkedIn requested phone verification while reading employment history."
        )
    if is_captcha(page):
        page = wait_for_manual_verification(page.context, page)

    history = []
    main = page.locator("main").first
    text = (
        main.inner_text(timeout=3000)
        if main.count()
        else page.locator("body").inner_text(timeout=3000)
    )
    experience_years, working_since = experience_from_text(text)

    items = page.locator("main li, section li")
    for index in range(items.count()):
        item = items.nth(index)
        try:
            text = item.inner_text(timeout=1000)
        except Exception:
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) < 2 or len(text) > 2500:
            continue

        date_line = next(
            (
                line for line in lines
                if re.search(
                    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|\d{4}).*(Present|\d{4})",
                    line,
                    re.I,
                )
            ),
            None,
        )
        start_date, end_date = parse_range(date_line or "")
        duration_match = re.search(
            r"\d+\s*(?:yr|year|yrs|years)[^\n]*",
            text,
            re.I,
        )
        history.append({
            "company": lines[1],
            "role": lines[0],
            "start_date": start_date,
            "end_date": end_date,
            "duration": duration_match.group(0).strip() if duration_match else None,
            "description": "\n".join(lines[2:]) if len(lines) > 2 else None,
        })

    return {
        **person,
        "about": about,
        "source_url": person["url"],
        "current_company": current_company or person.get("current"),
        "current_role": current_role or person.get("headline"),
        "total_experience_years": experience_years,
        "work_location": location or person.get("location"),
        "employment_history": history,
        "experienceYears": experience_years,
        "workingSince": working_since,
    }


def apply_location_filter(page, location):
    page.get_by_text("Locations", exact=True).first.click()
    pause(page, 800, 1500)
    location_input = page.locator(
        'input[placeholder*="location" i]:visible, '
        'input[aria-label*="location" i]:visible'
    ).first
    location_input.wait_for(state="visible", timeout=8000)
    location_input.press_sequentially(location, delay=100)
    pause(page, 1500, 2500)
    option = page.get_by_role("option").filter(
        has_text=re.compile(re.escape(location[:5]), re.I)
    ).first
    option.wait_for(state="visible", timeout=8000)
    option.click()
    pause(page, 800, 1500)
    page.get_by_text("Show results", exact=True).last.click()
    page.wait_for_url(re.compile(r"geoUrn="), timeout=15000)
    pause(page, 2000, 3500)


def scrape_result_cards(page):
    for _ in range(6):
        page.mouse.wheel(0, 900)
        pause(page, 400, 800)

    people = []
    items = page.locator('[role="listitem"]')
    for index in range(items.count()):
        item = items.nth(index)
        link = item.locator('a[href*="/in/"]').first
        if not link.count():
            continue
        href = link.get_attribute("href")
        if not href:
            continue
        profile_url = normalize_source_url(
            href if href.startswith("http") else "https://www.linkedin.com" + href
        )
        lines = [
            line.strip()
            for line in item.inner_text().splitlines()
            if line.strip()
        ]
        lines = [
            line for line in lines
            if not re.match(r"^(?:•|Connect|Follow|Message|Pending)$", line, re.I)
        ]
        current = next(
            (line for line in lines if re.match(r"^(Current|Past):", line)),
            "",
        )
        rest = [
            line for line in lines
            if line != current and not re.search(r"followers$", line, re.I)
        ]
        name = rest[0] if rest else link.inner_text().strip()
        if not name:
            continue
        people.append({
            "name": name,
            "headline": rest[1] if len(rest) > 1 else "",
            "location": rest[2] if len(rest) > 2 else "",
            "current": current,
            "url": profile_url,
            "source_url": profile_url,
        })
    return people


def search_candidates(page, criteria):
    role = criteria["technical_role"]
    selected_location = criteria["work_location"]
    locations = (
        ["Mangaluru", "Udupi"] if selected_location == "Both" else [selected_location]
    )
    people_by_url = {}

    for location in locations:
        print(f"Searching {role} in {location}...", file=sys.stderr)
        search_url = (
            "https://www.linkedin.com/search/results/people/"
            f"?keywords={quote(role)}&origin=GLOBAL_SEARCH_HEADER"
        )
        page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        pause(page, 1800, 2600)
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
                pause(page, 1800, 2600)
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

    candidates = []
    people = list(people_by_url.values())[:50]
    for index, person in enumerate(people, start=1):
        try:
            candidate = collect_profile(page, person)
            candidates.append(candidate)
            experience = candidate["total_experience_years"]
            print(
                f"[{index}/{len(people)}] {person['name']} — "
                f"{experience if experience is not None else '?'} yrs",
                file=sys.stderr,
            )
        except RuntimeError as error:
            print(str(error), file=sys.stderr)
    return candidates


def write_candidates_csv(candidates, path):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for candidate in candidates:
            row = {
                field: candidate.get(field)
                for field in CSV_FIELDS
                if field != "employment_history"
            }
            row["employment_history"] = json.dumps(
                candidate.get("employment_history", []),
                ensure_ascii=False,
            )
            writer.writerow(row)


def main():
    if len(sys.argv) > 2:
        raise SystemExit("Pass no arguments for the default search or one JSON criteria argument.")
    if len(sys.argv) == 2:
        try:
            criteria = json.loads(sys.argv[1])
        except json.JSONDecodeError as error:
            raise SystemExit(f"Invalid criteria JSON: {error}")
    else:
        criteria = DEFAULT_CRITERIA.copy()

    session = login()
    try:
        candidates = search_candidates(session["page"], criteria)
        minimum_experience = criteria["minimum_experience"]
        matching_candidates = [
            candidate
            for candidate in candidates
            if candidate["total_experience_years"] is not None
            and candidate["total_experience_years"] >= minimum_experience
        ]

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
        all_path = OUTPUT_DIR / f"{role_slug}-{location_slug}-all.csv"
        matches_path = OUTPUT_DIR / (
            f"{role_slug}-{location_slug}-{minimum_experience:g}yrs.csv"
        )
        write_candidates_csv(candidates, all_path)
        write_candidates_csv(matching_candidates, matches_path)
        json_path = OUTPUT_DIR / f"{role_slug}-{location_slug}.json"
        with json_path.open("w", encoding="utf-8") as json_file:
            json.dump(
                {"all": candidates, "matches": matching_candidates},
                json_file,
                ensure_ascii=False,
                indent=2,
            )
        print(
            f"Saved {len(candidates)} candidates to {all_path} and {json_path}",
            file=sys.stderr,
        )
        print(
            f"Saved {len(matching_candidates)} matching candidates to {matches_path}",
            file=sys.stderr,
        )
        print(json.dumps({"candidates": candidates}, ensure_ascii=False))
    finally:
        session["browser"].close()
        session["playwright"].stop()


if __name__ == "__main__":
    main()
