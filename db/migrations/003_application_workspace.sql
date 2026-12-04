ALTER TABLE applications
    DROP CONSTRAINT applications_vacancy_id_key,
    ADD COLUMN version integer NOT NULL DEFAULT 1,
    ADD COLUMN contact text,
    ADD COLUMN resume_label varchar(160);

CREATE UNIQUE INDEX applications_one_open_attempt
    ON applications(vacancy_id) WHERE status NOT IN ('offer', 'rejected', 'withdrawn');
CREATE INDEX applications_vacancy_attempts ON applications(vacancy_id, created_at DESC, id);

ALTER TABLE application_events ADD COLUMN recorded_at timestamptz;
UPDATE application_events SET recorded_at = changed_at;
ALTER TABLE application_events ALTER COLUMN recorded_at SET NOT NULL,
    ALTER COLUMN recorded_at SET DEFAULT now();

CREATE TABLE application_event_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id bigint NOT NULL REFERENCES application_events(id) ON DELETE CASCADE,
    previous jsonb NOT NULL,
    replacement jsonb NOT NULL,
    reason text NOT NULL CHECK (length(trim(reason)) > 0),
    recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE application_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('task', 'interview', 'note')),
    text text NOT NULL CHECK (length(trim(text)) BETWEEN 1 AND 2000),
    due_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'note' AND due_at IS NULL AND completed_at IS NULL) OR
           (kind <> 'note' AND due_at IS NOT NULL))
);
CREATE INDEX application_items_by_attempt ON application_items(application_id, created_at DESC);
CREATE INDEX application_items_open_due ON application_items(due_at) WHERE completed_at IS NULL AND due_at IS NOT NULL;
