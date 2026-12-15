"""Pathfinder PDF - the question service: a small web service on the server that searches and answers.

VERSION = "0.2.0"

Changelog
0.2.0 (2026-12-15) every request may name a "game" (D13: db/<game>.db; default pathfinder; an unknown game is
      refused) and /ask a "history": the tab's earlier turns [{q, a}], answer texts only (D14). health also lists the games.
0.1.0 (2026-12-14) first version (design note, section 7). Python's own http.server, no install.
      GET /health, POST /search, POST /ask. Every request carries the access key (D7) in the header
      X-Pathfinder-Key. One model call at a time (a lock): a second /ask waits, then gets MODEL_BUSY.

Settings: private_settings.json in the data folder (never in code):
    {"llm": {...as for pf_answer.py...},
     "service": {"bind": "0.0.0.0", "port": 9941, "key": "<long random text>", "busy_wait_seconds": 300}}
Without a key the service only starts when bound to 127.0.0.1 (this machine only).

Usage (from the Pathfinder folder on the server):
    env/bin/python code/pf_service.py
Stop with Ctrl+C. Each request is written to logs/service_<date>.log; each answer also to
logs/answer_<time>.json (as pf_answer.py does).

Requests and replies (JSON):
    GET  /health -> {service_version, books, chunks, pages, router, model, model_loaded}
    POST /search {"question": "...", "limit": 5, "book": null}
         -> {status: "OK", hits: [{book, pages, title, type, place}], seconds}
    POST /ask    {"question": "...", "limit": 5, "book": null, "rewrite": true}
         -> what pf_answer.answer() returns: status (ANSWERED, NOT_FOUND, BAD_CITATION, TRUNCATED,
            EMPTY, NO_MODEL, NO_ROUTER, LOAD_FAILED, MODEL_BUSY), questions, answer, cited, sources, seconds
    A wrong or missing key -> HTTP 401 {status: "BAD_KEY"}.
"""
import hmac
import json
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pf_answer as pa
import pf_common as pc
import pf_search as ps

VERSION = "0.2.0"
MAX_BODY = 60000          # bytes; a question is short
MODEL_LOCK = threading.Lock()


def service_settings() -> dict:
    f = pc.data_dir() / "private_settings.json"
    return json.loads(f.read_text(encoding="utf-8")).get("service", {})


def log_line(text: str) -> None:
    d = pc.data_dir() / "logs"
    d.mkdir(exist_ok=True)
    with open(d / f"service_{datetime.now():%Y%m%d}.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")


# ---------- the three requests ----------

def game_of(q: dict) -> str:
    """The request's game (D13); an unknown name is refused (connect() would create an empty database)."""
    g = str(q.get("game") or pc.DEFAULT_GAME).lower()
    if g not in pc.games():
        raise ValueError(f"no database for the game {g!r} (have: {', '.join(pc.games()) or 'none'})")
    return g


def health(q: dict | None = None) -> dict:
    try:
        game = game_of(q or {})
    except ValueError as e:
        return {"status": "NO_GAME", "error": str(e), "games": pc.games()}
    with pc.connect(pc.db_path(game)) as con:
        books = con.execute("SELECT COUNT(DISTINCT book) FROM chunks").fetchone()[0]
        chunks = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        pages = con.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    cfg = pa.settings()
    url, st = pa.find_router(cfg)
    loaded = False
    if st == "OK":
        try:
            loaded = any(m["id"] == cfg["model"] and pa.status_of(m) == "loaded"
                         for m in pa.http(url + "/v1/models", None, 5)["data"])
        except Exception:
            pass
    return {"status": "OK", "service_version": VERSION, "game": game, "games": pc.games(),
            "books": books, "chunks": chunks, "pages": pages,
            "router": st, "model": cfg["model"], "model_loaded": loaded}


def search(q: dict) -> dict:
    t = time.time()
    with pc.connect(pc.db_path(game_of(q))) as con:
        hits = ps.search_best(con, q["question"], int(q.get("limit", 5)), q.get("book"))
        out = [{"book": r[1], "pages": ps.pages_str(r[4], r[5]), "title": r[2], "type": r[3],
                "place": ps.path_of(con, r)} for r in hits]
    return {"status": "OK", "hits": out, "seconds": round(time.time() - t, 1)}


def ask(q: dict) -> dict:
    wait = service_settings().get("busy_wait_seconds", 300)
    if not MODEL_LOCK.acquire(timeout=wait):
        return {"status": "MODEL_BUSY", "message": q["question"]}
    try:
        hist = [{"q": str(t.get("q", "")), "a": str(t.get("a", ""))} for t in (q.get("history") or [])
                if isinstance(t, dict) and str(t.get("q", "")).strip()]
        res = pa.answer(q["question"], int(q.get("limit", 5)), q.get("book"), bool(q.get("rewrite", True)),
                        hist, game_of(q))
    finally:
        MODEL_LOCK.release()
    res["log"] = pa.log(res)
    return res


# ---------- the web part ----------

class Handler(BaseHTTPRequestHandler):
    server_version = f"pf_service/{VERSION}"

    def reply(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def key_ok(self) -> bool:
        key = service_settings().get("key")
        if not key:                      # only allowed when bound to 127.0.0.1 (checked at start)
            return True
        return hmac.compare_digest(self.headers.get("X-Pathfinder-Key", ""), key)

    def log_message(self, fmt, *args) -> None:      # quiet: our own log instead
        pass

    def do_GET(self) -> None:
        if not self.key_ok():
            log_line(f"{self.client_address[0]}  GET {self.path}  BAD_KEY")
            return self.reply(401, {"status": "BAD_KEY"})
        if self.path != "/health":
            return self.reply(404, {"status": "NOT_FOUND_PATH"})
        try:
            self.reply(200, health())
        except Exception as e:
            self.reply(500, {"status": "ERROR", "error": str(e)})

    def do_POST(self) -> None:
        who = self.client_address[0]
        if not self.key_ok():
            log_line(f"{who}  POST {self.path}  BAD_KEY")
            return self.reply(401, {"status": "BAD_KEY"})
        if self.path not in ("/search", "/ask"):
            return self.reply(404, {"status": "NOT_FOUND_PATH"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > MAX_BODY:
                return self.reply(413, {"status": "TOO_LONG"})
            q = json.loads(self.rfile.read(n).decode("utf-8"))
            if not str(q.get("question", "")).strip():
                return self.reply(400, {"status": "NO_QUESTION"})
        except Exception:
            return self.reply(400, {"status": "BAD_REQUEST"})
        t = time.time()
        try:
            res = search(q) if self.path == "/search" else ask(q)
        except Exception as e:
            res = {"status": "ERROR", "error": str(e)}
        log_line(f"{who}  {self.path}  {res.get('status')}  {time.time() - t:.1f} s  {q['question'][:120]!r}")
        self.reply(200, res)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    s = service_settings()
    bind, port = s.get("bind", "127.0.0.1"), int(s.get("port", 9941))
    if not s.get("key") and bind != "127.0.0.1":
        sys.exit("No access key in private_settings.json (service.key): refusing to listen on the network.")
    if not pc.db_path().is_file():
        sys.exit("No database yet: run pf_index.py first.")
    print(f"pf_service {VERSION}: loading the search models ...", flush=True)
    with pc.connect() as con:                         # first search loads the meaning-search models
        ps.search_best(con, "grapple", 1)
    h = health()
    print(f"ready: {h['books']} book(s), {h['chunks']} rule chunks; router {h['router']}, "
          f"model {h['model']} {'loaded' if h['model_loaded'] else 'not loaded (loads on the first question)'}")
    print(f"listening on {bind}:{port} (access key {'on' if s.get('key') else 'OFF'}). Stop with Ctrl+C.", flush=True)
    log_line(f"start {VERSION} on {bind}:{port}")
    srv = ThreadingHTTPServer((bind, port), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
        log_line("stop")


if __name__ == "__main__":
    main()
