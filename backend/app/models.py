from datetime import datetime, timezone
from uuid import uuid4

from .extensions import db


def utc_now():
    return datetime.now(timezone.utc)


class Candidate(db.Model):
    __tablename__ = "candidates"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    # Normalized profile URL (search.normalize_source_url): the person's identity.
    linkedin_url = db.Column(db.Text, nullable=False, unique=True)
    # LinkedIn's internal member id ("ACwAA..."). Search APIs return profile
    # URLs built from it instead of the public URL, so it is what lets a
    # search skip stored and blocked people before paying for a profile.
    linkedin_member_id = db.Column(db.Text, index=True)
    name = db.Column(db.String(300), nullable=False)
    headline = db.Column(db.Text)
    about = db.Column(db.Text)
    source_url = db.Column(db.Text, nullable=False)
    consent_source = db.Column(db.Text)
    skills = db.Column(db.JSON, nullable=False, default=list)
    current_company = db.Column(db.String(300))
    current_role = db.Column(db.String(300))
    total_experience_years = db.Column(db.Float)
    work_location = db.Column(db.String(300))
    employment_history = db.Column(db.JSON, nullable=False, default=list)
    last_seen_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )
    # Rejected by a recruiter: hidden from the Candidate Bank and from search
    # results by default, never deleted (deletion is the privacy route).
    rejected_at = db.Column(db.DateTime(timezone=True))
    rejection_reason = db.Column(db.Text)

    role_scores = db.relationship(
        "RoleScore",
        back_populates="candidate",
        cascade="all, delete-orphan",
    )
    role_screenings = db.relationship(
        "RoleScreening",
        back_populates="candidate",
        cascade="all, delete-orphan",
    )
    tag_links = db.relationship(
        "CandidateTag",
        back_populates="candidate",
        cascade="all, delete-orphan",
    )


class Search(db.Model):
    __tablename__ = "searches"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    criteria_hash = db.Column(db.String(64), nullable=False, unique=True)
    technical_role = db.Column(db.String(300), nullable=False)
    minimum_experience = db.Column(db.Float, nullable=False)
    work_location = db.Column(db.String(20), nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_run_at = db.Column(db.DateTime(timezone=True))
    # LinkedIn job titles this search looks for: the role first, then the
    # related titles the recruiter ticked. Null on searches from before the
    # Role Master (migration 008), which searched the role alone.
    search_titles = db.Column(db.JSON)


class Role(db.Model):
    """A role in the Role Master: the name recruiters pick, its department,
    and the related LinkedIn job titles they can tick to search too."""

    __tablename__ = "roles"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    # Stable key of a role that came from data/role_catalog.json; null for
    # roles added in the app. Seeding adds catalog keys not yet present.
    catalog_key = db.Column(db.String(80), unique=True)
    name = db.Column(db.String(100), nullable=False)
    # Case-folded, collapsed name, so "java  developer" is "Java Developer".
    name_key = db.Column(db.String(100), nullable=False, unique=True)
    department = db.Column(db.String(60), nullable=False)
    titles = db.Column(db.JSON, nullable=False, default=list)
    # Words that help the role picker find the role; never sent to LinkedIn.
    keywords = db.Column(db.JSON, nullable=False, default=list)
    # Catalog keys of related roles, offered as extra titles to tick.
    related = db.Column(db.JSON, nullable=False, default=list)
    archived_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class RoleScore(db.Model):
    """Gemini's assessment of one person for one role.

    Keyed by (linkedin_url, role_query), so a role is assessed once per person
    whatever location or experience a search asks for. Experience and location
    matches depend on the search and are computed when results are read.
    """

    __tablename__ = "role_scores"

    linkedin_url = db.Column(
        db.Text,
        db.ForeignKey(
            "candidates.linkedin_url", ondelete="CASCADE", onupdate="CASCADE"
        ),
        primary_key=True,
    )
    # The role text trimmed, lower-cased, spaces collapsed (normalize_role_query).
    role_query = db.Column(db.String(300), primary_key=True)
    ai_score = db.Column(db.Integer, nullable=False, default=0)
    ai_summary = db.Column(db.Text, nullable=False, default="")
    strengths = db.Column(db.JSON, nullable=False, default=list)
    concerns = db.Column(db.JSON, nullable=False, default=list)
    selection_reason = db.Column(db.Text, nullable=False, default="")
    timeline_json = db.Column(db.JSON, nullable=False, default=list)
    # Hash of exactly what Gemini was given; unchanged input skips the call.
    input_fingerprint = db.Column(db.String(64))
    assessed_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    candidate = db.relationship("Candidate", back_populates="role_scores")


class RoleScreening(db.Model):
    """Whether a stored person's job titles fit a role, from the quick title
    shortlist. Only people marked relevant get a full Gemini assessment for
    that role; the verdict is kept so nobody is screened twice."""

    __tablename__ = "role_screenings"

    linkedin_url = db.Column(
        db.Text,
        db.ForeignKey(
            "candidates.linkedin_url", ondelete="CASCADE", onupdate="CASCADE"
        ),
        primary_key=True,
    )
    role_query = db.Column(db.String(300), primary_key=True)
    relevant = db.Column(db.Boolean, nullable=False)
    # Hash of the role and the titles screened; changed titles mean re-screening.
    input_fingerprint = db.Column(db.String(64), nullable=False)
    screened_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    candidate = db.relationship("Candidate", back_populates="role_screenings")


class Tag(db.Model):
    """A recruiter's label for a group of candidates, such as "December 2026"."""

    __tablename__ = "tags"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    name = db.Column(db.String(60), nullable=False)
    # Case-folded, collapsed name: "december  2026" reuses "December 2026".
    name_key = db.Column(db.String(60), nullable=False, unique=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    candidate_links = db.relationship(
        "CandidateTag",
        back_populates="tag",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CandidateTag(db.Model):
    __tablename__ = "candidate_tags"

    linkedin_url = db.Column(
        db.Text,
        db.ForeignKey(
            "candidates.linkedin_url", ondelete="CASCADE", onupdate="CASCADE"
        ),
        primary_key=True,
    )
    tag_id = db.Column(
        db.String(36),
        db.ForeignKey("tags.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    tagged_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    candidate = db.relationship("Candidate", back_populates="tag_links")
    tag = db.relationship("Tag", back_populates="candidate_links")


class SearchRun(db.Model):
    """One background execution of a saved search (scrape + assessment)."""

    __tablename__ = "search_runs"

    ACTIVE_STATUSES = ("queued", "running")

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    search_id = db.Column(
        db.String(36),
        db.ForeignKey("searches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # queued | running | completed | failed (verification_required only
    # appears on runs of the removed Playwright scraper)
    status = db.Column(db.String(30), nullable=False, default="queued")
    # New profiles this run may fetch, as entered on the search form. Null on
    # runs from before it was asked for (migration 007).
    profiles_to_fetch = db.Column(db.Integer)
    message = db.Column(db.Text)
    candidate_count = db.Column(db.Integer)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
    started_at = db.Column(db.DateTime(timezone=True))
    finished_at = db.Column(db.DateTime(timezone=True))

    search = db.relationship(
        "Search",
        backref=db.backref("runs", cascade="all, delete-orphan", passive_deletes=True),
    )


class BlockedProfile(db.Model):
    """Profiles whose owners asked for deletion; never ingested again.

    Only a SHA-256 hash of the normalized profile URL is kept, so the block
    list itself holds no readable personal data.
    """

    __tablename__ = "blocked_profiles"

    url_hash = db.Column(db.String(64), primary_key=True)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )
