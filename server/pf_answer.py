"""Pathfinder PDF - the answer step: rewrite the question, search, ask the LLM, check the citations.

VERSION = "0.2.0"

Changelog
0.2.0 (2026-12-15) conversation and games. history = the tab's earlier turns, the player's questions and the
      model's answer TEXTS only (D14, the user: never the rules): sent as the conversation before the new
      message; the rewrite sees the last few to complete a follow-up. The books are searched once, for the new
      message only. The oldest turns are dropped past HISTORY_TOKENS. game picks the database (D13).
      The reply also gives context_tokens, history_turns, history_tokens, history_dropped.
0.1.3 (2026-12-14) sources get page marks ("[p. N]" where a new page starts) and their place in the book
      (pf_sources.py), shown in the source headers and the sources list. No index change.
0.1.2 (2026-12-14) better answers on disputed rules (Q21, Q25): a rule written for a named action does not
      cover another; "can" is a choice someone makes; point out doubts in the wording ("functions as",
      two spell levels). Temperature 0 so the same question gets the same answer.
0.1.1 (2026-12-14) after the first answer test (data\\tests\\answer_review_2026-12-14.md): the rewrite may not add
      rule facts or sub-questions; "in Pathfinder 1st Edition" is stripped in code; answers start with Yes /
      No / "The book does not settle this"; a source with no page is left out.
0.1.0 (2026-12-14) first version, command line. The LLM (the server's llama.cpp router, OpenAI-style
      /v1/chat/completions, thinking off) first rewrites the message into standalone questions in the
      book's terms (fallback: split at "?"); each is searched (pf_search.search_best + gather); all the
      sources go to the LLM in one prompt within the source budget; the code checks every book + page the
      answer cites against the sources it was given.

Settings: private_settings.json in the data folder (never in code):
    {"llm": {"urls": [...], "model": "...", "timeout_seconds": 600, "context_tokens": 32768}}

Usage (from the Pathfinder folder):
    env\\Scripts\\python.exe code\\pf_answer.py "can i cleave and charge? total defense?"
    ... [--no-rewrite] [--limit 5] [--book CRB] [--show-sources]
The router does not load a model on a chat call: the code unloads any other model and loads the one
in the settings first (POST /models/load), then waits for "loaded".
Status: ANSWERED, NOT_FOUND, BAD_CITATION, TRUNCATED, EMPTY, NO_MODEL, NO_ROUTER, LOAD_FAILED.
Every run is logged to logs\\answer_<time>.json in the data folder.
"""
import argparse
import json
import re
import sys
import time
import urllib.request
from datetime import datetime

import pf_common as pc
import pf_search as ps
import pf_sources

VERSION = "0.2.0"
MAX_QUESTIONS = 5        # rewritten questions at most
ANSWER_TOKENS = 3000     # room kept for the answer
REWRITE_TOKENS = 400
HISTORY_TOKENS = 8000    # earlier turns sent at most (D14); never more than a quarter of the context
REWRITE_TURNS = 6        # earlier turns the rewrite sees
REWRITE_ANSWER_CHARS = 700

from pf_prompts import ANSWER_PROMPT, REWRITE_PROMPT   # the LLM instructions (pf_prompts.py)

CITE = re.compile(r"\b([A-Z][A-Z0-9]{1,7})\s+pp?\.\s*(\d+)(?:\s*[-–]\s*(\d+))?")


# ---------- settings and the router ----------

def settings() -> dict:
    f = pc.data_dir() / "private_settings.json"
    if not f.is_file():
        sys.exit("No private_settings.json in the data folder (the LLM address lives there).")
    return json.loads(f.read_text(encoding="utf-8"))["llm"]


def http(url: str, body: dict | None, timeout: float) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def find_router(cfg: dict) -> tuple[str | None, str]:
    """The first address that answers, and a status: OK, NO_MODEL or NO_ROUTER."""
    for url in cfg["urls"]:
        try:
            models = {m["id"] for m in http(url + "/v1/models", None, 5)["data"]}
        except Exception:
            continue
        return url, "OK" if cfg["model"] in models else "NO_MODEL"
    return None, "NO_ROUTER"


def status_of(m: dict) -> str:
    s = m.get("status")
    return (s.get("value") if isinstance(s, dict) else s) or ""


def ensure_loaded(url: str, cfg: dict, say=print) -> str:
    """The router holds one model at a time and does not load on a chat call: unload any other
    model, load ours, wait until it is "loaded". Returns "OK" or "LOAD_FAILED: ..."."""
    listing = http(url + "/v1/models", None, 10)["data"]
    if any(m["id"] == cfg["model"] and status_of(m) == "loaded" for m in listing):
        return "OK"
    for m in listing:
        if m["id"] != cfg["model"] and status_of(m) in ("loaded", "loading"):
            say(f"[router] unloading {m['id']} ...")
            http(url + "/models/unload", {"model": m["id"]}, 60)
    say(f"[router] loading {cfg['model']} (can take a minute) ...")
    if not any(m["id"] == cfg["model"] and status_of(m) == "loading" for m in listing):
        http(url + "/models/load", {"model": cfg["model"]}, 60)
    t = time.time()
    while time.time() - t < cfg.get("load_timeout_seconds", 600):
        time.sleep(3)
        st = next((status_of(m) for m in http(url + "/v1/models", None, 10)["data"] if m["id"] == cfg["model"]), "")
        if st == "loaded":
            say(f"[router] loaded in {time.time() - t:.0f} s")
            return "OK"
        if st not in ("loading", "unloaded", ""):
            return f"LOAD_FAILED: status {st}"
    return "LOAD_FAILED: timed out"


def chat(url: str, cfg: dict, system: str, user: str, max_tokens: int, history: list[dict] | None = None) -> dict:
    """One call, thinking off; history: earlier turns [{"q", "a"}] sent as the conversation before the new
    user message (D14). Returns {text, finish, usage, seconds}."""
    turns = [m for t in (history or []) for m in ({"role": "user", "content": t["q"]},
                                                  {"role": "assistant", "content": t["a"]})]
    body = {"model": cfg["model"], "messages": [{"role": "system", "content": system}, *turns,
                                                {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": 0.0, "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False}}
    t = time.time()
    r = http(url + "/v1/chat/completions", body, cfg.get("timeout_seconds", 600))
    choice = r["choices"][0]
    text = re.sub(r"(?s)<think>.*?</think>", "", choice["message"].get("content") or "").strip()
    return {"text": text, "finish": choice.get("finish_reason"), "usage": r.get("usage", {}),
            "seconds": round(time.time() - t, 1)}


# ---------- the steps ----------

def split_questions(message: str) -> list[str]:
    """Fallback rewrite: split at each "?"."""
    parts = [p.strip() + "?" for p in message.split("?") if p.strip()]
    return parts[:MAX_QUESTIONS] or [message.strip()]


def fit_history(history: list[dict] | None, limit: int) -> tuple[list[dict], int]:
    """The newest earlier turns [{"q", "a"}] that fit in `limit` tokens (oldest dropped first), and how many
    were dropped. D14 (the user, 2026-12-15): the conversation only (questions and answer texts), never the
    rules; the books are searched once per message, for the new message only."""
    kept, used = [], 0
    for t in reversed(history or []):
        n = turn_tokens(t)
        if used + n > limit:
            break
        kept.insert(0, t)
        used += n
    return kept, len(history or []) - len(kept)


def turn_tokens(t: dict) -> int:
    return pc.tokens(t["q"]) + pc.tokens(t["a"]) + 8


def rewrite_input(message: str, history: list[dict]) -> str:
    """The rewrite sees the last turns (answers shortened) so a follow-up ("why?", "at 5th level?") can be completed."""
    if not history:
        return message
    lines = [f"Player: {t['q']}\nAnswer: {t['a'][:REWRITE_ANSWER_CHARS]}" for t in history[-REWRITE_TURNS:]]
    return "EARLIER CONVERSATION:\n" + "\n\n".join(lines) + f"\n\nNEW MESSAGE:\n{message}"


def rewrite(url: str, cfg: dict, message: str, history: list[dict] | None = None) -> tuple[list[str], str]:
    try:
        r = chat(url, cfg, REWRITE_PROMPT, rewrite_input(message, history or []), REWRITE_TOKENS)
        qs = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", l).strip() for l in r["text"].splitlines()]
        # the model adds this despite the prompt; the words pull in the book's introduction pages
        qs = [re.sub(r"(?i),?\s*\b(in|for|under)\s+(the\s+)?Pathfinder(\s+RPG)?(\s+(1st|first)\s+Edition|\s+1e)?\b", "", q)
              for q in qs]
        qs = [q for q in qs if len(q) > 3][:MAX_QUESTIONS]
        if qs and r["finish"] != "length":
            return qs, f"LLM ({r['seconds']} s)"
    except Exception as e:
        return split_questions(message), f"fallback, split at '?' (LLM error: {e})"
    return split_questions(message), "fallback, split at '?' (LLM gave no usable list)"


def sources_for(con, questions: list[str], limit: int, book: str | None, budget: int) -> list[dict]:
    """Search each question; its share of the budget; the same source only once."""
    out, seen = [], set()
    share = budget // len(questions)
    for n, q in enumerate(questions, 1):
        hits = ps.search_best(con, q, limit, book)
        for role, bk, p1, p2, title, text in ps.gather(con, hits, share):
            key = (bk, p1, p2, title)
            p1 = p1 if p1 is not None else p2
            if key in seen or p1 is None:      # a source with no page cannot be cited: left out
                continue
            seen.add(key)
            text, _ = pf_sources.mark_pages(con, bk, p1, p2, text)       # "[p. N]" where a page starts
            out.append({"n": len(out) + 1, "q": n, "role": role, "book": bk, "p1": p1, "p2": p2 or p1,
                        "title": title, "place": pf_sources.place(con, bk, p1, title), "text": text})
    return out


def label(s: dict) -> str:
    return f"{s['book']} {ps.pages_str(s['p1'], s['p2'])}"


def build_user(questions: list[str], sources: list[dict]) -> str:
    qs = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))
    src = "\n\n".join(f"=== [{label(s)}] {s['title']}" + (f" - in: {s['place']}" if s.get("place") else "")
                      + f" (for question {s['q']}; {s['role']}) ===\n{s['text']}" for s in sources)
    return f"QUESTIONS:\n{qs}\n\nSOURCES:\n{src}\n\nAnswer the questions from the sources only."


def check_citations(answer: str, sources: list[dict]) -> tuple[list[str], list[str]]:
    """Cited labels that match a source, and those that do not (BAD_CITATION)."""
    good, bad = [], []
    for book, a, b in CITE.findall(answer):
        pages = [int(a)] + ([int(b)] if b else [])
        ok = all(any(s["book"] == book and s["p1"] <= p <= s["p2"] for s in sources) for p in pages)
        tag = f"{book} {ps.pages_str(int(a), int(b) if b else None)}"
        (good if ok else bad).append(tag)
    return sorted(set(good)), sorted(set(bad))


def answer(message: str, limit: int = 5, book: str | None = None, use_rewrite: bool = True,
           history: list[dict] | None = None, game: str | None = None) -> dict:
    """The whole answer step; returns everything the window (or the command line) shows. history: the tab's
    earlier turns [{"q": question, "a": answer text}], oldest first (D14); game: which database (D13)."""
    cfg = settings()
    context = cfg.get("context_tokens", 32768)
    hist, dropped = fit_history(history, min(HISTORY_TOKENS, context // 4))
    res = {"message": message, "time": datetime.now().isoformat(timespec="seconds"), "model": cfg["model"],
           "version": VERSION, "game": game or pc.DEFAULT_GAME, "context_tokens": context,
           "history_turns": len(hist), "history_dropped": dropped, "history_tokens": sum(map(turn_tokens, hist))}
    url, st = find_router(cfg)
    res["router"] = url
    if st == "OK":
        st = ensure_loaded(url, cfg)
    if st != "OK":
        res["status"] = st
        return res
    t0 = time.time()
    qs, how = rewrite(url, cfg, message, hist) if use_rewrite else (split_questions(message), "split at '?'")
    res.update(questions=qs, rewrite=how)
    budget = context - ANSWER_TOKENS - 2500 - pc.tokens(message) - res["history_tokens"]
    budget = min(budget, ps.BUDGET)
    with pc.connect(pc.db_path(game)) as con:
        srcs = sources_for(con, qs, limit, book, budget)
    res["sources"] = srcs
    r = chat(url, cfg, ANSWER_PROMPT, build_user(qs, srcs), ANSWER_TOKENS, hist)
    res.update(answer=r["text"], finish=r["finish"], usage=r["usage"], answer_seconds=r["seconds"],
               seconds=round(time.time() - t0, 1))
    good, bad = check_citations(r["text"], srcs)
    res.update(cited=good, bad_citations=bad)
    if r["finish"] == "length":
        res["status"] = "TRUNCATED"
    elif not r["text"]:
        res["status"] = "EMPTY"
    elif bad:
        res["status"] = "BAD_CITATION"
    elif not good:
        res["status"] = "NOT_FOUND"
    else:
        res["status"] = "ANSWERED"
    return res


def log(res: dict) -> str:
    d = pc.data_dir() / "logs"
    d.mkdir(exist_ok=True)
    f = d / f"answer_{datetime.now():%Y%m%d_%H%M%S}.json"
    f.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    return f.name


def show(res: dict, show_sources: bool) -> None:
    print(f"STATUS: {res['status']}   router: {res.get('router') or '-'}   model: {res['model']}")
    if "questions" not in res:
        print({"NO_ROUTER": "No answer: no address in private_settings.json answered.",
               "NO_MODEL": "No answer: the router does not list the model named in private_settings.json."}
              .get(res["status"], "No answer: the model could not be loaded."))
        return
    print(f"\nSEARCHED FOR ({res['rewrite']}):")
    for i, q in enumerate(res["questions"], 1):
        print(f"  {i}. {q}")
    print(f"\nANSWER:\n{res['answer'] or '(empty)'}")
    if res["bad_citations"]:
        print(f"\nWARNING - cited pages it was NOT given: {', '.join(res['bad_citations'])}")
    print("\nSOURCES GIVEN TO THE LLM:")
    cited = set(res["cited"])
    for s in res["sources"]:
        mark = "*" if any(c.split()[0] == s["book"] and _overlap(c, s) for c in cited) else " "
        where = f"; {s['place']}" if s.get("place") else ""
        print(f" {mark} [{label(s)}] {s['title']}  (question {s['q']}; {s['role']}{where})")
        if show_sources:
            print("     " + " ".join(s["text"].split())[:300])
    u = res.get("usage", {})
    print(f"\n(* = cited)  {res['seconds']} s in all, answer {res['answer_seconds']} s; "
          f"prompt {u.get('prompt_tokens', '?')} tokens, answer {u.get('completion_tokens', '?')} tokens")


def _overlap(cite: str, s: dict) -> bool:
    m = CITE.search(cite)
    a, b = int(m.group(2)), int(m.group(3) or m.group(2))
    return a <= s["p2"] and b >= s["p1"]


def main() -> None:
    ap = argparse.ArgumentParser(description="Answer a rules question from the indexed books (uses the LLM).")
    ap.add_argument("message")
    ap.add_argument("--limit", type=int, default=5, help="rule hits per question (default 5)")
    ap.add_argument("--book", help="only this book (its id, e.g. CRB)")
    ap.add_argument("--no-rewrite", action="store_true", help="no LLM rewrite: split at '?' instead")
    ap.add_argument("--show-sources", action="store_true", help="show the start of each source")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if not pc.db_path().is_file():
        sys.exit("No database yet: run pf_index.py first.")
    res = answer(args.message, args.limit, args.book, not args.no_rewrite)
    show(res, args.show_sources)
    print(f"Log: logs\\{log(res)}")


if __name__ == "__main__":
    main()
