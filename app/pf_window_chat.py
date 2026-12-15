"""Pathfinder PDF - one tab of the desktop window: the chat, the rules list beside it, the token line (moved out
of pf_window.py 0.2.2 for file size, word for word).

VERSION = "0.1.0"

Changelog
0.1.0 (2026-12-15) moved out of pf_window.py 0.2.2 (Chat, search_source, overlap, STATUS_TEXT).
"""
import re
import tkinter as tk
from tkinter import scrolledtext, ttk

from pf_window_rules import RulesPanel

VERSION = "0.1.0"
CITE = re.compile(r"\b([A-Z][A-Z0-9]{1,7})\s+pp?\.\s*(\d+)(?:\s*[-–]\s*(\d+))?")
INLINE = re.compile(r"(\*\*.+?\*\*|\[[A-Z][A-Z0-9]{1,7}\s+pp?\.\s*\d+(?:\s*[-–]\s*\d+)?\])")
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
