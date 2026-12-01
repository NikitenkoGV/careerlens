-- Most frequently requested skills among vacancies in one direction and period.
-- Set track to NULL to include all directions.
WITH filters AS (
    SELECT
        DATE '2026-01-01' AS from_date,
        CURRENT_DATE AS to_date,
        'system_analyst'::career_track AS track
),
vacancy_count AS (
    SELECT COUNT(*) AS total
    FROM vacancies v
    CROSS JOIN filters f
    WHERE v.created_at::date BETWEEN f.from_date AND f.to_date
      AND (f.track IS NULL OR v.track = f.track)
)
SELECT
    s.name AS skill,
    s.category,
    COUNT(DISTINCT vs.vacancy_id) AS vacancies_count,
    ROUND(
        100.0 * COUNT(DISTINCT vs.vacancy_id) / NULLIF(MAX(vc.total), 0),
        1
    ) AS vacancy_share_percent,
    COUNT(*) FILTER (WHERE vs.requirement = 'required') AS required_mentions,
    COUNT(*) FILTER (WHERE vs.requirement = 'preferred') AS preferred_mentions
FROM skills s
JOIN vacancy_skills vs ON vs.skill_id = s.id
JOIN vacancies v ON v.id = vs.vacancy_id
CROSS JOIN filters f
CROSS JOIN vacancy_count vc
WHERE v.created_at::date BETWEEN f.from_date AND f.to_date
  AND (f.track IS NULL OR v.track = f.track)
GROUP BY s.id, s.name, s.category
ORDER BY vacancies_count DESC, required_mentions DESC, s.name
LIMIT 20;
