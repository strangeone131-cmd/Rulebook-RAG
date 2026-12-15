"""Pathfinder PDF - extract and index tool. Run by hand; never uses an LLM.

VERSION = "0.3.0"

Changelog
0.3.0 (2026-12-14) as its last step it runs pf_chunk.py for the book (rule chunks), which runs
      pf_links.py over all books (links rebuilt every time a book is indexed). --no-chunks skips both.
0.2.0 (2026-12-14) cleaning: the running-header names are learned from the whole book first and
      removed from the top and bottom 5 lines of every page; page numbers printed twice ("9292")
      are removed too. Tables: each title goes to ONE table (the nearest one below it).
0.1.0 (2026-12-14) first version: reads one book's settings file, takes the text of every
      rules page with PyMuPDF, cleans it, finds the tables, and stores pages and tables in
      the SQLite database (data\\db\\pathfinder.db) with full-text search.

Usage (from the Pathfinder folder):
    env\\Scripts\\python.exe code\\pf_index.py data\\books\\<book>.json [--force]

The settings file (JSON, in the data folder) holds:
    book         short id, e.g. "CRB"
    title        the book's name
    pdf          the PDF's path, relative to the data folder
    page_offset  printed page = viewer page + offset (REQUIRED: the tool refuses a book without it)
    rules_pages  viewer pages holding rules, e.g. "8-17, 20-27"; nothing else is indexed
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pymupdf

import pf_common as pc

VERSION = "0.3.0"

TABLE_TITLE = re.compile(r"^Table\s+\d+\s*[–—-]\s*\d+\s*:.*")
BARE_NUMBER = re.compile(r"^(\d{1,3})\1?$")          # "92", or "9292" (printed twice)
HEADER_WITH_NUMBER = re.compile(r"^([A-Z][A-Za-z'’ ]{2,40}?)\s+(\d{1,2})$")
# "Magic Items", "Creating NPCs": up to 4 capitalised words, each with a small letter (so not ALL CAPS), no digits
HEADER_NAME = re.compile(r"^[A-Z][A-Za-z]*[a-z][A-Za-z]*(?: [A-Z][A-Za-z]*[a-z][A-Za-z]*){0,3}$")
EDGE_LINES = 5         # how many lines at the top and at the bottom are looked at
HEADER_MIN_PAGES = 3    # a "Name N" edge line seen on at least this many pages is a running header


# ---------- settings ----------

def load_settings(path: Path) -> dict:
    s = json.loads(path.read_text(encoding="utf-8"))
    missing = [k for k in ("book", "title", "pdf", "page_offset", "rules_pages") if k not in s]
    if missing:
        sys.exit(f"REFUSED: {path.name} is missing {', '.join(missing)}. "
                 "The page offset and the rules pages are set by the user before a book is read.")
    if not isinstance(s["page_offset"], int):
        sys.exit(f"REFUSED: page_offset in {path.name} must be a whole number.")
    return s


def parse_ranges(text: str) -> list[int]:
    pages = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if hi < lo:
            sys.exit(f"REFUSED: bad page range '{part}'.")
        pages.extend(range(lo, hi + 1))
    return pages


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


# ---------- text ----------

def page_lines(text: str) -> list[str]:
    return [l.rstrip() for l in text.splitlines() if l.strip()]


def edge_indexes(lines: list[str]) -> set[int]:
    n = len(lines)
    return set(range(min(EDGE_LINES, n))) | set(range(max(0, n - EDGE_LINES), n))


def learn_headers(texts: list[str]) -> set[str]:
    """Running-header names of the book: "Name N" lines seen at a page edge on several pages.

    For the Core Rulebook these are the chapter names ("Getting Started", "Magic Items", ...).
    """
    seen: dict[str, set[int]] = {}
    for n, text in enumerate(texts):
        lines = page_lines(text)
        edge = [lines[i].strip() for i in sorted(edge_indexes(lines))]
        has_chapter_number = any(re.fullmatch(r"\d{1,2}", s) for s in edge)
        for s in edge:
            if m := HEADER_WITH_NUMBER.match(s):
                seen.setdefault(m.group(1).strip(), set()).add(n)
            elif has_chapter_number and HEADER_NAME.match(s):
                seen.setdefault(s, set()).add(n)
    return {name for name, pages in seen.items() if len(pages) >= HEADER_MIN_PAGES}


def clean_page_text(text: str, headers: set[str]) -> str:
    """Remove page-number lines and the running header from the top and bottom of a page.

    Only the first and last EDGE_LINES lines are looked at, and only these lines go:
    a bare number (page or chapter number, also when printed twice), a running header
    name alone ("Magic Items"), or with its chapter number ("Magic Items 15").
    """
    lines = page_lines(text)
    edge = edge_indexes(lines)
    keep = []
    for i, line in enumerate(lines):
        s = line.strip()
        if i in edge:
            m = HEADER_WITH_NUMBER.match(s)
            if BARE_NUMBER.match(s) or s in headers or (m and m.group(1).strip() in headers):
                continue
        keep.append(line)
    return "\n".join(keep).replace("­", "")


# ---------- tables ----------

def table_rows(table) -> list[list[str]]:
    """Rows of a found table, with wrapped lines merged back into their row.

    A row whose first cell is empty continues the row above (a long cell that wrapped).
    """
    rows = []
    for raw in table.extract():
        cells = [(c or "").replace("\n", " ").strip() for c in raw]
        if not any(cells):
            continue
        if rows and not cells[0] and len(rows[-1]) == len(cells):
            rows[-1] = [(a + " " + b).strip() if b else a for a, b in zip(rows[-1], cells)]
        else:
            rows.append(cells)
    return rows


def table_title(bbox, titles: list[tuple[float, str]], used: set[str]) -> str | None:
    """The nearest unused "Table N-N: ..." line above the table (or just inside its top edge).

    Each title goes to one table only, so a second table under the same title stays untitled.
    """
    top = bbox[1]  # bbox is (x0, y0, x1, y1)
    best = None
    for y, title in titles:
        if title not in used and y <= top + 15 and (best is None or y > best[0]):
            best = (y, title)
    return best[1] if best else None


def find_tables(page) -> tuple[list[tuple[str | None, str]], list[str]]:
    """(title, text) for each table on the page, and the titles that had no table found."""
    titles = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if TABLE_TITLE.match(text):
                titles.append((line["bbox"][1], text))
    found, used = [], set()
    for t in sorted(page.find_tables(strategy="lines").tables, key=lambda t: t.bbox[1]):
        rows = table_rows(t)
        if len(rows) < 2:
            continue
        title = table_title(t.bbox, titles, used)
        if title:
            used.add(title)
        found.append((title, "\n".join(" | ".join(r) for r in rows)))
    unmatched = [t for _, t in titles if t not in used]
    return found, unmatched


# ---------- main ----------

def main() -> None:
    ap = argparse.ArgumentParser(description="Extract and index one book (no LLM).")
    ap.add_argument("settings", type=Path, help="the book's settings file (JSON)")
    ap.add_argument("--force", action="store_true", help="index again even if already done")
    ap.add_argument("--no-chunks", action="store_true", help="skip the rule chunks and links steps")
    args = ap.parse_args()

    s = load_settings(args.settings)
    data = pc.data_dir()
    pdf_path = (data / s["pdf"]).resolve()
    if not pdf_path.is_file():
        sys.exit(f"REFUSED: PDF not found in the data folder: {s['pdf']}")
    wanted = parse_ranges(s["rules_pages"])
    digest = sha256(pdf_path)

    con = pc.connect()
    done = con.execute("SELECT pdf_sha256, tool_version FROM books WHERE book=?", (s["book"],)).fetchone()
    if done == (digest, VERSION) and not args.force:
        print(f"SKIPPED: {s['book']} is already indexed from this PDF by version {VERSION} (use --force).")
        return

    doc = pymupdf.open(pdf_path)
    label_to_pos = {}
    for i in range(doc.page_count):
        label_to_pos.setdefault(doc[i].get_label() or str(i + 1), i + 1)
    missing = [p for p in wanted if str(p) not in label_to_pos]
    if missing:
        sys.exit(f"REFUSED: rules pages not found in the PDF's page labels: {missing[:10]}")

    raw_texts = {v: doc[label_to_pos[str(v)] - 1].get_text("text", flags=pymupdf.TEXT_DEHYPHENATE)
                 for v in wanted}
    headers = learn_headers(list(raw_texts.values()))
    log_lines = [f"running headers learned: {', '.join(sorted(headers)) or '(none)'}"]
    with con:
        old_ids = [r[0] for r in con.execute("SELECT id FROM pages WHERE book=?", (s["book"],))]
        for i in old_ids:
            con.execute("INSERT INTO pages_fts(pages_fts, rowid, text) "
                        "SELECT 'delete', id, text FROM pages WHERE id=?", (i,))
        for (i,) in con.execute("SELECT id FROM tables WHERE book=?", (s["book"],)).fetchall():
            con.execute("INSERT INTO tables_fts(tables_fts, rowid, title, text) "
                        "SELECT 'delete', id, coalesce(title,''), text FROM tables WHERE id=?", (i,))
        con.execute("DELETE FROM pages WHERE book=?", (s["book"],))
        con.execute("DELETE FROM tables WHERE book=?", (s["book"],))

        n_pages = n_tables = 0
        for viewer in wanted:
            pos = label_to_pos[str(viewer)]
            page = doc[pos - 1]
            printed = viewer + s["page_offset"]
            text = clean_page_text(raw_texts[viewer], headers)
            if len(text) < 50:
                log_lines.append(f"WARNING page {viewer} (file position {pos}): almost no text ({len(text)} characters)")
            cur = con.execute("INSERT INTO pages(book, file_pos, viewer_page, printed_page, text) "
                              "VALUES (?,?,?,?,?)", (s["book"], pos, str(viewer), printed, text))
            con.execute("INSERT INTO pages_fts(rowid, text) VALUES (?,?)", (cur.lastrowid, text))
            n_pages += 1

            tables, unmatched = find_tables(page)
            for title, ttext in tables:
                cur = con.execute("INSERT INTO tables(book, file_pos, printed_page, title, text, source) "
                                  "VALUES (?,?,?,?,?, 'pdf')", (s["book"], pos, printed, title, ttext))
                con.execute("INSERT INTO tables_fts(rowid, title, text) VALUES (?,?,?)",
                            (cur.lastrowid, title or "", ttext))
                n_tables += 1
                log_lines.append(f"table  page {printed}: {title or '(no title found)'}")
            for title in unmatched:
                log_lines.append(f"NO TABLE FOUND for title on page {printed}: {title}")

        con.execute("INSERT OR REPLACE INTO books(book, title, pdf_file, pdf_sha256, page_offset, pages, tables, "
                    "tool_version, indexed_at, printing, kind, published) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (s["book"], s["title"], pdf_path.name, digest, s["page_offset"], n_pages, n_tables,
                     VERSION, dt.datetime.now().isoformat(timespec="seconds"),
                     s.get("printing"), s.get("kind"), s.get("published")))

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = data / "logs" / f"index_{s['book']}_{stamp}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    summary = (f"pf_index {VERSION} | book {s['book']} | {n_pages} pages | {n_tables} tables | "
               f"offset {s['page_offset']} | sha256 {digest}")
    log_path.write_text(summary + "\n" + "\n".join(log_lines) + "\n", encoding="utf-8")
    warnings = sum(1 for l in log_lines if l.startswith(("WARNING", "NO TABLE")))
    print(summary)
    print(f"{warnings} warnings. Log: {log_path.relative_to(data)}")
    if not args.no_chunks:
        subprocess.run([sys.executable, str(Path(__file__).with_name("pf_chunk.py")), str(args.settings)],
                       check=True)


if __name__ == "__main__":
    main()
