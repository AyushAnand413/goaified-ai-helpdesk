import os
from pathlib import Path

from psycopg import sql

from app.accounts import PROFILES
from app.database import connect, reader_credentials


def initialize():
    with connect("owner") as conn:
        accounts = [("policy_reader", os.environ["POLICY_PASSWORD"])]
        accounts.extend(reader_credentials(employee) for employee in PROFILES)
        for name, password in accounts:
            if not conn.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)
            ).fetchone():
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(name),
                        sql.Literal(password),
                    )
                )
        for script in ("schema", "seed", "permissions"):
            conn.execute(Path(f"db/{script}.sql").read_text(encoding="utf-8"))


if __name__ == "__main__":
    initialize()
