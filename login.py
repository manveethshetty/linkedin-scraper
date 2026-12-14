import os
import random
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parent
STATE_FILE = PROJECT_ROOT / "auth" / "state.json"
load_dotenv(PROJECT_ROOT / ".env")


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


def is_phone_verification(page):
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
    text = body_text(page)
    try:
        frame_count = page.locator(
            'iframe[src*="recaptcha" i], iframe[title*="recaptcha" i], '
            'iframe[src*="captcha" i], iframe[title*="captcha" i]'
        ).count()
    except Exception:
        frame_count = 0
    return frame_count > 0 or bool(
        re.search(r"\bcaptcha\b|i['’]?m not a robot|quick security check", text)
    )


def type_like_human(locator, text):
    locator.click()
    time.sleep(random.randint(200, 500) / 1000)
    for character in text:
        locator.type(character, delay=random.randint(60, 180))


def wait_for_manual_verification(context, page, timeout_ms=20 * 60 * 1000):
    deadline = time.monotonic() + (timeout_ms / 1000)
    while time.monotonic() < deadline:
        for open_page in context.pages:
            if open_page.is_closed():
                continue
            if open_page is not page:
                continue

            if is_phone_verification(page):
                page.context.browser.close()
                raise RuntimeError(
                    "LinkedIn requested phone verification. The browser was closed "
                    "and no information was submitted."
                )

            if is_captcha(page):
                page.bring_to_front()
                print(
                    "LinkedIn CAPTCHA detected. Complete manual approval in "
                    "the browser.",
                    file=sys.stderr,
                )
            else:
                return page

        time.sleep(1)

    raise RuntimeError(
        "LinkedIn manual verification was not completed within 20 minutes."
    )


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

    deadline = time.monotonic() + (20 * 60)
    while time.monotonic() < deadline:
        for open_page in context.pages:
            if open_page.is_closed():
                continue

            if is_phone_verification(open_page):
                open_page.close()
                browser.close()
                playwright.stop()
                raise RuntimeError(
                    "LinkedIn requested phone verification. The browser was closed "
                    "and no information was submitted."
                )

            if is_captcha(open_page):
                open_page.bring_to_front()
                print(
                    "LinkedIn CAPTCHA detected. Complete manual approval in "
                    "the browser.",
                    file=sys.stderr,
                )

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
    raise RuntimeError(
        "LinkedIn manual verification was not completed within 20 minutes."
    )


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
