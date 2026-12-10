CREATE TABLE resume_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name varchar(160) NOT NULL CHECK (btrim(name) <> ''),
    name_key text NOT NULL UNIQUE,
    url varchar(2083) NOT NULL,
    archived boolean NOT NULL DEFAULT false
);

ALTER TABLE applications
    ADD COLUMN resume_version_id uuid REFERENCES resume_versions(id);
