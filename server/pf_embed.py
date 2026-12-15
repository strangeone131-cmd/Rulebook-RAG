"""Pathfinder PDF - meaning search (embeddings) and reranking for the rule chunks. No LLM.

VERSION = "0.1.1"

Changelog
0.1.1 (2026-12-15) ONNX Runtime telemetry switched off (ORT_DISABLE_TELEMETRY, set before the library loads).
0.1.0 (2026-12-14) first version: one vector per rule chunk (title + text) stored in the database;
      meaning search by cosine similarity; reranking of candidates with a cross-encoder, each chunk
      scored by its best passage (a long rule is read in overlapping pieces, not just its start).
      Each vector keeps a fingerprint of the text it was made from and is made again when the text
      changes (chunk ids can be reused when a book is indexed again).

Two small local models, run with fastembed (onnxruntime) on the CPU; downloaded once into the data
folder (models\\), never into code\\:
    embedding  BAAI/bge-small-en-v1.5 (fastembed source Qdrant/bge-small-en-v1.5-onnx-Q, 384 numbers)
    reranker   Xenova/ms-marco-MiniLM-L-6-v2, quantized file onnx/model_quantized.onnx
Usage (from the Pathfinder folder; pf_chunk.py runs it automatically before pf_links.py):
    env\\Scripts\\python.exe code\\pf_embed.py          vectors for chunks that have none yet
    env\\Scripts\\python.exe code\\pf_embed.py --all    all vectors again
"""
import argparse
import hashlib
import os
import sys
import time

import numpy as np

import pf_common as pc

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")      # ONNX Runtime: no usage telemetry
VERSION = "0.1.1"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "local/ms-marco-MiniLM-L-6-v2-quantized"
RERANK_SOURCE = "Xenova/ms-marco-MiniLM-L-6-v2"
RERANK_FILE = "onnx/model_quantized.onnx"
EMBED_CHARS = 2000    # the model reads about 512 tokens; the start of a chunk carries its rule
PASSAGE = 1000        # the reranker reads each candidate in pieces of this many characters ...
PASSAGE_STEP = 700    # ... starting every this many characters (pieces overlap)

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id  INTEGER PRIMARY KEY,
    model     TEXT NOT NULL,
    digest    TEXT NOT NULL,         -- fingerprint of the text the vector was made from
    vector    BLOB NOT NULL          -- float32, normalised to length 1
);
"""
_models: dict = {}


def cache_dir() -> str:
    return str(pc.data_dir() / "models")


def embedder():
    if "e" not in _models:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from fastembed import TextEmbedding
        _models["e"] = TextEmbedding(EMBED_MODEL, cache_dir=cache_dir())
    return _models["e"]


def reranker():
    if "r" not in _models:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        from fastembed.common.model_description import ModelSource
        if RERANK_MODEL not in {m["model"] for m in TextCrossEncoder.list_supported_models()}:
            TextCrossEncoder.add_custom_model(model=RERANK_MODEL, sources=ModelSource(hf=RERANK_SOURCE),
                                              model_file=RERANK_FILE, size_in_gb=0.023)
        _models["r"] = TextCrossEncoder(RERANK_MODEL, cache_dir=cache_dir())
    return _models["r"]


def doc_text(title: str, text: str, chars: int) -> str:
    return f"{title}\n{text}"[:chars]


def digest(title: str, text: str) -> str:
    return hashlib.sha1(doc_text(title, text, EMBED_CHARS).encode("utf-8")).hexdigest()


def build(con, redo: bool = False) -> str:
    """Vectors for chunks without a current one (all with redo); vectors of deleted chunks go."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(chunk_vectors)")}
    if cols and "digest" not in cols:
        con.execute("DROP TABLE chunk_vectors")     # made by 0.1.0 before fingerprints: start again
    con.executescript(SCHEMA)
    start = time.time()
    with con:
        con.execute("DELETE FROM chunk_vectors WHERE chunk_id NOT IN (SELECT id FROM chunks)")
        if redo:
            con.execute("DELETE FROM chunk_vectors")
        have = {cid: (m, d) for cid, m, d in con.execute("SELECT chunk_id, model, digest FROM chunk_vectors")}
        rows = [(cid, t, x) for cid, t, x in con.execute("SELECT id, title, text FROM chunks")
                if have.get(cid) != (EMBED_MODEL, digest(t, x))]
        if rows:
            vecs = embedder().embed([doc_text(t, x, EMBED_CHARS) for _, t, x in rows], batch_size=64)
            for (cid, t, x), v in zip(rows, vecs):
                v = np.asarray(v, dtype=np.float32)
                con.execute("INSERT OR REPLACE INTO chunk_vectors VALUES (?,?,?,?)",
                            (cid, EMBED_MODEL, digest(t, x), (v / np.linalg.norm(v)).tobytes()))
    total = con.execute("SELECT count(*) FROM chunk_vectors").fetchone()[0]
    return f"pf_embed {VERSION} | {len(rows)} new vectors in {time.time() - start:.0f} s | {total} in all"


_matrix: dict = {}


def meaning_search(con, question: str, limit: int, ids_allowed: set | None = None) -> list[int]:
    """Chunk ids closest in meaning to the question, best first."""
    con.executescript(SCHEMA)
    if "m" not in _matrix:
        rows = con.execute("SELECT chunk_id, vector FROM chunk_vectors WHERE model=?", (EMBED_MODEL,)).fetchall()
        if not rows:
            return []
        _matrix["ids"] = np.array([r[0] for r in rows])
        _matrix["m"] = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
    q = np.asarray(next(iter(embedder().query_embed([question]))), dtype=np.float32)
    scores = _matrix["m"] @ (q / np.linalg.norm(q))
    order = np.argsort(-scores)
    ids = [int(_matrix["ids"][i]) for i in order[: limit * 20]]
    if ids_allowed is not None:
        ids = [i for i in ids if i in ids_allowed]
    return ids[:limit]


def passages(title: str, text: str) -> list[str]:
    """Overlapping pieces of a chunk, each starting with its title."""
    out = []
    for i in range(0, max(len(text), 1), PASSAGE_STEP):
        out.append(f"{title}\n{text[i:i + PASSAGE]}")
        if i + PASSAGE >= len(text):
            break
    return out


def rerank(question: str, candidates: list[tuple[int, str, str]]) -> list[int]:
    """Candidate chunk ids (id, title, text) re-ordered by the cross-encoder, best first.
    Each candidate scores as its best passage, so a rule deep inside a long section still counts."""
    if not candidates:
        return []
    pairs = [(cid, p) for cid, t, x in candidates for p in passages(t, x)]
    scores = list(reranker().rerank(question, [p for _, p in pairs]))
    best: dict[int, float] = {}
    for (cid, _), sc in zip(pairs, scores):
        best[cid] = max(best.get(cid, float("-inf")), sc)
    return sorted((c for c, _, _ in candidates), key=lambda c: -best[c])


def main() -> None:
    ap = argparse.ArgumentParser(description="Vectors for meaning search (no LLM).")
    ap.add_argument("--all", action="store_true", help="make all vectors again")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    print(build(pc.connect(), args.all))


if __name__ == "__main__":
    main()
