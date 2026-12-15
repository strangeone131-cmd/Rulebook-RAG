"""Pathfinder PDF - runs the answer step on every test question and saves the answers for review.

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-14) first version: every question in tests\\questions.json goes through pf_answer.answer();
      the answer, status, cited pages, expected pages (cited or not) and the question's answer_notes are
      saved side by side for a person (or Claude) to judge. No automatic right/wrong verdict on the content.

Usage (from the Pathfinder folder; uses the LLM, about 30-60 s a question):
    env\\Scripts\\python.exe code\\pf_answer_test.py [--only Q21,Q25]
Output: logs\\answer_test_<time>.md (to read) and .json (everything) in the data folder.
"""
import argparse
import json
import sys
from datetime import datetime

import pf_answer as pa
import pf_common as pc

VERSION = "0.1.0"


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the answer step on the test questions.")
    ap.add_argument("--only", help="comma-separated ids, e.g. Q21,Q25")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    qs = json.loads((pc.data_dir() / "tests" / "questions.json").read_text(encoding="utf-8"))["questions"]
    if args.only:
        keep = {x.strip() for x in args.only.split(",")}
        qs = [q for q in qs if q["id"] in keep]
    now = f"{datetime.now():%Y%m%d_%H%M%S}"
    out, md = [], [f"# Answer test {now} (pf_answer {pa.VERSION})\n"]
    for q in qs:
        res = pa.answer(q["question"])
        cited = res.get("cited", [])
        exp = [f"{e['book']} p. {e['page']}" for e in q.get("expected", [])]
        hit = [e for e in q.get("expected", [])
               if any(pa._overlap(c, {"p1": e["page"], "p2": e["page"]}) and c.split()[0] == e["book"]
                      for c in cited)]
        given = [e for e in q.get("expected", [])
                 if any(s["book"] == e["book"] and s["p1"] <= e["page"] <= s["p2"] for s in res.get("sources", []))]
        line = (f"{q['id']}  {res['status']:<12} expected pages given {len(given)}/{len(exp)}, "
                f"cited {len(hit)}/{len(exp)}  ({res.get('seconds', '-')} s)")
        print(line, flush=True)
        out.append({"id": q["id"], "result": res, "expected": exp, "given": len(given), "cited_expected": len(hit)})
        md += [f"## {q['id']}: {q['question']}", f"`{line}`", "",
               "Searched for: " + " | ".join(res.get("questions", [])), "",
               f"Expected: {', '.join(exp)}. Cited: {', '.join(cited) or '-'}"
               + (f". BAD: {', '.join(res['bad_citations'])}" if res.get("bad_citations") else ""), "",
               f"Notes (the right answer): {q.get('answer_notes', '-')}", "", "Answer:", "",
               res.get("answer") or "(none)", "", "---", ""]
    d = pc.data_dir() / "logs"
    d.mkdir(exist_ok=True)
    (d / f"answer_test_{now}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    (d / f"answer_test_{now}.md").write_text("\n".join(md), encoding="utf-8")
    n = len(out)
    print(f"ANSWERED {sum(o['result']['status'] == 'ANSWERED' for o in out)} of {n}; "
          f"expected pages given {sum(o['given'] for o in out)}, cited {sum(o['cited_expected'] for o in out)} "
          f"of {sum(len(o['expected']) for o in out)}")
    print(f"Saved: logs\\answer_test_{now}.md and .json")


if __name__ == "__main__":
    main()
