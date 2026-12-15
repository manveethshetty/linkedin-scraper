-- search_runs and blocked_profiles are new tables, so db.create_all() creates
-- them on startup. Only the new column on an existing table needs this file.
ALTER TABLE search_candidates
    ADD COLUMN IF NOT EXISTS input_fingerprint VARCHAR(64);
