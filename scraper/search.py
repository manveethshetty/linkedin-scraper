import contextlib
import csv
import hashlib
import itertools
import json
import os
import random
import re
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from login import (
    PHONE_VERIFICATION_MESSAGE,
    VerificationRequired,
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
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "output"
DAILY_PROFILE_LIMIT = 50
MID_RUN_BREAK_AFTER = 24
MAX_CONSECUTIVE_PROFILE_FAILURES = 3
# Saved pages for offline parser debugging (SCRAPER_SAVE_HTML=1); git-ignored
# with the rest of output/, and removed by the backend's deletion requests.
DEBUG_HTML_DIRNAME = "debug-html"
# LinkedIn shows at most 100 result pages (about 1,000 people) per search.
LINKEDIN_MAX_RESULT_PAGES = 100
# Process exit codes read by backend/app/services/linkedin_scraper.py.
EXIT_OK = 0
EXIT_VERIFICATION_REQUIRED = 3
EXIT_BUSY = 4
# Lines that hold a date range are short ("Jan 2020 - Present · 4 yrs").
# Longer lines are description text that happens to mention years.
MAX_DATE_LINE_LENGTH = 80
# ...and start with the date, unlike a description that mentions "2019 - 2020".
DATE_LINE_START = re.compile(r"^(?:[A-Za-z]{3,9}\.?\s+)?\d{4}\s*[-–]")
SKILL_NOISE = re.compile(r"endorse|^show all|^see all|^\d+\s+\w+$", re.I)

# Returns every <li> under the root in document order, with only its own
# visible lines (nested <li> removed) and the index of its nearest <li>
# ancestor. LinkedIn renders visible text in span[aria-hidden="true"];
# pages without those spans fall back to plain text split on newlines.
LIST_ITEMS_SCRIPT = """
root => {
  const skip = 'nav, header, footer, [role="tablist"], [role="menu"]';
  const items = Array.from(root.querySelectorAll('li')).filter(li => !li.closest(skip));
  const indexOf = new Map(items.map((li, index) => [li, index]));
  const ownLines = li => {
    const clone = li.cloneNode(true);
    clone.querySelectorAll('li').forEach(node => node.remove());
    const spans = Array.from(clone.querySelectorAll('span[aria-hidden="true"]'))
      .filter(span => !span.parentElement.closest('span[aria-hidden="true"]'));
    const raw = spans.length
      ? spans.map(span => span.textContent || '')
      : (clone.textContent || '').split('\\n');
    return raw.map(text => text.replace(/\\s+/g, ' ').trim()).filter(Boolean);
  };
  const parentOf = li => {
    let node = li.parentElement ? li.parentElement.closest('li') : null;
    while (node && !indexOf.has(node)) {
      node = node.parentElement ? node.parentElement.closest('li') : null;
    }
    return node ? indexOf.get(node) : null;
  };
  return items.map(li => ({ lines: ownLines(li), parent: parentOf(li) }));
}
"""
# LinkedIn's 2026 profile pages have no <li> lists: each experience or skill
# entry is an element whose componentkey starts with "entity-collection-item"
# (class names are generated and change). Returns the same shape as
# LIST_ITEMS_SCRIPT: own text lines (nested entries removed) and the index of
# the nearest enclosing entry, so experience_entries_from_items works on both.
ENTITY_ITEMS_SCRIPT = """
root => {
  const entity = '[componentkey^="entity-collection-item"]';
  const skip = 'nav, header, footer, aside, [role="tablist"], [role="menu"]';
  // Several roles at one company are one entry holding a <ul> of role <li>s.
  const items = Array.from(root.querySelectorAll(`${entity}, ${entity} li`))
    .filter(item => !item.closest(skip));
  const indexOf = new Map(items.map((item, index) => [item, index]));
  const linesOf = element => (element.innerText || element.textContent || '')
    .split('\\n').map(text => text.replace(/\\s+/g, ' ').trim()).filter(Boolean);
  const parentOf = item => {
    for (let node = item.parentElement; node && node !== root; node = node.parentElement) {
      if (indexOf.has(node)) return indexOf.get(node);
    }
    return null;
  };
  return items.map(item => {
    const lines = linesOf(item);
    // Drop the lines that belong to entries nested inside this one.
    const nested = items.filter(other => other !== item && parentOf(other) === indexOf.get(item));
    const remove = new Map();
    nested.flatMap(linesOf).forEach(line => remove.set(line, (remove.get(line) || 0) + 1));
    const own = lines.filter(line => {
      const left = remove.get(line) || 0;
      if (left) { remove.set(line, left - 1); return false; }
      return true;
    });
    return { lines: own, parent: parentOf(item) };
  });
}
"""
ENTITY_ITEM_SELECTOR = '[componentkey^="entity-collection-item"]'
# Lines on experience entries that are not part of the role: the repeated
# "Present" badge and attachment names.
EXPERIENCE_LINE_NOISE = re.compile(
    r"^present$|^certificate$|\.(pdf|jpe?g|png|docx?)$", re.I
)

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


def max_profiles_per_run():
    """MAX_PROFILES_PER_RUN from the environment, capped at the daily limit.

    Lets a test run visit only a few profiles (e.g. 5) while the daily limit
    and the mid-run break stay as they are.
    """
    raw = os.getenv("MAX_PROFILES_PER_RUN", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DAILY_PROFILE_LIMIT
    return max(1, min(value, DAILY_PROFILE_LIMIT))


def max_result_pages():
    """MAX_RESULT_PAGES from the environment, 1-100 (default 100)."""
    raw = os.getenv("MAX_RESULT_PAGES", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return LINKEDIN_MAX_RESULT_PAGES
    return max(1, min(value, LINKEDIN_MAX_RESULT_PAGES))


def pause_between_result_pages():
    time.sleep(random.uniform(4, 8))


def save_html_enabled():
    return os.getenv("SCRAPER_SAVE_HTML", "").strip().lower() in {"1", "true", "yes"}


def save_debug_html(page, profile_url, name):
    """Keep the page as loaded so parsing can be fixed without another visit."""
    if not save_html_enabled():
        return
    folder = OUTPUT_DIR / DEBUG_HTML_DIRNAME / profile_url_hash(profile_url)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.html"
    temporary_path = target.with_suffix(".html.tmp")
    temporary_path.write_text(page.content(), encoding="utf-8")
    temporary_path.replace(target)


MAIN_TEXT_LENGTH_SCRIPT = "main => (main.innerText || '').length"


def load_lazy_sections(page, max_scrolls=8):
    """Scroll down like a reader until the page stops growing.

    LinkedIn's 2026 pages add About, Skills and long lists only after the
    page appears, and lists grow as they are scrolled. Reading or saving the
    page before this finds them missing.
    """
    viewport = page.viewport_size or {"width": 1280, "height": 800}
    page.mouse.move(viewport["width"] // 2, viewport["height"] // 2)
    last_length, unchanged = -1, 0
    for _ in range(max_scrolls):
        try:
            length = evaluate_main(page, MAIN_TEXT_LENGTH_SCRIPT)
        except PlaywrightError:
            break
        unchanged = unchanged + 1 if length == last_length else 0
        if unchanged >= 2:
            break
        last_length = length
        page.mouse.wheel(0, random.randint(700, 1100))
        time.sleep(random.uniform(0.8, 1.6))
    page.mouse.wheel(0, -20000)
    time.sleep(random.uniform(0.4, 0.9))


def pause_for_detail_action():
    time.sleep(random.uniform(2, 4))


def expand_about(page):
    button = page.locator(
        'main section:has(#about) button:visible, '
        'main section:has(h2:text-is("About")) button:visible'
    ).filter(
        has_text=re.compile(r"see more", re.I)
    ).first
    if button.count():
        button.click()
        pause_for_detail_action()


def open_page(page, url, require_main=True):
    """Open a LinkedIn page; a slow load is retried once after a short pause."""
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except PlaywrightTimeoutError:
        print(f"Slow page load, retrying once: {url}", file=sys.stderr)
        time.sleep(random.uniform(5, 10))
        response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if require_main:
        page.locator("main").first.wait_for(state="visible", timeout=20000)
    return response


def open_detail_page(page, url):
    pause_for_detail_action()
    return open_page(page, url, require_main=False)


def detail_page_available(page, url, response):
    """A missing optional detail page must not discard the main profile."""
    if response is not None and response.status in (404, 410):
        return False
    return urlsplit(page.url).path.rstrip("/") == urlsplit(url).path.rstrip("/")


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


# The line after a job's dates when it is that job's place: "Bengaluru,
# Karnataka, India · On-site", "Remote", "Manglore · Hybrid".
_PLACE = r"[A-Z][\w'’-]*(?: [\w'’-]+){0,2}"
_WORK_MODE = r"(?:On-site|Remote|Hybrid)"
JOB_LOCATION = re.compile(
    rf"^(?:{_PLACE}(?:, {_PLACE}){{1,3}}(?: · {_WORK_MODE})?"
    rf"|{_PLACE} · {_WORK_MODE}"
    rf"|{_WORK_MODE})$"
)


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
        # "· Full-time" alone: the member did not name the company. Keep the
        # role; company stays empty.
        company = company or None
    elif not company:
        return None

    duration_match = re.search(r"\d+\s*(?:yr|year|yrs|years)[^\n]*", text, re.I)
    after = lines[date_index + 1:]
    location = after.pop(0) if after and JOB_LOCATION.match(after[0]) else None
    return {
        "company": company,
        "role": role,
        "start_date": start_date,
        "end_date": end_date,
        "duration": duration_match.group(0).strip() if duration_match else None,
        "location": location,
        "description": "\n".join(after) or None,
    }


def _has_date_range(lines):
    for line in lines[:4]:
        if len(line) <= MAX_DATE_LINE_LENGTH and DATE_LINE_START.match(line):
            start_date, end_date = parse_range(line)
            if start_date and end_date:
                return True
    return False


def experience_entries_from_items(items):
    """Build employment history from LIST_ITEMS_SCRIPT output.

    A position is a list item with its own date range and no dated items
    inside it. An item that contains dated items is a company group, and its
    first line is the company for every role inside it. Undated items inside
    a position (description, skills) become that position's description.
    """
    children = {index: [] for index in range(len(items))}
    for index, item in enumerate(items):
        if item.get("parent") is not None:
            children[item["parent"]].append(index)

    dated = [_has_date_range(item.get("lines", [])) for item in items]
    has_dated_descendant = [False] * len(items)
    for index in reversed(range(len(items))):
        has_dated_descendant[index] = any(
            dated[child] or has_dated_descendant[child] for child in children[index]
        )
    is_position = [
        dated[index] and not has_dated_descendant[index] for index in range(len(items))
    ]

    entries = []
    for index, item in enumerate(items):
        if not is_position[index]:
            continue
        parent_company = None
        ancestor = item.get("parent")
        while ancestor is not None:
            if has_dated_descendant[ancestor]:
                lines = items[ancestor].get("lines", [])
                parent_company = (
                    re.split(r"\s*[·•]\s*", lines[0], maxsplit=1)[0].strip()
                    if lines else None
                )
                break
            ancestor = items[ancestor].get("parent")

        entry = parse_experience_entry("\n".join(item["lines"]), parent_company)
        if not entry:
            continue

        extra_lines = []
        pending = list(children[index])
        while pending:
            child = pending.pop(0)
            extra_lines.extend(items[child].get("lines", []))
            pending[0:0] = children[child]
        if extra_lines:
            entry["description"] = "\n".join(
                line for line in [entry["description"], *extra_lines] if line
            )
        entries.append(entry)
    return entries


# The lines after a heading, up to the next card, the "More profiles for you"
# sidebar or LinkedIn's footer (both inside <main> on 2026 pages).
SECTION_LINES_SCRIPT = """
(main, [heading, stop]) => {
  const clean = value => (value || '').replace(/\\s+/g, ' ').trim();
  const lines = (main.innerText || '').split('\\n').map(clean).filter(Boolean);
  const start = lines.findIndex(line => new RegExp(heading, 'i').test(line));
  if (start < 0) return [];
  const end = new RegExp(stop, 'i');
  const out = [];
  for (const line of lines.slice(start + 1)) {
    if (end.test(line)) break;
    out.push(line);
  }
  return out;
}
"""
SKILLS_HEADING = r"^Skills(?: \(\d+\))?$"
SECTION_END = (
    r"^(show all|show more|more profiles for you|people also viewed|"
    r"people you may know|accessibility|about|activity|experience|education|"
    r"licenses & certifications|projects|courses|honors & awards|languages|"
    r"recommendations|interests|following|organizations|volunteering|"
    r"publications|causes)$"
)


def section_lines(page, heading):
    return evaluate_main(page, SECTION_LINES_SCRIPT, [heading, SECTION_END])
SKILL_TABS = {
    "skills", "all", "industry knowledge", "tools & technologies",
    "interpersonal skills", "other skills", "languages", "about",
}
SKILL_TEXT_NOISE = re.compile(
    r"endorse|\bat\b|experiences? |compan(y|ies)|assessment|^show |^see |"
    r"^\d|^[·•+]|followers|connections|linkedin|^(he|she|they)/|"
    r"^(connect|follow|message|pending)$",
    re.I,
)
# "Sentiment Analysis, Java and +31 skills" or "Skills: Machine Learning · SQL"
# on an experience entry.
JOB_SKILLS_LINE = re.compile(
    r"^(?:Skills:\s*(?P<listed>.+)|(?P<named>.+?)(?:,|\s+and)\s+\+\d+\s+skills?)$", re.I
)


MORE_SKILLS = re.compile(r"^(?:and\s+)?\+\d+\s+skills?$", re.I)


def skills_from_text(lines):
    """Skill names from the Skills section's lines when entries can't be read."""
    skills = []
    for line in lines:
        if line.lower() in SKILL_TABS or len(line) > 60 or SKILL_TEXT_NOISE.search(line):
            continue
        skills.append(line)
    return list(dict.fromkeys(skills))


def skills_from_history(history):
    """Skills a member listed on their jobs."""
    skills = []
    for job in history:
        for line in (job.get("description") or "").splitlines():
            match = JOB_SKILLS_LINE.match(line.strip())
            if not match:
                continue
            names = match.group("listed") or match.group("named")
            # "Python, Data Lakes, +5 skills": the "+5 skills" part is a count.
            skills.extend(
                name.strip() for name in re.split(r"\s*[,·•]\s*", names)
                if name.strip() and not MORE_SKILLS.match(name.strip())
            )
    return [skill for skill in skills if len(skill) <= 80]


def profile_skills(page):
    """Top skills from the profile's "Skills (N)" card."""
    return skills_from_text(section_lines(page, SKILLS_HEADING))


def read_skills(page, history, top_skills=()):
    """Skills page entries, else its text; plus the profile's top skills and
    the skills named on jobs."""
    skills = skills_from_items(list_items(page))
    if not skills:
        skills = skills_from_text(section_lines(page, SKILLS_HEADING))
    if not skills:
        print("No skills could be read from the skills page.", file=sys.stderr)
    return list(dict.fromkeys(skills + list(top_skills) + skills_from_history(history)))


def skills_from_items(items):
    skills = []
    for item in items:
        lines = item.get("lines", [])
        if item.get("parent") is not None or not lines:
            continue
        name = lines[0]
        if len(name) <= 80 and not SKILL_NOISE.search(name):
            skills.append(name)
    return list(dict.fromkeys(skills))


def evaluate_main(page, script, arg=None):
    """Run `script` (a function of the element) on <main>, else <body>.

    Uses page.evaluate, which runs at once: a locator's evaluate waits up to
    30 s for <main>, and one such wait cost a whole profile.
    """
    return page.evaluate(
        f"([arg]) => ({script})(document.querySelector('main') || document.body, arg)",
        [arg],
    )


def list_items(page):
    if page.locator(f"main {ENTITY_ITEM_SELECTOR}").count():
        items = evaluate_main(page, ENTITY_ITEMS_SCRIPT)
        return [
            {**item, "lines": [
                line for line in item["lines"] if not EXPERIENCE_LINE_NOISE.search(line)
            ]}
            for item in items
        ]
    return evaluate_main(page, LIST_ITEMS_SCRIPT)


# True once <main> holds a real entry. The skills page's tabs are <li>s in a
# <nav>, so a plain "main li" is there before the skills are.
ENTRIES_READY_SCRIPT = """
() => {
  const main = document.querySelector('main');
  if (!main) return false;
  const skip = 'nav, header, footer, aside, [role="tablist"], [role="menu"]';
  return Array.from(main.querySelectorAll('[componentkey^="entity-collection-item"], li'))
    .some(node => !node.closest(skip));
}
"""


def wait_for_entries(page, timeout_ms=15000):
    """Detail pages fill their list after load; wait for it, but not forever."""
    try:
        page.wait_for_function(ENTRIES_READY_SCRIPT, timeout=timeout_ms)
        return True
    except PlaywrightError:
        print("No list entries appeared on this page.", file=sys.stderr)
        return False


def handle_challenges(page):
    """Stop on phone verification; wait for a person to solve a CAPTCHA."""
    if is_phone_verification(page):
        raise VerificationRequired("phone", PHONE_VERIFICATION_MESSAGE)
    if is_captcha(page):
        page = wait_for_manual_verification(page.context, page)
    return page


def profile_url_hash(profile_url):
    return hashlib.sha256(
        normalize_source_url(profile_url).encode("utf-8")
    ).hexdigest()


TOP_CARD_SCRIPT = """
main => {
  const clean = value => (value || '').replace(/\\s+/g, ' ').trim();
  const card = Array.from(main.querySelectorAll('section')).find(s => s.querySelector('h2'));
  if (!card) return null;
  const name = clean(card.querySelector('h2').textContent);
  const lines = (card.innerText || '').split('\\n').map(clean).filter(Boolean);
  const start = lines.indexOf(name);
  const contact = lines.findIndex(line => /^contact info$/i.test(line));
  const noise = /^[·•]$|^[·•]?\\s*(1st|2nd|3rd\\+?)$|^(he|she|they)\\/\\w+$|verified/i;
  const body = lines.slice(start + 1, contact > start ? contact : undefined)
    .filter(line => !noise.test(line));
  return { name, lines: body };
}
"""


def top_card_fields(page):
    """Name, headline, company and location from the 2026 profile top card.

    The card's lines are: name, headline, then the current company (if any)
    and the location, which is the last line before "Contact info".
    """
    card = evaluate_main(page, TOP_CARD_SCRIPT)
    if not card or not card.get("name"):
        return {}
    lines = card["lines"]
    fields = {"name": card["name"], "headline": lines[0] if lines else None}
    rest = lines[1:]
    if rest:
        fields["location"] = rest[-1]
        if len(rest) > 1:
            # "Company · School" or "· School": the company is the first part.
            company = re.split(r"\s*[·•]\s*", rest[0], maxsplit=1)[0].strip()
            # "Updapt + 1 more": the member has several current companies.
            company = re.sub(r"\s*\+\s*\d+\s+more$", "", company)
            fields["current_company"] = company or None
    return fields


ABOUT_SCRIPT = """
main => {
  const clean = value => (value || '').replace(/\\s+/g, ' ').trim();
  // The card's heading: any element whose whole text is "About", except the
  // footer's "About" link.
  const heading = Array.from(main.querySelectorAll('h2, h3, [role="heading"], span, p, div'))
    .find(node => clean(node.textContent) === 'About' && !node.closest('a, footer'));
  const card = heading ? heading.closest('section') : null;
  if (!card) return null;
  const lines = (card.innerText || '').split('\\n').map(clean).filter(Boolean)
    .filter(line => !/^about$|^…?\\s*(see )?more$|^…$/i.test(line));
  return lines.join('\\n') || null;
}
"""


def profile_fields(page):
    """Top-of-profile fields; also used by debug_parse_html.py."""
    fields = legacy_profile_fields(page)
    if not fields["name"]:
        for key, value in top_card_fields(page).items():
            fields[key] = fields.get(key) or value
    if not fields["about"]:
        fields["about"] = evaluate_main(page, ABOUT_SCRIPT)
    return fields


def legacy_profile_fields(page):
    """Profile fields from LinkedIn's pre-2026 markup (and the offline demo)."""
    return {
        "name": safe_text(page, ("main h1",)),
        "headline": safe_text(page, (
            "main div.text-body-medium.break-words",
            ".text-body-medium.break-words",
        )),
        "location": safe_text(page, (
            "main div.text-body-small.inline.t-black--light.break-words",
            "span.text-body-small.inline.t-black--light",
        )),
        "about": safe_text(page, (
            'section:has(#about) div.display-flex.full-width',
            '[data-field="summary"]',
        )),
        "current_company": safe_text(page, (
            "main section:has(#experience) div.t-14.t-normal",
            "main section:has(#experience) span.t-14.t-normal",
        )),
    }


def collect_profile(page, person):
    profile_url = person["url"]
    open_page(page, profile_url)
    page = handle_challenges(page)
    load_lazy_sections(page)
    expand_about(page)
    save_debug_html(page, profile_url, "profile")
    fields = profile_fields(page)
    top_skills = profile_skills(page)
    about = fields["about"]
    current_role = fields["headline"]
    location = fields["location"]
    current_company = fields["current_company"]
    name = fields["name"]
    headline = current_role

    experience_url = profile_url.rstrip("/") + "/details/experience/"
    experience_response = open_detail_page(page, experience_url)
    page = handle_challenges(page)
    experience_years, working_since, history = None, None, []
    if detail_page_available(page, experience_url, experience_response):
        page.locator("main").first.wait_for(state="visible", timeout=20000)
        wait_for_entries(page)
        load_lazy_sections(page)
        main = page.locator("main").first
        text = main.text_content(timeout=3000)
        save_debug_html(page, profile_url, "experience")
        experience_years, working_since = experience_from_text(text or "")
        history = experience_entries_from_items(list_items(page))

    skills_url = profile_url.rstrip("/") + "/details/skills/"
    skills_response = open_detail_page(page, skills_url)
    page = handle_challenges(page)
    if detail_page_available(page, skills_url, skills_response):
        page.locator("main").first.wait_for(state="visible", timeout=20000)
        wait_for_entries(page)
        load_lazy_sections(page)
        save_debug_html(page, profile_url, "skills")
        skills = read_skills(page, history, top_skills)
    else:
        skills = list(dict.fromkeys([*top_skills, *skills_from_history(history)]))

    return {
        **person,
        "name": name or person.get("name"),
        "headline": headline or person.get("headline"),
        "skills": skills,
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


class ResultsNotRecognised(RuntimeError):
    """Result cards had profile links but no person could be read from them."""


# Reads people from search result cards. The entity-result classes are
# LinkedIn's older markup (and the offline demo's); newer markup has no stable
# classes, so the name falls back to the profile link's own text, its
# aria-label or the photo's alt text, and headline/location to the card's
# text lines after the name.
RESULT_CARDS_SCRIPT = r"""items => {
  const clean = value => (value || '').replace(/\s+/g, ' ').trim();
  const noise = /^(connect|message|follow|pending|view profile|status is|[•·]|(1st|2nd|3rd\+?)$|degree connection)/i;
  const ariaName = label => clean(label)
    .replace(/^view\s+/i, '')
    .replace(/[’']s\s+profile.*$/i, '')
    .replace(/\s+profile$/i, '');
  let withLink = 0;
  const people = items.flatMap(item => {
    const links = [...item.querySelectorAll('a[href*="/in/"]')];
    if (!links.length || !links[0].href) return [];
    withLink += 1;
    const url = links[0].href.split('?')[0].replace(/\/$/, '');
    const text = selector => {
      const element = item.querySelector(selector);
      return element ? clean(element.textContent) : '';
    };
    const linkText = links
      .map(link => clean(link.querySelector('span[aria-hidden="true"]')?.textContent) ||
        clean((link.innerText || '').split('\n')[0]))
      .find(Boolean) || '';
    const label = links.map(link => link.getAttribute('aria-label')).find(Boolean);
    const photo = item.querySelector('img[alt]');
    let name = text('.entity-result__title-text') || linkText ||
      (label ? ariaName(label) : '') || clean(photo && photo.alt);
    name = name.split(/\s+[•·]\s+/)[0].trim();
    if (!name) return [];
    const lines = (item.innerText || '').split('\n').map(clean)
      .filter(line => line && !noise.test(line));
    const at = lines.findIndex(line => line.startsWith(name));
    const rest = lines.slice(at >= 0 ? at + 1 : 1)
      .filter(line => !line.startsWith(name));
    return [{
      name,
      headline: text('.entity-result__primary-subtitle') || rest[0] || '',
      location: text('.entity-result__secondary-subtitle') || rest[1] || '',
      current: text('.entity-result__simple-insight-text') ||
        rest.find(line => /^(current|past):/i.test(line)) || '',
      url,
      source_url: url
    }];
  });
  return { items: items.length, with_link: withLink, people };
}"""


def read_result_cards(page):
    """{"items", "with_link", "people"} for the result page now loaded."""
    return page.locator('[role="listitem"]').evaluate_all(RESULT_CARDS_SCRIPT)


def scrape_result_cards(page):
    items = page.locator('[role="listitem"]')
    items.first.wait_for(state="visible", timeout=15000)
    found = read_result_cards(page)
    print(
        f"Result cards: {found['items']} list items, {found['with_link']} with a "
        f"profile link, {len(found['people'])} people read",
        file=sys.stderr,
    )
    if found["with_link"] and not found["people"]:
        raise ResultsNotRecognised(
            "LinkedIn's search results were not recognised: "
            f"{found['with_link']} cards had a profile link but no name could be "
            "read. LinkedIn may have changed its layout. Run with "
            "SCRAPER_SAVE_HTML=1 and check output/debug-html/search-results/."
        )
    return found["people"]


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value).strip().lower()).strip("-")


def save_results_html(page, role, location, page_number):
    """Keep a search result page as loaded (SCRAPER_SAVE_HTML=1 only)."""
    if not save_html_enabled():
        return
    folder = OUTPUT_DIR / DEBUG_HTML_DIRNAME / "search-results"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{_slug(role)}-{_slug(location)}-p{page_number}.html"
    temporary_path = target.with_suffix(".html.tmp")
    temporary_path.write_text(page.content(), encoding="utf-8")
    temporary_path.replace(target)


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


def _scrape_key(criteria):
    # Progress files are per role and location (see output_paths); the
    # experience threshold only filters results and does not change what is
    # scraped, so it must not reset saved progress.
    return (
        str(criteria.get("technical_role", "")).strip().casefold(),
        criteria.get("work_location"),
    )


def load_progress(path, criteria):
    saved = read_json_file(path)
    saved_criteria = saved.get("criteria") if isinstance(saved, dict) else None
    if (
        saved is None
        or not isinstance(saved_criteria, dict)
        or _scrape_key(saved_criteria) != _scrape_key(criteria)
    ):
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
    # Result page each location resumes from; kept across days so daily runs
    # go deeper instead of re-reading the same first pages.
    next_page = saved.get("next_page", {})
    if not isinstance(next_page, dict):
        next_page = {}
    next_page = {
        str(location): page
        for location, page in next_page.items()
        if isinstance(page, int) and not isinstance(page, bool) and page >= 1
    }
    return {
        "date": date.today().isoformat(),
        "criteria": criteria,
        "attempted_urls": list(dict.fromkeys(attempted_urls)),
        "completed_urls": list(dict.fromkeys(completed_urls)),
        "known_profile_urls": list(dict.fromkeys(known_profile_urls)),
        "next_page": next_page,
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


def _save_progress_file(progress, paths):
    if paths.get("progress"):
        atomic_write_json(paths["progress"], progress)


def search_candidates(
    page,
    criteria,
    progress,
    daily_state,
    paths,
    known_profile_urls=None,
    blocked_profile_hashes=None,
):
    role = criteria["technical_role"]
    selected_location = criteria["work_location"]
    locations = (
        ["Mangaluru", "Udupi"] if selected_location == "Both" else [selected_location]
    )
    if len(daily_state["visited_urls"]) >= DAILY_PROFILE_LIMIT:
        print(
            f"Daily profile limit ({DAILY_PROFILE_LIMIT}) already reached.",
            file=sys.stderr,
        )
        return progress["candidates"]

    daily_urls = set(daily_state["visited_urls"])
    attempted_urls = set(progress["attempted_urls"])
    completed_urls = set(progress["completed_urls"])
    known_urls = {
        normalize_source_url(url) for url in (known_profile_urls or [])
    }
    blocked_hashes = set(blocked_profile_hashes or [])
    progress["known_profile_urls"] = []

    def needs_visit(profile_url):
        return not (
            (blocked_hashes and profile_url_hash(profile_url) in blocked_hashes)
            or normalize_source_url(profile_url) in known_urls
            or profile_url in completed_urls
            or profile_url in attempted_urls
            or profile_url in daily_urls
        )

    run_limit = min(
        max_profiles_per_run(), DAILY_PROFILE_LIMIT - len(daily_state["visited_urls"])
    )
    # Each location pages only until it has its share of new profiles, so a
    # small run (MAX_PROFILES_PER_RUN=5) loads one or two result pages.
    wanted_per_location = -(-run_limit // len(locations))
    people_by_url = {}
    people_by_location = []

    for location in locations:
        print(f"Searching {role} in {location}...", file=sys.stderr)
        search_url = (
            "https://www.linkedin.com/search/results/people/"
            f"?keywords={quote(role)}&origin=GLOBAL_SEARCH_HEADER"
        )
        page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        page = handle_challenges(page)

        apply_location_filter(page, location)
        filtered_url = page.url
        location_people = []
        last_page = max_result_pages()
        next_pages = progress.setdefault("next_page", {})
        first_page = min(max(next_pages.get(location, 1), 1), last_page)
        if first_page > 1:
            print(f"Resuming {location} at result page {first_page}", file=sys.stderr)

        for page_number in range(first_page, last_page + 1):
            if page_number > first_page:
                pause_between_result_pages()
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
                page = handle_challenges(page)

            save_results_html(page, role, location, page_number)
            results = scrape_result_cards(page)
            before = len(people_by_url)
            for person in results:
                if person["url"] not in people_by_url:
                    people_by_url[person["url"]] = person
                    location_people.append(person)
            print(
                f"Page {page_number}: {len(results)} results "
                f"({len(people_by_url)} unique total)",
                file=sys.stderr,
            )
            if not results or len(people_by_url) == before:
                # End of the results: start from the top next time, where
                # people who joined since tend to appear.
                next_pages[location] = 1
                _save_progress_file(progress, paths)
                break
            # This page may still hold people this run leaves for later.
            next_pages[location] = page_number
            _save_progress_file(progress, paths)
            new_here = sum(1 for person in location_people if needs_visit(person["url"]))
            if new_here >= wanted_per_location:
                break
        else:
            # Read up to the last page LinkedIn shows.
            next_pages[location] = 1
            _save_progress_file(progress, paths)
        people_by_location.append(location_people)

    # Alternate locations ("Both") so a capped run covers each of them.
    people = [
        person
        for group in itertools.zip_longest(*people_by_location)
        for person in group
        if person is not None
    ]
    visits_this_run = 0
    run_limit_logged = False

    visited_this_run = False
    consecutive_failures = 0
    for index, person in enumerate(people, start=1):
        profile_url = person["url"]
        if blocked_hashes and profile_url_hash(profile_url) in blocked_hashes:
            # The person asked for their data to be deleted; never revisit.
            continue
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
        if visits_this_run >= run_limit:
            # Keep looping without visiting, so profiles already stored are
            # still reported back for scoring.
            if not run_limit_logged:
                print(
                    f"Visited {visits_this_run} profiles, the limit for one run "
                    f"(MAX_PROFILES_PER_RUN={max_profiles_per_run()}).",
                    file=sys.stderr,
                )
                run_limit_logged = True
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
        visits_this_run += 1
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
                f"[{visits_this_run}/{run_limit}] {person['name']} — "
                f"{experience if experience is not None else '?'} yrs, "
                f"{len(candidate.get('employment_history') or [])} jobs, "
                f"{len(candidate.get('skills') or [])} skills"
                f"{', about' if candidate.get('about') else ''}",
                file=sys.stderr,
            )
            save_progress(progress, daily_state, paths)
            consecutive_failures = 0
        except PlaywrightError as error:
            # One slow or odd profile should not end the run, but a closed
            # browser or a run of failures means something is wrong
            # (logged out, blocked, or the page layout changed).
            save_progress(progress, daily_state, paths)
            if page.is_closed():
                raise
            consecutive_failures += 1
            first_line = (str(error).strip().splitlines() or [type(error).__name__])[0]
            print(
                f"[{visits_this_run}/{run_limit}] Could not read {person['name']}: {first_line}",
                file=sys.stderr,
            )
            if consecutive_failures >= MAX_CONSECUTIVE_PROFILE_FAILURES:
                raise RuntimeError(
                    f"Stopped after {consecutive_failures} profiles in a row failed "
                    "to load. LinkedIn may have logged out the session or changed "
                    "its page layout."
                ) from error
    return progress["candidates"]


@contextlib.contextmanager
def scraper_lock():
    """Allow one scraper process at a time across the whole machine.

    The OS releases the lock if the process dies, so a crash never leaves a
    stale lock behind.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(OUTPUT_DIR / "scraper.lock", "a+")
    try:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _string_list(value, name):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SystemExit(f"{name} must be a JSON string array.")
    return value


def read_request(argv, stdin):
    """Return (criteria, known_profile_urls, blocked_profile_hashes).

    The backend sends one JSON object on stdin (`search.py --stdin`) because
    the list of known profile URLs grows without limit and would overflow the
    Windows command-line length. Manual runs may still pass criteria and
    known URLs as command-line JSON.
    """
    if argv[1:] == ["--stdin"]:
        try:
            payload = json.load(stdin)
        except json.JSONDecodeError as error:
            raise SystemExit(f"Invalid JSON on stdin: {error}")
        if not isinstance(payload, dict) or not isinstance(payload.get("criteria"), dict):
            raise SystemExit("stdin must hold a JSON object with a criteria object.")
        return (
            payload["criteria"],
            _string_list(payload.get("known_profile_urls", []), "known_profile_urls"),
            _string_list(
                payload.get("blocked_profile_hashes", []), "blocked_profile_hashes"
            ),
        )

    if len(argv) > 3:
        raise SystemExit(
            "Pass optional JSON criteria and known profile URLs as arguments, "
            "or use --stdin."
        )
    criteria = DEFAULT_CRITERIA.copy()
    if len(argv) >= 2:
        try:
            criteria = json.loads(argv[1])
        except json.JSONDecodeError as error:
            raise SystemExit(f"Invalid criteria JSON: {error}")
    known_profile_urls = []
    if len(argv) == 3:
        try:
            known_profile_urls = json.loads(argv[2])
        except json.JSONDecodeError as error:
            raise SystemExit(f"Invalid known profile URL list: {error}")
        _string_list(known_profile_urls, "Known profile URLs")
    return criteria, known_profile_urls, []


def emit(payload):
    """Write the single JSON result the backend reads from stdout."""
    print(json.dumps(payload, ensure_ascii=False))


def _close_session(session):
    if session is None:
        return
    for close in (session["browser"].close, session["playwright"].stop):
        try:
            close()
        except Exception:
            pass


def main():
    criteria, known_profile_urls, blocked_profile_hashes = read_request(
        sys.argv, sys.stdin
    )

    with scraper_lock() as acquired:
        if not acquired:
            message = "Another LinkedIn scrape is already running on this machine."
            print(message, file=sys.stderr)
            emit({"status": "busy", "message": message})
            return EXIT_BUSY
        return _run(criteria, known_profile_urls, blocked_profile_hashes)


def _run(criteria, known_profile_urls, blocked_profile_hashes):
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
                blocked_profile_hashes,
            )
        else:
            print(
                f"Daily profile limit ({DAILY_PROFILE_LIMIT}) reached; "
                "returning saved progress.",
                file=sys.stderr,
            )
            candidates = progress["candidates"]
    except VerificationRequired as error:
        save_progress(progress, daily_state, paths)
        print(str(error), file=sys.stderr)
        emit(
            {
                "status": "verification_required",
                "reason": error.reason,
                "message": str(error),
            }
        )
        return EXIT_VERIFICATION_REQUIRED
    finally:
        _close_session(session)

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
    emit(
        {
            "status": "ok",
            "candidates": candidates,
            "known_profile_urls": progress.get("known_profile_urls", []),
        }
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
