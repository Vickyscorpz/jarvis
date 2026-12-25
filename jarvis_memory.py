import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import ollama

DB = Path(__file__).parent / "jarvis.db"
EMBED_MODEL = "nomic-embed-text"
MIN_SCORE = 0.5   # minimum similarity for a memory to count as a match
TOP_K = 5         # maximum number of memories returned


def _connect():
    con = sqlite3.connect(DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS memories ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "created TEXT NOT NULL, "
        "text TEXT NOT NULL)"
    )
    columns = [row[1] for row in con.execute("PRAGMA table_info(memories)")]
    if "embedding" not in columns:
        con.execute("ALTER TABLE memories ADD COLUMN embedding TEXT")
    con.commit()
    return con


def _embed(text: str, kind: str):
    """kind is 'search_document' or 'search_query'."""
    response = ollama.embed(model=EMBED_MODEL, input=f"{kind}: {text}",
                            keep_alive="30m")
    return response.embeddings[0]


def _cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _backfill(con) -> None:
    rows = con.execute("SELECT id, text FROM memories WHERE embedding IS NULL").fetchall()
    for row_id, text in rows:
        try:
            vec = json.dumps(_embed(text, "search_document"))
        except Exception:
            return
        con.execute("UPDATE memories SET embedding = ? WHERE id = ?", (vec, row_id))


def remember(text: str) -> str:
    """Store a fact in long-term memory. Write it as a fact about Vicky,
    for example "Vicky's favourite game is football".

    Args:
        text: the fact to remember, as one short clear sentence
    """
    text = text.strip()
    if not text or len(text) > 500:
        return "Error: memory must be 1-500 characters."
    try:
        vec = json.dumps(_embed(text, "search_document"))
    except Exception:
        vec = None
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with closing(_connect()) as con, con:
        con.execute(
            "INSERT INTO memories (created, text, embedding) VALUES (?, ?, ?)",
            (stamp, text, vec),
        )
    if vec is None:
        return "Remembered, but meaning-based search is unavailable right now."
    return "Remembered."


def recall(query: str):
    """Return (text, best_score). Used by the auto-recall step in jarvis.py."""
    query = query.strip()
    if not query or len(query) > 300:
        return "", 0.0
    try:
        query_vec = _embed(query, "search_query")
    except Exception:
        return "", 0.0
    with closing(_connect()) as con, con:
        _backfill(con)
        rows = con.execute(
            "SELECT created, text, embedding FROM memories WHERE embedding IS NOT NULL"
        ).fetchall()
    scored = []
    for created, text, embedding in rows:
        score = _cosine(query_vec, json.loads(embedding))
        if score >= MIN_SCORE:
            scored.append((score, created, text))
    scored.sort(reverse=True)
    if not scored:
        return "", 0.0
    best = scored[0][0]
    return "\n".join(f"- {t}" for _s, _c, t in scored[:TOP_K]), best


def search_memory(query: str) -> str:
    """Search long-term memory by meaning. Use this to look up anything Vicky told you.

    Args:
        query: what to look for, for example 'programming languages'
    """
    text, best = recall(query)
    if not text:
        return "Nothing found in memory."
    return f"(best match {best:.2f})\n{text}"


def recent_memories() -> str:
    """List the 10 most recent items in long-term memory."""
    with closing(_connect()) as con:
        rows = con.execute(
            "SELECT created, text FROM memories ORDER BY id DESC LIMIT 10"
        ).fetchall()
    if not rows:
        return "Memory is empty."
    return "\n".join(f"[{c}] {t}" for c, t in rows)