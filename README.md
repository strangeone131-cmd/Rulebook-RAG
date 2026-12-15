# Pathfinder PDF - a rules assistant that cites its sources

Ask a question about a tabletop game's rulebooks in plain words ("can I charge and cleave in the same
round?") and get a short answer that cites the book and the printed page for every point, then a list of
the rules it used, each one clickable to read. Follow-up questions build on the conversation ("why?").

It is a retrieval-augmented generation (RAG) system that runs entirely on hardware at home: a Linux server
with a GPU holds the books, the search index and a local language model; a small desktop app asks it
questions over the home network. No cloud services, and the books never leave the server.

## What it does
- **Loads PDF rulebooks by itself.** A new PDF dropped into a folder is scanned, its pages are sorted by
  the local model (rules, story, adverts, index, ...), its layout is worked out (heading fonts and levels,
  running headers, page-number offset) and it is indexed, with no settings written by hand. An automatic
  quality check removes a badly cut book instead of letting it pollute the index.
- **Cuts books into rules, not pages.** Each rule becomes one searchable piece with its chapter, section
  and type (spell, feat, monster, magic item, table, ...); bold lead-in terms (conditions) are kept apart.
- **Links rules together:** cross-references ("functions as X", "see page N"), term definitions, and the
  same rule across books, with an order of precedence (errata before supplements before the core book).
- **Searches two ways at once:** full-text keyword search (SQLite FTS5) and meaning search (small local
  embedding model), merged and reranked by a cross-encoder.
- **Answers only from what it found.** The model is told to cite every point; the code then checks each
  cited book and page against the rules it was actually given, and flags anything else.
- **Remembers the conversation:** earlier questions and answers (text only, never the rule texts) go with
  each new question, trimmed oldest-first to fit the model's context window.
- **One database per game**, chosen from a list in the app.
- **Tested:** a set of test questions with the pages a correct answer must reach is scored after every
  change, so a change that helps one book but hurts another shows up at once.

## How it fits together

    Desktop app (Tkinter)                 Server (Linux, GPU)
    ---------------------                 -------------------------------------------------------
    pf_window.py  --HTTP/JSON-->  shared app service  -->  pf_job.py  -->  pf_answer.py
    pf_ask.py         (one door for several apps,              |          rewrite -> search -> answer
                       access key checked by pf_job)            |          -> check citations
                                                                v
                                       SQLite: pages, tables, rule chunks, links, vectors (one file per game)
                                       llama.cpp model router (OpenAI-style /v1/chat/completions)

## Repository layout

    code\
      server\          everything that runs on the server
        scripts\       the shell scripts run there (load new PDFs, re-cut, remove a book)
      app\             the desktop app (Python's own libraries only)

The repository holds code only. Beside it, never in git:

    data\   books' settings, the database, logs, models, private settings (addresses, access key)
    env\    the Python environment
    app\    the installed app: a copy of code\app\ plus its private app_settings.json

On the server the code is a flat copy of `code\server\` in `<install>/code/`, next to `<install>/data/`.
The code finds the data folder beside it, or the folder named by the environment variable
`PATHFINDER_DATA`.

## Server files (code\server)
| File | What it does |
|---|---|
| pf_book_setup.py | Sets up a new book by itself: scan, page sorting by the local model, layout, settings draft, report; then indexing. |
| pf_setup_scan.py, pf_setup_headings.py | The scan (no model): page labels, fonts, page offset, chapter and heading styles, running headers. |
| pf_setup_report.py | The setup report, the automatic approval and its quality check. |
| pf_index.py | Extracts and indexes one book (pages, tables) from its settings; then runs pf_chunk.py. |
| pf_chunk.py | Cuts a book into rule chunks by its headings, with types and lead-in terms; then runs pf_embed.py and pf_links.py. |
| pf_embed.py | Meaning search: a vector per rule chunk; reranking of candidates. |
| pf_links.py | Cross-references, term map and same-rule links over all books. |
| pf_search.py | Keyword and meaning search merged and reranked; the answer step's context within a token budget. |
| pf_sources.py | Page marks inside multi-page rules, and each rule's place in its book. |
| pf_prompts.py | The model's instructions (question rewrite, answer rules). |
| pf_answer.py | The answer step: rewrite, search, answer, citation check, conversation history. |
| pf_llm.py | The connection to the model server: settings, finding the router, loading the model, one chat call. |
| pf_job.py | One request, JSON in and JSON out, access key checked: what the shared app service runs. |
| pf_service.py | A stand-alone HTTP service with the same requests, for use without a shared service. |
| pf_remove_book.py, pf_rename_book.py | Take a book out of the database, or give it a new id. |
| pf_score.py, pf_answer_test.py | Score the search on the test questions; run the answer step on them for review. |
| pf_common.py | Data folder, database layout, games, query helpers. |
| requirements.txt | Exact pinned versions of the Python libraries. |

## App files (code\app)
| File | What it does |
|---|---|
| pf_window.py | The window: game list, tabs, the connection status. |
| pf_window_chat.py | One tab: the conversation on the left, a movable bar, a token gauge. |
| pf_window_rules.py | The right side: every rule the answers used, listed once (cited, given but not cited, search finds), and its text. |
| pf_ask.py | Talks to the server (tries each address in turn); also a command-line client. |
| Pathfinder rules.bat | Starts the window without a console. |
| app_settings.example.json | The settings layout with placeholders (the real file is private). |

## Running it
Server (Linux):

    python3 -m venv env
    env/bin/python -m pip install --only-binary=:all: -r code/requirements.txt
    bash data/pdfs/Commands/load_new_pdfs.sh          # loads every new PDF in data/pdfs
    env/bin/python code/pf_search.py "your question"   # search from the command line
    env/bin/python code/pf_answer.py "your question"   # answer from the command line
    env/bin/python code/pf_score.py                    # score the test questions

Desktop: copy `code\app\` to a folder, copy `app_settings.example.json` to `app_settings.json`, fill in
the server's address and access key, and double-click `Pathfinder rules.bat`.

You need your own PDFs and a local model server: no books, data or models are included.

## Built with
Python 3.14, PyMuPDF (PDF text, page labels, fonts, tables), SQLite with FTS5, fastembed with onnxruntime
(BAAI/bge-small-en-v1.5 for meaning search, ms-marco-MiniLM-L-6-v2 for reranking, both run on the CPU),
a llama.cpp router serving a local model, and Tkinter. Developed with Claude Code as the coding assistant.

## Privacy
Server addresses, access keys and machine names are read at run time from private settings files beside
the code, never from the repository. The .gitignore blocks PDFs, databases, logs, environments and
settings files, in case one is ever copied into the code folder.

## Licence
This code uses PyMuPDF, which is licensed under the AGPL-3.0, so it is shared under the AGPL-3.0 as well.
