"""Pathfinder PDF - the connection to the LLM router (moved out of pf_answer.py 0.2.0 for file size, word for
word): the settings, finding the router, loading the model, one chat call. Never reads the books.

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-15) moved out of pf_answer.py 0.2.0; pf_answer.py still offers the same names (pa.chat etc.).
"""
import json
import re
import sys
import time
import urllib.request

import pf_common as pc

VERSION = "0.1.0"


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
