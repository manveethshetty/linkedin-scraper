-- Role Master: the roles recruiters pick from, with the related LinkedIn job
-- titles they can tick. Seeded from backend/app/data/role_catalog.json when the
-- backend starts. Apply this before starting the new backend: the searches
-- table gains a column the app reads.
CREATE TABLE IF NOT EXISTS roles (
    id VARCHAR(36) PRIMARY KEY,
    catalog_key VARCHAR(80) UNIQUE,
    name VARCHAR(100) NOT NULL,
    name_key VARCHAR(100) NOT NULL UNIQUE,
    department VARCHAR(60) NOT NULL,
    titles JSON NOT NULL DEFAULT '[]',
    keywords JSON NOT NULL DEFAULT '[]',
    related JSON NOT NULL DEFAULT '[]',
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The job titles a saved search looks for (role first, then ticked titles).
-- Null on older searches, which searched the role alone.
ALTER TABLE searches ADD COLUMN IF NOT EXISTS search_titles JSON;
