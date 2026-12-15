"""Pathfinder PDF - set up a new book by itself: scan the PDF, let the local LLM sort the pages, draft the book's
settings and a short report; then, after one page check by the user, index the book and score the tests.

VERSION = "0.1.3"

Changelog
0.1.3 (2026-12-15) a numbered volume ("Series - 05 - Title.pdf") takes its id from a sibling volume already set up
      (WOTR -> WOTR5) instead of the model (the model gave WR and WAR for volumes 3 and 5).
0.1.2 (2026-12-15) a model-proposed id that another PDF already has gets 2, 3, ... added (adventure path volumes).
      New page label ADVENTURE (the user: from adventure paths index only new rules, monsters and items; the
      adventure is kept apart): never indexed; its pages are listed in the settings as "adventure_pages" for a
      later, separate adventure index (data/design/later_adventure.md).
0.1.1 (2026-12-15) --approve <draft> --auto (no questions; see pf_setup_report.py 0.2.0), for data/pdfs/load_new_pdfs.sh.
0.1.0 (2026-12-15) first version (the server's own model, not a person, should do this work). pf_setup_scan.py finds the
      layout and offset (no LLM); the LLM (the server's router, pf_answer.chat) gives each page one word (RULES,
      STORY, FRONT, INDEX, SHEET, ADVERT, LICENSE, ART, OTHER), a type for each chapter and, if not given, the
      book's short id. Writes books/drafts/<ID>.json and books/drafts/<ID>_setup_report.md in the data folder
      (drafts sit apart: pf_links.py reads every books/*.json). Code decides first where it can: near-empty
      pages are ART, the Open Game License text is LICENSE, and a bookmark section named contents, credits,
      index, license or character sheet decides the page. Without bookmarks, "Conditions" sections are found
      by their heading text (the plain-PDF test found 5 linked terms instead of 40 without this).

Usage (from the Pathfinder folder; on the server: env/bin/python):
    python code/pf_book_setup.py "pdfs/<file>.pdf" [--id APG] [--kind supplement]     draft + report
    python code/pf_book_setup.py --approve books/drafts/<ID>.json                       page check, index, score
    python code/pf_book_setup.py "pdfs/<file>.pdf" --id TEST --compare books/core_rulebook.json   test vs hand settings
    ... --ignore-bookmarks     test: act as for a plain PDF without bookmarks
    python code/pf_book_setup.py --approve books/drafts/<ID>.json --auto                no questions (exit 3 = check)
"""
import argparse
import collections
import json
import re
import sys
from datetime import date
from pathlib import Path

import pf_answer as pa
import pf_common as pc
import pf_setup_scan as sc
from pf_setup_report import approve, compare, ranges, report   # report text, comparison, approve step

VERSION = "0.1.3"
LABELS = ["RULES", "ADVENTURE", "STORY", "FRONT", "INDEX", "SHEET", "ADVERT", "LICENSE", "ART", "OTHER"]
TYPES = ["rule", "race", "class", "archetype", "skill", "feat", "trait", "equipment", "combat", "magic", "spell",
         "gm", "environment", "npc", "magic item", "monster", "appendix"]
TERM_TITLES = ["Darkvision", "Low-Light Vision", "Blindsense", "Blindsight", "Concealment", "Cover", "Invisibility"]
PAGE_PROMPT = (
    "You sort the pages of a tabletop role-playing game rulebook (Pathfinder). Answer with ONE word only:\n"
    "RULES = game rules of any kind: rules text, classes, races, archetypes, feats, spells, skills, equipment, magic "
    "items, monsters, tables, GM advice, sidebars that explain rules. In an adventure: only the parts that "
    "present NEW rules for any game (a bestiary of new monsters, new items, spells, feats, traits)\n"
    "ADVENTURE = the text of a published adventure or module: its plot, encounters, rooms and areas, read-aloud "
    "text, the NPCs and monsters met in it (even with stat blocks), treasure found, maps, places of the setting\n"
    "STORY = fiction or a story, no rules\nFRONT = cover, title page, credits, table of contents, foreword, introduction "
    "about the book's making\nINDEX = the book's own index (terms with page numbers)\nSHEET = character sheet or "
    "blank form\nADVERT = advertisement\nLICENSE = Open Game License or legal text\nART = mostly a picture, almost "
    "no text\nOTHER = anything else")
TYPE_PROMPT = ("You are given the chapter names of a Pathfinder rulebook. For each, choose the one type that fits "
               f"best from: {', '.join(TYPES)}. Answer with JSON only: {{\"<chapter name>\": \"<type>\", ...}}")
SECTION_KINDS = [(r"contents", "FRONT"), (r"credits", "FRONT"), (r"\bindex\b", "INDEX"),
                 (r"licen[sc]e", "LICENSE"), (r"character sheet", "SHEET")]
ID_PROMPT = ("Give the usual short abbreviation of this Pathfinder Roleplaying Game book, 2 to 5 capital letters "
             "(e.g. Core Rulebook = CRB, Advanced Player's Guide = APG, Ultimate Magic = UM). Answer with the "
             "abbreviation only.")


# ---------- the LLM steps ----------

def llm() -> tuple[str, dict]:
    cfg = pa.settings()
    url, st = pa.find_router(cfg)
    if st == "OK":
        st = pa.ensure_loaded(url, cfg)
    if st != "OK":
        sys.exit(f"REFUSED: the model is not ready ({st}).")
    return url, cfg


def classify_pages(url: str, cfg: dict, pages: list[dict], toc: list) -> None:
    """Each page gets p["kind"]: one word from LABELS (code first for near-empty pages)."""
    marks = sorted((pos, title) for lvl, title, pos in toc if lvl <= 2)
    for n, p in enumerate(pages, 1):
        section = next((t for pos, t in reversed(marks) if pos <= p["pos"]), "")
        p["section"] = section
        by_section = next((k for pat, k in SECTION_KINDS if re.search(pat, section, re.I)), None)
        if p["chars"] < 80:
            p["kind"] = "ART"
        elif re.search(r"open game license version", " ".join(l["text"] for l in p["lines"]), re.I):
            p["kind"] = "LICENSE"
        elif by_section:
            p["kind"] = by_section
        else:
            text = "\n".join(l["text"] for l in p["lines"])[:1500]
            try:
                r = pa.chat(url, cfg, PAGE_PROMPT, f"Bookmark section: {section or '-'}\nPage text:\n{text}", 5)
                word = re.sub(r"[^A-Z]", "", r["text"].upper().split()[0]) if r["text"].strip() else ""
            except Exception as e:
                word = ""
                print(f"  page {p['label']}: LLM error {e}", flush=True)
            p["kind"] = word if word in LABELS else "OTHER"
        if n % 50 == 0:
            print(f"  {n} of {len(pages)} pages sorted", flush=True)


def chapter_types(url: str, cfg: dict, names: list[str]) -> dict:
    if not names:
        return {}
    try:
        r = pa.chat(url, cfg, TYPE_PROMPT, "\n".join(names), 600)
        got = json.loads(re.search(r"\{.*\}", r["text"], re.S).group(0))
    except Exception:
        got = {}
    return {n: (got.get(n) if got.get(n) in TYPES else "rule") for n in names}


def book_id(url: str, cfg: dict, title: str, file: str) -> str:
    try:
        r = pa.chat(url, cfg, ID_PROMPT, f"Title: {title}\nFile name: {file}", 10)
        bid = re.sub(r"[^A-Z0-9]", "", r["text"].upper())[:6]
    except Exception:
        bid = ""
    return bid if re.fullmatch(r"[A-Z][A-Z0-9]{1,5}", bid) else "BOOK"


# ---------- the draft ----------

def term_sections(s: dict, found: dict, keep: set) -> dict:
    """Sections whose entries are terms (conditions): from the bookmarks, else from heading lines on rules pages."""
    out = {t: "condition" for lvl, t, _ in s["toc"] if re.search(r"\bconditions$", t, re.I)}
    if not out:
        fonts = {(h["font"], h["size"]) for h in found["headings"]}
        out = {l["text"].strip(): "condition" for p in s["pages"] if p["pos"] in keep for l in p["lines"]
               if (l["font"], sc.bucket(l["size"])) in fonts and re.fullmatch(r"(.{0,25}[\s:])?conditions", l["text"].strip(), re.I)}
    return out


def doubtful(pages: list[dict]) -> list[str]:
    out = []
    for i, p in enumerate(pages):
        k = p.get("kind")
        before, after = (pages[i - 1].get("kind") if i else None), (pages[i + 1].get("kind") if i + 1 < len(pages) else None)
        if k == "RULES" and p["chars"] < 500:
            out.append(f"{p['label']}: RULES but little text ({p['chars']} characters)")
        elif k not in ("RULES", "ART") and before == "RULES" and after == "RULES":
            out.append(f"{p['label']}: {k} between two rules pages")
        elif k == "RULES" and re.search(r"index|credits|contents|character sheet|license", p.get("section", ""), re.I):
            out.append(f"{p['label']}: RULES but in the bookmark section '{p['section']}'")
    return out


VOLUME = re.compile(r"^(.+?)\s+-\s+(\d{1,3})\s+-\s")      # "Wrath of the Righteous - 05 - Herald ....pdf"


def series_id(data: Path, file: str) -> str | None:
    """A numbered volume of a series takes the id of a sibling volumes already set up (settings or drafts; the
    id most of them share), with its own number: WOTR (volume 1) -> volume 5 is WOTR5. None when the file is not a numbered volume or no
    sibling is set up yet (then the model proposes the id, as for any book)."""
    m = VOLUME.match(file)
    if not m:
        return None
    bases = []
    for f in sorted((data / "books").glob("*.json")) + sorted((data / "books" / "drafts").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        o = VOLUME.match(Path(d.get("pdf", "")).name)
        if o and o.group(1).lower() == m.group(1).lower() and o.group(2) != m.group(2):
            bases.append(re.sub(r"\d+$", "", d.get("book", "")))
    bases = [b for b in bases if b]
    if not bases:
        return None
    base = collections.Counter(bases).most_common(1)[0][0]     # the id most volumes share
    return f"{base}{int(m.group(2))}"


def free_id(data: Path, bid: str, pdf: str, given: bool) -> str:
    """The id, or, when another PDF already has it (settings or draft), the id with 2, 3, ... added (volumes of
    one series: the model may propose the same id for each). An id the user gave is kept, with a note."""
    def owner(i: str):
        for f in (data / "books" / f"{i}.json", data / "books" / "drafts" / f"{i}.json"):
            if f.is_file():
                return json.loads(f.read_text(encoding="utf-8")).get("pdf")
        return None
    if owner(bid) in (None, pdf):
        return bid
    if given:
        print(f"NOTE: books/{bid}.json already exists for another PDF; give --id to choose another id.", flush=True)
        return bid
    n = 2
    while owner(f"{bid}{n}") not in (None, pdf):
        n += 1
    print(f"NOTE: id {bid} belongs to another PDF; this book is {bid}{n}.", flush=True)
    return f"{bid}{n}"


def draft(args) -> None:
    data = pc.data_dir()
    pdf = (data / args.pdf).resolve()
    if not pdf.is_file():
        sys.exit(f"REFUSED: no PDF at {pdf}")
    print(f"pf_book_setup {VERSION}: scanning {pdf.name} ...", flush=True)
    s = sc.scan(pdf)
    if args.ignore_bookmarks:                      # test: behave as for a plain PDF without bookmarks
        s["toc"] = []
    pages = s["pages"]
    if sum(p["chars"] for p in pages) < 100 * len(pages):
        sys.exit("STOPPED: this PDF has (almost) no text layer - a scan. It needs OCR first (decision D2): tell Claude.")
    off = sc.find_offset(pages)
    title = (s["meta"].get("title") or "").strip() or re.sub(r"^Pathfinder RPG\s*-\s*|\s*\(.*?\)|\.pdf$", "", pdf.name).strip()
    print(f"scanned {len(pages)} pages ({len(s['toc'])} bookmarks); offset {off['offset']} ({off['agree']} of "
          f"{off['pages_with_number']} numbered pages agree). The model sorts the pages (about 1 s a page) ...", flush=True)
    url, cfg = llm()
    bid = args.id or series_id(data, pdf.name) or book_id(url, cfg, title, pdf.name)
    classify_pages(url, cfg, pages, s["toc"])
    keep = {p["pos"] for p in pages if p["kind"] == "RULES"}
    if not keep:
        sys.exit("STOPPED: the model found no rules pages - tell Claude.")
    lay, found = sc.layout(s, keep)
    print(f"layout from the {len(keep)} rules pages: headings from {found['headings_from']}", flush=True)
    chap_names = (found["chapter"]["names"] if found["chapter"]
                  else [sc.chapter_name(t) for lvl, t, _ in s["toc"] if lvl == 1])
    ctypes = chapter_types(url, cfg, chap_names)
    rules = [int(p["label"]) for p in pages if p["kind"] == "RULES" and p["label"].isdigit()]
    printing = re.search(r"(\d+(?:st|nd|rd|th)) Printing", pdf.name, re.I)
    bid = free_id(data, bid, Path(args.pdf).as_posix(), given=bool(args.id))
    settings = {
        "book": bid, "title": title, "pdf": Path(args.pdf).as_posix(),
        "page_offset": off["offset"] if off["agree"] >= 20 and off["agree"] >= 0.6 * off["pages_with_number"] else None,
        "rules_pages": ranges(rules), "printing": printing.group(1) if printing else None,
        "kind": args.kind or ("core" if "core rulebook" in title.lower() else "supplement"), "published": None,
        "notes": f"Drafted by pf_book_setup.py {VERSION} on {date.today()}; the offset is confirmed by the user's "
                 "page check (--approve).",
        "layout": lay, "chapter_types": ctypes,
        "chapters": [] if found["chapter"] else
                    [[sc.chapter_name(t), int(s["pages"][pos - 1]["label"])] for lvl, t, pos in s["toc"]
                     if lvl == 1 and pos >= 1 and s["pages"][pos - 1]["label"].isdigit()],
        "term_sections": term_sections(s, found, keep),
        "term_titles": TERM_TITLES,
        "adventure_pages": ranges([int(p["label"]) for p in pages if p["kind"] == "ADVENTURE" and p["label"].isdigit()]),
        "setup": {"tool": f"pf_book_setup {VERSION}", "offset_check": off,
                  "page_kinds": dict(collections.Counter(p["kind"] for p in pages))},
    }
    (data / "books" / "drafts").mkdir(parents=True, exist_ok=True)
    out = data / "books" / "drafts" / f"{bid}.json"
    out.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    rep = data / "books" / "drafts" / f"{bid}_setup_report.md"
    rep.write_text(report(settings, pages, found, doubtful(pages)), encoding="utf-8")
    print(f"\nDRAFT:  {out}\nREPORT: {rep}\n")
    print(rep.read_text(encoding="utf-8")[:3000])
    if args.compare:
        compare(settings, json.loads((data / args.compare).read_text(encoding="utf-8")))




def main() -> None:
    ap = argparse.ArgumentParser(description="Set up a new book: draft its settings (uses the local LLM).")
    ap.add_argument("pdf", nargs="?", help="the PDF, relative to the data folder (e.g. pdfs/<file>.pdf)")
    ap.add_argument("--id", help="the book's short id (e.g. APG); else the model proposes one")
    ap.add_argument("--kind", choices=["core", "supplement", "errata"])
    ap.add_argument("--compare", help="compare the draft with these settings (relative to the data folder)")
    ap.add_argument("--ignore-bookmarks", action="store_true", help="test: act as if the PDF had no bookmarks")
    ap.add_argument("--approve", help="a draft (relative to the data folder): page check, then index and score")
    ap.add_argument("--auto", action="store_true",
                    help="with --approve: no questions; index only if the offset is sure, else exit 3")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.approve:
        approve(pc.data_dir() / args.approve, auto=args.auto)
    elif args.pdf:
        draft(args)
    else:
        ap.error("give a PDF or --approve")


if __name__ == "__main__":
    main()
