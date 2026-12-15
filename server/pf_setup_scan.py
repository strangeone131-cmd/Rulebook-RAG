"""Pathfinder PDF - scan a new book's PDF and work out its layout. No LLM. Used by pf_book_setup.py.

VERSION = "0.3.0"

Changelog
0.3.0 (2026-12-15) before the Bestiary: the heading rules moved to pf_setup_headings.py (file size); a running
      page header that is not the chapter header is skipped, never a heading (running_headers); with chapter
      bookmarks, the chapter header must match two chapter names (the Bestiary's illustration credits do not).
0.2.0 (2026-12-15) after Ultimate Intrigue (most chunks tiny and without a page): a bookmark font must hold a
      fair share of bookmark matches (else it is a table/sidebar font), or be a whole-line capitals heading
      ("caps"); a font used at two bookmark depths takes the shallower one instead of being dropped; styles that
      repeat one text ("CHAPTER 1") are no headings; the chapter header keeps its names; lines without letters
      (page numbers) never make a heading style.
0.1.0 (2026-12-15) first version. From the PDF alone: page labels (what a viewer shows), each page's lines with
      their fonts, the page offset (bare page numbers in the TEXT layer at the top or bottom of a page, compared
      with the page label; never read from the image), the body font, the running chapter header, the heading
      fonts and their levels (from the PDF's bookmarks; without bookmarks: by size), the bold lead-in font,
      decorative fonts to skip, drop capitals. The result is a "layout" for pf_chunk.py. layout() looks only at
      the pages it is told to keep (the rules pages, once the LLM has sorted them), so covers, credits, sheets
      and adverts never shape it. Without bookmarks the heading guess by size leaves out big decorative fonts,
      table titles and rare styles.
"""
import collections
import re

import pymupdf

from pf_setup_headings import (NOT_HEADING, bookmark_levels, bucket, font_lines, headings_by_size,  # noqa: F401
                               headings_from_bookmarks, is_caps, more_headings, norm, to_ranges)

VERSION = "0.3.0"
EDGE = 5                                    # lines looked at, top and bottom, for page numbers and headers
NUM = re.compile(r"^(\d{1,3})(?:\1)?$")     # "92", or "9292" (printed twice)
CHAPTER_PREFIX = re.compile(r"^(?:chapt?er\s+\d+|appendix\s+\d+|part\s+\d+)\s*[-–—:.]?\s*", re.I)


def chapter_name(title: str) -> str:
    """"Chapter 8 - Combat" -> "Combat"; "Appendix 2: Conditions" -> "Conditions"."""
    return CHAPTER_PREFIX.sub("", title).strip() or title.strip()


# ---------- reading the PDF ----------

def scan(pdf_path) -> dict:
    doc = pymupdf.open(pdf_path)
    flags = pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_DEHYPHENATE
    pages = []
    for i in range(doc.page_count):
        page = doc[i]
        lines = []
        for bno, block in enumerate(page.get_text("dict", flags=flags)["blocks"]):
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = " ".join("".join(s["text"] for s in spans).replace("\xad", "").split())
                lines.append({"font": spans[0]["font"], "size": round(spans[0]["size"], 2), "text": text,
                              "spans": [(s["font"], round(s["size"], 2), len(s["text"].strip())) for s in spans],
                              "block": bno})
        pages.append({"pos": i + 1, "label": page.get_label() or str(i + 1), "lines": lines,
                      "chars": sum(len(l["text"]) for l in lines), "images": len(page.get_images())})
    return {"pages": pages, "toc": doc.get_toc(), "meta": doc.metadata or {}, "count": doc.page_count}


def edge(page: dict) -> list[dict]:
    ls = page["lines"]
    return ls[:EDGE] + ls[-EDGE:] if len(ls) > 2 * EDGE else ls


# ---------- page offset ----------

def find_offset(pages: list[dict]) -> dict:
    """printed = label + offset, from bare numbers at the page edges (text layer). Returns the best offset,
    how many pages agree, how many pages had a number, and a sample page for the user's check."""
    diffs, seen, sample = collections.Counter(), 0, {}
    for p in pages:
        if not p["label"].isdigit():
            continue
        nums = {int(m.group(1)) for l in edge(p) if (m := NUM.match(l["text"].replace(" ", "")))}
        if not nums:
            continue
        seen += 1
        for n in nums:
            d = n - int(p["label"])
            diffs[d] += 1
            sample.setdefault(d, []).append(p["pos"])
    if not diffs:
        return {"offset": None, "agree": 0, "pages_with_number": 0}
    d, c = diffs.most_common(1)[0]
    return {"offset": d, "agree": c, "pages_with_number": seen, "sample_pages": sample[d],
            "others": dict(diffs.most_common(4)[1:])}


# ---------- fonts ----------

def body_style(pages: list[dict]) -> tuple[str, float]:
    chars = collections.Counter()
    for p in pages:
        for l in p["lines"]:
            for font, size, n in l["spans"]:
                chars[(font, bucket(size))] += n
    return chars.most_common(1)[0][0]


def running_headers(pages: list[dict], body: tuple) -> set:
    """Styles of a running page header that is not the chapter header (Bestiary: "Demon, Dretch–Demon, Glabrezu"
    at the top of every page): its lines with letters sit at the page edge (>= 80%), on >= 30% of the pages,
    and repeat (each text on 1.5 pages or more on average) or are mostly ranges with a dash ("Cat–Cave Fisher":
    75% in the Bestiary). Such lines are skipped, never headings. A creature's name at the top of its page
    neither repeats nor holds a dash, so it stays a heading."""
    at_edge, total, texts, on_pages = (collections.Counter(), collections.Counter(),
                                       collections.defaultdict(set), collections.defaultdict(set))
    for p in pages:
        edges = {id(l) for l in edge(p)}
        for l in p["lines"]:
            if not re.search(r"[A-Za-z]", l["text"]):
                continue
            key = (l["font"], bucket(l["size"]))
            total[key] += 1
            if id(l) in edges:
                at_edge[key] += 1
                texts[key].add(l["text"])
                on_pages[key].add(p["pos"])
    dash = {k: sum(bool(re.search(r"[–—]", t)) for t in ts) / len(ts) for k, ts in texts.items() if ts}
    return {k for k in total if k != body and at_edge[k] >= 0.8 * total[k] and len(on_pages[k]) >= 0.3 * len(pages)
            and (len(on_pages[k]) >= 1.5 * len(texts[k]) or dash.get(k, 0) >= 0.5)}


def chapter_style(pages: list[dict], toc: list) -> dict | None:
    """The running chapter header: a style seen at the page edge on many pages, holding a few repeated names
    that look like the chapters in the bookmarks. None when there is no such header. With chapter bookmarks,
    at least two of its names must match them (Bestiary: the illustration credits repeat at the page edge too)."""
    names = {norm(chapter_name(t)) for lvl, t, _ in toc if lvl == 1}
    by_style = collections.defaultdict(lambda: collections.defaultdict(set))
    for p in pages:
        for l in edge(p):
            t = re.sub(r"\s*\d+$", "", l["text"]).strip()
            if 3 <= len(t) <= 40 and re.search(r"[A-Za-z]", t):
                by_style[(l["font"], bucket(l["size"]))][t].add(p["pos"])
    best, best_score = None, 0
    for style, texts in by_style.items():
        rep = {t: ps for t, ps in texts.items() if len(ps) >= 3}
        cover = sum(len(ps) for ps in rep.values())
        if len(rep) < 2 or cover < 0.25 * len(pages):
            continue
        if max(len(ps) for ps in rep.values()) > 0.6 * cover:      # one text everywhere: the book's name
            continue
        matches = sum(1 for t in rep if norm(t) in names or any(norm(t) in n or n in norm(t) for n in names if n))
        if names and matches < 2:
            continue
        score = cover * (1 + matches)
        if score > best_score:
            best, best_score = (style, sorted(rep, key=lambda t: min(rep[t]))), score
    if not best:
        return None
    (font, size), found = best
    return {"style": {"font": font, "min": size - 0.5, "max": size + 0.5}, "names": found}


def runin(pages: list[dict], body: tuple) -> dict | None:
    """The bold lead-in ("Benefit: ...", "Grappled: ..."): a non-body font at about body size that starts a
    line ending in ":" and is followed by body text on the same line."""
    found, sizes = collections.Counter(), collections.defaultdict(list)
    for p in pages:
        for l in p["lines"]:
            s = l["spans"]
            if (len(s) >= 2 and s[0][0] != body[0] and abs(s[0][1] - body[1]) <= 0.6
                    and re.match(r"^[A-Z][^:]{1,60}:", l["text"]) and any(f == body[0] for f, _, _ in s[1:])):
                found[s[0][0]] += 1
                sizes[s[0][0]].append(s[0][1])
    if not found:
        return None
    font, n = found.most_common(1)[0]
    return {"font": font, "max_size": round(max(sizes[font]) + 0.1, 2), "count": n} if n >= 5 else None


def decorative(pages: list[dict], body: tuple, used: set) -> list[dict]:
    """Very big fonts that are neither headings nor the chapter header (titles on art, pull quotes, chapter
    numbers): skipped. Medium-big fonts (box and table titles) are kept as text: dropping text is worse."""
    keys = set()
    for p in pages:
        for l in p["lines"]:
            key = (l["font"], bucket(l["size"]))
            if l["size"] >= 2.0 * body[1] and len(l["text"]) > 2 and not any(
                    f == key[0] and abs(s - key[1]) <= 0.6 for f, s in used):     # never near a heading size
                keys.add(key)
    out = []
    for font, size in sorted(keys):
        if out and out[-1]["font"] == font and size - 0.26 <= out[-1]["max"] + 0.01:
            out[-1]["max"] = round(size + 0.26, 2)
        else:
            out.append({"font": font, "min": round(size - 0.26, 2), "max": round(size + 0.26, 2)})
    return out


def dropcap_min(pages: list[dict], body: tuple) -> float:
    big = [l["size"] for p in pages for l in p["lines"]
           if len(l["text"]) <= 2 and l["text"][:1].isalpha() and l["size"] >= 2.5 * body[1]]
    return round(min(big) - 0.5, 1) if len(big) >= 3 else 99


def layout(scan_: dict, keep: set | None = None) -> tuple[dict, dict]:
    """The layout for pf_chunk.py, and what was found (for the report). keep: the page positions to look at."""
    pages = [p for p in scan_["pages"] if keep is None or p["pos"] in keep]
    scan_ = {**scan_, "pages": pages}
    body = body_style(pages)
    chap = chapter_style(pages, scan_["toc"])
    lines = font_lines(pages)
    if scan_["toc"]:
        heads = headings_from_bookmarks(bookmark_levels(scan_, body), lines, body)
        how = "bookmarks"
    else:
        heads, how = [], "sizes"
    chap_key = (chap["style"]["font"], bucket((chap["style"]["min"] + chap["style"]["max"]) / 2)) if chap else None
    headers = running_headers(pages, body) - {chap_key}
    avoid = ({chap_key} if chap_key else set()) | headers
    heads = [h for h in heads if (h["font"], h["size"]) not in avoid]
    if not heads:
        big = {(l["font"], bucket(l["size"])) for p in pages for l in p["lines"] if l["size"] >= 2.0 * body[1]}
        heads, how = headings_by_size(pages, body, avoid | big), "sizes"
    else:
        heads += more_headings(pages, body, heads, avoid, lines)
    lead = runin(pages, body)
    used = {(h["font"], h["size"]) for h in heads} | ({chap_key} if chap_key else set()) | headers
    skip = decorative(pages, body, used) + [{"font": f, "min": round(s - 0.26, 2), "max": round(s + 0.26, 2),
                                             "why": "running header"} for f, s in sorted(headers)]
    out = {"headings": to_ranges(heads), "skip": skip, "dropcap_min_size": dropcap_min(pages, body)}
    if chap:     # with its names: only a line holding a chapter's name starts a chapter (not "XP 153,")
        out["chapter"] = chap["style"] | {"names": chap["names"]}
    if lead:
        out["runin_font"], out["runin_max_size"] = lead["font"], lead["max_size"]
    found = {"body": body, "chapter": chap, "headings": heads, "headings_from": how, "runin": lead,
             "running_headers": sorted(headers)}
    return out, found
