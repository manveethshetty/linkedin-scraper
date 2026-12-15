-- Two data tables: candidates (unique linkedin_url) and role_scores
-- (unique linkedin_url + role_query). Run after 001 and 002, and before
-- starting the backend: create_all() would otherwise try to build role_scores
-- against a candidates table that has no linkedin_url column yet.
-- Safe to run more than once. A fresh database needs none of these files.
BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'candidates' AND column_name = 'normalized_source_url'
    ) THEN
        ALTER TABLE candidates RENAME COLUMN normalized_source_url TO linkedin_url;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS role_scores (
    linkedin_url TEXT NOT NULL
        REFERENCES candidates (linkedin_url) ON DELETE CASCADE ON UPDATE CASCADE,
    role_query VARCHAR(300) NOT NULL,
    ai_score INTEGER NOT NULL DEFAULT 0,
    ai_summary TEXT NOT NULL DEFAULT '',
    strengths JSON NOT NULL DEFAULT '[]',
    concerns JSON NOT NULL DEFAULT '[]',
    selection_reason TEXT NOT NULL DEFAULT '',
    timeline_json JSON NOT NULL DEFAULT '[]',
    input_fingerprint VARCHAR(64),
    assessed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (linkedin_url, role_query)
);

-- Copy old per-search scores across, newest per person and role, then keep
-- the old table as search_candidates_archive. The
-- fingerprint is left empty so each is re-assessed with the current prompt
-- on its next run.
DO $$
BEGIN
    IF to_regclass('search_candidates') IS NOT NULL THEN
        INSERT INTO role_scores (
            linkedin_url, role_query, ai_score, ai_summary, strengths, concerns,
            selection_reason, timeline_json, input_fingerprint, assessed_at
        )
        SELECT DISTINCT ON (c.linkedin_url, role_query)
            c.linkedin_url,
            lower(regexp_replace(btrim(s.technical_role), '\s+', ' ', 'g')) AS role_query,
            -- Rows from before 001 carry their score in role_match and summary.
            COALESCE(NULLIF(sc.ai_score, 0), sc.role_match),
            COALESCE(NULLIF(sc.ai_summary, ''), sc.summary),
            sc.strengths,
            sc.concerns,
            sc.selection_reason,
            sc.timeline_json,
            NULL,
            sc.assessed_at
        FROM search_candidates sc
        JOIN candidates c ON c.id = sc.candidate_id
        JOIN searches s ON s.id = sc.search_id
        ORDER BY c.linkedin_url, role_query, sc.assessed_at DESC
        ON CONFLICT (linkedin_url, role_query) DO NOTHING;

        -- Kept, not dropped: the old per-search scores stay readable.
        ALTER TABLE search_candidates RENAME TO search_candidates_archive;
    END IF;
END $$;

COMMIT;
