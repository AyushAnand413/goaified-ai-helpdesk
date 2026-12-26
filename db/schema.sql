CREATE SCHEMA IF NOT EXISTS hr;
CREATE TABLE IF NOT EXISTS hr.leave_balances (
    employee_id text PRIMARY KEY,
    granted integer NOT NULL CHECK (granted >= 0),
    used integer NOT NULL CHECK (used BETWEEN 0 AND granted),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS hr.leave_monthly (
    employee_id text NOT NULL REFERENCES hr.leave_balances(employee_id),
    month_start date NOT NULL CHECK (EXTRACT(DAY FROM month_start) = 1),
    used integer NOT NULL CHECK (used >= 0),
    PRIMARY KEY (employee_id, month_start)
);
CREATE OR REPLACE VIEW hr.my_leave WITH (security_barrier=true) AS
SELECT b.granted, b.used, b.granted - b.used AS remaining, b.updated_at,
       (SELECT jsonb_object_agg(to_char(m.month_start, 'YYYY-MM-DD'), m.used)
        FROM hr.leave_monthly m
        WHERE m.employee_id = b.employee_id
          AND m.month_start >= DATE '2026-01-01'
          AND m.month_start < DATE '2027-01-01') AS monthly_usage
FROM hr.leave_balances b WHERE b.employee_id = CASE session_user
    WHEN 'desk_e102' THEN 'E102'
    WHEN 'desk_e103' THEN 'E103'
    WHEN 'desk_e104' THEN 'E104'
END;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE TABLE IF NOT EXISTS kb.sections (
    section_id text PRIMARY KEY,
    title text NOT NULL,
    version text NOT NULL,
    effective date NOT NULL,
    heading text NOT NULL,
    text text NOT NULL,
    content_hash text NOT NULL,
    embedding vector(384) NOT NULL
);
