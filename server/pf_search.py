"""Pathfinder PDF - command-line search of the index. No LLM.

VERSION = "0.7.1"

Changelog
0.7.1 (2026-12-15) a heading with no text of its own is never a result (it took a top-5 place with nothing to
      read; its rules are in the pieces under it). The answer step gets at most MAX_SAME (2) entries of the same rule from other books per
      rule found (a shared heading once brought 13 other classes' "Class Features": 22,000 tokens).
0.7.0 (2026-12-15) the reranker no longer has the final say: its order is blended with the keyword + meaning
      order (RERANK_WEIGHT 1.0). Chosen from a comparison of four versions on all 46 test questions (with 13 books
      loaded): 43 -> 44 (Q08, Q13 won, Q09 lost); the right page first more often. 0.5 and a 40-rule shortlist
      were worse or no better.
0.6.0 (2026-12-14) meaning search + reranking (default): the keyword results and the meaning results
      (pf_embed.py) are merged (reciprocal rank fusion), the best RERANK_POOL are reranked by the
      cross-encoder, and only the best few are kept. --keyword: keyword search alone.
0.5.0 (2026-12-14) index version 2: searches rule chunks (title weighs 5x, titles holding a word pair
      first), filters --book / --type, shows chapter > section > parent, same rule in other books
      (precedence order), and --context: what the answer step would get (the rule, its parents, the
      cross-references and term definitions it links to) within a token budget. --pages: old page search.
      The scoring moved to pf_score.py (--test still works and calls it).
0.4.0 (2026-12-14) --test counts table results too.
0.3.0 (2026-12-14) word pairs in the query; pages with a matching rule heading first.
0.2.0 (2026-12-14) --test: scores the search on the test questions.
0.1.0 (2026-12-14) first version: ranked word search over pages and tables.

Usage (from the Pathfinder folder):
    env\\Scripts\\python.exe code\\pf_search.py "how does grapple work" [--limit 5] [--book CRB] [--type spell]
    env\\Scripts\\python.exe code\\pf_search.py "deeper darkness and torches" --context
    env\\Scripts\\python.exe code\\pf_search.py "how does grapple work" --pages     (or --keyword)
"""
import argparse
import sys

import pf_common as pc

VERSION = "0.7.1"
RERANK_POOL = 20     # merged candidates the reranker reads
RERANK_WEIGHT = 1.0  # the reranker's order is blended with the keyword + meaning order (reciprocal rank fusion,
                     # reranker counted RERANK_WEIGHT times), so it cannot push down a rule both searches agree on
                     # (more books = more look-alike rules to prefer). None: the reranker's order alone (before 0.7.0)
RRF_K = 60           # reciprocal rank fusion constant
POOL = 30            # candidates ranked by bm25 before titles with a word pair move up
TITLE_WEIGHT = 5.0   # a word in a chunk's title counts 5x a word in its text
BUDGET = 20000       # tokens of source text for the answer step (later_answer_notes.md, section 3)
MAX_DEPTH = 2        # how far cross-references are followed
MAX_LINKED = 12      # linked chunks and terms added at most
PARENT_CHARS = 1500  # a parent contributes its introduction, cut to this length
TERM_CHARS = 400     # a term contributes a short definition
MAX_SAME = 2         # same rule in other books: at most this many per rule found


# ---------- pages (old search, for comparison) ----------

def search_pages(con, question: str, limit: int) -> list:
    """Best pages first: (book id, book title, printed page, snippet); pages with a rule heading
    for one of the question's word pairs first."""
    q = pc.fts_query(question)
    if not q:
        return []
    _, pairs = pc.query_terms(question)
    rows = con.execute(
        "SELECT p.book, b.title, p.printed_page, snippet(pages_fts, 0, '[', ']', ' ... ', 16), p.text "
        "FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid JOIN books b ON b.book = p.book "
        "WHERE pages_fts MATCH ? ORDER BY bm25(pages_fts) LIMIT ?", (q, max(limit, 20))).fetchall()
    first = lambda r: 0 if any(pc.is_heading(l, t) for l in r[4].splitlines() for t in pairs) else 1
    return [r[:4] for r in sorted(rows, key=first)[:limit]]


def search_tables(con, question: str, limit: int) -> list:
    """Best tables first: (book id, book title, printed page, table title)."""
    q = pc.fts_query(question)
    if not q:
        return []
    return con.execute(
        "SELECT t.book, b.title, t.printed_page, coalesce(t.title, '(no title)') "
        "FROM tables_fts JOIN tables t ON t.id = tables_fts.rowid JOIN books b ON b.book = t.book "
        "WHERE tables_fts MATCH ? ORDER BY bm25(tables_fts) LIMIT ?", (q, limit)).fetchall()


# ---------- chunks (index version 2) ----------

CHUNK_COLS = "c.id, c.book, c.title, c.type, c.start_page, c.end_page, c.chapter, c.section, c.parent_id"


def search_chunks(con, question: str, limit: int, book: str | None = None, ctype: str | None = None) -> list:
    """Best rule chunks first: rows of CHUNK_COLS. Filters by book and type come before ranking."""
    q = pc.fts_query(question)
    if not q:
        return []
    _, pairs = pc.query_terms(question)
    where, args = "chunks_fts MATCH ? AND c.text != ''", [q]
    if book:
        where += " AND c.book = ?"
        args.append(book)
    if ctype:
        where += " AND c.type = ?"
        args.append(ctype)
    rows = con.execute(f"SELECT {CHUNK_COLS} FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
                       f"WHERE {where} ORDER BY bm25(chunks_fts, {TITLE_WEIGHT}, 1.0) LIMIT ?",
                       (*args, max(limit, POOL))).fetchall()
    first = lambda r: 0 if any(p in r[2].lower() for p in pairs) else 1
    return sorted(rows, key=first)[:limit]


def rrf(lists: list[list[int]], k: int = RRF_K) -> list[int]:
    """Merge ranked lists: each id scores the sum of 1 / (k + rank) over the lists it is in."""
    score: dict[int, float] = {}
    for ids in lists:
        for rank, cid in enumerate(ids, 1):
            score[cid] = score.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(score, key=lambda c: -score[c])


def search_best(con, question: str, limit: int, book: str | None = None, ctype: str | None = None) -> list:
    """Keyword + meaning search, merged, reranked; the best `limit` rows of CHUNK_COLS."""
    import pf_embed
    keyword = [r[0] for r in search_chunks(con, question, POOL, book, ctype)]
    allowed = None
    if book or ctype:
        allowed = {r[0] for r in con.execute(
            "SELECT id FROM chunks WHERE (? IS NULL OR book = ?) AND (? IS NULL OR type = ?)",
            (book, book, ctype, ctype))}
    meaning = pf_embed.meaning_search(con, question, POOL, allowed)
    merged = [c for c in rrf([keyword, meaning])
              if con.execute("SELECT text != '' FROM chunks WHERE id=?", (c,)).fetchone()[0]][:RERANK_POOL]
    cands = [(c, *con.execute("SELECT title, text FROM chunks WHERE id=?", (c,)).fetchone()) for c in merged]
    order = pf_embed.rerank(question, cands)
    if RERANK_WEIGHT is not None:
        order = blend(order, merged, RERANK_WEIGHT)
    return [chunk(con, c)[:9] for c in order[:limit]]


def blend(reranked: list[int], merged: list[int], weight: float, k: int = RRF_K) -> list[int]:
    """The reranker's order and the keyword + meaning order, fused; the reranker counts `weight` times."""
    score = {c: weight / (k + r) for r, c in enumerate(reranked, 1)}
    for r, c in enumerate(merged, 1):
        score[c] = score.get(c, 0.0) + 1.0 / (k + r)
    return sorted(score, key=lambda c: -score[c])


def chunk(con, cid: int):
    return con.execute(f"SELECT {CHUNK_COLS}, c.text FROM chunks c WHERE c.id = ?", (cid,)).fetchone()


def path_of(con, row) -> str:
    """chapter > section > parent, for showing where a chunk sits."""
    parent = chunk(con, row[8])[2] if row[8] else None
    parts = [row[6], row[7] if row[7] != row[2] else None, parent if parent not in (row[7], row[2]) else None]
    return " > ".join(p for p in parts if p)


def same_rule(con, cid: int) -> list:
    """Entries of the same rule in other books: (chunk row, relation). chunk_a is always the
    higher-precedence entry (pf_links.py stores them that way)."""
    rows = con.execute("SELECT chunk_a, chunk_b, relation FROM rule_links WHERE chunk_a = ? OR chunk_b = ?",
                       (cid, cid)).fetchall()
    return [(chunk(con, b), f"ranks below this one ({rel})") if a == cid
            else (chunk(con, a), f"RANKS ABOVE this one ({rel})") for a, b, rel in rows]


def gather(con, hits: list, budget: int = BUDGET) -> list:
    """What the answer step gets: (role, book, first page, last page, title, text), within the budget.
    Order: the hits; then for each hit its cross-references (up to MAX_DEPTH), its parents'
    introductions, the short definitions of the terms it uses, and the same rule in other books."""
    items, seen, used = [], set(), 0

    def put(role, book, p1, p2, title, text, key) -> bool:
        nonlocal used
        if key in seen or used + pc.tokens(text) > budget:
            return False
        seen.add(key)
        used += pc.tokens(text)
        items.append((role, book, p1, p2, title, text))
        return True

    for r in hits:
        put("hit", r[1], r[4], r[5], r[2], chunk(con, r[0])[9], ("c", r[0]))
    linked = 0
    for r in hits:
        frontier = [r[0]]
        for depth in range(1, MAX_DEPTH + 1):
            nxt = []
            for cid in frontier:
                for (to,) in con.execute("SELECT to_chunk FROM links WHERE from_chunk=? AND kind='xref'", (cid,)):
                    t = chunk(con, to)
                    if linked < MAX_LINKED and put(f"see (level {depth})", t[1], t[4], t[5], t[2], t[9], ("c", to)):
                        linked += 1
                        nxt.append(to)
            frontier = nxt
        p = r[8]
        for _ in range(2):
            if not p:
                break
            t = chunk(con, p)
            put("parent", t[1], t[4], t[5], t[2], t[9][:PARENT_CHARS], ("c", p))
            p = t[8]
        for eid, term, book, page, text in con.execute(
                "SELECT e.id, e.term, e.book, e.page, e.text FROM links l JOIN entries e ON e.id = l.to_entry "
                "WHERE l.from_chunk=? AND l.kind='term'", (r[0],)).fetchall():
            if linked < MAX_LINKED and put("term", book, page, page, term, text[:TERM_CHARS], ("e", eid)):
                linked += 1
        for t, rel in same_rule(con, r[0])[:MAX_SAME]:
            put(f"same rule: {rel}", t[1], t[4], t[5], t[2], chunk(con, t[0])[9], ("c", t[0]))
    return items


def pages_str(p1, p2) -> str:
    return f"p. {p1}" if p1 == p2 or not p2 else f"pp. {p1}-{p2}"


def show(con, args) -> None:
    if args.pages:
        print(f"PAGES for: {args.question}")
        for n, (_, title, page, snip) in enumerate(search_pages(con, args.question, args.limit), 1):
            print(f"{n}. {title}, page {page}: {' '.join(snip.split())}")
        print("TABLES:")
        for n, (_, title, page, ttitle) in enumerate(search_tables(con, args.question, 3), 1):
            print(f"{n}. {title}, page {page}: {ttitle}")
        return
    find = search_chunks if args.keyword else search_best
    hits = find(con, args.question, args.limit, args.book, args.type)
    print(f"RULES for: {args.question}")
    for n, r in enumerate(hits, 1):
        print(f"{n}. [{r[1]} {pages_str(r[4], r[5])}] {r[2]}  ({r[3]}; {path_of(con, r)})")
        for t, rel in same_rule(con, r[0]):
            print(f"     same rule, {rel}: [{t[1]} {pages_str(t[4], t[5])}] {t[2]}")
    if not hits:
        print("   none found")
    if args.context:
        items = gather(con, hits)
        total = sum(pc.tokens(i[5]) for i in items)
        print(f"CONTEXT for the answer step: {len(items)} pieces, about {total} tokens (budget {BUDGET}):")
        for role, book, p1, p2, title, text in items:
            print(f"   {role:<18} [{book} {pages_str(p1, p2)}] {title}  ({pc.tokens(text)} tokens)")


def main() -> None:
    ap = argparse.ArgumentParser(description="Search the indexed books (no LLM).")
    ap.add_argument("question", nargs="?")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--book", help="only this book (its id, e.g. CRB)")
    ap.add_argument("--type", help="only this type (spell, feat, condition, table, ...)")
    ap.add_argument("--context", action="store_true", help="also list what the answer step would get")
    ap.add_argument("--pages", action="store_true", help="old search by page, for comparison")
    ap.add_argument("--keyword", action="store_true", help="keyword search alone (no meaning search, no reranking)")
    ap.add_argument("--test", action="store_true", help="score the test questions (same as pf_score.py)")
    args = ap.parse_args()
    if not pc.db_path().is_file():
        sys.exit("No database yet: run pf_index.py first.")
    sys.stdout.reconfigure(encoding="utf-8")
    con = pc.connect()
    if args.test:
        import pf_score
        pf_score.run(con, "pages" if args.pages else "keyword" if args.keyword else "best", args.limit)
        return
    if not args.question:
        ap.error("give a question, or --test")
    show(con, args)


if __name__ == "__main__":
    main()
