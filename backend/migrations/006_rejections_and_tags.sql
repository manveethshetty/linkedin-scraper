-- Candidate Bank: rejecting candidates without deleting them, and tags.
-- Apply before starting the backend on an existing database: create_all()
-- creates the new tables but does not add columns to candidates.

ALTER TABLE candidates ADD COLUMN IF NOT EXISTS rejected_at TIMESTAMPTZ;
ALTER TABLE candidates ADD COLUMN IF NOT EXISTS rejection_reason TEXT;

CREATE TABLE IF NOT EXISTS tags (
    id VARCHAR(36) PRIMARY KEY,
    name VARCHAR(60) NOT NULL,
    name_key VARCHAR(60) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS candidate_tags (
    linkedin_url TEXT NOT NULL
        REFERENCES candidates (linkedin_url) ON DELETE CASCADE ON UPDATE CASCADE,
    tag_id VARCHAR(36) NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    tagged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (linkedin_url, tag_id)
);

CREATE INDEX IF NOT EXISTS ix_candidate_tags_tag_id ON candidate_tags (tag_id);
