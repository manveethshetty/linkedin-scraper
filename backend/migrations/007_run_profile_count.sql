-- How many new profiles each search run may fetch, as entered on the search
-- form. Null on runs from before the form asked for it.
ALTER TABLE search_runs ADD COLUMN IF NOT EXISTS profiles_to_fetch INTEGER;
