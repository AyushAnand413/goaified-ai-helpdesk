import os
from uuid import uuid4

import pytest


@pytest.fixture(scope="session")
def account_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("demo-identities")


@pytest.fixture(autouse=True)
def isolate_accounts(monkeypatch, account_dir):
    monkeypatch.setenv("SARVAM_API_KEY", "offline")
    monkeypatch.setenv("GEMINI_API_KEY", "offline")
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


@pytest.fixture
def local_models(monkeypatch):
    """Keep HTTP and graph unit tests independent of downloaded weights."""
    from unittest.mock import Mock

    from app.local_models import LocalModels, RetrievalPlan

    local = Mock(spec=LocalModels)
    local.plan.side_effect = lambda q, permitted: RetrievalPlan(q, not permitted, False)
    local.relevant.side_effect = lambda q, hits: hits
    monkeypatch.setattr("app.local_models.LocalModels", lambda root: local)
    return local


@pytest.fixture(scope="session")
def cpu_models():
    from app.local_models import LocalModels
    from app.settings import Settings

    return LocalModels(Settings().model_dir)
