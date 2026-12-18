-- Quick title shortlist verdicts: whether a stored person's job titles fit a
-- role. Only people marked relevant get a full Gemini assessment for it.
-- create_all() also creates this table; this file is for parity.
CREATE TABLE IF NOT EXISTS role_screenings (
    linkedin_url TEXT NOT NULL
        REFERENCES candidates (linkedin_url) ON DELETE CASCADE ON UPDATE CASCADE,
    role_query VARCHAR(300) NOT NULL,
    relevant BOOLEAN NOT NULL,
    input_fingerprint VARCHAR(64) NOT NULL,
    screened_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (linkedin_url, role_query)
);
