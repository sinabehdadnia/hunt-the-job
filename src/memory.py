"""Adaptive Personalization & Local RAG Memory (SQLite + hybrid BM25 / optional local embeddings).

100% local-first and transparent:
  - Stores three explicit memory kinds in SQLite (`memory_items`):
      * `fact`         — user-confirmed facts & promoted hints (verified evidence for cover letters)
      * `style_sample` — uploaded or approved cover letter excerpts (tone/framing ONLY, never facts)
      * `preference`   — user-confirmed role/workflow preferences
  - Records Approve / Dismiss triage signals (`triage_feedback`) so the system learns which stacks,
    roles, companies, and work styles the user actually likes vs. passes on.
  - Hybrid retrieval: pure-Python BM25 lexical scoring always works with zero dependencies; when
    `llm.embeddings.enabled` is configured, combines local OpenAI-compatible `/v1/embeddings` cosine
    similarity with BM25 via reciprocal rank fusion (gracefully falling back to BM25 on error).
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import urllib.request
from collections import Counter
from datetime import UTC, datetime

from src import db
from src.config import load_preferences
from src.techterms import find_terms

VALID_KINDS = ("fact", "style_sample", "preference")
MEMORY_FACTS_TITLE = "Confirmed candidate memory (verified facts stated by the candidate)"

_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "have", "your", "will", "are", "you",
    "our", "not", "but", "all", "can", "was", "has", "been", "into", "more", "about", "also",
    "der", "die", "das", "und", "mit", "für", "von", "auf", "ist", "ein", "eine", "wir", "sie",
    "sich", "als", "bei", "oder", "dem", "den", "des", "im", "zu", "in", "an", "am", "aus",
}


def _tokenize(text: str) -> list[str]:
    return [
        w for w in re.findall(r"[a-z0-9äöüß+#.-]{2,}", (text or "").lower())
        if w not in _STOP and len(w) >= 2
    ]


def _row_to_dict(row) -> dict:
    tags = []
    if row["tags"]:
        try:
            tags = json.loads(row["tags"])
        except Exception:
            tags = []
    return {
        "id": row["id"],
        "kind": row["kind"],
        "topic": row["topic"],
        "content": row["content"],
        "tags": tags,
        "pinned": bool(row["pinned"]),
        "source": row["source"] or "manual",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _maybe_embed(text: str) -> list[float] | None:
    """Call configured local OpenAI-compatible /v1/embeddings endpoint if enabled; None on fallback."""
    try:
        emb_cfg = (load_preferences().get("llm") or {}).get("embeddings") or {}
        if not emb_cfg.get("enabled") or not emb_cfg.get("base_url") or not emb_cfg.get("model"):
            return None
        url = emb_cfg["base_url"].rstrip("/") + "/embeddings"
        headers = {"Content-Type": "application/json"}
        if emb_cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {emb_cfg['api_key']}"
        body = json.dumps({"model": emb_cfg["model"], "input": text[:4000]}).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.load(resp)
        vec = ((data.get("data") or [{}])[0]).get("embedding")
        if isinstance(vec, list) and vec and all(isinstance(x, (int, float)) for x in vec):
            return [float(x) for x in vec]
    except Exception:
        return None
    return None


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def add_memory(
    kind: str,
    topic: str,
    content: str,
    *,
    tags: list[str] | None = None,
    pinned: bool = False,
    source: str = "manual",
) -> dict:
    if kind not in VALID_KINDS:
        raise ValueError(f"Invalid memory kind '{kind}'. Choose from: {', '.join(VALID_KINDS)}")
    topic = (topic or "").strip()[:160]
    content = (content or "").strip()[:3000]
    if not topic or not content:
        raise ValueError("Both 'topic' and 'content' are required.")
    clean_tags = [str(t).strip()[:60] for t in (tags or []) if str(t).strip()][:20]
    if not clean_tags:
        clean_tags = sorted(find_terms(f"{topic} {content}"))[:10]
    vec = _maybe_embed(f"{topic}\n{content}")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO memory_items (kind, topic, content, tags, pinned, source, embedding_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                kind, topic, content, json.dumps(clean_tags, ensure_ascii=False),
                int(bool(pinned)), source[:60], json.dumps(vec) if vec else None, now, now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM memory_items WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_dict(row)


def list_memory(kind: str | None = None) -> list[dict]:
    if kind is not None and kind not in VALID_KINDS:
        raise ValueError(f"Invalid memory kind '{kind}'")
    with db.get_conn() as conn:
        if kind:
            rows = conn.execute(
                "SELECT * FROM memory_items WHERE kind = ? ORDER BY pinned DESC, updated_at DESC, id DESC",
                (kind,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM memory_items ORDER BY pinned DESC, updated_at DESC, id DESC"
            ).fetchall()
    return [_row_to_dict(r) for r in rows]


def update_memory(
    item_id: int,
    *,
    topic: str | None = None,
    content: str | None = None,
    tags: list[str] | None = None,
    pinned: bool | None = None,
) -> dict:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM memory_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise LookupError("unknown memory item")
        new_topic = row["topic"] if topic is None else topic.strip()[:160]
        new_content = row["content"] if content is None else content.strip()[:3000]
        if not new_topic or not new_content:
            raise ValueError("'topic' and 'content' cannot be empty.")
        new_tags = row["tags"] if tags is None else json.dumps(
            [str(t).strip()[:60] for t in tags if str(t).strip()][:20], ensure_ascii=False
        )
        new_pinned = row["pinned"] if pinned is None else int(bool(pinned))
        vec_json = row["embedding_json"]
        if topic is not None or content is not None:
            vec = _maybe_embed(f"{new_topic}\n{new_content}")
            if vec is not None:
                vec_json = json.dumps(vec)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        conn.execute(
            """UPDATE memory_items
               SET topic = ?, content = ?, tags = ?, pinned = ?, embedding_json = ?, updated_at = ?
               WHERE id = ?""",
            (new_topic, new_content, new_tags, new_pinned, vec_json, now, item_id),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM memory_items WHERE id = ?", (item_id,)).fetchone()
    return _row_to_dict(updated)


def delete_memory(item_id: int) -> bool:
    with db.get_conn() as conn:
        cur = conn.execute("DELETE FROM memory_items WHERE id = ?", (item_id,))
        conn.commit()
        return cur.rowcount > 0


def _bm25_scores(query_tokens: list[str], docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> list[float]:
    if not docs or not query_tokens:
        return [0.0] * len(docs)
    n = len(docs)
    avgdl = sum(len(d) for d in docs) / max(1, n)
    df: Counter[str] = Counter()
    for d in docs:
        for t in set(d):
            df[t] += 1
    q_set = set(query_tokens)
    scores: list[float] = []
    for d in docs:
        tf = Counter(d)
        dl = len(d)
        s = 0.0
        for t in q_set:
            if t not in tf:
                continue
            idf = math.log(1.0 + (n - df[t] + 0.5) / (df[t] + 0.5))
            num = tf[t] * (k1 + 1.0)
            den = tf[t] + k1 * (1.0 - b + b * dl / max(1.0, avgdl))
            s += idf * (num / den)
        scores.append(s)
    return scores


def retrieve(query_text: str, *, kind: str | None = None, top_k: int = 5) -> list[dict]:
    """Hybrid BM25 (+ optional cosine similarity) retrieval over memory items.

    Pinned items receive a relevance boost so essential candidate facts are never missed.
    """
    with db.get_conn() as conn:
        if kind:
            rows = conn.execute("SELECT * FROM memory_items WHERE kind = ?", (kind,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM memory_items").fetchall()
    if not rows:
        return []

    q_tokens = _tokenize(query_text)
    docs = [_tokenize(f"{r['topic']} {r['content']} {r['tags'] or ''}") for r in rows]
    bm25 = _bm25_scores(q_tokens, docs)

    q_vec = _maybe_embed(query_text)
    vec_scores = [0.0] * len(rows)
    if q_vec:
        for i, r in enumerate(rows):
            if r["embedding_json"]:
                with contextlib.suppress(Exception):
                    vec_scores[i] = max(0.0, _cosine(q_vec, json.loads(r["embedding_json"])))

    # Reciprocal rank fusion when embeddings exist; otherwise BM25 + pin boost
    bm25_ranks = {idx: rank for rank, idx in enumerate(sorted(range(len(rows)), key=lambda i: -bm25[i]), 1)}
    vec_ranks = {idx: rank for rank, idx in enumerate(sorted(range(len(rows)), key=lambda i: -vec_scores[i]), 1)}

    scored = []
    for i, r in enumerate(rows):
        base = bm25[i]
        if q_vec and any(vec_scores):
            base = (1.0 / (40 + bm25_ranks[i])) + (1.0 / (40 + vec_ranks[i]))
        if r["pinned"]:
            base += 1.0
        if base > 0 or r["pinned"]:
            item = _row_to_dict(r)
            item["score"] = round(base, 4)
            scored.append(item)

    scored.sort(key=lambda x: (-int(x["pinned"]), -x["score"], -x["id"]))
    return scored[:top_k]


def memory_facts_section(query_text: str, top_k: int = 5) -> str:
    """Markdown block of relevant confirmed facts to append to cover-letter CV context."""
    items = retrieve(query_text, kind="fact", top_k=top_k)
    if not items:
        return ""
    lines = [f"\n\n---\n\n## {MEMORY_FACTS_TITLE}"]
    for it in items:
        lines.append(f"- **{it['topic']}**: {it['content']}")
    return "\n".join(lines) + "\n"


def style_samples_block(query_text: str, top_k: int = 2) -> str:
    """Prompt block of relevant past cover-letter excerpts for tone/framing inspiration ONLY."""
    items = retrieve(query_text, kind="style_sample", top_k=top_k)
    if not items:
        return ""
    lines = [
        "## WRITING STYLE SAMPLES (STYLE & TONE INSPIRATION ONLY — NEVER copy facts, tools, metrics, or employers from here)"
    ]
    for it in items:
        lines.append(f"### Sample: {it['topic']}\n{it['content'][:900]}")
    return "\n\n".join(lines)


def _extract_job_keywords(title: str, raw_text: str) -> list[str]:
    terms = sorted(find_terms(f"{title}\n{raw_text}"))
    title_words = [w for w in _tokenize(title) if len(w) >= 3][:6]
    return list(dict.fromkeys([*terms[:12], *title_words]))[:15]


def record_triage_feedback(job_id: int, action: str, reason: str | None = None) -> dict | None:
    """Record an Approve or Dismiss action so the system learns user preferences."""
    if action not in ("approve", "dismiss"):
        raise ValueError("action must be 'approve' or 'dismiss'")
    job = db.get_job(job_id)
    if not job:
        return None
    raw = job["raw_text"] or ""
    loc = job["location"] or ""
    is_remote = int("remote" in loc.lower() or "work style: remote" in raw.lower())
    keywords = _extract_job_keywords(job["title"], raw)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO triage_feedback
               (job_id, action, title, company, location, remote, fit_score, keywords_json, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                job_id, action, job["title"], job["company"], loc, is_remote,
                job["fit_score"], json.dumps(keywords, ensure_ascii=False),
                (reason or "").strip()[:300] or None, now,
            ),
        )
        conn.commit()
    return {"job_id": job_id, "action": action, "keywords": keywords}


def learned_insights() -> dict:
    """Summarize learned Approve vs. Dismiss patterns transparently for the Memory & Insights view."""
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM triage_feedback ORDER BY id DESC LIMIT 500").fetchall()

    approved_kw: Counter[str] = Counter()
    dismissed_kw: Counter[str] = Counter()
    approved_cos: Counter[str] = Counter()
    dismissed_cos: Counter[str] = Counter()
    approves = dismisses = 0
    remote_approves = remote_dismisses = 0

    for r in rows:
        try:
            kws = json.loads(r["keywords_json"] or "[]")
        except Exception:
            kws = []
        if r["action"] == "approve":
            approves += 1
            remote_approves += int(bool(r["remote"]))
            approved_cos[r["company"]] += 1
            for k in kws:
                approved_kw[k] += 1
        else:
            dismisses += 1
            remote_dismisses += int(bool(r["remote"]))
            dismissed_cos[r["company"]] += 1
            for k in kws:
                dismissed_kw[k] += 1

    # Net affinity per keyword
    all_kws = set(approved_kw) | set(dismissed_kw)
    net = {k: approved_kw[k] - dismissed_kw[k] for k in all_kws}
    liked_signals = [{"keyword": k, "approves": approved_kw[k], "dismisses": dismissed_kw[k], "net": net[k]}
                     for k in sorted(all_kws, key=lambda x: (-net[x], -approved_kw[x])) if net[k] > 0][:10]
    avoided_signals = [{"keyword": k, "approves": approved_kw[k], "dismisses": dismissed_kw[k], "net": net[k]}
                       for k in sorted(all_kws, key=lambda x: (net[x], -dismissed_kw[x])) if net[k] < 0][:10]

    return {
        "total_decisions": approves + dismisses,
        "approves": approves,
        "dismisses": dismisses,
        "remote_approve_rate": round(remote_approves / approves, 2) if approves else None,
        "liked_signals": liked_signals,
        "avoided_signals": avoided_signals,
        "liked_companies": [c for c, _ in approved_cos.most_common(5)],
        "dismissed_companies": [c for c, _ in dismissed_cos.most_common(5)],
    }


def score_affinity(job_row) -> dict:
    """Personalized relevance signal for an Inbox card based on past Approve/Dismiss decisions."""
    insights = learned_insights()
    if insights["total_decisions"] < 2:
        return {"delta": 0, "reasons": []}
    kws = set(_extract_job_keywords(job_row["title"], job_row["raw_text"] or ""))
    liked_map = {s["keyword"]: s["net"] for s in insights["liked_signals"]}
    avoided_map = {s["keyword"]: abs(s["net"]) for s in insights["avoided_signals"]}
    pos = [k for k in kws if k in liked_map]
    neg = [k for k in kws if k in avoided_map]
    delta = min(10, sum(liked_map[k] for k in pos)) - min(10, sum(avoided_map[k] for k in neg))
    reasons = []
    if pos:
        reasons.append(f"Matches liked signals: {', '.join(sorted(pos)[:3])}")
    if neg:
        reasons.append(f"Matches previously passed signals: {', '.join(sorted(neg)[:3])}")
    return {"delta": delta, "reasons": reasons}
