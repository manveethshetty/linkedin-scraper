from datetime import datetime, timezone
from uuid import uuid4

from .extensions import db


def utc_now():
    return datetime.now(timezone.utc)


class Candidate(db.Model):
    __tablename__ = "candidates"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    normalized_source_url = db.Column(db.Text, nullable=False, unique=True)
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

    search_results = db.relationship(
        "SearchCandidate", back_populates="candidate", cascade="all, delete-orphan"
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

    candidates = db.relationship(
        "SearchCandidate", back_populates="search", cascade="all, delete-orphan"
    )


class SearchCandidate(db.Model):
    __tablename__ = "search_candidates"

    search_id = db.Column(
        db.String(36), db.ForeignKey("searches.id", ondelete="CASCADE"), primary_key=True
    )
    candidate_id = db.Column(
        db.String(36),
        db.ForeignKey("candidates.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role_match = db.Column(db.Integer, nullable=False)
    experience_match = db.Column(db.Integer, nullable=False)
    location_match = db.Column(db.Integer, nullable=False)
    final_score = db.Column(db.Integer, nullable=False)
    recommendation = db.Column(db.String(30), nullable=False)
    strengths = db.Column(db.JSON, nullable=False, default=list)
    concerns = db.Column(db.JSON, nullable=False, default=list)
    selection_reason = db.Column(db.Text, nullable=False)
    summary = db.Column(db.Text, nullable=False)
    # Hash of exactly what Gemini was given; unchanged input skips the call.
    input_fingerprint = db.Column(db.String(64))
    ai_score = db.Column(db.Integer, nullable=False, default=0)
    ai_summary = db.Column(db.Text, nullable=False, default="")
    timeline_json = db.Column(db.JSON, nullable=False, default=list)
    assessed_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now
    )

    search = db.relationship("Search", back_populates="candidates")
    candidate = db.relationship("Candidate", back_populates="search_results")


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
    # queued | running | completed | failed | verification_required
    status = db.Column(db.String(30), nullable=False, default="queued")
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
