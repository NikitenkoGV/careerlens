"""Dashboard metrics and their SQL definitions."""

COUNTS = """
WITH cohort AS (
    SELECT a.id, a.applied_at
    FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
    WHERE (%(track)s::career_track IS NULL OR v.track = %(track)s)
      AND a.applied_at >= %(start)s AND a.applied_at < %(end)s
), milestones AS (
    SELECT c.id, c.applied_at,
           min(e.changed_at) FILTER (WHERE e.to_status IN ('screening', 'interview', 'offer', 'rejected')) AS response_at,
           bool_or(e.to_status = 'interview') AS interviewed,
           bool_or(e.to_status = 'offer') AS offered
    FROM cohort c LEFT JOIN application_events e
      ON e.application_id = c.id AND e.changed_at >= c.applied_at AND e.changed_at < %(end)s
    GROUP BY c.id, c.applied_at
)
SELECT count(*) AS applications_count, count(response_at) AS responses_count,
       count(*) FILTER (WHERE interviewed) AS interview_count,
       count(*) FILTER (WHERE offered) AS offer_count,
       count(response_at)::float / nullif(count(*), 0) AS response_rate,
       percentile_cont(0.5) WITHIN GROUP (
           ORDER BY extract(epoch FROM response_at - applied_at) / 3600
       ) AS median_response_hours
FROM milestones
"""

VACANCY_COUNTS = """
SELECT count(*) AS vacancies_count,
       count(*) FILTER (WHERE salary_min IS NOT NULL OR salary_max IS NOT NULL) AS salary_count
FROM vacancies
WHERE created_at >= %(start)s AND created_at < %(end)s
  AND (%(track)s::career_track IS NULL OR track = %(track)s)
"""

SKILLS = """
WITH selected AS (
    SELECT id FROM vacancies
    WHERE created_at >= %(start)s AND created_at < %(end)s
      AND (%(track)s::career_track IS NULL OR track = %(track)s)
)
SELECT s.name, count(*) AS mentions,
       count(*) FILTER (WHERE vs.requirement = 'required') AS required,
       count(*) FILTER (WHERE vs.requirement = 'preferred') AS preferred
FROM selected v JOIN vacancy_skills vs ON vs.vacancy_id = v.id
JOIN skills s ON s.id = vs.skill_id
GROUP BY s.id
ORDER BY mentions DESC, required DESC, s.name
LIMIT 12
"""

CURRENT_STATUSES = """
SELECT a.status, count(*) AS count
FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
WHERE a.created_at >= %(start)s AND a.created_at < %(end)s
  AND (%(track)s::career_track IS NULL OR v.track = %(track)s)
GROUP BY a.status
ORDER BY a.status
"""

ACTIVITY = """
WITH events AS (
    SELECT (created_at AT TIME ZONE 'UTC')::date AS day, 1 AS saved, 0 AS sent
    FROM vacancies
    WHERE created_at >= %(chart_start)s AND created_at < %(end)s
      AND (%(track)s::career_track IS NULL OR track = %(track)s)
    UNION ALL
    SELECT (a.applied_at AT TIME ZONE 'UTC')::date, 0, 1
    FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
    WHERE a.applied_at >= %(chart_start)s AND a.applied_at < %(end)s
      AND (%(track)s::career_track IS NULL OR v.track = %(track)s)
), totals AS (
    SELECT (day - %(chart_day)s) / %(step)s AS bucket, sum(saved) AS saved, sum(sent) AS sent
    FROM events GROUP BY bucket
)
SELECT %(chart_day)s + n * %(step)s AS start,
       least(%(chart_day)s + n * %(step)s + (%(step)s - 1), %(last)s) AS "end",
       coalesce(saved, 0) AS vacancies, coalesce(sent, 0) AS applications
FROM generate_series(0, (%(last)s - %(chart_day)s) / %(step)s) AS bins(n)
LEFT JOIN totals ON totals.bucket = n
ORDER BY n
"""
