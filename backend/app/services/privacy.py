import csv
import json
import shutil
from urllib.parse import urlsplit
from pathlib import Path

from .search import CandidateDataError, normalize_source_url, profile_url_hash

PROJECT_ROOT = Path(__file__).resolve().parents[3]
OUTPUT_DIR = PROJECT_ROOT / "output"


def _matches_profile(record, normalized_profile_url):
    if not isinstance(record, dict):
        return False
    for key in ("Profile_URL", "source_url", "url"):
        value = record.get(key)
        if isinstance(value, str):
            try:
                if normalize_source_url(value) == normalized_profile_url:
                    return True
            except CandidateDataError:
                continue
    return False


def _remove_json_records(value, normalized_profile_url):
    if isinstance(value, list):
        cleaned = []
        for item in value:
            if _matches_profile(item, normalized_profile_url):
                continue
            if isinstance(item, str):
                try:
                    if normalize_source_url(item) == normalized_profile_url:
                        continue
                except CandidateDataError:
                    pass
            cleaned.append(
                _remove_json_records(item, normalized_profile_url)
                if isinstance(item, (list, dict))
                else item
            )
        return cleaned
    if isinstance(value, dict):
        if _matches_profile(value, normalized_profile_url):
            return None
        return {
            key: _remove_json_records(item, normalized_profile_url)
            if isinstance(item, (list, dict))
            else item
            for key, item in value.items()
        }
    return value


def remove_candidate_artifacts(profile_url):
    normalized_profile_url = normalize_source_url(profile_url)
    if not OUTPUT_DIR.exists():
        return

    # Pages saved for parser debugging (search.py, SCRAPER_SAVE_HTML=1).
    debug_folder = OUTPUT_DIR / "debug-html" / profile_url_hash(normalized_profile_url)
    if debug_folder.is_dir():
        shutil.rmtree(debug_folder)
    # Saved search result pages list many people; drop any that show this one.
    profile_path = urlsplit(normalized_profile_url).path.lower()
    for results_page in (OUTPUT_DIR / "debug-html" / "search-results").glob("*.html"):
        if profile_path in results_page.read_text(encoding="utf-8", errors="ignore").lower():
            results_page.unlink()

    for path in OUTPUT_DIR.glob("*.json"):
        with path.open(encoding="utf-8") as json_file:
            payload = json.load(json_file)
        cleaned = _remove_json_records(payload, normalized_profile_url)
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        with temporary_path.open("w", encoding="utf-8") as json_file:
            json.dump(cleaned, json_file, ensure_ascii=False, indent=2)
            json_file.flush()
        temporary_path.replace(path)

    for path in OUTPUT_DIR.glob("*.csv"):
        with path.open(newline="", encoding="utf-8-sig") as csv_file:
            reader = csv.DictReader(csv_file)
            fieldnames = reader.fieldnames
            if not fieldnames:
                continue
            rows = [
                row
                for row in reader
                if not _matches_profile(row, normalized_profile_url)
            ]
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        with temporary_path.open(
            "w", newline="", encoding="utf-8-sig"
        ) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            csv_file.flush()
        temporary_path.replace(path)
