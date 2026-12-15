"""Pathfinder PDF - take one book out of the database. Run by hand (or by the automatic loader when a book's
index fails the quality check); never uses an LLM.

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-15) first version (the user: a way to remove a bad book, so the database never fills with
      garbage). Deletes the book's pages, tables, rule chunks, entries and vectors (and their full-text rows),
      then rebuilds the links over the books left (pf_links.py). Its settings file books/<ID>.json and any
      draft for the same PDF move to books/removed/ (kept, never deleted). The PDF is never touched: if it
      stays in pdfs/, the automatic loader sees it as new again and loads it afresh.

Usage (from the Pathfinder folder; on the server: env/bin/python):
    python code/pf_remove_book.py --list            the books in the database
    python code/pf_remove_book.py UI                remove book UI (asks first)
    python code/pf_remove_book.py UI --yes          no question (used by the loader)
"""
import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pf_common as pc

VERSION = "0.1.0"
CODE = Path(__file__).resolve().parent


def list_books(con) -> None:
    for book, title, pages in con.execute("SELECT book, title, pages FROM books ORDER BY book"):
        n = con.execute("SELECT count(*) FROM chunks WHERE book=?", (book,)).fetchone()[0]
        print(f"{book:6} {title}  ({pages} pages, {n} chunks)")


def remove(con, book: str) -> dict:
    """Delete every row of the book; return the counts deleted."""
    counts = {}
    with con:
        for table, fts, cols in (("pages", "pages_fts", "text"), ("tables", "tables_fts", "coalesce(title,''), text"),
                                 ("chunks", "chunks_fts", "title, text")):
            names = "text" if table == "pages" else "title, text"
            con.execute(f"INSERT INTO {fts}({fts}, rowid, {names}) "
                        f"SELECT 'delete', id, {cols} FROM {table} WHERE book=?", (book,))
            counts[table] = con.execute(f"DELETE FROM {table} WHERE book=?", (book,)).rowcount
        counts["entries"] = con.execute("DELETE FROM entries WHERE book=?", (book,)).rowcount
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='chunk_vectors'").fetchone():
            counts["vectors"] = con.execute(
                "DELETE FROM chunk_vectors WHERE chunk_id NOT IN (SELECT id FROM chunks)").rowcount
        con.execute("DELETE FROM links WHERE from_chunk NOT IN (SELECT id FROM chunks)")
        con.execute("DELETE FROM rule_links WHERE chunk_a NOT IN (SELECT id FROM chunks) "
                    "OR chunk_b NOT IN (SELECT id FROM chunks)")
        con.execute("DELETE FROM books WHERE book=?", (book,))
    return counts


def move_settings(book: str, with_drafts: bool = True) -> list[str]:
    """books/<ID>.json and (with_drafts) drafts of the same PDF -> books/removed/ (with the time in the name).
    The loader's quality check keeps the draft: the book then waits for Claude instead of being loaded again."""
    books = pc.data_dir() / "books"
    out = books / "removed"
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    moved, pdf = [], None
    settings = books / f"{book}.json"
    if settings.is_file():
        pdf = json.loads(settings.read_text(encoding="utf-8")).get("pdf")
    drafts = [p for p in (books / "drafts").glob("*.json") if with_drafts
              and (p.stem == book or json.loads(p.read_text(encoding="utf-8")).get("pdf") == pdf)]
    for f in ([settings] if settings.is_file() else []) + drafts:
        out.mkdir(exist_ok=True)
        for g in [f, f.with_name(f"{f.stem}_setup_report.md")]:
            if g.is_file():
                dest = out / f"{g.stem}_{'draft_' if g.parent.name == 'drafts' else ''}{stamp}{g.suffix}"
                shutil.move(str(g), str(dest))
                moved.append(f"{g.relative_to(pc.data_dir()).as_posix()} -> {dest.relative_to(pc.data_dir()).as_posix()}")
    return moved


def main() -> None:
    ap = argparse.ArgumentParser(description="Take one book out of the database (no LLM).")
    ap.add_argument("book", nargs="?", help="the book's short id, e.g. UI")
    ap.add_argument("--list", action="store_true", help="list the books in the database")
    ap.add_argument("--yes", action="store_true", help="do not ask first")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    con = pc.connect()
    if args.list or not args.book:
        list_books(con)
        return
    book = args.book.upper()
    row = con.execute("SELECT title FROM books WHERE book=?", (book,)).fetchone()
    if not row:
        print(f"{book} is not in the database. Books there:")
        list_books(con)
        sys.exit(1)
    if not args.yes:
        print(f"Remove {book} ({row[0]}) from the database? Its settings file moves to books/removed/; "
              "the PDF is not touched. [y/n] ", end="", flush=True)
        if input().strip().lower() != "y":
            sys.exit("Stopped: nothing changed.")
    counts = remove(con, book)
    con.close()
    print(f"pf_remove_book {VERSION} | removed {book} | " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    for m in move_settings(book):
        print(f"  moved {m}")
    subprocess.run([sys.executable, str(CODE / "pf_links.py")], check=True)     # links over the books left


if __name__ == "__main__":
    main()
