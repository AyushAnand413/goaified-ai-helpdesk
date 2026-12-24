from pathlib import Path
from unittest.mock import Mock

import pytest

from app.local_models import DEBERTA, MINILM, IntentScores, LocalModels
from app.retrieval import read_policies
from app.settings import Settings


def test_plan_differentiates_sources_without_authorizing_reads(monkeypatch):
    local = object.__new__(LocalModels)
    record = IntentScores(0.96, 0.05)
    policy = IntentScores(0.04, 0.92)
    monkeypatch.setattr(local, "classify", Mock(return_value=record))
    assert not local.plan("My leave balance", True).search
    assert local.plan("My leave balance", False).search
    local.classify.side_effect = [record, policy]
    plan = local.plan("My leave balance and how can I use the cafeteria?", True)
    assert plan.search and plan.query == "how can I use the cafeteria"


def test_cached_cpu_models_on_independent_examples():
    root = Settings().model_dir
    if not all((s.folder(root) / s.weights).is_file() for s in (DEBERTA, MINILM)):
        pytest.skip("Optional CPU model weights absent")
    models = LocalModels(root)
    for model in (models.classifier, models.reranker):
        assert model.session.get_providers() == ["CPUExecutionProvider"]
    assert not models.plan("What is my vacation balance?", True).search
    assert not models.plan("My time off balance plus my used days", True).search
    mixed = models.plan("How do I replace a badge and check my leave balance?", True)
    assert mixed.search and mixed.query == "How do I replace a badge"
    docs = read_policies(Path("data/policies"))
    hits = [docs["accounts-1"], docs["leave-1"]]
    assert models.relevant("Who approves my annual leave request?", hits) == [
        docs["leave-1"]
    ]
    assert not models.relevant("Where is the nearest lighthouse?", hits)
