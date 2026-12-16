"""Compare people-data providers on one search, using their free tiers.

Runs the same role + location search through each provider whose API key is
in the root .env, checks every record with the backend's own
``normalize_candidate``, and reports how many people each returned, how many
are really in the city, and how complete their job history and skills are.

Nothing here opens linkedin.com or uses a LinkedIn account.

    python tools/provider_bakeoff.py --role "Data Analyst" --location Mangaluru --experience 2
    python tools/provider_bakeoff.py --role "Data Analyst" --location Mangaluru --experience 2 --live

Without --live it only prints what it would call and the most credits each
call can use. With --live it spends provider credits (at most --limit people
per provider) and writes output/provider-bakeoff/<time>/: one
<provider>.json of normalized candidates per provider and summary.md.
--save-raw also writes each provider's raw response (<provider>.raw.json) for
fixing field mappings. These files hold personal data: delete the folder when
the comparison is done. A deletion request (DELETE /api/internal/candidates)
also removes the person from them.
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services import data_providers  # noqa: E402
from app.services.search import (  # noqa: E402
    CandidateDataError,
    _location_matches,
    experience_credit,
    normalize_candidate,
    profile_url_hash,
    validate_criteria,
)

OUTPUT_DIR = PROJECT_ROOT / "output" / "provider-bakeoff"
MAX_LIMIT = 25
PROFILE_URL_PATTERN = re.compile(r"linkedin\.com/in/([^/?#\"\\\s]+)", re.IGNORECASE)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--role", required=True, help='for example "Data Analyst"')
    parser.add_argument(
        "--location", required=True, choices=("Mangaluru", "Udupi", "Both")
    )
    parser.add_argument("--experience", type=float, default=0, help="minimum years")
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help=f"most people per provider (1-{MAX_LIMIT}, default 10)",
    )
    parser.add_argument(
        "--providers",
        default=",".join(data_providers.PROVIDERS),
        help="comma-separated, from: " + ", ".join(data_providers.PROVIDERS),
    )
    parser.add_argument(
        "--live", action="store_true", help="call the APIs (spends credits)"
    )
    parser.add_argument(
        "--save-raw", action="store_true", help="also save raw API responses"
    )
    parser.add_argument(
        "--skip-db-check",
        action="store_true",
        help="run without reading blocked profiles from the database",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= MAX_LIMIT:
        parser.error(f"--limit must be between 1 and {MAX_LIMIT}.")
    names = [name.strip() for name in args.providers.split(",") if name.strip()]
    unknown = [name for name in names if name not in data_providers.PROVIDERS]
    if unknown:
        parser.error("unknown provider: " + ", ".join(unknown))
    args.providers = names
    return args


def load_database_state():
    """Blocked URL hashes and stored profile URLs, or None without a database.

    Blocked people asked to be deleted; their records are dropped before
    anything is written.
    """
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        return None
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            blocked = {
                row[0]
                for row in connection.execute(text("SELECT url_hash FROM blocked_profiles"))
            }
            stored = {
                row[0]
                for row in connection.execute(text("SELECT linkedin_url FROM candidates"))
            }
    finally:
        engine.dispose()
    return {"blocked": blocked, "stored": stored}


def blocked_url(url, database_state):
    if not database_state or not database_state["blocked"]:
        return False
    try:
        return profile_url_hash(url) in database_state["blocked"]
    except CandidateDataError:
        return False


def mentions_blocked(raw, database_state):
    """True when any LinkedIn profile URL in ``raw`` belongs to a blocked person."""
    if not database_state or not database_state["blocked"]:
        return False
    found = PROFILE_URL_PATTERN.findall(json.dumps(raw, default=str))
    return any(
        blocked_url(f"https://www.linkedin.com/in/{slug}", database_state) for slug in found
    )


def evaluate(records, criteria, database_state):
    """Normalize records and measure how useful they are for our scoring."""
    valid, problems = [], []
    blocked = stored = 0
    for record in records:
        try:
            candidate = normalize_candidate(record)
        except CandidateDataError as error:
            problems.append(f"{record.get('name') or 'unnamed'}: {error}")
            continue
        if database_state is not None:
            if profile_url_hash(candidate["linkedin_url"]) in database_state["blocked"]:
                blocked += 1
                continue
            if candidate["linkedin_url"] in database_state["stored"]:
                stored += 1
        valid.append(candidate)

    # The same person can come back twice (once per city spelling).
    unique = list({candidate["linkedin_url"]: candidate for candidate in valid}.values())
    count = len(unique)
    histories = [candidate["employment_history"] for candidate in unique]
    jobs = [entry for history in histories for entry in history]
    newest_starts = sorted(
        max(entry["start_date"] for entry in history if entry["start_date"])
        for history in histories
        if any(entry["start_date"] for entry in history)
    )

    def share(number):
        return f"{number}/{count}" if count else "0/0"

    return {
        "candidates": unique,
        "metrics": {
            "returned": len(records),
            "valid": count,
            "rejected": len(problems),
            "blocked_dropped": blocked,
            "already_stored": stored if database_state is not None else None,
            "in_city": share(
                sum(
                    _location_matches(candidate["work_location"], criteria["work_location"])
                    for candidate in unique
                )
            ),
            "years_known": share(
                sum(candidate["total_experience_years"] is not None for candidate in unique)
            ),
            "meets_minimum": share(
                sum(
                    experience_credit(
                        candidate["total_experience_years"], criteria["minimum_experience"]
                    )
                    == 100
                    for candidate in unique
                    if candidate["total_experience_years"] is not None
                )
            ),
            "with_history": share(sum(bool(history) for history in histories)),
            "avg_jobs": round(len(jobs) / count, 1) if count else 0,
            "jobs_with_dates": (
                f"{round(100 * sum(bool(entry['start_date']) for entry in jobs) / len(jobs))}%"
                if jobs
                else "-"
            ),
            "with_skills": share(sum(bool(candidate["skills"]) for candidate in unique)),
            "avg_skills": (
                round(sum(len(candidate["skills"]) for candidate in unique) / count, 1)
                if count
                else 0
            ),
            "with_about": share(sum(bool(candidate["about"]) for candidate in unique)),
            "median_newest_job_start": (
                statistics.median_low(newest_starts) if newest_starts else "-"
            ),
        },
        "problems": problems,
    }


METRIC_LABELS = (
    ("returned", "Records returned"),
    ("valid", "Valid unique people"),
    ("rejected", "Rejected by normalize_candidate"),
    ("blocked_dropped", "Dropped (deletion requested)"),
    ("already_stored", "Already in our database"),
    ("in_city", "Location matches the city"),
    ("years_known", "Years of experience known"),
    ("meets_minimum", "Meets the minimum years"),
    ("with_history", "Have job history"),
    ("avg_jobs", "Average jobs per person"),
    ("jobs_with_dates", "Jobs with a start month"),
    ("with_skills", "Have skills"),
    ("avg_skills", "Average skills per person"),
    ("with_about", "Have an About section"),
    ("median_newest_job_start", "Median newest job start"),
    ("seconds", "Seconds taken"),
    ("credits", "Credits used (estimate)"),
)


def summary_markdown(criteria, results):
    names = list(results)
    lines = [
        f"# Provider comparison: {criteria['technical_role']}, "
        f"{criteria['work_location']}, {criteria['minimum_experience']:g}+ years",
        "",
        f"Run at {datetime.now().isoformat(timespec='seconds')}.",
        "",
        "| Measure | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    for key, label in METRIC_LABELS:
        cells = []
        for name in names:
            result = results[name]
            value = result.get("metrics", {}).get(key) if "metrics" in result else None
            if key in ("seconds", "credits"):
                value = result.get(key)
            cells.append("-" if value is None else str(value))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")
    for name in names:
        result = results[name]
        if result.get("error"):
            lines.append(f"- **{name}** failed: {result['error']}")
        for problem in result.get("problems", [])[:5]:
            lines.append(f"- {name}: {problem}")
        for note in result.get("notes", []):
            lines.append(f"- {name}: {note}")
    lines.append("")
    lines.append(
        "These files hold personal data. Delete this folder once the comparison is done."
    )
    return "\n".join(lines) + "\n"


def write_json(path, payload):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    temporary.replace(path)


def run(args):
    load_dotenv(PROJECT_ROOT / ".env")
    try:
        criteria = validate_criteria(
            {
                "technical_role": args.role,
                "minimum_experience": args.experience,
                "work_location": args.location,
            }
        )
    except CandidateDataError as error:
        print(f"Invalid search: {error}", file=sys.stderr)
        return 2

    providers = [data_providers.PROVIDERS[name]() for name in args.providers]
    print(
        f"Search: {criteria['technical_role']} in {criteria['work_location']}, "
        f"{criteria['minimum_experience']:g}+ years, up to {args.limit} people per provider."
    )
    ready = []
    for provider in providers:
        missing = provider.missing_keys()
        status = "missing " + ", ".join(missing) if missing else "ready"
        print(f"- {provider.name}: {status}. {provider.plan(criteria, args.limit)}")
        if not missing:
            ready.append(provider)

    if not args.live:
        print("\nDry run: nothing was called. Add --live to call the ready providers.")
        return 0
    if not ready:
        print("\nNo provider has its API key in .env.", file=sys.stderr)
        return 2

    database_state = None
    if not args.skip_db_check:
        try:
            database_state = load_database_state()
        except Exception as error:  # Any driver or connection failure.
            print(
                f"\nCould not read blocked profiles from the database ({type(error).__name__}). "
                "Start PostgreSQL, or pass --skip-db-check if no one has asked to be deleted.",
                file=sys.stderr,
            )
            return 2
        if database_state is None:
            print(
                "\nDATABASE_URL is not set, so blocked profiles cannot be checked. "
                "Pass --skip-db-check if no one has asked to be deleted.",
                file=sys.stderr,
            )
            return 2

    def is_blocked(url):
        return blocked_url(url, database_state)

    folder = OUTPUT_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    results = {}
    for provider in ready:
        print(f"\n{provider.name}: searching...")
        started = time.monotonic()
        try:
            outcome = provider.search(criteria, args.limit, skip=is_blocked)
        except data_providers.ProviderError as error:
            results[provider.name] = {
                "error": str(error),
                "seconds": data_providers.elapsed_since(started),
            }
            print(f"{provider.name}: {error}")
            continue
        evaluation = evaluate(outcome.records, criteria, database_state)
        results[provider.name] = {
            "metrics": evaluation["metrics"],
            "problems": evaluation["problems"],
            "notes": outcome.notes,
            "credits": outcome.credits,
            "seconds": data_providers.elapsed_since(started),
        }
        write_json(folder / f"{provider.name}.json", evaluation["candidates"])
        if args.save_raw:
            if mentions_blocked(outcome.raw, database_state):
                results[provider.name]["notes"].append(
                    "Raw response not saved: it mentions someone who asked to be deleted."
                )
            else:
                write_json(folder / f"{provider.name}.raw.json", outcome.raw)
        metrics = evaluation["metrics"]
        print(
            f"{provider.name}: {metrics['valid']} people, {metrics['in_city']} in the city, "
            f"{metrics['with_history']} with job history, {metrics['with_skills']} with skills."
        )

    summary = summary_markdown(criteria, results)
    (folder / "summary.md").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    print(f"Saved to {folder}")
    return 0


def main(argv=None):
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
