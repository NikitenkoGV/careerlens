ALTER TABLE vacancies ADD COLUMN salary_period varchar(16)
    CHECK (salary_period IN ('hourly', 'monthly', 'yearly', 'one_time'));
