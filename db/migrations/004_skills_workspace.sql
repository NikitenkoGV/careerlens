CREATE TABLE career_tracks (
    code varchar(40) PRIMARY KEY CHECK (code ~ '^[a-z][a-z0-9_]*$'),
    name varchar(100) NOT NULL CHECK (length(trim(name)) > 0),
    archived boolean NOT NULL DEFAULT false
);

INSERT INTO career_tracks (code, name) VALUES
    ('data_analyst', 'Аналитик данных'),
    ('system_analyst', 'Системный аналитик'),
    ('database_admin', 'Администратор БД'),
    ('other', 'Другое');

ALTER TABLE vacancies ALTER COLUMN track TYPE varchar(40) USING track::text,
    ADD FOREIGN KEY (track) REFERENCES career_tracks(code);

CREATE TABLE vacancy_tags (
    name text PRIMARY KEY CHECK (name = lower(trim(name)) AND length(name) BETWEEN 1 AND 40),
    archived boolean NOT NULL DEFAULT false
);
INSERT INTO vacancy_tags(name)
SELECT DISTINCT unnest(tags) FROM vacancies;

CREATE TABLE saved_views (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name varchar(80) NOT NULL CHECK (length(trim(name)) > 0),
    filters jsonb NOT NULL
);
CREATE UNIQUE INDEX saved_views_name_idx ON saved_views (lower(name));

CREATE TABLE skill_aliases (
    alias text PRIMARY KEY CHECK (alias = lower(trim(alias)) AND length(alias) BETWEEN 1 AND 100),
    skill_id bigint NOT NULL REFERENCES skills(id) ON DELETE CASCADE
);

CREATE TABLE skill_profile (
    skill_id bigint PRIMARY KEY REFERENCES skills(id) ON DELETE CASCADE,
    level text NOT NULL CHECK (level IN ('learning', 'practical', 'confident')),
    note varchar(2000)
);

CREATE TABLE learning_plan (
    skill_id bigint PRIMARY KEY REFERENCES skills(id) ON DELETE CASCADE,
    priority text NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high')),
    progress text NOT NULL DEFAULT 'planned' CHECK (progress IN ('planned', 'active', 'done')),
    note varchar(2000)
);
