"""Pathfinder PDF - cross-references, term map and same-rule links over ALL books. Never uses an LLM.

VERSION = "0.2.0"

Changelog
0.2.0 (2026-12-15) same-rule links only for a heading that starts once per book: shared headings ("Class
      Features", "Class Skills", "Spells", "Ecology", "Introduction") linked every class's features to every
      other class's (3,500 of 4,800 links) and filled the answer step with unrelated rules. The log names
      each too-common term once.
0.1.0 (2026-12-14) first version: "functions as / like X", "as the X spell", "see (X on) page N" are
      resolved to the chunk they name (any book); chunks are linked to the short definitions of the
      terms they use (conditions, vision and concealment terms, per-book term titles); chunks with the
      same title and type in different books are linked as the same rule, in precedence order.

Runs automatically as the LAST step of pf_chunk.py, every time a book is indexed, and rebuilds all links
over all books, so older books link to newer ones. It can also be run alone:
    env\\Scripts\\python.exe code\\pf_links.py
Settings it reads (data folder): books\\*.json (term_titles), precedence.json, rule_overrides.json.
"""
import json
import re
import sys
from collections import defaultdict
from datetime import datetime

import pf_common as pc

VERSION = "0.2.0"
NAME = r"(?P<name>[A-Za-z][A-Za-z' /-]{2,40}?)"
XREF_PATTERNS = [
    re.compile(r"\b(?:functions?|works?|acts?) (?:just )?(?:as|like) (?:the |an? )?(?:spell )?" + NAME +
               r"(?:\s+spell)?(?=[,.;:)]|\s+except\b|\s+but\b|\s+and\b|\s+with\b|\s+in\b)", re.I),
    re.compile(r"\bas (?:the |an? )?" + NAME + r" spell\b", re.I),
    re.compile(r"\bsee (?:the )?(?:(?P<name>[A-Z][\w' -]{2,40}?)\s*(?:,|on|in|\()?\s*)?"
               r"(?:page|pages|p\.)\s*(?P<page>\d+)"),
]
TITLE_TERM_SKIP = {"spell", "magic item", "feat", "table"}   # a term title in these types is not a definition
CONTINUED = re.compile(r"\(part ([2-9]|\d{2,})\)$")   # a later part of a long rule
MAX_TERM_CHUNKS = 400        # a term used by more chunks than this is too common to be worth linking


def norm(title: str) -> str:
    t = re.sub(r"\s*\(part \d+\)$", "", title.lower()).strip()
    return re.sub(r"\s+", " ", t)


def short_title(title: str) -> str:
    """"power attack (combat)" -> "power attack"; "rage (ex)" -> "rage"."""
    return re.sub(r"\s*\([^)]*\)$", "", norm(title))


def resolve(name: str, src, by_title: dict) -> int | None:
    """The chunk a name points to: exact title first, then without a trailing "(...)"; same book and
    same type preferred; never the chunk itself."""
    key = norm(name)
    for cand in (by_title.get(key, []), by_title.get("~" + short_title(key), [])):
        cand = [c for c in cand if c[0] != src[0]]
        if cand:
            cand.sort(key=lambda c: (c[1] != src[1], c[2] != src[2], c[3]))
            return cand[0][0]
    return None


def page_target(book: str, page: int, name: str | None, chunks_by_book: dict, by_title: dict, src) -> int | None:
    if name and (t := resolve(name, src, by_title)):
        return t
    on_page = [c for c in chunks_by_book[book] if c[3] is not None and c[3] <= page <= (c[4] or c[3])]
    starting = [c for c in on_page if c[3] == page]
    pick = (starting or on_page)
    pick = [c for c in pick if c[0] != src[0]]
    return min(pick, key=lambda c: (c[2], c[0]))[0] if pick else None


def build(con) -> list[str]:
    data = pc.data_dir()
    rows = con.execute("SELECT id, book, type, level, start_page, end_page, title, text FROM chunks "
                       "WHERE level < 9").fetchall()
    by_title, chunks_by_book = defaultdict(list), defaultdict(list)
    for cid, book, ctype, level, p1, p2, title, _ in rows:
        by_title[norm(title)].append((cid, book, ctype, level))
        by_title["~" + short_title(title)].append((cid, book, ctype, level))
        chunks_by_book[book].append((cid, title, level, p1, p2))
    log = []
    with con:
        con.execute("DELETE FROM links")
        con.execute("DELETE FROM rule_links")
        con.execute("DELETE FROM entries WHERE kind = 'term'")

        # 1. cross-references
        n_xref = 0
        for cid, book, ctype, level, p1, p2, title, text in rows:
            flat = " ".join(text.split())
            done = set()
            for pat in XREF_PATTERNS:
                for m in pat.finditer(flat):
                    name = m.group("name")
                    page = m.groupdict().get("page")
                    src = (cid, book, ctype)
                    to = (page_target(book, int(page), name, chunks_by_book, by_title, src) if page
                          else resolve(name, src, by_title))
                    if to and to not in done:
                        done.add(to)
                        con.execute("INSERT INTO links(from_chunk, to_chunk, kind, detail) VALUES (?,?, 'xref', ?)",
                                    (cid, to, m.group(0)[:80]))
                        n_xref += 1

        # 2. term map: defined terms (entries with a term kind) + term titles from each book's settings
        for path in sorted((data / "books").glob("*.json")):
            s = json.loads(path.read_text(encoding="utf-8"))
            for t in s.get("term_titles", []):
                for cid, book, ctype, level in by_title.get(norm(t), []):
                    if ctype in TITLE_TERM_SKIP:
                        continue
                    text, page = con.execute("SELECT text, start_page FROM chunks WHERE id=?", (cid,)).fetchone()
                    con.execute("INSERT INTO entries(book, chunk_id, term, kind, page, text) VALUES (?,?,?, 'term', ?, ?)",
                                (book, cid, t, page, text))
        terms = con.execute("SELECT id, term, chunk_id FROM entries WHERE kind != 'entry'").fetchall()
        n_term, skipped = 0, []
        for eid, term, home in terms:
            pat = re.compile(r"\b" + re.escape(term.lower()) + r"\b")
            users = [cid for cid, *_, text in rows if cid != home and pat.search(text.lower())]
            if len(users) > MAX_TERM_CHUNKS:
                skipped.append(f"{term} ({len(users)})")
                continue
            con.executemany("INSERT INTO links(from_chunk, to_entry, kind, detail) VALUES (?,?, 'term', ?)",
                            [(u, eid, term) for u in users])
            n_term += len(users)

        # 3. the same rule in several books, in precedence order
        prec = pc.precedence()
        info = {b: (k, p) for b, k, p in con.execute("SELECT book, kind, published FROM books")}
        groups = defaultdict(list)
        starts = defaultdict(int)      # how often a heading STARTS in a book (a "(part 2)" continues one)
        for cid, book, ctype, level, p1, p2, title, _ in rows:
            groups[(short_title(title), ctype)].append((cid, book))
            if not CONTINUED.search(title.lower()):
                starts[(short_title(title), ctype, book)] += 1
        n_same = 0
        for key, members in groups.items():
            books = {b for _, b in members}
            if len(books) < 2 or any(starts[(*key, b)] > 1 for b in books):
                continue               # one book only, or a shared heading such as "Class Features"
            members.sort(key=lambda m: pc.book_rank(m[1], *info.get(m[1], (None, None)), prec))
            for i, (a, ba) in enumerate(members):
                for b, bb in members[i + 1:]:
                    if ba != bb:
                        rel = "replaces" if info.get(ba, (None,))[0] == "errata" else "same_rule"
                        con.execute("INSERT INTO rule_links VALUES (?,?,?, 'auto')", (a, b, rel))
                        n_same += 1
        n_set = apply_overrides(con, data)

    log.append(f"pf_links {VERSION} | {datetime.now():%Y-%m-%d %H:%M:%S} | {len(rows)} chunks over "
               f"{len(chunks_by_book)} book(s)")
    log.append(f"cross-references: {n_xref} | term links: {n_term} from {len(terms) - len(skipped)} terms | "
               f"same-rule links: {n_same} (+{n_set} set by hand)")
    if skipped:
        log.append(f"terms too common to link: {', '.join(dict.fromkeys(skipped))}")   # each name once
    return log


def apply_overrides(con, data) -> int:
    """data\\rule_overrides.json: [{"a": "BOOK:Title", "b": "BOOK:Title", "relation": "replaces"|"adds_to"}],
    "a" being the entry that wins. Set by the user; the GM still has the final say."""
    path = data / "rule_overrides.json"
    if not path.is_file():
        return 0
    n = 0
    for o in json.loads(path.read_text(encoding="utf-8")):
        ids = []
        for ref in (o["a"], o["b"]):
            book, _, title = ref.partition(":")
            row = con.execute("SELECT id FROM chunks WHERE book=? AND lower(title)=lower(?)", (book, title)).fetchone()
            ids.append(row[0] if row else None)
        if None in ids:
            continue
        con.execute("DELETE FROM rule_links WHERE (chunk_a=? AND chunk_b=?) OR (chunk_a=? AND chunk_b=?)",
                    (ids[0], ids[1], ids[1], ids[0]))
        con.execute("INSERT INTO rule_links VALUES (?,?,?, 'set')", (ids[0], ids[1], o["relation"]))
        n += 1
    return n


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    con = pc.connect()
    log = build(con)
    print("\n".join(log))
    path = pc.data_dir() / "logs" / f"links_{datetime.now():%Y%m%d_%H%M%S}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(log) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
