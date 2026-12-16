import os
import random
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = PROJECT_ROOT / "auth" / "state.json"
load_dotenv(PROJECT_ROOT / ".env")

# Pages whose body text is member-written content (profiles, search results,
# feed). Scanning their text for "captcha" or "verify your phone" gives false
# positives, so only structural challenge markers are checked there.
CONTENT_PATH_PREFIXES = ("/in/", "/search/results/", "/feed")
CAPTCHA_FRAME_SELECTOR = (
    'iframe[src*="recaptcha" i], iframe[title*="recaptcha" i], '
    'iframe[src*="captcha" i], iframe[title*="captcha" i]'
)


class VerificationRequired(Exception):
    """LinkedIn asked for a check that a person must complete by hand.

    The scraper stops completely when this is raised; it never continues to
    the next profile or search.
    """

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


PHONE_VERIFICATION_MESSAGE = (
    "LinkedIn asked for phone verification. The scraper stopped without "
    "submitting anything. Sign in to LinkedIn yourself in a normal browser, "
    "complete the verification, run `python login.py`, then start the search again."
)
# How long a run waits for a person to solve a CAPTCHA in the visible browser.
CAPTCHA_WAIT_MINUTES = 5
# Logged while waiting; the backend recognises it (runs.CAPTCHA_WAITING_MESSAGE)
# to show the frontend's CAPTCHA notice, so keep the two the same.
CAPTCHA_WAITING_MESSAGE = (
    "LinkedIn CAPTCHA: waiting for someone to solve it in the scraper's browser window."
)
CAPTCHA_TIMEOUT_MESSAGE = (
    f"LinkedIn showed a CAPTCHA that was not completed within {CAPTCHA_WAIT_MINUTES} minutes. "
    "Run `python login.py`, complete the check in the browser window, then "
    "start the search again."
)


def pause(page, minimum=400, maximum=1200):
    page.wait_for_timeout(random.randint(minimum, maximum))


def body_text(page):
    try:
        return page.locator("body").inner_text(timeout=2000).lower()
    except Exception:
        return ""


def is_feed(page):
    url = page.url.lower()
    return any(
        marker in url
        for marker in ("/feed", "/mynetwork", "/in/")
    )


def on_content_page(page):
    try:
        path = urlsplit(page.url).path.lower()
    except ValueError:
        return False
    return path.startswith(CONTENT_PATH_PREFIXES)


def _count(page, selector):
    try:
        return page.locator(selector).count()
    except Exception:
        return 0


def is_phone_verification(page):
    if on_content_page(page):
        return _count(page, '[role="dialog"] input[type="tel"]:visible') > 0
    text = body_text(page)
    patterns = (
        r"verify (?:your )?(?:mobile|phone)",
        r"phone (?:number )?verification",
        r"enter (?:your )?(?:mobile|phone) number",
        r"add (?:a )?(?:mobile|phone) number",
        r"(?:sms|text message).*verification code",
    )
    return any(re.search(pattern, text) for pattern in patterns)


def is_captcha(page):
    if on_content_page(page):
        visible_frames = ", ".join(
            f"{selector.strip()}:visible"
            for selector in CAPTCHA_FRAME_SELECTOR.split(",")
        )
        return _count(page, visible_frames) > 0
    text = body_text(page)
    frame_count = _count(page, CAPTCHA_FRAME_SELECTOR)
    return frame_count > 0 or bool(
        re.search(r"\bcaptcha\b|i['’]?m not a robot|quick security check", text)
    )


def type_like_human(locator, text):
    locator.click()
    time.sleep(random.randint(200, 500) / 1000)
    for character in text:
        locator.type(character, delay=random.randint(60, 180))


def wait_for_manual_verification(
    context, page, timeout_ms=CAPTCHA_WAIT_MINUTES * 60 * 1000
):
    """Wait for a person to solve a CAPTCHA in the visible browser.

    Phone verification is never waited on: it raises VerificationRequired at
    once so the run stops without touching the form.
    """
    deadline = time.monotonic() + (timeout_ms / 1000)
    announced = False
    while time.monotonic() < deadline:
        if page.is_closed():
            raise RuntimeError("The browser page was closed during manual verification.")
        if is_phone_verification(page):
            raise VerificationRequired("phone", PHONE_VERIFICATION_MESSAGE)
        if not is_captcha(page):
            return page
        if not announced:
            page.bring_to_front()
            print(CAPTCHA_WAITING_MESSAGE, file=sys.stderr, flush=True)
            announced = True
        time.sleep(1)

    raise VerificationRequired("captcha_timeout", CAPTCHA_TIMEOUT_MESSAGE)


def login():
    email = os.getenv("LINKEDIN_EMAIL")
    password = os.getenv("LINKEDIN_PASSWORD")
    if not email or not password:
        raise RuntimeError(
            "Set LINKEDIN_EMAIL and LINKEDIN_PASSWORD in the project .env."
        )

    playwright = sync_playwright().start()
    browser = playwright.chromium.launch(headless=False, slow_mo=50)
    context = browser.new_context(
        storage_state=str(STATE_FILE) if STATE_FILE.exists() else None,
        viewport={"width": 1366, "height": 820},
        locale="en-US",
    )
    page = context.new_page()

    if STATE_FILE.exists():
        page.goto(
            "https://www.linkedin.com/feed/",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        pause(page, 1200, 2200)

    if "/login" in page.url.lower() or not is_feed(page):
        page.goto(
            "https://www.linkedin.com/login",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        pause(page, 1000, 1800)

        email_field = page.locator(
            '#username:visible, input[autocomplete^="username"]:visible'
        ).first
        password_field = page.locator(
            '#password:visible, input[type="password"]:visible'
        ).first
        email_field.wait_for(state="visible", timeout=15000)

        type_like_human(email_field, email)
        pause(page, 400, 800)
        type_like_human(password_field, password)
        pause(page, 500, 900)

        page.get_by_role("button", name="Sign in", exact=True).first.click()
        pause(page, 1500, 2500)

    deadline = time.monotonic() + (CAPTCHA_WAIT_MINUTES * 60)
    announced = False
    while time.monotonic() < deadline:
        for open_page in context.pages:
            if open_page.is_closed():
                continue

            if is_phone_verification(open_page):
                browser.close()
                playwright.stop()
                raise VerificationRequired("phone", PHONE_VERIFICATION_MESSAGE)

            if is_captcha(open_page) and not announced:
                open_page.bring_to_front()
                print(CAPTCHA_WAITING_MESSAGE, file=sys.stderr, flush=True)
                announced = True

            if is_feed(open_page):
                open_page.bring_to_front()
                STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
                context.storage_state(path=str(STATE_FILE))
                return {
                    "playwright": playwright,
                    "browser": browser,
                    "context": context,
                    "page": open_page,
                }

        time.sleep(1)

    browser.close()
    playwright.stop()
    raise VerificationRequired("captcha_timeout", CAPTCHA_TIMEOUT_MESSAGE)


if __name__ == "__main__":
    try:
        session = login()
        print("LinkedIn login completed.")
        input("Press Enter to close the browser...")
        session["browser"].close()
        session["playwright"].stop()
    except Exception as error:
        print(f"Login failed: {error}", file=sys.stderr)
        raise SystemExit(1)
