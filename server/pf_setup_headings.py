"""Pathfinder PDF - which fonts are headings, and at which level. No LLM. Used by pf_setup_scan.py (moved out of
it on 2026-12-15 for file size; pf_setup_scan imports everything from here).

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-15) moved from pf_setup_scan.py 0.2.0 unchanged; NOT_HEADING also leaves out a stat block's
      challenge rating line ("CR 13", "CR 1/2": Bestiary), which belongs in the creature's text.
"""
import collections
import math
import re

VERSION = "0.1.0"
NOT_HEADING = r"^(Table\b|Diagram\b|CR\s+[\d/]+$)"    # tables and diagrams are stored apart; "CR 13" is text


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def bucket(size: float) -> float:
    """Font sizes in steps of 0.5 (12.0, 12.5, ...), rounded half up."""
    return math.floor(size * 2 + 0.5) / 2


def is_caps(text: str) -> bool:
    """A heading in capitals ("INSECT SPIES, GREATER"): at least 3 letters, none lower case."""
    return len(re.sub(r"[^A-Za-z]", "", text)) >= 3 and text == text.upper()


def font_lines(pages: list[dict]) -> dict:
    """For each (font, size bucket): its lines, its whole-line capital lines, and how many different texts."""
    out = collections.defaultdict(lambda: {"lines": 0, "caps": 0, "texts": set()})
    for p in pages:
        for l in p["lines"]:
            o = out[(l["font"], bucket(l["size"]))]
            o["lines"] += 1
            o["texts"].add(l["text"])
            if len({f for f, _, _ in l["spans"]}) == 1 and is_caps(l["text"]):
                o["caps"] += 1
    return out


def bookmark_levels(scan_: dict, body: tuple) -> dict:
    """For each (font, size bucket): how often a line in it matches a bookmark of each depth (and how many of
    those lines are in capitals)."""
    by_pos = {p["pos"]: p for p in scan_["pages"]}
    stats, examples = collections.defaultdict(collections.Counter), collections.defaultdict(list)
    caps = collections.Counter()
    for depth, title, pos in scan_["toc"]:
        nt = norm(title)
        if depth < 2 or pos < 1 or len(nt) < 3 or re.match(NOT_HEADING, title):
            continue
        hit = None
        for p in filter(None, (by_pos.get(pos), by_pos.get(pos + 1))):
            for l in p["lines"]:
                nl = norm(l["text"])
                if nl and (nl == nt or (len(nl) >= 4 and nt.startswith(nl) and len(nl) >= 0.5 * len(nt))):
                    hit = l
                    break
            if hit:
                break
        if hit and (hit["font"], bucket(hit["size"])) != body:
            key = (hit["font"], bucket(hit["size"]))
            stats[key][depth] += 1
            caps[key] += is_caps(hit["text"])
            if len(examples[key]) < 4:
                examples[key].append(hit["text"][:40])
    return {"stats": stats, "examples": examples, "caps": caps}


def headings_from_bookmarks(found: dict, lines: dict, body: tuple) -> list[dict]:
    """A font about body size is a heading font only when bookmarks match a fair share of its lines (>= 30%;
    bigger fonts need no share: the Core Rulebook's sidebar titles have 3 bookmarks in 158 lines): a body-size font used
    for tables and sidebars (Ultimate Intrigue: 2 bookmark hits in 5,446 lines) is not. When its bookmark hits are
    all in capitals, it is a heading only as a whole line in capitals ("caps"; Ultimate Intrigue's spell names
    share their font with table headers). Its level: the shallowest bookmark depth that holds >= 30% of its hits
    (a font used at two depths is no longer dropped). A font whose lines repeat one text ("CHAPTER 5") is not."""
    out = []
    for key, depths in found["stats"].items():
        total = sum(depths.values())
        info = lines.get(key, {"lines": total, "caps": 0, "texts": set()})
        if total < 2 or len(info["texts"]) < 0.5 * info["lines"]:
            continue
        caps = found["caps"][key] == total
        small = key[1] < body[1] + 0.4          # about body size: may be a table or sidebar font
        if small and total < 0.3 * info["lines"] and not (caps and total >= 0.3 * info["caps"]):
            continue
        depth = min(d for d, n in depths.items() if n >= 0.3 * total)
        h = {"level": min(3, max(1, depth - 1)), "font": key[0], "size": key[1], "count": total,
             "examples": found["examples"][key]}
        if small and caps and total < 0.3 * info["lines"]:
            h["caps"] = True
        out.append(h)
    return out


def headings_by_size(pages: list[dict], body: tuple, skip_keys: set) -> list[dict]:
    """Without bookmarks: whole-line, short lines in a non-body font at least body size, not mostly table titles,
    seen at least 8 times. Bigger = higher level; only styles seen 20+ times can be level 1 or 2."""
    counts, examples = collections.Counter(), collections.defaultdict(list)
    for p in pages:
        for l in p["lines"]:
            key = (l["font"], bucket(l["size"]))
            if (key != body and key not in skip_keys and len(l["spans"]) == 1 and 3 <= len(l["text"]) <= 60
                    and re.search(r"[A-Za-z]", l["text"])                 # not page numbers ("1212")
                    and l["size"] >= body[1] - 0.3 and not l["text"].rstrip().endswith((".", ":"))):
                counts[key] += 1
                if len(examples[key]) < 4:
                    examples[key].append(l["text"][:40])
    keys = [k for k, n in counts.items() if n >= 8 and k[1] >= body[1] + 0.4
            and sum(re.match(NOT_HEADING, e) is not None for e in examples[k]) < len(examples[k]) / 2]
    sizes = sorted({k[1] for k in keys if counts[k] >= 20}, reverse=True)[:2]
    return [{"level": sizes.index(k[1]) + 1 if k[1] in sizes and counts[k] >= 20 else 3, "font": k[0],
             "size": k[1], "count": counts[k], "examples": examples[k]} for k in keys]


def more_headings(pages: list[dict], body: tuple, heads: list[dict], avoid: set, lines: dict) -> list[dict]:
    """Sub-headings without a bookmark: whole-line short lines in a font that already serves as a bookmarked
    heading, at another size between body text and the biggest bookmarked heading. Level: that of the nearest
    size of the same font, one deeper if smaller than all of them. Other fonts are left as text, and so is a
    style whose lines mostly repeat one text (a page decoration such as "CHAPTER 1")."""
    have = {(h["font"], h["size"]) for h in heads}
    top = max(h["size"] for h in heads)
    out = []
    for c in headings_by_size(pages, body, avoid | have):
        same = [h for h in heads if h["font"] == c["font"]]
        if not same or not (body[1] + 0.3 <= c["size"] <= top + 0.5):
            continue
        info = lines.get((c["font"], c["size"]))
        if info and len(info["texts"]) < 0.5 * info["lines"]:
            continue
        near = min(same, key=lambda h: abs(h["size"] - c["size"]))
        level = near["level"] + (1 if c["size"] < min(h["size"] for h in same) else 0)
        out.append(c | {"level": min(3, level), "extra": True})
    return out


def to_ranges(items: list[dict]) -> list[dict]:
    """Size buckets of one font and level -> min/max ranges that never overlap another level of that font."""
    out = []
    for it in sorted(items, key=lambda x: (x["font"], x["size"])):
        lo, hi = it["size"] - 0.26, it["size"] + 0.26
        prev = out[-1] if out else None
        if (prev and prev["font"] == it["font"] and prev["level"] == it["level"] and lo <= prev["max"] + 0.01
                and prev.get("caps") == it.get("caps")):
            prev["max"] = round(hi, 2)
            continue
        out.append({"level": it["level"], "font": it["font"], "min": round(lo, 2), "max": round(hi, 2),
                    "not_match": NOT_HEADING} | ({"caps": True} if it.get("caps") else {}))
    return sorted(out, key=lambda h: (h["level"], -h["max"]))
