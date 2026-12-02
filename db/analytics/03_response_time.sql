-- Time from an 'applied' event to the first employer response.
-- Results are grouped by calendar month of the first response.
WITH first_application AS (
    SELECT application_id, MIN(changed_at) AS applied_at
    FROM application_events
    WHERE to_status = 'applied'
    GROUP BY application_id
),
first_response AS (
    SELECT
        e.application_id,
        MIN(e.changed_at) AS responded_at,
        fa.applied_at
    FROM application_events e
    JOIN first_application fa ON fa.application_id = e.application_id
    WHERE e.to_status IN ('screening', 'interview', 'offer', 'rejected')
      AND e.changed_at >= fa.applied_at
    GROUP BY e.application_id, fa.applied_at
)
SELECT
    date_trunc('month', fr.responded_at)::date AS response_month,
    COUNT(*) AS responses_count,
    ROUND(AVG(EXTRACT(EPOCH FROM (fr.responded_at - fr.applied_at)) / 3600)::numeric, 1)
        AS average_response_hours,
    ROUND((
        percentile_cont(0.5) WITHIN GROUP (
            ORDER BY EXTRACT(EPOCH FROM (fr.responded_at - fr.applied_at)) / 3600
        )
    )::numeric, 1) AS median_response_hours
FROM first_response fr
GROUP BY response_month
ORDER BY response_month;
