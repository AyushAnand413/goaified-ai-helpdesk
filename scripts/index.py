from pathlib import Path

from app.retrieval import encoder, read_policies


def index_policies(root: Path) -> int:
    from pgvector.psycopg import register_vector

    from app.database import connect

    sections = read_policies(root)
    vectors = encoder().embed([p.heading + "\n" + p.text for p in sections.values()])
    with connect("owner") as conn:
        register_vector(conn)
        for p, v in zip(sections.values(), vectors, strict=True):
            conn.execute(
                """INSERT INTO kb.sections
                (section_id,title,version,effective,heading,text,content_hash,embedding)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (section_id) DO UPDATE SET title=excluded.title,version=excluded.version,
                    effective=excluded.effective,heading=excluded.heading,text=excluded.text,
                    content_hash=excluded.content_hash,embedding=excluded.embedding""",
                (
                    p.section_id,
                    p.title,
                    p.version,
                    p.effective,
                    p.heading,
                    p.text,
                    p.digest,
                    v,
                ),
            )
        conn.execute(
            "DELETE FROM kb.sections WHERE NOT (section_id=ANY(%s))", (list(sections),)
        )
    return len(sections)


if __name__ == "__main__":
    print(index_policies(Path("data/policies")), "sections")
