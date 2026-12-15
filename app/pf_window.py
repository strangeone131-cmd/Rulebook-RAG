"""Pathfinder PDF - the desktop window (D5: Tkinter, built into Python, no install).

VERSION = "0.2.2"

Changelog
0.2.2 (2026-12-15) neutral wording ("the server"); the app folder is self-contained (pf_ask.py 0.3.0).
0.2.1 (2026-12-15) the user: the rules list also holds the rules given but not cited (grey) and "Search only"
      finds (grey italics); rule text shown as paragraphs (pf_window_rules.py 0.2.0).
0.2.0 (2026-12-15) the user's requests:
      - a game list at the top (D13): one database per game on the server; the list comes from the server. A tab keeps
        the game it was started with; picking another game for a tab that already has a conversation opens a
        new tab for it.
      - a conversation (D14): each question goes with the tab's earlier questions and the model's answer texts
        (never the rules); the books are searched once, for the new message. The server drops the oldest turns past
        about 8,000 tokens.
      - each tab is split by a bar that can be moved: the chat on the left; on the right ONE list of the rules
        the answers cited, each added once, and the text of the one clicked (pf_window_rules.py; replaces the
        pop-up window). A click on a citation in the chat ([CRB p. 12]) selects it in the list.
      - a token line under the chat: the conversation so far and how full the model's 32K window was.
0.1.1 (2026-12-15) needs only pf_ask.py and pf_common.py.
0.1.0 (2026-12-14) first version: tabs, Ask and Search only, answers with citations, sources, a status line.

The app is this folder: pf_window.py, pf_window_rules.py, pf_ask.py, "Pathfinder rules.bat" and the private
app_settings.json (server addresses and access key; see app_settings.example.json). Only Python's own libraries.
Usage:
    double-click "Pathfinder rules.bat"         (no console window)
    py -3 pf_window.py                           (with a console, for errors)
"""
import re
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import scrolledtext, ttk

import pf_ask
from pf_window_rules import RulesPanel

VERSION = "0.2.2"
CITE = re.compile(r"\b([A-Z][A-Z0-9]{1,7})\s+pp?\.\s*(\d+)(?:\s*[-–]\s*(\d+))?")
INLINE = re.compile(r"(\*\*.+?\*\*|\[[A-Z][A-Z0-9]{1,7}\s+pp?\.\s*\d+(?:\s*[-–]\s*\d+)?\])")
DEFAULT_GAME = "pathfinder"
SEND_TURNS = 30            # earlier turns sent at most (the server trims further by tokens)
STATUS_TEXT = {
    "ANSWERED": "answered", "NOT_FOUND": "not found in the books (no page cited)",
    "BAD_CITATION": "WARNING: the answer cites pages it was not given", "TRUNCATED": "the answer was cut off",
    "EMPTY": "the model gave an empty answer", "NO_MODEL": "the router does not have the model",
    "NO_ROUTER": "the server's model router did not answer", "LOAD_FAILED": "the model could not be loaded",
    "WORKER_BUSY": "the server is busy with something else; try again in a moment",
    "BAD_KEY": "the access key was refused (check app_settings.json)", "NO_GAME": "the server has no such game",
    "INFRA_ERROR": "the worker could not run Pathfinder", "ERROR": "Pathfinder hit an error",
}


def search_source(r: dict) -> dict:
    """A "Search only" hit as a list entry: book, pages, title, type, place; no text (no extra call to the server)."""
    m = re.match(r"pp?\.\s*(\d+)(?:\s*[-–]\s*(\d+))?", r.get("pages") or "")
    p1 = int(m.group(1)) if m else 0
    return {"book": r["book"], "p1": p1, "p2": int(m.group(2)) if m and m.group(2) else p1, "title": r["title"],
            "place": r.get("place") or "", "type": r.get("type") or ""}


def overlap(cite: str, s: dict) -> bool:
    """True when a cited "CRB p. 12" / "CRB pp. 12-13" touches the source's pages."""
    m = CITE.search(cite)
    a, b = int(m.group(2)), int(m.group(3) or m.group(2))
    return a <= s["p2"] and b >= s["p1"]


class Chat:
    """One tab: the chat (left), the rules list (right), a bar between them that can be moved."""

    def __init__(self, app: "App", number: int, game: str):
        self.app, self.game, self.history, self.named = app, game, [], False
        self.frame = ttk.Frame(app.tabs)
        app.tabs.add(self.frame, text=f"Chat {number}")
        f = app.fonts
        split = ttk.PanedWindow(self.frame, orient="horizontal")
        split.pack(fill="both", expand=True)
        left = ttk.Frame(split)
        self.rules = RulesPanel(split, f)
        split.add(left, weight=3)
        split.add(self.rules.frame, weight=2)
        self._place_bar(split)
        self.out = scrolledtext.ScrolledText(left, wrap="word", font=f["body"], padx=10, pady=8,
                                             state="disabled", cursor="arrow")
        self.out.pack(fill="both", expand=True)
        for tag, opts in {"q": {"font": f["q"], "spacing1": 12, "foreground": "#1a3d7c"},
                          "h": {"font": f["h"], "spacing1": 8, "spacing3": 2},
                          "b": {"font": f["bold"]}, "cite": {"foreground": "#0b6e4f", "font": f["bold"]},
                          "small": {"font": f["small"], "foreground": "#555555"},
                          "label": {"font": f["small_bold"], "foreground": "#333333", "spacing1": 8},
                          "warn": {"foreground": "#b00020", "font": f["bold"]},
                          "rule": {"foreground": "#bbbbbb"}}.items():
            self.out.tag_configure(tag, **opts)
        self.out.tag_bind("cite", "<Enter>", lambda e: self.out.configure(cursor="hand2"))
        self.out.tag_bind("cite", "<Leave>", lambda e: self.out.configure(cursor="arrow"))
        self.out.tag_bind("cite", "<Button-1>", self._cite_clicked)
        self.tokens = ttk.Label(left, text="", font=f["small"], foreground="#555555", anchor="w")
        self.tokens.pack(fill="x", pady=(4, 0))
        bottom = ttk.Frame(left)
        bottom.pack(fill="x", pady=(4, 0))
        self.box = tk.Text(bottom, height=3, wrap="word", font=f["body"], undo=True)
        self.box.pack(side="left", fill="x", expand=True)
        self.box.bind("<Return>", self._enter)
        buttons = ttk.Frame(bottom)
        buttons.pack(side="left", padx=(6, 0))
        self.ask_btn = ttk.Button(buttons, text="Ask", command=lambda: self.send("ask"))
        self.ask_btn.pack(fill="x")
        self.search_btn = ttk.Button(buttons, text="Search only", command=lambda: self.send("search"))
        self.search_btn.pack(fill="x", pady=(4, 0))
        self.write([(f"Game: {game}. Ask a rules question; follow-up questions build on the earlier ones in this "
                     "tab. Enter sends, Shift+Enter starts a new line.\n", "small")])
        self.box.focus_set()

    def _place_bar(self, split) -> None:
        """Chat 60 %, list 40 %, once the tab has its width (the user can move the bar afterwards)."""
        if split.winfo_width() > 200:
            split.sashpos(0, int(split.winfo_width() * 0.6))
        else:
            split.after(100, self._place_bar, split)

    # ---------- writing to the chat ----------
    def write(self, parts: list[tuple[str, str | tuple]]) -> None:
        self.out.configure(state="normal")
        for text, tags in parts:
            self.out.insert("end", text, tags)
        self.out.configure(state="disabled")
        self.out.see("end")

    def markdown(self, md: str) -> list:
        parts = []
        for line in md.splitlines():
            s = line.strip()
            if s.startswith("#"):
                parts.append((s.lstrip("#").strip() + "\n", "h"))
            elif re.fullmatch(r"-{3,}|\*{3,}", s):
                parts.append(("─" * 30 + "\n", "rule"))
            else:
                for piece in INLINE.split(line):
                    if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
                        parts.append((piece[2:-2], "b"))
                    elif INLINE.fullmatch(piece):
                        parts.append((piece, "cite"))
                    elif piece:
                        parts.append((piece, ()))
                parts.append(("\n", ()))
        return parts

    def _cite_clicked(self, event) -> None:
        idx = self.out.index(f"@{event.x},{event.y}")
        rng = self.out.tag_prevrange("cite", f"{idx}+1c")
        m = CITE.search(self.out.get(*rng)) if rng else None
        if m:
            self.rules.select(m.group(1), int(m.group(2)))

    # ---------- sending ----------
    def _enter(self, event):
        if event.state & 0x0001:          # Shift+Enter: a new line
            return None
        self.send("ask")
        return "break"

    def send(self, action: str) -> None:
        q = self.box.get("1.0", "end").strip()
        if not q or self.app.busy:
            return
        self.box.delete("1.0", "end")
        if not self.named:
            self.app.tabs.tab(self.frame, text=(q[:22] + "…") if len(q) > 23 else q)
            self.named = True
        self.write([("\n" + ("Q: " if action == "ask" else "Search: ") + q + "\n", "q")])
        self.app.run(self, action, q)

    def show(self, action: str, q: str, res: dict, seconds: float) -> None:
        st = res.get("status", "?")
        if action == "search":
            if st != "OK":
                self.write([(f"{STATUS_TEXT.get(st, st)} {res.get('error', '')}\n", "warn")])
                return
            parts = [("Rules found (no LLM):\n", "label")]
            for n, r in enumerate(res.get("hits", []), 1):
                parts += [(f"{n}. ", ()), (f"[{r['book']} {r['pages']}]", "cite"), (f" {r['title']}", "b"),
                          (f"  {r['type']}; {r['place']}\n", "small")]
            new = self.rules.add([search_source(r) for r in res.get("hits", [])], "search")
            parts.append((f"{seconds:.1f} s · {new} new in the list on the right (grey italics)\n", "small"))
            self.write(parts)
            return
        if "sources" not in res:
            self.write([(f"No answer: {STATUS_TEXT.get(st, st)}. {res.get('error_kind', '')} {res.get('error', '')}\n",
                         "warn")])
            return
        parts = []
        qs = res.get("questions") or [q]
        def plain(x):
            return re.sub(r"\W+", " ", x).strip().lower()
        if len(qs) > 1 or plain(qs[0]) != plain(q):
            parts.append(("Searched for:\n", "label"))
            parts += [(f"  {i}. {x}\n", "small") for i, x in enumerate(qs, 1)]
        parts.append(("\n", ()))
        answer = res.get("answer") or ""
        parts += self.markdown(answer or "(empty answer)")
        if st != "ANSWERED":
            parts.append((f"\n{STATUS_TEXT.get(st, st)}\n", "warn"))
        if res.get("bad_citations"):
            parts.append((f"Cited but NOT given to it: {', '.join(res['bad_citations'])}\n", "warn"))
        used = self.cited(res)
        new = self.rules.add(used)
        given = [x for x in res["sources"] if x not in used]
        new_given = self.rules.add(given, "given")
        parts.append((f"{len(used)} rule(s) cited, {new} new in the list on the right; {len(given)} more given to the "
                      f"model, not cited ({new_given} new, in grey) · "
                      f"{res.get('seconds', seconds)} s on the server\n", "small"))
        self.write(parts)
        if answer and st in ("ANSWERED", "NOT_FOUND", "BAD_CITATION"):
            self.history.append({"q": q, "a": answer})
        self.show_tokens(res)

    def cited(self, res: dict) -> list[dict]:
        cited = res.get("cited", [])
        answer = (res.get("answer") or "").lower()
        def is_cited(s):
            if not any(c.split()[0] == s["book"] and overlap(c, s) for c in cited):
                return False
            # many short term entries share one page: count one only if the answer names it
            return s["role"] != "term" or re.sub(r"\s*\(.*\)$", "", s["title"]).lower() in answer
        return [s for s in res["sources"] if is_cited(s)]

    def show_tokens(self, res: dict) -> None:
        """The conversation so far (what goes with the next question) and how full this question's call was."""
        u = res.get("usage", {})
        ctx = res.get("context_tokens", 32768)
        conv = sum((len(t["q"]) + len(t["a"])) // 4 + 9 for t in self.history)
        used = (u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0)
        dropped = res.get("history_dropped", 0)
        self.tokens.configure(
            text=f"Conversation: {len(self.history)} turn(s), about {conv:,} tokens (the server keeps the newest "
                 f"~8,000{f'; {dropped} oldest left out' if dropped else ''}) · last question used "
                 f"{used:,} of {ctx:,} tokens ({100 * used // ctx}%)")


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(f"Pathfinder rules (window {VERSION})")
        self.root.geometry("1280x800")
        base = 11
        self.fonts = {"body": tkfont.Font(family="Segoe UI", size=base),
                      "bold": tkfont.Font(family="Segoe UI", size=base, weight="bold"),
                      "q": tkfont.Font(family="Segoe UI", size=base + 1, weight="bold"),
                      "h": tkfont.Font(family="Segoe UI", size=base + 2, weight="bold"),
                      "small": tkfont.Font(family="Segoe UI", size=base - 2),
                      "small_bold": tkfont.Font(family="Segoe UI", size=base - 2, weight="bold"),
                      "small_italic": tkfont.Font(family="Segoe UI", size=base - 2, slant="italic")}
        self.sizes = {k: f.cget("size") for k, f in self.fonts.items()}
        self.busy = False
        self.url, self.settings = None, None
        top = ttk.Frame(self.root, padding=(8, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Game:").pack(side="left")
        self.game = tk.StringVar(value=DEFAULT_GAME)
        self.game_box = ttk.Combobox(top, textvariable=self.game, values=[DEFAULT_GAME], state="readonly", width=16)
        self.game_box.pack(side="left", padx=(4, 12))
        self.game_box.bind("<<ComboboxSelected>>", self._game_picked)
        ttk.Button(top, text="New tab", command=self.new_tab).pack(side="left")
        ttk.Button(top, text="Close tab", command=self.close_tab).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Reconnect", command=self.connect).pack(side="left", padx=(6, 0))
        self.status = ttk.Label(top, text="connecting ...", anchor="e")
        self.status.pack(side="right", fill="x", expand=True)
        self.tabs = ttk.Notebook(self.root, padding=(8, 0, 8, 8))
        self.tabs.pack(fill="both", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.chats, self.count = {}, 0
        self.new_tab()
        self.root.bind("<Control-equal>", lambda e: self.zoom(1))
        self.root.bind("<Control-plus>", lambda e: self.zoom(1))
        self.root.bind("<Control-minus>", lambda e: self.zoom(-1))
        self.connect()

    def zoom(self, step: int) -> None:
        for k, f in self.fonts.items():
            self.sizes[k] = max(7, min(28, self.sizes[k] + step))
            f.configure(size=self.sizes[k])

    def current(self) -> Chat | None:
        return self.chats.get(self.tabs.select())

    def new_tab(self, game: str | None = None) -> None:
        self.count += 1
        c = Chat(self, self.count, game or self.game.get())
        self.chats[str(c.frame)] = c
        self.tabs.select(c.frame)

    def close_tab(self) -> None:
        if len(self.chats) > 1 and not self.busy:
            cur = self.tabs.select()
            self.tabs.forget(cur)
            self.chats.pop(cur, None)

    def _tab_changed(self, _event) -> None:
        c = self.current()
        if c and c.game != self.game.get():
            self.game.set(c.game)
            self.connect()

    def _game_picked(self, _event) -> None:
        c, g = self.current(), self.game.get()
        if c is None or c.game == g:
            return
        if c.history or c.named:                 # this tab has its conversation: the new game gets its own tab
            self.new_tab(g)
        else:
            c.game = g
            c.write([(f"Game: {g}.\n", "small")])
        self.connect()

    def set_status(self, text: str) -> None:
        self.status.configure(text=text)

    # ---------- talking to the server, in a thread ----------
    def connect(self) -> None:
        if self.busy:
            return
        game = self.game.get()
        self.set_status("connecting ...")
        def work():
            try:
                s = pf_ask.settings()
                url, h = pf_ask.find_service(s)
                if url and h.get("status") == "OK" and h.get("game", DEFAULT_GAME) != game:
                    h = pf_ask.call(url, s, "health", {"game": game}, timeout=10)
            except BaseException as e:            # settings() may sys.exit
                url, h, s = None, {"status": "ERROR", "error": str(e)}, None
            self.root.after(0, self._connected, url, h, s)
        threading.Thread(target=work, daemon=True).start()

    def _connected(self, url, h, s) -> None:
        st = h.get("status", "?")
        self.settings = s
        self.url = url if url and st in ("OK", "NO_GAME") else None      # NO_GAME: the server answers, the game is wrong
        if h.get("games"):
            self.game_box.configure(values=h["games"])
        if st != "OK":
            self.set_status(f"NOT CONNECTED: {STATUS_TEXT.get(st, 'no address answered (is the server on?)')} "
                            f"{h.get('error', '')}".strip())
            return
        where = {0: "home network", 1: "remote network"}.get(s["urls"].index(url), f"address {s['urls'].index(url) + 1}")
        self.set_status(f"Server via {where} · {h.get('game', DEFAULT_GAME)}: {h['books']} book(s), {h['chunks']} "
                        f"rules · model {'loaded' if h['model_loaded'] else 'not loaded (first answer ~1 min longer)'}")

    def run(self, chat: Chat, action: str, q: str) -> None:
        if not self.url:
            chat.write([("Not connected to the server: press Reconnect.\n", "warn")])
            return
        self.busy = True
        for c in self.chats.values():
            c.ask_btn.state(["disabled"])
            c.search_btn.state(["disabled"])
        t0 = time.time()
        word = "Asking" if action == "ask" else "Searching"
        def tick():
            if self.busy:
                self.set_status(f"{word} the server ... {time.time() - t0:.0f} s")
                self.root.after(500, tick)
        tick()
        body = {"question": q, "limit": 5, "game": chat.game}
        if action == "ask" and chat.history:
            body["history"] = chat.history[-SEND_TURNS:]
        def work():
            try:
                res = pf_ask.call(self.url, self.settings, action, body)
            except Exception as e:
                res = {"status": "ERROR", "error": f"{type(e).__name__}: {e}"}
            self.root.after(0, self._done, chat, action, q, res, time.time() - t0)
        threading.Thread(target=work, daemon=True).start()

    def _done(self, chat: Chat, action: str, q: str, res: dict, seconds: float) -> None:
        self.busy = False
        for c in self.chats.values():
            c.ask_btn.state(["!disabled"])
            c.search_btn.state(["!disabled"])
        try:
            chat.show(action, q, res, seconds)
        except Exception as e:
            chat.write([(f"Could not show the reply: {type(e).__name__}: {e}\n", "warn")])
        self.connect()


if __name__ == "__main__":
    App().root.mainloop()
