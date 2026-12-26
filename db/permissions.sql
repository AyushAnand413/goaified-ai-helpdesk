REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA hr FROM PUBLIC, policy_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA hr FROM PUBLIC, policy_reader;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='leave_reader') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA hr FROM leave_reader;
        REVOKE ALL ON SCHEMA hr FROM leave_reader;
    END IF;
END $$;
REVOKE ALL ON ALL TABLES IN SCHEMA hr FROM desk_e102, desk_e103, desk_e104;
GRANT USAGE ON SCHEMA hr TO desk_e102, desk_e103, desk_e104;
GRANT SELECT ON hr.my_leave TO desk_e102, desk_e103, desk_e104;

REVOKE ALL ON SCHEMA kb FROM PUBLIC, desk_e102, desk_e103, desk_e104;
GRANT USAGE ON SCHEMA kb TO policy_reader;
GRANT SELECT ON kb.sections TO policy_reader;
