"""Pinned CPU-only ONNX inference. Only the explicit setup task downloads files."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from app import tracing
from app.retrieval import Passage
from app.safety import personal

# Relevance is a shortlist filter. The provider must still verify direct support.
# See eval/calibration.json and scripts/calibrate_router.py.
MIN_RELEVANCE = -7.0


@dataclass(frozen=True)
class ModelFiles:
    name: str
    repo: str
    revision: str
    weights: str

    def folder(self, root: Path) -> Path:
        return root / "routing" / self.name / self.revision


DEBERTA = ModelFiles(
    "deberta",
    "MoritzLaurer/deberta-v3-xsmall-zeroshot-v1.1-all-33",
    "262ae02f29173eec1c250f90804dc7edc677dcff",
    "onnx/model_quantized.onnx",
)
MINILM = ModelFiles(
    "minilm",
    "Xenova/ms-marco-MiniLM-L-6-v2",
    "a09144355adeed5f58c8ed011d209bf8ee5a1fec",
    "onnx/model.onnx",
)


def prepare_models(root: Path) -> None:
    from huggingface_hub import hf_hub_download

    for spec in (DEBERTA, MINILM):
        for filename in ("config.json", "tokenizer.json", spec.weights):
            hf_hub_download(
                spec.repo,
                filename,
                revision=spec.revision,
                token=False,
                local_dir=spec.folder(root),
            )


class PairEncoder:
    """Score a short batch of text pairs with one shared, read-only session."""

    def __init__(self, spec: ModelFiles, root: Path):
        folder = spec.folder(root)
        if not (folder / spec.weights).exists():
            raise RuntimeError(
                "Missing local routing weights. Run python -m scripts.prepare_router."
            )
        self.config = json.loads((folder / "config.json").read_bytes())
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(
            max_length=self.config["max_position_embeddings"]
        )
        self.tokenizer.enable_padding(pad_id=self.config["pad_token_id"])
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(folder / spec.weights),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )

    def logits(self, pairs: list[tuple[str, str]]) -> np.ndarray:
        encoded = self.tokenizer.encode_batch(pairs)
        fields = {
            "input_ids": "ids",
            "attention_mask": "attention_mask",
            "token_type_ids": "type_ids",
        }
        inputs = {
            arg.name: np.asarray(
                [getattr(e, fields[arg.name]) for e in encoded], dtype=np.int64
            )
            for arg in self.session.get_inputs()
        }
        output = self.session.run(["logits"], inputs)[0]
        if len(output) != len(pairs) or not np.isfinite(output).all():
            raise ValueError("Invalid local model scores")
        return output


@dataclass(frozen=True)
class IntentScores:
    personal: float
    policy: float

    @property
    def record_only(self) -> bool:
        return self.personal >= 0.7 and self.policy <= 0.4


@dataclass(frozen=True)
class RetrievalPlan:
    query: str
    search: bool
    policy: bool

    def search_query(self, question: str) -> str:
        """Restore an omitted leave subject for retrieval only."""
        if self.query != question and re.search(
            r"(?i)\b(?:apply|request|ask|book) (?:for )?more$|"
            r"\b(?:roll|carry|transfer|save|move) (?:my )?(?:unused )?days?\b",
            self.query,
        ):
            return f"annual leave: {self.query}"
        return self.query


def split_request(question: str) -> list[str]:
    """Keep boundaries as candidate splits only. A conjunction is not an intent."""
    parts = re.split(r"(?i)\b(?:and|also|plus)\b|[?;]", question, maxsplit=4)
    return [part.strip(" ,.") for part in parts if part.strip(" ,.")]


def independent_question(clause: str) -> bool:
    """An auxiliary followed by a subject starts a separate yes/no question.

    Compare 'and can contractors attend?' with 'and my remaining days'.
    A handbook search is safe here, but it cannot authorize a personal read.
    """
    return bool(
        re.match(
            r"(?i)^(?:do|does|did|can|could|may|might|must|should|would|will|"
            r"is|are|was|were|has|have)\s+\w+\s+\w+",
            clause,
        )
    )


class LocalModels:
    def __init__(self, root: Path):
        self.classifier = PairEncoder(DEBERTA, root)
        self.reranker = PairEncoder(MINILM, root)

    def classify(self, question: str, *, include_limits: bool = False) -> IntentScores:
        # Distinct hypotheses also cover fragments that omit the subject.
        record = (
            "This is about a leave balance.",
            "This text refers to the number of days taken or remaining.",
            "This question asks how many were taken, used or are left.",
        )
        guidance = (
            "This question is about a rule or procedure.",
            "This is a request for instructions.",
        )
        if include_limits:
            # A quantity can be a policy limit even when it sounds like a balance.
            guidance += ("This question asks what is allowed.",)
        hypotheses = record + guidance
        logits = self.classifier.logits(
            [(question, hypothesis) for hypothesis in hypotheses]
        )
        weights = np.exp(logits - logits.max(axis=1, keepdims=True))
        index = self.classifier.config["label2id"]["entailment"]
        # These groups are independent. A user can ask for both sources.
        scores = weights[:, index] / weights.sum(axis=1)
        result = IntentScores(
            float(scores[: len(record)].max()), float(scores[len(record) :].max())
        )
        if run := tracing.step():
            run["outputs"].setdefault("scores", []).append(
                dict(
                    query=tracing.filtered(question),
                    personal=result.personal,
                    policy=result.policy,
                )
            )
        return result

    def plan(self, question: str, permitted: bool) -> RetrievalPlan:
        scores = self.classify(question)
        if not permitted:
            # Classifier scores never grant permission to read an employee row.
            return RetrievalPlan(question, True, scores.policy >= 0.7)
        parts = split_request(question)

        # An authorized request can omit the noun in a follow-up clause.
        # Keep units in a personal usage question out of policy filtering.
        def record_clause(part: str) -> bool:
            return personal(part) or bool(
                re.search(
                    r"(?i)\bdays?\s+(?:have I (?:already )?(?:taken|used)|"
                    r"did I (?:take|use)|I(?:'ve| have)? (?:used|taken))\b",
                    part,
                )
            )

        others = [p for p in parts if not record_clause(p)]
        if len(parts) > 1 and len(others) < len(parts):
            policy_parts = [
                p
                for p in others
                if independent_question(p)
                or not self.classify(p, include_limits=True).record_only
            ]
            if policy_parts:
                return RetrievalPlan(" ".join(policy_parts), True, True)
            return RetrievalPlan(question, False, False)
        return RetrievalPlan(question, not scores.record_only, scores.policy >= 0.7)

    def rank(self, question: str, hits: list[Passage]) -> list[tuple[Passage, float]]:
        if not hits:
            return []
        pairs = [(question, f"{hit.heading}\n{hit.text}") for hit in hits]
        scores = self.reranker.logits(pairs).reshape(-1).tolist()
        return sorted(
            zip(hits, scores, strict=True), key=lambda item: item[1], reverse=True
        )

    def relevant(self, question: str, hits: list[Passage]) -> list[Passage]:
        # MiniLM emits raw relevance logits, not cosine similarities.
        ranked = self.rank(question, hits)
        if run := tracing.step():
            run["outputs"].setdefault("rankings", []).append(
                dict(
                    query=tracing.filtered(question),
                    threshold=MIN_RELEVANCE,
                    scores=[
                        dict(section_id=h.section_id, logit=float(score))
                        for h, score in ranked
                    ],
                )
            )
        return [hit for hit, logit in ranked if logit >= MIN_RELEVANCE]

    def contextual(
        self, focus: str, hits: list[Passage], question: str
    ) -> list[Passage]:
        """An isolated clause may depend on a subject from the rest of the question."""
        shortlist = self.relevant(focus, hits)
        if shortlist or focus == question:
            return shortlist
        # Reuse only the same screened passages and the same acceptance threshold.
        return self.relevant(question, hits)
