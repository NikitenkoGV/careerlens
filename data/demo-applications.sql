-- Optional demo. Runs only for vacancies from the sample CSV and leaves existing applications alone.
BEGIN;

WITH demo(path, stage) AS (VALUES
    ('da-001', 5), ('da-002', 2), ('sa-001', 4),
    ('sa-002', 6), ('dba-001', 3), ('dba-002', 1)
),
steps(stage, status, age, note) AS (VALUES
    (1, 'saved'::application_status, interval '8 days', 'Вакансия добавлена'),
    (2, 'planned', interval '7 days', 'Проверить требования и обновить резюме'),
    (3, 'applied', interval '6 days', 'Резюме отправлено'),
    (4, 'screening', interval '4 days', 'Получено первое сообщение'),
    (5, 'interview', interval '2 days', 'Техническое интервью пройдено'),
    (6, 'offer', interval '1 day', 'Получено предложение')
),
new_applications AS (
    INSERT INTO applications (vacancy_id, status, applied_at, created_at, updated_at)
    SELECT v.id, s.status, CASE WHEN d.stage >= 3 THEN now() - interval '6 days' END,
           now() - interval '8 days', now() - s.age
    FROM demo d JOIN steps s USING (stage)
    JOIN vacancies v ON v.url = 'https://jobs.example.invalid/' || d.path AND v.source = 'sample'
    WHERE NOT EXISTS (SELECT 1 FROM applications a WHERE a.vacancy_id = v.id)
    ON CONFLICT DO NOTHING
    RETURNING id, vacancy_id
)
INSERT INTO application_events (application_id, from_status, to_status, changed_at, note)
SELECT a.id, prev.status, s.status, now() - s.age, s.note
FROM new_applications a
JOIN vacancies v ON v.id = a.vacancy_id
JOIN demo d ON v.url = 'https://jobs.example.invalid/' || d.path
JOIN steps s ON s.stage <= d.stage
LEFT JOIN steps prev ON prev.stage = s.stage - 1
ORDER BY a.id, s.stage;

COMMIT;
