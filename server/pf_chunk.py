"""Pathfinder PDF - split one book into rule chunks by its headings. Run by hand; never uses an LLM.

VERSION = "0.4.1"

Changelog
0.4.1 (2026-12-15) a heading line in brackets right after a heading with no text yet continues that heading:
      "ACROBATICS" + "(Dex; Armor Check Penalty)" is one title (the skill text was titled by the brackets).
0.4.0 (2026-12-15) after Ultimate Intrigue: a heading-only chunk gets its heading's page (was no page); a heading
      with no text and nothing under it is not stored; headings marked "caps" count only as whole lines in
      capitals; with chapter names in the layout, only a line holding one starts a chapter; --dry; a line with
      no letters in a heading font (a page number, "1212") is skipped, never a heading.
0.3.0 (2026-12-15) for books set up by pf_book_setup.py: chapters may come from a page list ("chapters":
      [[name, first viewer page], ...]) when the layout has no running chapter header; term_sections match
      headings whatever their capitals. The Core Rulebook is chunked exactly as before.
0.2.0 (2026-12-14) afterwards runs pf_embed.py (meaning-search vectors), then pf_links.py.
0.1.0 (2026-12-14) first version: chunks by heading (chapter, section, parent), types, bold lead-in
      entries and term kinds, tables as chunks; --survey lists a book's fonts.

Usage (from the Pathfinder folder), after pf_index.py has stored the book's pages and tables:
    env\\Scripts\\python.exe code\\pf_chunk.py data\\books\\<book>.json
    env\\Scripts\\python.exe code\\pf_chunk.py data\\books\\<book>.json --survey
The book's heading styles come from "layout" in its settings file (see data\\design\\index_v2.md).
Afterwards it runs pf_embed.py (vectors for the new chunks) and pf_links.py over all books (last step).
"""
import argparse
import collections
import re
import subprocess
import sys
from pathlib import Path

import pymupdf

import pf_common as pc
from pf_index import load_settings, parse_ranges

VERSION = "0.4.1"
MAX_CHARS = 6000          # a longer chunk is cut into parts at a line break
RUNIN = re.compile(r"^([A-Z][^:]{1,60}?):")


def in_range(span: dict, style: dict) -> bool:
    return span["font"] == style["font"] and style["min"] <= span["size"] <= style["max"]


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def is_caps(text: str) -> bool:
    return len(re.sub(r"[^A-Za-z]", "", text)) >= 3 and text == text.upper()


def line_kind(spans: list[dict], text: str, layout: dict) -> tuple[str, int]:
    """What a line is: chapter, skip, dropcap, heading (with level), runin or text."""
    f = spans[0]
    chap = layout.get("chapter")
    if chap and in_range(f, chap):
        if not re.search(r"[A-Za-z]", text):
            return "skip", 0
        names = {norm(n) for n in chap.get("names", [])}
        if not names or norm(re.sub(r"\s*\d+$", "", text)) in names:
            return "chapter", 0          # with names: a line in that style without a chapter's name is text
    if any(in_range(f, s) for s in layout.get("skip", [])):
        return "skip", 0
    if f["size"] >= layout.get("dropcap_min_size", 99) and len(text) <= 2:
        return "dropcap", 0
    whole_caps = len({s["font"] for s in spans}) == 1 and is_caps(text)
    for h in layout["headings"]:
        if (in_range(f, h) and not (h.get("not_match") and re.match(h["not_match"], text))
                and (whole_caps or not h.get("caps"))):
            if not re.search(r"[A-Za-z]", text):
                return "skip", 0         # a page number in a heading font ("1212"): never a heading
            return "heading", h["level"]
    if f["font"] == layout.get("runin_font") and f["size"] <= layout.get("runin_max_size", 99):
        return "runin", 0
    return "text", 0


def page_lines(page, layout: dict):
    """(kind, level, text, block number) for each line of a page, in reading order."""
    flags = pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_DEHYPHENATE
    for bno, block in enumerate(page.get_text("dict", flags=flags)["blocks"]):
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = " ".join("".join(s["text"] for s in spans).replace("­", "").split())
            kind, level = line_kind(spans, text, layout)
            yield kind, level, text, bno


def classify(title: str, text: str, chapter: str | None, settings: dict, term_kind: str | None) -> str:
    """The chunk's type: from its own text pattern first, else its chapter (settings chapter_types)."""
    head = text[:400]
    if term_kind == "condition":
        return "condition"
    if re.search(r"\bSchool\b", head) and re.search(r"\bLevel\b", head):
        return "spell"
    if "Prerequisite" in text and "Benefit" in text:
        return "feat"
    if re.search(r"\bAura\b", head) and re.search(r"\bCL\b", head) and "Price" in text:
        return "magic item"
    return settings.get("chapter_types", {}).get(chapter or "", "rule")


class Builder:
    """Collects lines into chunks while walking the book's pages."""

    def __init__(self, settings: dict):
        self.s = settings
        self.chunks: list[dict] = []      # each: title, level, chapter, section, parent, lines[(page, text)]
        self.entries: list[dict] = []     # each: chunk index, term, page, lines
        self.stack: list[int] = []        # open heading chunks by level
        self.chapter = None
        self.pending_cap = ""

    def open(self, title: str, level: int, page: int) -> None:
        while self.stack and self.chunks[self.stack[-1]]["level"] >= level:
            self.stack.pop()
        section = next((self.chunks[i]["title"] for i in self.stack if self.chunks[i]["level"] == 1), None)
        if level == 1:
            section = title
        self.chunks.append({"title": title, "level": level, "chapter": self.chapter, "section": section,
                            "parent": self.stack[-1] if self.stack else None, "lines": [], "page": page})
        self.stack.append(len(self.chunks) - 1)

    def add(self, text: str, page: int) -> None:
        if not self.chunks:
            self.open(self.chapter or "Introduction", 0, page)
        if self.pending_cap:
            text, self.pending_cap = self.pending_cap + text, ""
        self.chunks[-1]["lines"].append((page, text))
        if self.entries and self.entries[-1]["chunk"] == len(self.chunks) - 1 and self.entries[-1]["open"]:
            self.entries[-1]["lines"].append(text)

    def walk(self, doc, label_to_pos: dict, pages: list[int]) -> None:
        layout = self.s["layout"]
        last = None   # (kind, level, block, page) of the previous heading line, to merge wrapped headings
        starts = {} if layout.get("chapter") else {p: n for n, p in self.s.get("chapters", [])}
        for viewer in pages:
            printed = viewer + self.s["page_offset"]
            if starts:                     # chapters from the page list: the latest one started at or before
                name = next((starts[p] for p in sorted(starts, reverse=True) if p <= viewer), None)
                if name and name != self.chapter:
                    self.chapter = name
                    self.stack = []
                    self.open(name, 0, printed)
            for kind, level, text, bno in page_lines(doc[label_to_pos[str(viewer)] - 1], layout):
                if kind == "chapter":
                    text = re.sub(r"\s*\d+$", "", text)      # "Feats 5" -> "Feats"
                    if text != self.chapter:
                        self.chapter = text
                        self.stack = []
                        self.open(text, 0, printed)
                    continue
                if kind == "skip":
                    continue
                if kind == "dropcap":
                    self.pending_cap = text
                    continue
                if kind == "heading":
                    wrapped = last == (level, bno, printed) or (last and text.startswith("("))
                    if wrapped and self.chunks and not self.chunks[-1]["lines"]:
                        self.chunks[-1]["title"] += " " + text       # a heading wrapped onto two lines
                        if level == 1:
                            self.chunks[-1]["section"] = self.chunks[-1]["title"]
                    else:
                        self.open(text, level, printed)
                    last = (level, bno, printed)
                    continue
                last = None
                if kind == "runin" and (m := RUNIN.match(text)):
                    if self.entries:
                        self.entries[-1]["open"] = False
                    self.add(text, printed)
                    self.entries.append({"chunk": len(self.chunks) - 1, "term": m.group(1).strip(),
                                         "page": printed, "lines": [text], "open": True})
                    continue
                self.add(text, printed)


def split_parts(chunk: dict) -> list[dict]:
    """Cut a long chunk into parts of at most MAX_CHARS at line breaks."""
    parts, cur, size = [], [], 0
    for page, text in chunk["lines"]:
        if cur and size + len(text) > MAX_CHARS:
            parts.append(cur)
            cur, size = [], 0
        cur.append((page, text))
        size += len(text) + 1
    parts.append(cur)
    return parts


def term_kind_for(i: int, chunks: list[dict], term_sections: dict) -> str | None:
    """The term kind of chunk i: from its own title or any heading above it (settings term_sections)."""
    while i is not None:
        kind = term_sections.get(chunks[i]["title"]) or term_sections.get(chunks[i]["title"].lower())
        if kind:
            return kind
        i = chunks[i]["parent"]
    return None


def store(con, s: dict, b: Builder) -> tuple[int, int, collections.Counter]:
    book, term_sections = s["book"], s.get("term_sections", {})
    term_sections = term_sections | {k.lower(): v for k, v in term_sections.items()}
    for (i,) in con.execute("SELECT id FROM chunks WHERE book=?", (book,)).fetchall():
        con.execute("INSERT INTO chunks_fts(chunks_fts, rowid, title, text) "
                    "SELECT 'delete', id, title, text FROM chunks WHERE id=?", (i,))
    con.execute("DELETE FROM chunks WHERE book=?", (book,))
    con.execute("DELETE FROM entries WHERE book=?", (book,))
    ids: dict[int, int] = {}
    types = collections.Counter()

    def insert(title, level, chapter, section, parent, ctype, first, last, text) -> int:
        cur = con.execute("INSERT INTO chunks(book, chapter, section, title, level, parent_id, type, "
                          "start_page, end_page, text) VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (book, chapter, section, title, level, parent, ctype, first, last, text))
        con.execute("INSERT INTO chunks_fts(rowid, title, text) VALUES (?,?,?)", (cur.lastrowid, title, text))
        types[ctype] += 1
        return cur.lastrowid

    has_child = {c["parent"] for c in b.chunks if c["parent"] is not None}
    for n, c in enumerate(b.chunks):
        if not c["lines"] and n not in has_child:      # a heading with no text and nothing under it: noise
            continue
        kind = term_kind_for(n, b.chunks, term_sections)
        full = "\n".join(t for _, t in c["lines"])
        ctype = classify(c["title"], full, c["chapter"], s, kind)
        parent = ids.get(c["parent"]) if c["parent"] is not None else None
        parts = split_parts(c) if c["lines"] else [[]]
        for k, part in enumerate(parts):
            title = c["title"] + (f" (part {k + 1})" if len(parts) > 1 else "")
            pages = [p for p, _ in part] or [c["page"]]      # a heading-only chunk: its heading's page
            cid = insert(title, c["level"], c["chapter"], c["section"], parent, ctype, pages[0], pages[-1],
                         "\n".join(t for _, t in part))
            ids.setdefault(n, cid)
        c["kind"] = kind
    for e in b.entries:
        kind = b.chunks[e["chunk"]].get("kind") or "entry"
        con.execute("INSERT INTO entries(book, chunk_id, term, kind, page, text) VALUES (?,?,?,?,?,?)",
                    (book, ids[e["chunk"]], e["term"], kind, e["page"], "\n".join(e["lines"])))
    for tid, title, page, text in con.execute(
            "SELECT id, coalesce(title, '(no title)'), printed_page, text FROM tables WHERE book=?",
            (book,)).fetchall():
        insert(title, 9, None, None, None, "table", page, page, text)
    return len(ids), len(b.entries), types


def quality(chunks: list[dict]) -> str:
    """Chunk count, median size, share under 200 characters, chapters seen (for --dry)."""
    sizes = sorted(sum(len(t) + 1 for _, t in c["lines"]) for c in chunks) or [0]
    small = sum(s < 200 for s in sizes)
    chapters = collections.Counter(c["chapter"] for c in chunks)
    no_name = sum(not re.search(r"[A-Za-z]", c["title"]) for c in chunks)
    return (f"{len(chunks)} chunks with text | median {sizes[len(sizes) // 2]} chars | under 200 chars: {small} "
            f"({100 * small // max(1, len(chunks))}%) | titled without letters: {no_name} | chapters: {dict(chapters)}")


def survey(doc, label_to_pos: dict, pages: list[int]) -> None:
    """Fonts used for lines that start larger than body text or in bold: helps set the layout."""
    stats, examples = collections.Counter(), {}
    for v in pages:
        for block in doc[label_to_pos[str(v)] - 1].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if spans and (spans[0]["size"] > 8.6 or "Bold" in spans[0]["font"]):
                    key = (spans[0]["font"], round(spans[0]["size"], 1))
                    stats[key] += 1
                    examples.setdefault(key, []).append(f"p{v}: {spans[0]['text'].strip()[:30]}")
    for key, n in stats.most_common(40):
        print(n, key, examples[key][:3])


def main() -> None:
    ap = argparse.ArgumentParser(description="Split one book into rule chunks by its headings (no LLM).")
    ap.add_argument("settings", type=Path)
    ap.add_argument("--survey", action="store_true", help="list the book's heading fonts, store nothing")
    ap.add_argument("--no-links", action="store_true", help="do not run pf_embed.py and pf_links.py afterwards")
    ap.add_argument("--dry", action="store_true", help="chunk in memory and print the quality figures; store nothing")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    s = load_settings(args.settings)
    doc = pymupdf.open((pc.data_dir() / s["pdf"]).resolve())
    label_to_pos = {}
    for i in range(doc.page_count):
        label_to_pos.setdefault(doc[i].get_label() or str(i + 1), i + 1)
    pages = parse_ranges(s["rules_pages"])
    if args.survey:
        survey(doc, label_to_pos, pages)
        return
    if "layout" not in s:
        sys.exit(f"REFUSED: {args.settings.name} has no layout (heading styles). Run with --survey first.")
    if args.dry:
        b = Builder(s)
        b.walk(doc, label_to_pos, pages)
        print(quality([c for c in b.chunks if c["lines"]]))
        return
    con = pc.connect()
    if not con.execute("SELECT 1 FROM books WHERE book=?", (s["book"],)).fetchone():
        sys.exit(f"REFUSED: {s['book']} is not indexed yet: run pf_index.py first.")
    b = Builder(s)
    b.walk(doc, label_to_pos, pages)
    with con:
        n_chunks, n_entries, types = store(con, s, b)
        con.execute("UPDATE books SET printing=?, kind=?, published=? WHERE book=?",
                    (s.get("printing"), s.get("kind"), s.get("published"), s["book"]))
    print(f"pf_chunk {VERSION} | book {s['book']} | {n_chunks} rule chunks | {n_entries} entries | "
          f"types: {', '.join(f'{k} {v}' for k, v in types.most_common())}")
    if not args.no_links:
        for step in ("pf_embed.py", "pf_links.py"):
            subprocess.run([sys.executable, str(Path(__file__).with_name(step))], check=True)


if __name__ == "__main__":
    main()
