"""Pathfinder PDF - give a book in the database a new short id (what answers cite: "[WOTR5 p. 12]"). No LLM.

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-15) first version (the model named Wrath of the Righteous volumes 3 and 5 "WR" and "WAR"; the
      others are WOTR, WOTR2, ...). Changes the id in the books, pages, tables, chunks and entries rows (the
      full-text tables hold no id, the links point at row numbers: both stay as they are), then renames the
      settings file books/<OLD>.json to books/<NEW>.json (its "book" field too) and the draft and report in
      books/drafts/ the same way. Refused if the new id is already used.

Usage (from the Pathfinder folder; on the server: env/bin/python):
    python code/pf_rename_book.py WAR WOTR5
"""
import json
import re
import sys

import pf_common as pc

VERSION = "0.1.0"
TABLES = ("books", "pages", "tables", "chunks", "entries")


def rename_files(old: str, new: str) -> list[str]:
    books = pc.data_dir() / "books"
    done = []
    for folder in (books, books / "drafts"):
        f = folder / f"{old}.json"
        if f.is_file():
            d = json.loads(f.read_text(encoding="utf-8"))
            d["book"] = new
            (folder / f"{new}.json").write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
            f.unlink()
            done.append(f"{folder.name}/{old}.json -> {new}.json")
        r = folder / f"{old}_setup_report.md"
        if r.is_file():
            r.rename(folder / f"{new}_setup_report.md")
            done.append(f"{folder.name}/{r.name} -> {new}_setup_report.md")
    return done


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 3:
        sys.exit("Usage: pf_rename_book.py OLD NEW")
    old, new = sys.argv[1].upper(), sys.argv[2].upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,7}", new):
        sys.exit(f"REFUSED: {new!r} is not a short id (a letter, then up to 7 letters or digits).")
    books = pc.data_dir() / "books"
    con = pc.connect()
    if not con.execute("SELECT 1 FROM books WHERE book=?", (old,)).fetchone():
        sys.exit(f"REFUSED: {old} is not in the database.")
    if (con.execute("SELECT 1 FROM books WHERE book=?", (new,)).fetchone()
            or (books / f"{new}.json").exists() or (books / "drafts" / f"{new}.json").exists()):
        sys.exit(f"REFUSED: the id {new} is already used.")
    with con:
        counts = {t: con.execute(f"UPDATE {t} SET book=? WHERE book=?", (new, old)).rowcount for t in TABLES}
    con.close()
    print(f"pf_rename_book {VERSION} | {old} -> {new} | " + ", ".join(f"{t} {n}" for t, n in counts.items()))
    for line in rename_files(old, new):
        print(f"  renamed {line}")


if __name__ == "__main__":
    main()
