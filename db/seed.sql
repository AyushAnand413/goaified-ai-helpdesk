-- E101 through E1100 are fictional. Keep the original two demo records stable.
INSERT INTO hr.leave_balances(employee_id, granted, used)
VALUES ('E102',12,5), ('E103',18,2)
ON CONFLICT (employee_id) DO NOTHING;

-- Five entitlement bands. A stable hash supplies variation without random()
-- or a dependency on the machine clock.
WITH employees AS (
    SELECT 'E' || n AS employee_id, 12 + 3 * (n % 5) AS granted
    FROM generate_series(101, 1100) AS ids(n)
    WHERE n NOT IN (102, 103)
)
INSERT INTO hr.leave_balances(employee_id, granted, used)
SELECT employee_id, granted,
       get_byte(decode(md5(employee_id), 'hex'), 0) % (granted + 1)
FROM employees
ON CONFLICT (employee_id) DO NOTHING;

-- Assign each day used to one month. Both setup and the owner-only demo
-- adjustment use this allocation so monthly totals match the annual record.
CREATE OR REPLACE FUNCTION hr.allocate_leave(
    employee text, days_used integer, month_number integer
) RETURNS integer LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT count(*)::integer
    FROM generate_series(1, days_used) AS days(day_no)
    WHERE month_number = CASE
        WHEN employee = 'E102' THEN
            (ARRAY[2, 4, 7, 10, 12, 11, 1, 3, 5, 6, 8, 9])[1 + (day_no - 1) % 12]
        ELSE
            1 + get_byte(decode(md5(employee || ':' || day_no::text), 'hex'), 0) % 12
    END
$$;
REVOKE ALL ON FUNCTION hr.allocate_leave(text, integer, integer) FROM PUBLIC;

-- Fixed 2026 demo calendar, with December usage through the demo date.
-- Only seed the fictional roster and leave existing monthly edits intact.
INSERT INTO hr.leave_monthly(employee_id, month_start, used)
SELECT b.employee_id, make_date(2026, m, 1),
       hr.allocate_leave(b.employee_id, b.used, m)
FROM generate_series(101, 1100) AS ids(n)
JOIN hr.leave_balances b ON b.employee_id = 'E' || n
CROSS JOIN generate_series(1, 12) AS months(m)
ON CONFLICT (employee_id, month_start) DO NOTHING;
