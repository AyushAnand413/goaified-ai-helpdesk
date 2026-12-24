"""Exercise the synthetic demo seed only in disposable PostgreSQL databases."""

from pathlib import Path

import pytest

from app.database import connect

pytestmark = pytest.mark.owner


def test_seeded_year_matches_each_employee_balance(isolated_db):
    with connect("owner") as db:
        rows = db.execute(
            """
            SELECT b.employee_id, b.granted, b.used,
                   array_agg(m.used ORDER BY m.month_start)
            FROM hr.leave_balances b
            JOIN hr.leave_monthly m USING (employee_id)
            WHERE m.month_start BETWEEN DATE '2026-01-01' AND DATE '2026-12-01'
            GROUP BY b.employee_id
            """
        ).fetchall()
        assert len(rows) == 1_000
        assert {granted for _, granted, _, _ in rows} == {12, 15, 18, 21, 24}
        assert len({tuple(months) for _, _, _, months in rows}) > 750
        for _, granted, used, months in rows:
            assert len(months) == 12 and min(months) >= 0
            assert sum(months) == used <= granted
        fixtures = {key: (grant, used, months) for key, grant, used, months in rows}
        assert fixtures["E102"] == (12, 5, [0, 1, 0, 1, 0, 0, 1, 0, 0, 1, 0, 1])
        assert fixtures["E103"][:2] == (18, 2)


def test_reseeding_preserves_edits_and_recreates_missing_data(isolated_db):
    seed = Path("db/seed.sql").read_text(encoding="utf-8")
    with connect("owner") as db:
        db.execute("UPDATE hr.leave_balances SET granted=22 WHERE employee_id='E103'")
        db.execute(
            """
            UPDATE hr.leave_monthly SET used = 1 - used
            WHERE employee_id='E102' AND month_start IN ('2026-01-01','2026-02-01')
            """
        )
        query = """
            SELECT employee_id, granted, month_start, m.used
            FROM hr.leave_balances JOIN hr.leave_monthly m USING (employee_id)
            ORDER BY employee_id, month_start
        """
        expected = db.execute(query).fetchall()
        assert len(expected) == 12_000
        db.execute("DELETE FROM hr.leave_monthly WHERE employee_id='E105'")
        db.execute(seed)
        db.execute(seed)
        assert db.execute(query).fetchall() == expected


def test_allocator_is_owner_only(isolated_db):
    with connect("owner") as db:
        for role in ("desk_e102", "desk_e103", "desk_e104", "policy_reader"):
            assert db.execute(
                "SELECT has_function_privilege(%s, 'hr.allocate_leave(text,int,int)', 'EXECUTE')",
                (role,),
            ).fetchone() == (False,)
