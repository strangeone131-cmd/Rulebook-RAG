"""Pathfinder PDF - ask Pathfinder on the server through its shared app service, from another machine.

VERSION = "0.3.0"

Changelog
0.3.0 (2026-12-15) the app folder is self-contained: settings from app_settings.json beside this file (else,
      while developing, the project's data/private_settings.json); needs only Python's own libraries (no
      pf_common, no pf_answer: the command line prints the answer itself).
0.2.0 (2026-12-14) goes through the server's ONE shared app service (its app door (POST /apps/pathfinder on port 5000,
      header X-App-Key; the user: one service for all apps). The worker runs code/pf_job.py. pf_service.py
      (port 9941) is no longer used. Same command line as before.
0.1.0 (2026-12-14) first version, against pf_service.py on port 9941.

Settings: app_settings.json beside this file (the app folder; private, never in the repository):
    {"service": {"urls": ["http://<home address>:5000", "http://<remote address>:5000", ...],
                 "app": "pathfinder", "key": "..."}}
While developing (no app_settings.json beside it), the "service" part of the project's
data/private_settings.json is used instead (code/app/../../data).

Usage (in the app folder; needs only Python's own libraries):
    py -3 pf_ask.py "can i cleave and charge?"
    ... --health | --search [--limit 5] [--book CRB] [--no-rewrite] [--show-sources]
The window (pf_window.py) uses settings(), find_service() and call().
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path


VERSION = "0.3.0"


HERE = Path(__file__).resolve().parent


def settings() -> dict:
    """The server addresses and access key: app_settings.json in the app folder (the installed app), else the
    project's data/private_settings.json (development)."""
    for f in (HERE / "app_settings.json", HERE.parent.parent / "data" / "private_settings.json"):
        if f.is_file():
            s = json.loads(f.read_text(encoding="utf-8")).get("service", {})
            if not s.get("urls"):
                sys.exit(f"No service.urls in {f.name}.")
            return s
    sys.exit("No app_settings.json beside pf_ask.py (see app_settings.example.json).")


def call(url: str, s: dict, action: str, body: dict | None = None, timeout: float = 900) -> dict:
    """One request to the shared app service; returns the job's JSON (or the service's own status)."""
    data = json.dumps({"action": action, **(body or {})}).encode("utf-8")
    req = urllib.request.Request(f"{url}/apps/{s.get('app', 'pathfinder')}", data=data,
                                 headers={"Content-Type": "application/json", "X-App-Key": s.get("key", "")})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"status": f"HTTP_{e.code}"}


def find_service(s: dict) -> tuple[str | None, dict]:
    """The first address whose health action answers, and that answer."""
    for url in s["urls"]:
        try:
            return url, call(url, s, "health", timeout=10)
        except Exception:
            continue
    return None, {"status": "NO_SERVICE"}


def main() -> None:
    ap = argparse.ArgumentParser(description="Ask Pathfinder on the server (through its shared app service).")
    ap.add_argument("question", nargs="?")
    ap.add_argument("--health", action="store_true", help="only check the service")
    ap.add_argument("--search", action="store_true", help="search only, no LLM")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--book")
    ap.add_argument("--no-rewrite", action="store_true")
    ap.add_argument("--show-sources", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    s = settings()
    url, h = find_service(s)
    if not url:
        sys.exit("NO_SERVICE: no address answered (is the server on, and its app service running?).")
    if h.get("status") != "OK":
        sys.exit(f"{h.get('status')}: {url} refused ({h.get('error') or 'check service.key in private_settings.json'}).")
    print(f"server {url}  pathfinder {h['service_version']} (job {h.get('job_version', '?')})  {h['books']} book(s), "
          f"{h['chunks']} rule chunks; model {h['model']} {'loaded' if h['model_loaded'] else 'not loaded'}")
    if args.health or not args.question:
        return
    body = {"question": args.question, "limit": args.limit, "book": args.book, "rewrite": not args.no_rewrite}
    res = call(url, s, "search" if args.search else "ask", body)
    if res.get("status") == "WORKER_BUSY":
        print("WORKER_BUSY: the server is working on something else right now; try again in a moment.")
        return
    if args.search:
        print(f"RULES for: {args.question}   ({res.get('status')}, {res.get('seconds')} s)")
        for n, r in enumerate(res.get("hits", []), 1):
            print(f"{n}. [{r['book']} {r['pages']}] {r['title']}  ({r['type']}; {r['place']})")
        return
    if "sources" not in res:
        print(f"STATUS: {res.get('status')}  {res.get('error_kind', '')} {res.get('error', '')}")
        return
    print(f"STATUS: {res.get('status')}   searched: {' | '.join(res.get('questions') or [])}\n")
    print(res.get("answer") or "(empty answer)")
    print("\nSources given to the model:")
    for s in res.get("sources", []):
        print(f"  [{s['book']} p. {s['p1']}{'-' + str(s['p2']) if s['p2'] != s['p1'] else ''}] {s['title']}")
        if args.show_sources:
            print("      " + s.get("text", "")[:300].replace("\n", " "))
    u = res.get("usage", {})
    print(f"\n{res.get('seconds')} s; prompt {u.get('prompt_tokens', '?')} tokens, answer {u.get('completion_tokens', '?')}"
          f"; log on the server: logs/{res.get('log')}")


if __name__ == "__main__":
    main()
