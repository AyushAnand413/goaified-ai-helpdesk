import argparse

from app.database import connect


def change(used: int):
    with connect("owner") as conn:
        result = conn.execute(
            "UPDATE hr.leave_balances SET used=%s, updated_at=now() WHERE employee_id='E102'",
            (used,),
        )
        if result.rowcount != 1:
            raise RuntimeError("Missing demo employee")
        history = conn.execute(
            """UPDATE hr.leave_monthly
               SET used = hr.allocate_leave(employee_id, %s, EXTRACT(MONTH FROM month_start)::int)
               WHERE employee_id='E102' AND month_start BETWEEN '2026-01-01' AND '2026-12-01'""",
            (used,),
        )
        if history.rowcount != 12:
            raise RuntimeError("Incomplete demo leave history")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--used", type=int, choices=range(13), required=True)
    change(parser.parse_args().used)
