import os
from uuid import uuid4

import pytest


@pytest.fixture(scope="session")
def account_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("demo-identities")


@pytest.fixture(autouse=True)
def isolate_accounts(monkeypatch, account_dir):
    monkeypatch.setattr("app.main.ACCOUNT_DIR", account_dir)


def pytest_collection_modifyitems(items):
    for item in items:
        for marker, key in [
            ("owner", "OWNER_PASSWORD"),
            ("integration", "LEAVE_PASSWORD"),
        ]:
            if item.get_closest_marker(marker) and not os.getenv(key):
                item.add_marker(pytest.mark.skip(reason=f"requires {marker} database"))


@pytest.fixture
def isolated_db(monkeypatch):
    from psycopg import sql

    from app.database import connect
    from scripts.database import initialize

    name = "test_" + uuid4().hex
    with connect("owner") as admin:
        admin.autocommit = True
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            monkeypatch.setenv("PGDATABASE", name)
            initialize()
            yield
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
