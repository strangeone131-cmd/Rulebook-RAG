"""Pathfinder PDF - one request, JSON in and JSON out: the door for the server's shared app service.

VERSION = "0.2.0"

Changelog
0.2.0 (2026-12-15) passes "game" (D13) and "history" (D14) on; health lists the games; an unknown game -> NO_GAME.
0.1.0 (2026-12-14) first version. The shared app service runs this script with Pathfinder's OWN Python
      (pathfinder/env/bin/python), so the worker needs none of Pathfinder's packages. Same three requests
      as pf_service.py (health, search, ask), same replies; the access key is checked HERE (D7), so the
      key never has to live in the worker.

Usage (from the Pathfinder folder):
    echo '{"action": "ask", "key": "...", "question": "can i cleave and charge?"}' | env/bin/python code/pf_job.py
Input (one JSON object on stdin):
    {"action": "health" | "search" | "ask", "key": "<the access key>",
     "question": "...", "limit": 5, "book": null, "rewrite": true,
     "game": "pathfinder", "history": [{"q": "earlier question", "a": "its answer text"}, ...]}
Output: exactly ONE JSON object on stdout, always, and exit code 0 (also on errors):
    health -> {status: "OK", service_version, game, games, books, chunks, pages, router, model, model_loaded}
    search -> {status: "OK", hits: [{book, pages, title, type, place}], seconds}
    ask    -> {status: ANSWERED | NOT_FOUND | BAD_CITATION | TRUNCATED | EMPTY | NO_MODEL | NO_ROUTER |
               LOAD_FAILED, questions, answer, cited, bad_citations, sources, seconds, log, ...}
    errors -> {status: "BAD_KEY" | "BAD_REQUEST" | "NO_QUESTION" | "NO_GAME" | "ERROR", error}
Progress and warnings go to stderr only. Each request is logged to logs/service_<date>.log.
"""
import contextlib
import hmac
import json
import sys
import time

import pf_service as sv

VERSION = "0.2.0"


def run(req: dict) -> dict:
    key = sv.service_settings().get("key", "")
    if not key or not hmac.compare_digest(str(req.get("key", "")), key):
        return {"status": "BAD_KEY"}
    action = req.get("action")
    if action == "health":
        return sv.health(req) | {"job_version": VERSION}
    if action not in ("search", "ask"):
        return {"status": "BAD_REQUEST", "error": f"unknown action {action!r}"}
    if not str(req.get("question", "")).strip():
        return {"status": "NO_QUESTION"}
    try:
        sv.game_of(req)
    except ValueError as e:
        return {"status": "NO_GAME", "error": str(e)}
    return sv.search(req) if action == "search" else sv.ask(req)


def main() -> None:
    out = sys.stdout
    t = time.time()
    try:
        req = json.loads(sys.stdin.read() or "{}")
        if not isinstance(req, dict):
            raise ValueError("not a JSON object")
    except Exception as e:
        res, req = {"status": "BAD_REQUEST", "error": str(e)}, {}
    else:
        try:
            with contextlib.redirect_stdout(sys.stderr):       # progress lines must not spoil the JSON
                res = run(req)
        except Exception as e:
            res = {"status": "ERROR", "error": f"{type(e).__name__}: {e}"}
    if req.get("action") in ("search", "ask"):
        sv.log_line(f"worker  {req['action']}  {res.get('status')}  {time.time() - t:.1f} s  "
                    f"{str(req.get('question', ''))[:120]!r}")
    out.write(json.dumps(res, ensure_ascii=False) + "\n")
    out.flush()


if __name__ == "__main__":
    main()
