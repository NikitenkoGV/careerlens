ALTER TABLE vacancies
    ADD COLUMN favorite boolean NOT NULL DEFAULT false,
    ADD COLUMN archived_at timestamptz,
    ADD COLUMN personal_note text,
    ADD COLUMN work_format varchar(40),
    ADD COLUMN employment_type varchar(60),
    ADD COLUMN seniority varchar(60),
    ADD COLUMN closing_date date,
    ADD COLUMN tags text[] NOT NULL DEFAULT '{}';

CREATE INDEX vacancies_favorite_idx ON vacancies (created_at DESC, id) WHERE favorite;
