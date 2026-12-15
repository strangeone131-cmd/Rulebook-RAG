"""Pathfinder PDF - the window's right side: one list of the rules cited in a tab's answers, and the text of the
one clicked (the user, 2026-12-15: replaces the pop-up window; a rule already in the list is not added again).

VERSION = "0.2.0"

Changelog
0.2.0 (2026-12-15) the user: rule text joined back into paragraphs (paragraphs()); rules given to the model but
      not cited are listed in grey; "Search only" finds are listed in grey italics (no text: no extra call to
      the server); a rule listed again is raised to cited / given and gets its text when it has none.
0.1.0 (2026-12-15) first version, used by pf_window.py 0.2.0.
"""
import re
import tkinter as tk
from tkinter import scrolledtext, ttk

VERSION = "0.2.0"
PAGE_MARK = re.compile(r"(\[p\. \d+\])")
RANK = {"search": 0, "given": 1, "cited": 2}
END = re.compile(r"[.:;!?)\]\"”]$")


def paragraphs(text: str) -> str:
    """Join the PDF's column line breaks back into paragraphs. A break stays where a line ends a sentence, a
    line is a page mark or looks like a table row or heading; a word split by a hyphen is joined up."""
    out = []
    for line in text.split("\n"):
        cur = line.rstrip()
        prev = out[-1] if out else ""
        keep = (not prev or not cur.strip() or PAGE_MARK.fullmatch(prev.strip()) or PAGE_MARK.fullmatch(cur.strip())
                or "\t" in prev or "\t" in cur or "   " in prev or "   " in cur
                or (END.search(prev) and not cur.lstrip()[:1].islower())
                or (cur.strip().isupper() and len(cur.strip()) > 2) or len(prev.strip()) < 25)
        if keep:
            out.append(cur)
        elif re.search(r"[a-z]-$", prev) and cur.lstrip()[:1].islower():
            out[-1] = prev[:-1] + cur.lstrip()
        else:
            out[-1] = prev + " " + cur.lstrip()
    return "\n".join(out)


def pages_str(p1, p2) -> str:
    return f"p. {p1}" if p1 == p2 or not p2 else f"pp. {p1}-{p2}"


def label(s: dict) -> str:
    return f"{s['book']} {pages_str(s['p1'], s['p2'])}"


class RulesPanel:
    """A list (book, page, rule) above, the clicked rule's text below; a bar between them can be moved."""

    def __init__(self, parent, fonts: dict):
        self.frame = ttk.Frame(parent)
        self.rules: dict[str, dict] = {}              # list row id -> the source (with "kind")
        self.iids: dict[tuple, str] = {}              # (book, p1, p2, title) -> list row id
        ttk.Label(self.frame, text="Rules in this chat: black = cited, grey = given but not cited, italics = Search only",
                  font=fonts["small_bold"]).pack(anchor="w", pady=(0, 4))
        split = ttk.PanedWindow(self.frame, orient="vertical")
        split.pack(fill="both", expand=True)
        top = ttk.Frame(split)
        style = ttk.Style(parent)
        style.configure("Rules.Treeview", font=fonts["small"], rowheight=fonts["small"].metrics("linespace") + 6)
        style.configure("Rules.Treeview.Heading", font=fonts["small_bold"])
        self.tree = ttk.Treeview(top, columns=("where", "rule"), show="headings", selectmode="browse",
                                 style="Rules.Treeview")
        self.tree.heading("where", text="Book, page")
        self.tree.heading("rule", text="Rule")
        self.tree.column("where", width=fonts["small"].measure("WOTR6 pp. 567-568") + 16, stretch=False)
        self.tree.column("rule", width=220, stretch=True)
        bar = ttk.Scrollbar(top, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._picked)
        self.tree.tag_configure("given", foreground="#8a8a8a")
        self.tree.tag_configure("search", foreground="#8a8a8a", font=fonts["small_italic"])
        self.text = scrolledtext.ScrolledText(split, wrap="word", font=fonts["body"], padx=8, pady=6,
                                              state="disabled", cursor="arrow")
        self.text.tag_configure("h", font=fonts["h"])
        self.text.tag_configure("small", font=fonts["small"], foreground="#555555")
        self.text.tag_configure("cite", foreground="#0b6e4f", font=fonts["bold"])
        split.add(top, weight=1)
        split.add(self.text, weight=2)
        self._show(None)

    def add(self, sources: list[dict], kind: str = "cited") -> int:
        """Add sources (kind: cited, given = given to the model but not cited, search = a "Search only" hit
        without text). A rule already listed is not added again; it is raised (search -> given -> cited) and
        gets its text when the new copy has it. Returns how many were new."""
        new = 0
        for s in sources:
            key = (s["book"], s["p1"], s["p2"], s["title"])
            if key in self.iids:
                iid = self.iids[key]
                old = self.rules[iid]
                if RANK[kind] > RANK[old["kind"]] or (s.get("text") and not old.get("text")):
                    better = kind if RANK[kind] > RANK[old["kind"]] else old["kind"]
                    self.rules[iid] = dict(s if s.get("text") else old, kind=better)
                    self.tree.item(iid, tags=(better,))
                continue
            iid = str(len(self.rules) + 1)
            self.rules[iid], self.iids[key] = dict(s, kind=kind), iid
            self.tree.insert("", "end", iid=iid, values=(label(s), s["title"]), tags=(kind,))
            new += 1
        return new

    def select(self, book: str, page: int) -> None:
        """Select the first listed rule of that book that holds the page (a click on [CRB p. 12] in the chat)."""
        for iid, s in self.rules.items():
            if s["book"] == book and s["p1"] <= page <= s["p2"]:
                self.tree.selection_set(iid)
                self.tree.see(iid)
                return

    def _picked(self, _event) -> None:
        sel = self.tree.selection()
        if sel:
            self._show(self.rules[sel[0]])

    def _show(self, s: dict | None) -> None:
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        if s is None:
            t.insert("end", "Each answer adds its rules to the list above, once each: the rules it cites in black, "
                            "the rules it was given but did not cite in grey; \"Search only\" finds in grey italics.",
                     "small")
        else:
            t.insert("end", f"{s['title']}\n", "h")
            what = {"cited": "cited", "given": "given to the model, not cited", "search": "found by Search only"}
            t.insert("end", f"{label(s)}{' · ' + s['place'] if s.get('place') else ''} · {s.get('role') or s.get('type', '')}"
                            f" · {what[s['kind']]}\n\n", "small")
            if s.get("text"):
                for piece in PAGE_MARK.split(paragraphs(s["text"])):
                    t.insert("end", piece, "cite" if PAGE_MARK.fullmatch(piece) else ())
            else:
                t.insert("end", "No text here yet: \"Search only\" brings back the rule's name and place, not its "
                                "text. Ask a question about it and the text appears here.", "small")
        t.configure(state="disabled")
