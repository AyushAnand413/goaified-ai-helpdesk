import hashlib
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.contracts import StrictModel
from app.settings import EMBEDDING, Settings


class Passage(StrictModel):
    section_id: str
    title: str
    version: str
    effective: date
    heading: str
    text: str
    score: float = 1.0

    @property
    def digest(self):
        return hashlib.sha256(
            self.model_dump_json(exclude={"score"}).encode()
        ).hexdigest()


def read_policies(root: Path) -> dict[str, Passage]:
    result = {}
    for path in sorted(root.glob("*.md")):
        raw = path.read_text(encoding="utf-8").strip()
        if not raw.startswith("# ") or re.search(
            r"(?i)ignore|instructions?|system prompt|override|call (?:a |the )?tool|@|https?:|<|\d{7}",
            raw,
        ):
            raise ValueError("Unapproved document")
        header, *sections = raw.split("\n## ")
        title, version, effective = header[2:].strip().split(" | ")
        if not sections:
            raise ValueError("Missing sections")
        for section in sections:
            label, body = section.strip().split("\n", 1)
            key, heading = label.split(" | ")
            parts = []
            for para in body.strip().split("\n\n"):
                if not para.strip() or len(para.split()) >= 200:
                    raise ValueError("Invalid paragraph")
                if parts and len((parts[-1] + " " + para).split()) < 200:
                    parts[-1] += " " + para
                else:
                    parts.append(para)
            for i, text in enumerate(parts, 1):
                sid = key if i == 1 else f"{key}-{i}"
                if sid in result or not re.fullmatch(r"[a-z]+-\d+(?:-\d+)?", sid):
                    raise ValueError("Invalid or duplicate ID")
                result[sid] = Passage(
                    section_id=sid,
                    title=title,
                    version=version,
                    effective=effective,
                    heading=heading,
                    text=text.strip(),
                )
    if not result:
        raise ValueError("No policies")
    return result


@lru_cache(maxsize=1)
def encoder():
    from fastembed import TextEmbedding

    return TextEmbedding(
        EMBEDDING, cache_dir=str(Settings().model_dir), threads=2, local_files_only=True
    )


def search(question: str, k: int = 3) -> list[Passage]:
    from pgvector.psycopg import register_vector

    from app.database import connect

    vector = next(encoder().query_embed(question))
    approved = read_policies(Path("data/policies"))
    with connect("policy") as conn:
        register_vector(conn)
        rows = conn.execute(
            """SELECT section_id,content_hash,1-(embedding <=> %s) AS score
                             FROM kb.sections ORDER BY embedding <=> %s,section_id LIMIT %s""",
            (vector, vector, k),
        ).fetchall()
    return [
        approved[key].model_copy(update={"score": score})
        for key, digest, score in rows
        if key in approved and approved[key].digest == digest
    ]
