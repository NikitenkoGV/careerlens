"""Dashboard metrics and their SQL definitions."""

COHORT = """
WITH cohort AS (
    SELECT a.id, a.applied_at, v.id AS vacancy_id, v.title, v.company, v.track
    FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
    WHERE (%(track)s::text IS NULL OR v.track = %(track)s)
      AND a.applied_at >= %(start)s AND a.applied_at < %(end)s
), milestones AS (
    SELECT c.id, c.applied_at,
           min(e.changed_at) FILTER (WHERE e.to_status IN ('screening', 'interview', 'offer', 'rejected')) AS response_at,
           coalesce(bool_or(e.to_status = 'interview'), false) AS interviewed,
           coalesce(bool_or(e.to_status = 'offer'), false) AS offered
    FROM cohort c LEFT JOIN application_events e
      ON e.application_id = c.id AND e.changed_at >= c.applied_at AND e.changed_at < %(end)s
    GROUP BY c.id, c.applied_at
)
"""

COUNTS = COHORT + """
SELECT count(*) AS applications_count, count(response_at) AS responses_count,
       count(*) FILTER (WHERE interviewed) AS interview_count,
       count(*) FILTER (WHERE offered) AS offer_count,
       count(response_at)::float / nullif(count(*), 0) AS response_rate,
       count(*) FILTER (WHERE interviewed)::float / nullif(count(*), 0) AS interview_rate,
       count(*) FILTER (WHERE offered)::float / nullif(count(*), 0) AS offer_rate,
       percentile_cont(0.5) WITHIN GROUP (
           ORDER BY extract(epoch FROM response_at - applied_at) / 3600
       ) AS median_response_hours
FROM milestones
"""

VACANCY_PERIOD = """
v.created_at >= %(start)s AND v.created_at < %(end)s
AND (%(track)s::text IS NULL OR v.track = %(track)s)
"""

DIRECTIONS = COHORT + """
, saved AS (
    SELECT v.track, count(*) AS vacancies,
           count(*) FILTER (WHERE v.salary_min IS NOT NULL OR v.salary_max IS NOT NULL) AS with_salary
    FROM vacancies v WHERE """ + VACANCY_PERIOD + """
    GROUP BY v.track
), sent AS (
    SELECT c.track, count(*) AS applications, count(m.response_at) AS responses,
           count(*) FILTER (WHERE m.interviewed) AS interviews, count(*) FILTER (WHERE m.offered) AS offers
    FROM cohort c JOIN milestones m ON m.id=c.id GROUP BY c.track
), skill_counts AS (
    SELECT v.track, s.name, count(*) AS mentions,
           row_number() OVER (PARTITION BY v.track ORDER BY count(*) DESC, s.name) AS rank
    FROM vacancies v JOIN vacancy_skills vs ON vs.vacancy_id=v.id JOIN skills s ON s.id=vs.skill_id
    WHERE """ + VACANCY_PERIOD + """
    GROUP BY v.track, s.name
), top_skills AS (
    SELECT track, jsonb_agg(jsonb_build_object('name', name, 'mentions', mentions) ORDER BY rank) AS skills
    FROM skill_counts WHERE rank <= 3 GROUP BY track
)
SELECT t.code, t.name, coalesce(saved.vacancies, 0) AS vacancies, coalesce(saved.with_salary, 0) AS with_salary,
       coalesce(sent.applications, 0) AS applications, coalesce(sent.responses, 0) AS responses,
       coalesce(sent.interviews, 0) AS interviews, coalesce(sent.offers, 0) AS offers,
       coalesce(top_skills.skills, '[]'::jsonb) AS skills
FROM career_tracks t LEFT JOIN saved ON saved.track=t.code LEFT JOIN sent ON sent.track=t.code
LEFT JOIN top_skills ON top_skills.track=t.code
WHERE saved.track IS NOT NULL OR sent.track IS NOT NULL ORDER BY vacancies DESC, t.name, t.code
"""

CURRENCIES = """
SELECT salary_currency AS currency, coalesce(v.salary_period, 'unspecified') AS period, count(*) AS vacancies,
       count(*) FILTER (WHERE salary_min IS NOT NULL AND salary_max IS NOT NULL) AS full_ranges
FROM vacancies v WHERE """ + VACANCY_PERIOD + """
AND salary_currency IS NOT NULL AND (salary_min IS NOT NULL OR salary_max IS NOT NULL)
GROUP BY salary_currency, v.salary_period ORDER BY vacancies DESC, currency, period
"""

SALARY_SAMPLES = """
SELECT (v.salary_min + v.salary_max) / 2 AS midpoint
FROM vacancies v WHERE """ + VACANCY_PERIOD + """
AND v.salary_currency=%(currency)s AND coalesce(v.salary_period, 'unspecified')=%(pay_period)s AND v.salary_min IS NOT NULL AND v.salary_max IS NOT NULL
ORDER BY midpoint
"""

DRILL_ATTEMPTS = COHORT + """
SELECT c.id, c.vacancy_id, c.title, c.company, c.track,
       c.applied_at, m.response_at,
       extract(epoch FROM m.response_at - c.applied_at) / 3600 AS response_hours
FROM cohort c JOIN milestones m ON m.id=c.id
"""

DRILL_VACANCIES = """
SELECT v.id, v.id AS vacancy_id, v.title, v.company, v.track, v.created_at,
       v.salary_min, v.salary_max, v.salary_currency, v.salary_period
FROM vacancies v WHERE """ + VACANCY_PERIOD
VACANCY_COUNTS = """
SELECT count(*) AS vacancies_count,
       count(*) FILTER (WHERE salary_min IS NOT NULL OR salary_max IS NOT NULL) AS salary_count
FROM vacancies
WHERE created_at >= %(start)s AND created_at < %(end)s
  AND (%(track)s::text IS NULL OR track = %(track)s)
"""

SKILLS = """
WITH selected AS (
    SELECT id FROM vacancies
    WHERE created_at >= %(start)s AND created_at < %(end)s
      AND (%(track)s::text IS NULL OR track = %(track)s)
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
  AND (%(track)s::text IS NULL OR v.track = %(track)s)
GROUP BY a.status
ORDER BY a.status
"""

ACTIVITY = """
WITH events AS (
    SELECT (created_at AT TIME ZONE 'UTC')::date AS day, 1 AS saved, 0 AS sent
    FROM vacancies
    WHERE created_at >= %(chart_start)s AND created_at < %(end)s
      AND (%(track)s::text IS NULL OR track = %(track)s)
    UNION ALL
    SELECT (a.applied_at AT TIME ZONE 'UTC')::date, 0, 1
    FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
    WHERE a.applied_at >= %(chart_start)s AND a.applied_at < %(end)s
      AND (%(track)s::text IS NULL OR v.track = %(track)s)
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
