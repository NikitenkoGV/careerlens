-- Current application funnel for the selected period and career track.
-- Change the values in filters before running the report.
WITH filters AS (
    SELECT
        CURRENT_DATE - 30 AS from_date,
        CURRENT_DATE AS to_date,
        NULL::career_track AS track
),
stages(status, sort_order) AS (
    VALUES
        ('saved'::application_status, 1),
        ('planned'::application_status, 2),
        ('applied'::application_status, 3),
        ('screening'::application_status, 4),
        ('interview'::application_status, 5),
        ('offer'::application_status, 6),
        ('rejected'::application_status, 7),
        ('withdrawn'::application_status, 8)
), filtered_applications AS (
    SELECT a.id, a.status, a.applied_at
    FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
    CROSS JOIN filters f
    WHERE a.created_at::date BETWEEN f.from_date AND f.to_date
      AND (f.track IS NULL OR v.track = f.track)
)
SELECT
    s.status,
    COUNT(a.id) AS applications_count,
    COUNT(a.id) FILTER (WHERE a.applied_at IS NOT NULL) AS applications_with_submission
FROM stages s
LEFT JOIN filtered_applications a ON a.status = s.status
GROUP BY s.status, s.sort_order
ORDER BY s.sort_order;
