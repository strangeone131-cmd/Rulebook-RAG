#!/bin/bash
# pinky_commands_add_book.sh   version 1.1.0   (Pathfinder, 2026-12-15)
# 1.1.0 finds the Pathfinder folder from its own place (no fixed path); neutral wording.
# Adds a new rulebook, done by the server's own local model, not by a person. This script stays here and is used
# again for every new book.
#   1. lists the PDFs in pathfinder/data/pdfs that are not set up yet; you pick one by its number
#   2. you may type a short id for the book (e.g. APG), or press Enter and the model proposes one
#   3. the setup: scan + the model sorts every page (about 1 s a page) -> a draft and a report
#   4. after you have read the report: the page check (it names a page; you type the number PRINTED on it),
#      then it asks "Index the book now?" -> indexing (10-15 min for a big book) and the test score
#
# HOW TO RUN (one line, as your own user - no sudo):
#   bash <Pathfinder folder>/commands/pinky_commands_add_book.sh
# Everything is shown on screen AND written to .../pathfinder/commands/add_book_<date>_<time>.log.
# Before: copy the PDF into <Pathfinder folder>/data/pdfs/. Don't run other jobs that use the model meanwhile.
# TOUCHES: data/books/drafts/ (draft + report), then, after your yes: data/books/<ID>.json and the database
# (the new book is added; the books already there are re-linked).
# NOT touched: the PDFs, the app service, the router's settings.

PF="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"          # the Pathfinder folder (this script is in its commands/)
LOG="$PF/commands/add_book_$(date +%Y%m%d_%H%M).log"
exec > >(tee -a "$LOG") 2>&1
cd "$PF" || { echo "!!! cannot enter $PF"; exit 1; }
echo "===== pinky_commands_add_book.sh 1.1.0 - start $(date '+%Y-%m-%d %H:%M:%S') ====="
echo "log: $LOG"

echo; echo "===== STEP 1: PDFs not set up yet ====="
mapfile -t NEW < <(env/bin/python - <<'EOF'
import json, pathlib
d = pathlib.Path("data")
used = {json.loads(p.read_text(encoding="utf-8")).get("pdf") for p in (d / "books").glob("*.json")}
for f in sorted((d / "pdfs").glob("*.pdf")):
    if f"pdfs/{f.name}" not in used:
        print(f.name)
EOF
)
if [ ${#NEW[@]} -eq 0 ]; then
    echo "No new PDF in $PF/data/pdfs - copy the PDF there first."
    exit 0
fi
for i in "${!NEW[@]}"; do echo "  $((i+1)). ${NEW[$i]}"; done
read -r -p "Which one? Type its number (Enter alone = stop): " N
[[ "$N" =~ ^[0-9]+$ ]] && [ "$N" -ge 1 ] && [ "$N" -le ${#NEW[@]} ] || { echo "Stopped: nothing changed."; exit 0; }
PDF="${NEW[$((N-1))]}"
echo "chosen: $PDF"
read -r -p "Short id for the book, e.g. APG (Enter alone = the model proposes one): " ID
ID=$(echo "$ID" | tr '[:lower:]' '[:upper:]' | tr -cd 'A-Z0-9')

echo; echo "===== STEP 2: the setup (scan + the model sorts the pages; about 1 s a page) ====="
START=$(date +%s)
env/bin/python -u code/pf_book_setup.py "pdfs/$PDF" ${ID:+--id "$ID"} || { echo "!!! setup failed - tell Claude"; exit 1; }
DRAFT=$(find data/books/drafts -name '*.json' -newermt "@$START" | head -1)
[ -n "$DRAFT" ] || { echo "!!! no draft written - tell Claude"; exit 1; }
DRAFT=${DRAFT#data/}

echo; echo "===== STEP 3: page check, then indexing ====="
echo "The whole report is in $PF/data/${DRAFT%.json}_setup_report.md (look at 'Rules pages' and 'Warnings')."
read -r -p "Go on to the page check? [y/n] " GO
[ "$GO" = "y" ] || { echo "Stopped after the draft. Tell Claude what looks wrong; nothing else changed."; exit 0; }
env/bin/python -u code/pf_book_setup.py --approve "$DRAFT"

echo; echo "===== end $(date '+%Y-%m-%d %H:%M:%S') - tell Claude it has finished ====="

# ---- UNDO (a book that should not be there) ----
# Tell Claude: the book's settings file data/books/<its id>.json is removed and the index is rebuilt
# without it (pf_index.py). The PDF itself is never touched.
