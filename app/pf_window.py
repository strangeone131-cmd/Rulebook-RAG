"""Pathfinder PDF - the desktop window (D5: Tkinter, built into Python, no install).

VERSION = "0.2.3"

Changelog
0.2.3 (2026-12-15) one tab (Chat) moved to pf_window_chat.py for file size; no change in what it does.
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

The app is this folder: pf_window.py, pf_window_chat.py, pf_window_rules.py, pf_ask.py, "Pathfinder rules.bat" and the private
app_settings.json (server addresses and access key; see app_settings.example.json). Only Python's own libraries.
Usage:
    double-click "Pathfinder rules.bat"         (no console window)
    py -3 pf_window.py                           (with a console, for errors)
"""
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

import pf_ask
from pf_window_chat import SEND_TURNS, STATUS_TEXT, Chat

VERSION = "0.2.3"
DEFAULT_GAME = "pathfinder"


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
