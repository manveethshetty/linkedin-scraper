"""The Role Master: roles recruiters pick from instead of typing, each with
related LinkedIn job titles they can tick so one search covers them all.

The starting list lives in data/role_catalog.json. seed_roles() adds catalog
roles whose key is not in the table yet, so roles edited or archived in the
app are never overwritten and a later catalog can add new ones.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from ..extensions import db
from ..models import Role

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "role_catalog.json"

MAX_NAME_LENGTH = 100
MAX_TITLES = 10
MAX_TITLE_LENGTH = 100
MAX_KEYWORDS = 20
MAX_KEYWORD_LENGTH = 40
MAX_DEPARTMENT_LENGTH = 60


class RoleError(ValueError):
    """A request the Role Master refuses; the message is shown to the user."""


class RoleNotFound(LookupError):
    pass


def collapse(text):
    return " ".join(str(text).split())


def name_key(name):
    """'  java  developer ' -> 'java developer': one role per spelling."""
    return collapse(name).casefold()


def load_catalog():
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def departments():
    return list(load_catalog()["departments"])


def seed_roles():
    """Add catalog roles that are not in the table yet. Returns how many."""
    catalog = load_catalog()
    keys = {key for (key,) in Role.query.with_entities(Role.catalog_key).all() if key}
    names = {key for (key,) in Role.query.with_entities(Role.name_key).all()}
    added = 0
    for entry in catalog["roles"]:
        if entry["key"] in keys or name_key(entry["name"]) in names:
            continue
        db.session.add(
            Role(
                catalog_key=entry["key"],
                name=collapse(entry["name"]),
                name_key=name_key(entry["name"]),
                department=entry["department"],
                titles=clean_titles(entry.get("titles"), entry["name"]),
                keywords=clean_keywords(entry.get("keywords")),
                related=list(entry.get("related") or []),
            )
        )
        names.add(name_key(entry["name"]))
        added += 1
    if added:
        db.session.commit()
    return added


def clean_titles(titles, role_name=""):
    """Trimmed, de-duplicated (case-insensitively) titles, without the role's
    own name. Raises RoleError when there are too many or one is too long."""
    if titles is None:
        return []
    if not isinstance(titles, list) or not all(isinstance(t, str) for t in titles):
        raise RoleError("Titles must be a list of text.")
    seen = {name_key(role_name)} if role_name else set()
    cleaned = []
    for title in titles:
        title = collapse(title)
        if not title or name_key(title) in seen:
            continue
        if len(title) > MAX_TITLE_LENGTH:
            raise RoleError(f"Each title must be at most {MAX_TITLE_LENGTH} characters.")
        seen.add(name_key(title))
        cleaned.append(title)
    if len(cleaned) > MAX_TITLES:
        raise RoleError(f"A role can have at most {MAX_TITLES} related titles.")
    return cleaned


def clean_keywords(keywords):
    if keywords is None:
        return []
    if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
        raise RoleError("Keywords must be a list of text.")
    cleaned, seen = [], set()
    for keyword in keywords:
        keyword = collapse(keyword).casefold()
        if not keyword or keyword in seen:
            continue
        if len(keyword) > MAX_KEYWORD_LENGTH:
            raise RoleError(f"Each keyword must be at most {MAX_KEYWORD_LENGTH} characters.")
        seen.add(keyword)
        cleaned.append(keyword)
    return cleaned[:MAX_KEYWORDS]


def _clean_name(value):
    if not isinstance(value, str) or not collapse(value):
        raise RoleError("Enter a role name.")
    name = collapse(value)
    if len(name) > MAX_NAME_LENGTH:
        raise RoleError(f"Role names must be at most {MAX_NAME_LENGTH} characters.")
    return name


def _clean_department(value):
    if not isinstance(value, str) or not collapse(value):
        raise RoleError("Choose a department.")
    department = collapse(value)
    if len(department) > MAX_DEPARTMENT_LENGTH:
        raise RoleError(f"Department names must be at most {MAX_DEPARTMENT_LENGTH} characters.")
    return department


def _ensure_unique(name, role_id=None):
    clash = Role.query.filter_by(name_key=name_key(name)).first()
    if clash is not None and clash.id != role_id:
        state = " (archived)" if clash.archived_at else ""
        raise RoleError(f"{clash.name}{state} is already in the Role Master.")


def serialize_role(role, names_by_key):
    return {
        "id": role.id,
        "catalog_key": role.catalog_key,
        "name": role.name,
        "department": role.department,
        "titles": list(role.titles or []),
        "keywords": list(role.keywords or []),
        # Names of related roles, offered as extra titles to tick.
        "related": [
            names_by_key[key] for key in (role.related or []) if key in names_by_key
        ],
        "archived": role.archived_at is not None,
        "archived_at": role.archived_at.isoformat() if role.archived_at else None,
    }


def list_roles(include_archived=False):
    roles = Role.query.order_by(Role.name).all()
    names_by_key = {
        role.catalog_key: role.name
        for role in roles
        if role.catalog_key and role.archived_at is None
    }
    order = departments()
    for role in roles:
        if role.department not in order:
            order.append(role.department)
    shown = [role for role in roles if include_archived or role.archived_at is None]
    shown.sort(key=lambda role: (order.index(role.department), role.name.casefold()))
    return {
        "roles": [serialize_role(role, names_by_key) for role in shown],
        "departments": order,
        "active_count": sum(1 for role in roles if role.archived_at is None),
        "archived_count": sum(1 for role in roles if role.archived_at is not None),
    }


def _get(role_id):
    role = db.session.get(Role, role_id)
    if role is None:
        raise RoleNotFound("Role not found.")
    return role


def _names_by_key():
    return {
        key: name
        for key, name in Role.query.with_entities(Role.catalog_key, Role.name)
        .filter(Role.catalog_key.isnot(None), Role.archived_at.is_(None))
        .all()
    }


def create_role(payload):
    if not isinstance(payload, dict):
        raise RoleError("Request body must be a JSON object.")
    name = _clean_name(payload.get("name"))
    _ensure_unique(name)
    role = Role(
        name=name,
        name_key=name_key(name),
        department=_clean_department(payload.get("department")),
        titles=clean_titles(payload.get("titles"), name),
        keywords=clean_keywords(payload.get("keywords")),
        related=[],
    )
    db.session.add(role)
    db.session.commit()
    return serialize_role(role, _names_by_key())


def update_role(role_id, payload):
    if not isinstance(payload, dict):
        raise RoleError("Request body must be a JSON object.")
    role = _get(role_id)
    if "name" in payload:
        name = _clean_name(payload["name"])
        _ensure_unique(name, role.id)
        role.name, role.name_key = name, name_key(name)
    if "department" in payload:
        role.department = _clean_department(payload["department"])
    if "titles" in payload or "name" in payload:
        role.titles = clean_titles(payload.get("titles", role.titles), role.name)
    if "keywords" in payload:
        role.keywords = clean_keywords(payload["keywords"])
    db.session.commit()
    return serialize_role(role, _names_by_key())


def set_archived(role_id, archived):
    role = _get(role_id)
    role.archived_at = datetime.now(timezone.utc) if archived else None
    db.session.commit()
    return serialize_role(role, _names_by_key())
