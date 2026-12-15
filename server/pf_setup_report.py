"""Pathfinder PDF - the setup report, the comparison with hand-made settings, and the approve step (page check by
the user, then index and score). Used by pf_book_setup.py. No LLM.

VERSION = "0.3.1"

Changelog
0.3.1 (2026-12-15) --auto: the rules-share check leaves out ADVENTURE pages (adventure path volumes).
0.3.0 (2026-12-15) --auto: a quality check after indexing (pages and sizes of the rule chunks); a book that fails
      is taken out again (pf_remove_book.py) and waits, its draft kept. Also fails at > 5% of chunks titled
      without letters (UI's second load: 194 chunks named by page numbers).
0.2.0 (2026-12-15) --approve --auto: no questions; indexes only when the offset is sure (the user's choice for the
      automatic loader, data/pdfs/load_new_pdfs.sh), else exits 3 and leaves the draft for the page check.
0.1.0 (2026-12-15) first version.
"""
import json
import subprocess
import sys
from pathlib import Path

import pymupdf

import pf_common as pc
from pf_index import parse_ranges

VERSION = "0.3.1"
CODE = Path(__file__).resolve().parent


def ranges(nums: list[int]) -> str:
    out, start, prev = [], None, None
    for n in sorted(nums):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}-{prev}" if prev > start else str(start))
            start = prev = n
    if start is not None:
        out.append(f"{start}-{prev}" if prev > start else str(start))
    return ", ".join(out)


def ranges_of(nums) -> str:
    return ranges(list(nums)) or "-"


# ---------- the report ----------

def runs(pages: list[dict]) -> list[tuple[str, str, str, str]]:
    """Consecutive pages of the same kind: (first label, last label, kind, first words of the first page)."""
    out = []
    for p in pages:
        words = " ".join(l["text"] for l in p["lines"] if len(l["text"]) > 3 and not l["text"].isdigit())[:60]
        if out and out[-1][2] == p["kind"]:
            out[-1] = (out[-1][0], p["label"], p["kind"], out[-1][3])
        else:
            out.append((p["label"], p["label"], p["kind"], words))
    return out


def report(s: dict, pages: list[dict], found: dict, doubts: list[str]) -> str:
    off = s["setup"]["offset_check"]
    rules = parse_ranges(s["rules_pages"]) if s["rules_pages"] else []
    L = [f"# {s['title']} - setup report ({s['book']})", "",
         f"- PDF: {s['pdf']} ({len(pages)} pages); kind {s['kind']}; printing {s['printing'] or '-'}",
         f"- Page offset: {s['page_offset'] if s['page_offset'] is not None else 'NOT FOUND - your page check decides'}"
         f" (printed = viewer + offset; {off['agree']} of {off['pages_with_number']} numbered pages agree)",
         f"- Rules pages: {len(rules)} - {s['rules_pages'] or '(none)'}",
         f"- Page kinds: {', '.join(f'{k} {v}' for k, v in sorted(s['setup']['page_kinds'].items()))}", "",
         "## Pages, in runs", "| viewer pages | kind | starts with |", "|---|---|---|"]
    for a, b, kind, words in runs(pages):
        L.append(f"| {a if a == b else f'{a}-{b}'} | {kind} | {words.replace('|', '/')} |")
    L += ["", "## Chapters", "| chapter | type |", "|---|---|"]
    L += [f"| {n} | {t} |" for n, t in s["chapter_types"].items()]
    lay = s["layout"]
    L += ["", "## Layout (for pf_chunk.py)", f"- body text: {found['body'][0]} {found['body'][1]}",
          f"- chapter header: {lay['chapter']['font']} {lay['chapter']['min']}-{lay['chapter']['max']}" if lay.get("chapter")
          else "- chapter header: none found; chapters come from the bookmarks' page list",
          f"- headings (from {found['headings_from']}):"]
    for h in sorted(found["headings"], key=lambda h: (h["level"], -h["size"])):
        L.append(f"  - level {h['level']}: {h['font']} {h['size']} ({h['count']}x{', no bookmark' if h.get('extra') else ''})"
                 f" e.g. {'; '.join(h['examples'][:3])}")
    L.append(f"- bold lead-in: {lay.get('runin_font', 'none')} (up to {lay.get('runin_max_size', '-')})")
    L.append(f"- big decorative fonts skipped: {len(lay['skip'])}; drop capitals from size {lay['dropcap_min_size']}")
    warn = []
    if found["headings_from"] == "sizes":
        warn.append("No usable bookmarks: the heading fonts and levels are GUESSED from font sizes. Search works,"
                    " but rule titles may be rougher; the test questions show it.")
    if not found["headings"]:
        warn.append("No heading fonts found: the text is cut into pieces of about 6,000 characters instead of rules.")
    if not lay.get("chapter") and not s.get("chapters"):
        warn.append("No chapters found (no running header, no bookmarks): every rule gets its type from its own text.")
    if s["page_offset"] is None:
        warn.append("No page numbers in the text layer: the offset comes from your page check alone.")
    L += ["", "## Warnings", *(f"- {w}" for w in warn or ["(none)"]),
          "", "## Pages to look at", *(f"- {d}" for d in doubts[:40] or ["(none)"]), "",
          "## Next", "If the rules pages above look right, run the approve step (page check, then indexing):",
          f"    env/bin/python code/pf_book_setup.py --approve books/drafts/{s['book']}.json"]
    return "\n".join(L) + "\n"


# ---------- comparison with hand-made settings ----------

def compare(d: dict, h: dict) -> None:
    a, b = set(parse_ranges(d["rules_pages"] or "")), set(parse_ranges(h["rules_pages"]))
    print("\n===== COMPARISON with the hand-made settings =====")
    print(f"offset: draft {d['page_offset']} | hand {h['page_offset']}")
    print(f"rules pages: draft {len(a)} | hand {len(b)} | both {len(a & b)}")
    print(f"  only in the draft: {ranges_of(a - b)}")
    print(f"  only by hand:      {ranges_of(b - a)}")
    dl, hl = d["layout"], h.get("layout", {})
    print(f"chapter header: draft {dl.get('chapter')} | hand {hl.get('chapter')}")
    print(f"lead-in: draft {dl.get('runin_font')} {dl.get('runin_max_size')} | hand {hl.get('runin_font')} {hl.get('runin_max_size')}")
    for name, lay in (("draft", dl), ("hand", hl)):
        print(f"headings, {name}:")
        for x in lay.get("headings", []):
            print(f"   level {x['level']}: {x['font']} {x['min']}-{x['max']}")
    diff = {k: (v, h.get('chapter_types', {}).get(k)) for k, v in d["chapter_types"].items()
            if v != h.get("chapter_types", {}).get(k)}
    print(f"chapter types that differ (draft, hand): {diff or 'none'}")


# ---------- approve: page check, then index and score ----------

def ask(q: str) -> str:
    print(q, end=" ", flush=True)
    return input().strip()


NEEDS_CHECK = 3          # exit code of --approve --auto when the book is left for the user's page check


def approve_auto(s: dict, data: Path, rules: list[int]) -> None:
    """No questions (the user, 2026-12-15: page check only when unsure). Index only when the scan's offset is sure
    (printed numbers agree on >= 20 pages and >= 60% of numbered pages: page_offset is then set in the draft), the
    rules pages are a fair share of the book, and the id is free. Otherwise exit NEEDS_CHECK and leave the draft."""
    kinds = s["setup"]["page_kinds"]
    total = sum(kinds.values()) - kinds.get("ADVENTURE", 0)       # adventure pages are left out on purpose
    why = ("the page offset is not sure (too few printed page numbers agree)" if s["page_offset"] is None else
           f"only {len(rules)} of {total} non-adventure pages were sorted as rules" if len(rules) < 0.3 * total else
           "no rules pages" if not rules else
           f"books/{s['book']}.json exists already (another book with this id?)"
           if (data / "books" / f"{s['book']}.json").is_file() else "")
    if why:
        print(f"\nNEEDS YOUR CHECK: {s['book']} not indexed - {why}.", flush=True)
        sys.exit(NEEDS_CHECK)
    s["notes"] += f" Offset {s['page_offset']} taken automatically (sure from the printed page numbers; no page check)."
    final = data / "books" / f"{s['book']}.json"
    final.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved books/{final.name} (offset {s['page_offset']}, automatic). Indexing ...", flush=True)
    subprocess.run([sys.executable, str(CODE / "pf_index.py"), str(final), "--force"], check=True)
    bad = quality_problem(s["book"])
    if bad:
        import pf_remove_book as rb
        con = pc.connect()
        rb.remove(con, s["book"])
        con.close()
        rb.move_settings(s["book"], with_drafts=False)       # the draft stays: the book waits for Claude
        subprocess.run([sys.executable, str(CODE / "pf_links.py")], check=True)
        print(f"\nNEEDS YOUR CHECK: {s['book']} failed the quality check and was taken out again - {bad}. "
              "Its draft stays in books/drafts/; tell Claude.", flush=True)
        sys.exit(NEEDS_CHECK)
    subprocess.run([sys.executable, str(CODE / "pf_score.py")], check=False)
    print(f"\nDONE: {s['book']} is indexed.", flush=True)


def quality_problem(book: str) -> str:
    """After indexing: '' if the book's rule chunks look sound, else what is wrong. Limits (2026-12-15): at most
    5% of chunks without a page (citations need it) and at most 35% under 200 characters (rules cut to bits).
    The Core Rulebook: 1% and 12%; Ultimate Intrigue's first, bad index: 77% and 82%."""
    con = pc.connect()
    n, no_page, small, no_name = con.execute(
        "SELECT count(*), sum(start_page IS NULL), sum(length(text) < 200), "
        "sum(title NOT GLOB '*[A-Za-z]*') FROM chunks WHERE book=? AND level != 9", (book,)).fetchone()
    con.close()
    print(f"quality check {book}: {n} chunks, {no_page or 0} without a page, {small or 0} under 200 characters, "
          f"{no_name or 0} titled without letters", flush=True)
    if not n:
        return "no rule chunks"
    if (no_name or 0) > 0.05 * n:
        return f"{no_name} of {n} chunks have a title without letters (page numbers taken as headings?)"
    if (no_page or 0) > 0.05 * n:
        return f"{no_page} of {n} chunks have no page"
    if (small or 0) > 0.35 * n:
        return f"{small} of {n} chunks are under 200 characters"
    return ""


def approve(draft_path: Path, auto: bool = False) -> None:
    s = json.loads(draft_path.read_text(encoding="utf-8"))
    data = pc.data_dir()
    rules = parse_ranges(s["rules_pages"])
    print(f"Book {s['book']}: {s['title']}\n  {len(rules)} rules pages: {s['rules_pages']}\n"
          f"  proposed page offset: {s['page_offset']}\n  report: books/drafts/{s['book']}_setup_report.md", flush=True)
    if auto:
        return approve_auto(s, data, rules)
    doc = pymupdf.open(data / s["pdf"])
    labels = {doc[i].get_label() or str(i + 1): i for i in range(doc.page_count)}
    check = rules[len(rules) // 2]
    words = next((l for l in doc[labels[str(check)]].get_text("text").splitlines()
                  if len(l.strip()) > 15 and not l.strip().isdigit()), "").strip()[:70]
    print(f"\nPAGE CHECK: open the PDF ({Path(s['pdf']).name}) in your PDF viewer and go to page {check}\n"
          f"(type {check} in the viewer's page box). Near its top it reads: \"{words}\"", flush=True)
    got = ask("What page number is PRINTED on that page? (Enter alone = stop)")
    if not got.isdigit():
        sys.exit("Stopped: nothing changed.")
    offset = int(got) - check
    if s["page_offset"] is not None and offset != s["page_offset"]:
        print(f"Your answer gives offset {offset}; the scan proposed {s['page_offset']}.")
        if ask(f"Use offset {offset}? [y/n]").lower() != "y":
            sys.exit("Stopped: nothing changed. Check the page again, or tell Claude.")
    s["page_offset"] = offset
    s["notes"] += f" Page check: viewer {check} = printed {got} (offset {offset})."
    final = data / "books" / f"{s['book']}.json"
    if final.is_file() and ask(f"books/{final.name} exists already. Replace it? [y/n]").lower() != "y":
        sys.exit("Stopped: nothing changed.")
    final.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved books/{final.name} (offset {offset}).", flush=True)
    if ask("Index the book now? It takes about 10-15 minutes for a big book. [y/n]").lower() != "y":
        print(f"Later: env/bin/python code/pf_index.py {final} --force")
        return
    subprocess.run([sys.executable, str(CODE / "pf_index.py"), str(final), "--force"], check=True)
    subprocess.run([sys.executable, str(CODE / "pf_score.py")], check=False)
    print(f"\nDONE: {s['book']} is indexed. Ask about it in the window (app\\Pathfinder rules.bat).")
