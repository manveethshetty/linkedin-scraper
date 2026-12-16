-- LinkedIn member ids ("ACwAA..."), so API searches, which return profile
-- URLs built from the member id, can skip stored and blocked people before
-- fetching their profiles. Apply before starting the updated backend.
ALTER TABLE candidates ADD COLUMN IF NOT EXISTS linkedin_member_id TEXT;
CREATE INDEX IF NOT EXISTS ix_candidates_linkedin_member_id
    ON candidates (linkedin_member_id);
