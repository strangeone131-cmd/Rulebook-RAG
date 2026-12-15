"""Pathfinder PDF - shared settings: where the data folder is, and the database layout.

VERSION = "0.4.1"

Changelog
0.4.1 (2026-12-15) data_dir() also finds the data folder two levels up (the code\\server\\ folder of the repository).
0.4.0 (2026-12-15) one database per game (D13): db_path(game) = db/<game>.db, games() lists them.
0.3.0 (2026-12-14) index version 2: tables for rule chunks (+ full-text search on title and text),
      entries (bold lead-in terms), links (cross-references, terms) and same-rule links; books get
      printing, kind and published; precedence settings; token estimate.
0.2.0 (2026-12-14) book terms weigh more: the query also holds each pair of neighbouring words as a
      phrase ("power attack"); is_heading() tells when a line is a rule heading for such a phrase.
0.1.1 (2026-12-14) the query helper leaves out common filler words ("how", "does", "the", ...).
0.1.0 (2026-12-14) first version: data folder lookup, database schema, query helper.

The code never holds private details. It only knows WHERE the data folder is:
the folder named by the environment variable PATHFINDER_DATA, or else the folder
"data" next to this code folder (code\\..\\data).
"""
import os
import re
import sqlite3
from pathlib import Path

VERSION = "0.4.1"

CODE_ROOT = Path(__file__).resolve().parent


def data_dir() -> Path:
    """The data folder: PATHFINDER_DATA if set, else the "data" folder beside the code folder: <install>/code/..
    /data on the server (code is a flat copy there), <project>/code/server/../../data where it is developed."""
    env = os.environ.get("PATHFINDER_DATA")
    if env:
        return Path(env).resolve()
    near = CODE_ROOT.parent / "data"
    return (near if near.is_dir() else CODE_ROOT.parent.parent / "data").resolve()


DEFAULT_GAME = "pathfinder"
GAME_NAME = re.compile(r"^[a-z0-9_]{1,40}$")


def db_path(game: str | None = None) -> Path:
    """A game's database inside the data folder: db/<game>.db (D13: one database file per game, side by side;
    the default game is pathfinder)."""
    return data_dir() / "db" / f"{game or DEFAULT_GAME}.db"


def games() -> list[str]:
    """The games there is a database for (the window's game list)."""
    d = data_dir() / "db"
    return sorted(p.stem for p in d.glob("*.db") if GAME_NAME.match(p.stem)) if d.is_dir() else []


SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    book         TEXT PRIMARY KEY,   -- short id from the book's settings file
    title        TEXT NOT NULL,
    pdf_file     TEXT NOT NULL,      -- file name only
    pdf_sha256   TEXT NOT NULL,
    page_offset  INTEGER NOT NULL,   -- printed page = viewer page + offset
    pages        INTEGER NOT NULL,   -- pages indexed
    tables       INTEGER NOT NULL,   -- tables stored
    tool_version TEXT NOT NULL,
    indexed_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    id           INTEGER PRIMARY KEY,
    book         TEXT NOT NULL,
    file_pos     INTEGER NOT NULL,   -- 1-based position in the PDF file
    viewer_page  TEXT NOT NULL,      -- the PDF's page label (what a viewer shows)
    printed_page INTEGER,            -- viewer page + offset (NULL if the label is not a number)
    text         TEXT NOT NULL,
    UNIQUE (book, file_pos)
);
CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
    text, content='pages', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS tables (
    id           INTEGER PRIMARY KEY,
    book         TEXT NOT NULL,
    file_pos     INTEGER NOT NULL,
    printed_page INTEGER,
    title        TEXT,               -- e.g. "Table 4-6: Knowledge Skill DCs"; NULL if none was found
    text         TEXT NOT NULL,      -- one row per line, cells separated by " | "
    source       TEXT NOT NULL       -- "pdf" (taken from the book) or a website (later step)
);
CREATE VIRTUAL TABLE IF NOT EXISTS tables_fts USING fts5(
    title, text, content='tables', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS chunks (      -- index version 2: one rule (or table) per row
    id           INTEGER PRIMARY KEY,
    book         TEXT NOT NULL,
    chapter      TEXT,                -- from the running header
    section      TEXT,                -- the level-1 heading above it
    title        TEXT NOT NULL,       -- its own heading
    level        INTEGER NOT NULL,    -- 0 chapter intro, 1 section, 2 rule, 3 sub-rule, 9 table
    parent_id    INTEGER,             -- the chunk of the heading above it
    type         TEXT NOT NULL,       -- spell, feat, condition, table, rule, ...
    start_page   INTEGER,             -- printed pages
    end_page     INTEGER,
    text         TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    title, text, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS entries (     -- bold lead-in terms: "Blinded: The creature cannot see..."
    id           INTEGER PRIMARY KEY,
    book         TEXT NOT NULL,
    chunk_id     INTEGER NOT NULL,
    term         TEXT NOT NULL,
    kind         TEXT NOT NULL,       -- "entry", or a term kind from the book settings ("condition", ...)
    page         INTEGER,
    text         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (       -- rebuilt over all books by pf_links.py
    from_chunk   INTEGER NOT NULL,
    to_chunk     INTEGER,             -- the chunk pointed to (cross-reference)
    to_entry     INTEGER,             -- or the term's entry (term map)
    kind         TEXT NOT NULL,       -- "xref" or "term"
    detail       TEXT                 -- the words that made the link
);
CREATE TABLE IF NOT EXISTS rule_links (  -- the same rule in two books
    chunk_a      INTEGER NOT NULL,    -- the higher-ranked entry (precedence)
    chunk_b      INTEGER NOT NULL,
    relation     TEXT NOT NULL,       -- "replaces", "adds_to" or "same_rule"
    status       TEXT NOT NULL        -- "auto" or "set" (from data\\rule_overrides.json)
);
"""

BOOK_COLUMNS = {"printing": "TEXT", "kind": "TEXT", "published": "TEXT"}


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open (and if needed create) the database."""
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(books)")}
    for col, kind in BOOK_COLUMNS.items():
        if col not in have:
            con.execute(f"ALTER TABLE books ADD COLUMN {col} {kind}")
    return con


def tokens(text: str) -> int:
    """Rough token count (about 4 characters a token) for the context budget."""
    return len(text) // 4 + 1


DEFAULT_PRECEDENCE = {"kind_order": ["errata", "supplement", "core"], "book_order": []}


def precedence() -> dict:
    """The precedence setting (data\\precedence.json): which entry of the same rule is shown first.
    Advice only: the GM has the final say."""
    path = data_dir() / "precedence.json"
    if path.is_file():
        import json
        return {**DEFAULT_PRECEDENCE, **json.loads(path.read_text(encoding="utf-8"))}
    return DEFAULT_PRECEDENCE


def book_rank(book: str, kind: str | None, published: str | None, prec: dict) -> tuple:
    """Sort key: books named in book_order first (in that order), then by kind_order, then newest."""
    order = prec.get("book_order", [])
    kinds = prec.get("kind_order", [])
    b = order.index(book) if book in order else len(order)
    k = kinds.index(kind) if kind in kinds else len(kinds)
    date = published or ""
    return (b, k, "".join(chr(0x10FFFF - ord(c)) for c in date))  # newest first


FILLER_WORDS = set("""
a an the and or but if of to in on at by for with from as into onto about over under up down out off
is are was were be been being am do does did done can could may might must shall should will would
how what when where which who whom whose why that this these those there here it its i me my we our
you your he him his she her they them their than then so not no yes any some all each every
work works get gets got use used using have has had
""".split())


def query_terms(question: str) -> tuple[list[str], list[str]]:
    """The words worth searching for (filler words left out, unless nothing else is left)
    and each pair of neighbouring kept words, e.g. "total defense", "power attack"."""
    words = re.findall(r"\w+", question.lower())
    kept = list(dict.fromkeys(w for w in words if w not in FILLER_WORDS)) or words
    pairs = list(dict.fromkeys(f"{a} {b}" for a, b in zip(kept, kept[1:])))
    return kept, pairs


def fts_query(question: str) -> str:
    """Turn free text into a safe FTS5 query: every word and word pair quoted, joined with OR.

    Ranking (bm25) then puts pages holding more of the words, rarer words and the exact
    word pairs (the book's terms, such as "power attack") first.
    """
    words, pairs = query_terms(question)
    return " OR ".join(f'"{t}"' for t in pairs + words)


def is_heading(line: str, term: str) -> bool:
    """True when the line is a rule heading for the term: it starts with the term and then
    ends, or goes on with "(" or ":" (e.g. "Power Attack (Combat)", "Flurry of Blows (Ex):"),
    or is a short line with nothing joined to the term."""
    low = line.strip().lower()
    if not low.startswith(term):
        return False
    rest = low[len(term):]
    return rest == "" or rest[0] in "(:" or (len(low) <= 40 and not rest[0].isalnum())
