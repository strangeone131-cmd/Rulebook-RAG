"""Pathfinder PDF - score the search on the test questions. No LLM.

VERSION = "0.2.0"

Changelog
0.2.0 (2026-12-14) three kinds: best (keyword + meaning search, reranked; the default), keyword, pages.
0.1.0 (2026-12-14) moved here from pf_search.py --test, and extended: scores rule chunks (default) or
      pages; also checks whether ALL expected pages reach the answer step (the hits plus what they
      link to); results per book; each run saved as JSON and compared with the previous run of the
      same kind, listing every REGRESSION (passed before, misses now).

Usage (from the Pathfinder folder):
    env\\Scripts\\python.exe code\\pf_score.py [--keyword | --pages] [--limit 5]
A question passes when one of its expected pages is in the top results (a chunk counts for every page
from its first to its last). Test questions: tests\\questions.json in the data folder.
"""
import argparse
import json
import sys
from datetime import datetime

import pf_common as pc
import pf_search as ps

VERSION = "0.2.0"


def score_question(con, qn: dict, mode: str, limit: int) -> dict:
    expected = [(e["book"], e["page"]) for e in qn["expected"]]
    if mode == "pages":
        found = [(b, p, p) for b, _, p, _ in ps.search_pages(con, qn["question"], limit)]
        found += [(b, p, p) for b, _, p, _ in ps.search_tables(con, qn["question"], 3)]
        context = found
        top = [str(p) for _, p, _ in found[:limit]]
    else:
        find = ps.search_chunks if mode == "keyword" else ps.search_best
        hits = find(con, qn["question"], limit)
        found = [(r[1], r[4], r[5] or r[4]) for r in hits]
        context = [(i[1], i[2], i[3] or i[2]) for i in ps.gather(con, hits)]
        top = [f"{r[4]}" + (f"-{r[5]}" if r[5] and r[5] != r[4] else "") for r in hits]

    def rank(e, rows):
        for n, (b, p1, p2) in enumerate(rows, 1):
            if b == e[0] and p1 is not None and p1 <= e[1] <= p2:
                return n
        return None

    ranks = [rank(e, found) for e in expected]
    in_context = [rank(e, context) is not None for e in expected]
    return {"id": qn["id"], "book": expected[0][0], "pass": any(r is not None for r in ranks),
            "ranks": ranks, "all_in_context": all(in_context), "pages_reached": sum(in_context),
            "expected": [f"{b} {p}" for b, p in expected], "top": top}


def previous_run(logs, mode: str, limit: int, now: str) -> dict | None:
    for path in sorted(logs.glob("search_test_*.json"), reverse=True):
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("mode") == mode and old.get("limit") == limit and old.get("time") != now:
            return old
    return None


def run(con, mode: str = "best", limit: int = 5) -> dict:
    data = pc.data_dir()
    path = data / "tests" / "questions.json"
    if not path.is_file():
        sys.exit("No test questions: tests\\questions.json not found in the data folder.")
    questions = json.loads(path.read_text(encoding="utf-8"))["questions"]
    now = datetime.now().strftime("%Y%m%d_%H%M%S")
    results = [score_question(con, qn, mode, limit) for qn in questions]

    lines = [f"pf_score {VERSION} | {now} | mode {mode} | top {limit}",
             "id   result  expected -> rank (- = not in top) | context has all | top found"]
    for r in results:
        exp = ", ".join(f"{e}->{k or '-'}" for e, k in zip(r["expected"], r["ranks"]))
        lines.append(f"{r['id']:<4} {'PASS' if r['pass'] else 'MISS':<7} {exp} | "
                     f"{'yes' if r['all_in_context'] else 'no'} | {', '.join(r['top'])}")
    books = sorted({r["book"] for r in results})
    for b in books:
        rs = [r for r in results if r["book"] == b]
        lines.append(f"Book {b}: {sum(r['pass'] for r in rs)} of {len(rs)} passed; "
                     f"all expected pages reach the answer step: {sum(r['all_in_context'] for r in rs)} of {len(rs)}")
    n = len(results)
    reached = sum(r["pages_reached"] for r in results)
    wanted = sum(len(r["expected"]) for r in results)
    lines.append(f"TOTAL: {sum(r['pass'] for r in results)} of {n} passed; all expected pages reach the "
                 f"answer step: {sum(r['all_in_context'] for r in results)} of {n}; "
                 f"expected pages reached: {reached} of {wanted}")

    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    old = previous_run(logs, mode, limit, now)
    if old:
        before = {r["id"]: r["pass"] for r in old["results"]}
        lost = [r["id"] for r in results if before.get(r["id"]) and not r["pass"]]
        won = [r["id"] for r in results if r["id"] in before and r["pass"] and not before[r["id"]]]
        lines.append(f"Compared with the run of {old['time']}: REGRESSIONS {', '.join(lost) or 'none'}; "
                     f"newly passing {', '.join(won) or 'none'}.")
    else:
        lines.append("No earlier run of this kind to compare with.")
    print("\n".join(lines))
    (logs / f"search_test_{now}_{mode}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = {"time": now, "mode": mode, "limit": limit, "tool": VERSION, "results": results}
    (logs / f"search_test_{now}_{mode}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"Saved: logs\\search_test_{now}_{mode}.log and .json")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description="Score the search on the test questions (no LLM).")
    ap.add_argument("--pages", action="store_true", help="score the old page search instead of rule chunks")
    ap.add_argument("--keyword", action="store_true", help="score keyword search alone (no meaning search)")
    ap.add_argument("--limit", type=int, default=5)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    run(pc.connect(), "pages" if args.pages else "keyword" if args.keyword else "best", args.limit)


if __name__ == "__main__":
    main()
