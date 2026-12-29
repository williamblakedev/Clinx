"""Optional search by meaning: SapBERT, a medical name model, run on the CPU and searched with pgvector.

Without CODE_SEARCH_MODEL, the pgvector extension or vectors for the release, `vector_search` returns nothing and
keyword search is used alone.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from ..config import get_settings

logger = logging.getLogger("clinx.coding")
SIZE = 768
BATCH = 64


class Encoder:
    """Files are written by scripts/coding_models.py: model.onnx and tokenizer.json."""

    def __init__(self, folder: Path) -> None:
        import onnxruntime
        from tokenizers import Tokenizer

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = onnxruntime.InferenceSession(str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(64)
        self.tokenizer.enable_padding()

    def encode(self, names: list[str]):
        import numpy as np

        tokens = self.tokenizer.encode_batch(names)
        return self.session.run(None, {
            "input_ids": np.array([t.ids for t in tokens], "int64"),
            "attention_mask": np.array([t.attention_mask for t in tokens], "int64"),
        })[0]


@lru_cache
def encoder() -> Encoder | None:
    folder = get_settings().code_search_model
    if not folder:
        return None
    try:
        return Encoder(Path(folder))
    except Exception:  # missing or damaged files must not stop documents from being processed
        logger.exception("CODE_SEARCH_MODEL could not be loaded; using keyword search only")
        return None


def as_text(vector) -> str:
    return "[" + ",".join(f"{x:.5f}" for x in vector) + "]"


def create_table(conn: Connection) -> bool:
    """False when this Postgres has no pgvector, or the database user may not turn it on."""
    if not conn.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first():
        return False
    try:
        with conn.begin_nested():
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except ProgrammingError as exc:
        logger.warning("pgvector could not be turned on, so codes are found by keyword only: %s", exc.orig)
        return False
    conn.execute(text(
        "CREATE TABLE IF NOT EXISTS code_vectors (entry_id INTEGER PRIMARY KEY REFERENCES code_entries(id) ON DELETE CASCADE, "
        f"code_set_id VARCHAR(36) NOT NULL, vector vector({SIZE}) NOT NULL)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_code_vectors_set ON code_vectors (code_set_id)"))
    return True


def fill(db: Session, code_set_id: str, model: Encoder) -> int:
    """Add vectors for every code in a release that has none. Safe to stop and run again."""
    if not create_table(db.connection()):
        raise ValueError("pgvector is missing, or this database user may not turn it on")
    db.commit()
    todo = db.execute(text(
        "SELECT e.id, e.name FROM code_entries e LEFT JOIN code_vectors v ON v.entry_id = e.id "
        "WHERE e.code_set_id = :s AND v.entry_id IS NULL ORDER BY length(e.name)"), {"s": code_set_id}).all()
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        db.execute(text("INSERT INTO code_vectors VALUES (:i, :s, CAST(:v AS vector)) ON CONFLICT DO NOTHING"),
                   [{"i": e.id, "s": code_set_id, "v": as_text(v)}
                    for e, v in zip(batch, model.encode([e.name for e in batch]), strict=True)])
        if start % (BATCH * 50) == 0:
            db.commit()
    db.commit()
    return len(todo)


def vector_search(db: Session, code_set_id: str, name: str, specimen: str | None = None, limit: int = 200) -> list[tuple[int, float]]:
    """(entry id, similarity), best first."""
    model = encoder()
    if model is None or not db.scalar(text("SELECT to_regclass('code_vectors') IS NOT NULL")):
        return []
    # Half-filled vectors would crowd out good keyword results, so they wait until every code has one.
    if not db.scalar(text("SELECT (SELECT count(*) FROM code_vectors WHERE code_set_id = :s) >= entry_count "
                          "FROM code_sets WHERE id = :s"), {"s": code_set_id}):
        return []
    query = as_text(model.encode([name[:200] + (f" in {specimen}" if specimen else "")])[0])
    rows = db.execute(text(
        "SELECT entry_id, 1 - (vector <=> CAST(:q AS vector)) AS score FROM code_vectors WHERE code_set_id = :s "
        "ORDER BY vector <=> CAST(:q AS vector) LIMIT :k"), {"q": query, "s": code_set_id, "k": limit}).all()
    return [(r.entry_id, float(r.score)) for r in rows]
