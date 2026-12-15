"""Pathfinder PDF - prepares a source for the answer step: page marks inside rules that run over several
pages, and the rule's place in the book. No LLM, no index change: done at answer time, light work.

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-14) first version. A rule chunk spanning pages has no page marks in the index (a rebuild would
      add them; not on the laptop). Here each whole line of the rule is looked up in the stored page texts of its
      page range, and "[p. N]" is put where a new page starts. Pages only move forward; a line that is not
      found stays on the page before it. The place in the book comes from pf_search.path_of().
"""
import re

import pf_search as ps

VERSION = "0.1.0"
KEY_WORDS = 6      # a line needs this many words to be looked up (shorter ones are too common)


def _words(text: str) -> list[str]:
    # both texts keep the book's own line breaks, so a word broken over two lines is broken in both
    text = text.replace("­", "").replace("’", "'")
    return re.findall(r"[a-z0-9]+", text.lower())


def mark_pages(con, book: str, p1: int, p2: int, text: str) -> tuple[str, int]:
    """The text with "[p. N]" where a new page starts, and how many lines were placed by a match."""
    if p2 is None or p1 is None or p2 <= p1:
        return text, 0
    pages = [(p, " ".join(_words(t))) for p, t in con.execute(
        "SELECT printed_page, text FROM pages WHERE book=? AND printed_page BETWEEN ? AND ? ORDER BY printed_page",
        (book, p1, p2))]
    if len(pages) < 2:
        return text, 0
    out, cur, found = [f"[p. {p1}]"], p1, 0
    for line in text.split("\n"):
        w = _words(line)
        if len(w) >= KEY_WORDS:
            key = " " + " ".join(w) + " "       # the whole line: rules repeat their opening words
            hit = next((p for p, pt in pages if p >= cur and key in f" {pt} "), None)
            if hit is not None:
                found += 1
                if hit != cur:
                    cur = hit
                    out.append(f"[p. {cur}]")
        out.append(line)
    return "\n".join(out), found


def place(con, book: str, p1: int, title: str) -> str:
    """Where the rule sits in the book (chapter > section > parent), or "" if it is not a rule chunk."""
    row = con.execute(f"SELECT {ps.CHUNK_COLS} FROM chunks c WHERE c.book=? AND c.title=? AND c.start_page=? "
                      "LIMIT 1", (book, title, p1)).fetchone()
    return ps.path_of(con, row) if row else ""
