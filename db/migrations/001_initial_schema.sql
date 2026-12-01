-- CareerLens: initial PostgreSQL schema.
-- Applied by Docker only when the named volume is created for the first time.

CREATE TYPE career_track AS ENUM (
    'data_analyst',
    'system_analyst',
    'database_admin',
    'other'
);

CREATE TYPE skill_requirement AS ENUM ('required', 'preferred');

CREATE TYPE application_status AS ENUM (
    'saved',
    'planned',
    'applied',
    'screening',
    'interview',
    'offer',
    'rejected',
    'withdrawn'
);

CREATE TABLE vacancies (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source          varchar(80) NOT NULL DEFAULT 'manual',
    external_id     varchar(200),
    title           varchar(200) NOT NULL CHECK (length(trim(title)) > 0),
    company         varchar(200) NOT NULL CHECK (length(trim(company)) > 0),
    url             text NOT NULL UNIQUE CHECK (url ~ '^https?://'),
    location        varchar(200),
    track           career_track NOT NULL,
    description     text,
    posted_at       timestamptz,
    salary_min      numeric(12, 2) CHECK (salary_min IS NULL OR salary_min >= 0),
    salary_max      numeric(12, 2) CHECK (salary_max IS NULL OR salary_max >= 0),
    salary_currency char(3),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT vacancies_salary_range_check
        CHECK (salary_min IS NULL OR salary_max IS NULL OR salary_min <= salary_max),
    CONSTRAINT vacancies_currency_check
        CHECK (salary_currency IS NULL OR salary_currency ~ '^[A-Z]{3}$'),
    CONSTRAINT vacancies_source_external_id_unique
        UNIQUE (source, external_id)
);

CREATE TABLE skills (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        varchar(100) NOT NULL UNIQUE,
    category    varchar(80),
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT skills_name_normalized_check
        CHECK (name = lower(trim(name)) AND length(name) > 0)
);

CREATE TABLE vacancy_skills (
    vacancy_id  uuid NOT NULL REFERENCES vacancies(id) ON DELETE CASCADE,
    skill_id    bigint NOT NULL REFERENCES skills(id) ON DELETE RESTRICT,
    requirement skill_requirement NOT NULL,
    PRIMARY KEY (vacancy_id, skill_id)
);

CREATE TABLE applications (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vacancy_id  uuid NOT NULL UNIQUE REFERENCES vacancies(id) ON DELETE RESTRICT,
    status      application_status NOT NULL DEFAULT 'saved',
    applied_at  timestamptz,
    note        text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT applications_applied_at_check
        CHECK (status NOT IN ('applied', 'screening', 'interview', 'offer', 'rejected') OR applied_at IS NOT NULL)
);

CREATE TABLE application_events (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id  uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    from_status     application_status,
    to_status       application_status NOT NULL,
    note            text,
    changed_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT application_events_initial_state_check
        CHECK (from_status IS NOT NULL OR to_status = 'saved')
);

CREATE INDEX vacancies_track_posted_at_idx ON vacancies (track, posted_at DESC);
CREATE INDEX vacancies_company_idx ON vacancies (company);
CREATE INDEX skills_category_idx ON skills (category);
CREATE INDEX vacancy_skills_skill_requirement_idx ON vacancy_skills (skill_id, requirement);
CREATE INDEX applications_status_updated_at_idx ON applications (status, updated_at DESC);
CREATE INDEX application_events_application_changed_at_idx
    ON application_events (application_id, changed_at);

COMMENT ON TABLE vacancies IS 'Сохранённые вакансии по трём карьерным направлениям.';
COMMENT ON TABLE vacancy_skills IS 'Навыки вакансии с разделением на обязательные и желательные.';
COMMENT ON TABLE applications IS 'Личный отклик владельца трекера на вакансию.';
COMMENT ON TABLE application_events IS 'Неизменяемый журнал переходов статуса отклика.';
