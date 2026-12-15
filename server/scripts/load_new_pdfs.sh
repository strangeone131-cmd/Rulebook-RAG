#!/bin/bash
# load_new_pdfs.sh   version 1.1.0   (Pathfinder, 2026-12-15)
# 1.1.0 finds the Pathfinder folder from its own place (no fixed path); neutral wording.
# Loads EVERY new PDF in this folder, with no questions. Run it after copying one or more PDFs here.
#   For each PDF that is not loaded yet (no data/books/<ID>.json points to it):
#   1. the setup: scan + the server's model sorts every page (about 1 s a page) and proposes the book's short id
#   2. if the page numbering is SURE (the printed page numbers agree on most pages), the book is indexed
#      (10-15 min for a big book) and the tests are scored. No page check (the user's choice, 2026-12-15).
#      If NOT sure (or few rules pages, or the id is taken), the book is left as a draft and listed at the end
#      under "waiting for your page check"; later runs skip it until it is checked or its draft is removed.
#   One book failing does not stop the others.
#
# HOW TO RUN (one line on the server, as your own user - no sudo):
#   bash <Pathfinder folder>/data/pdfs/Commands/load_new_pdfs.sh
# Only PDFs directly in data/pdfs are loaded: its sub-folders (Commands/, temp/, loaded/, ...) are never looked at.
# Everything is shown on screen AND written to .../pathfinder/commands/load_new_pdfs_<date>_<time>.log.
# Don't run other jobs that use the model meanwhile. The server must stay on until it ends.
# TOUCHES: data/books/drafts/ (draft + report per book), data/books/<ID>.json and the database (each new book is
# added; the books already there are re-linked). NOT touched: the PDFs, the app service, the router's settings.

PF="$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)"    # the Pathfinder folder (this script is in data/pdfs/Commands/)
LOG="$PF/commands/load_new_pdfs_$(date +%Y%m%d_%H%M).log"
exec > >(tee -a "$LOG") 2>&1
cd "$PF" || { echo "!!! cannot enter $PF"; exit 1; }
echo "===== load_new_pdfs.sh 1.1.0 - start $(date '+%Y-%m-%d %H:%M:%S') ====="
echo "log: $LOG"

# NEW|<pdf name>  or  WAIT|<draft, relative to data>|<pdf name>
mapfile -t TODO < <(env/bin/python - <<'EOF'
import json, pathlib
d = pathlib.Path("data")
read = lambda p: json.loads(p.read_text(encoding="utf-8"))
loaded = {read(p).get("pdf") for p in (d / "books").glob("*.json")}
drafts = {read(p).get("pdf"): p.relative_to(d).as_posix() for p in (d / "books" / "drafts").glob("*.json")} \
    if (d / "books" / "drafts").is_dir() else {}
for f in sorted((d / "pdfs").glob("*.pdf")):
    key = f"pdfs/{f.name}"
    if key in loaded:
        continue
    print(f"WAIT|{drafts[key]}|{f.name}" if key in drafts else f"NEW|{f.name}")
EOF
)

DONE=(); WAITING=(); FAILED=()
for item in "${TODO[@]}"; do
    IFS='|' read -r KIND A B <<< "$item"
    [ "$KIND" = "WAIT" ] && { WAITING+=("$B  (draft: data/$A, from an earlier run)"); continue; }
    PDF="$A"
    echo; echo "===== $PDF ====="
    START=$(date +%s)
    if ! env/bin/python -u code/pf_book_setup.py "pdfs/$PDF"; then
        FAILED+=("$PDF  (setup failed - see above)"); continue
    fi
    DRAFT=$(find data/books/drafts -name '*.json' -newermt "@$START" | head -1)
    [ -n "$DRAFT" ] || { FAILED+=("$PDF  (no draft written)"); continue; }
    DRAFT=${DRAFT#data/}
    env/bin/python -u code/pf_book_setup.py --approve "$DRAFT" --auto
    case $? in
        0) DONE+=("$PDF  ($DRAFT)") ;;
        3) WAITING+=("$PDF  (draft: data/$DRAFT)") ;;
        *) FAILED+=("$PDF  (indexing failed - see above)") ;;
    esac
done

echo; echo "===== SUMMARY $(date '+%Y-%m-%d %H:%M:%S') ====="
[ ${#TODO[@]} -eq 0 ] && echo "No new PDF in $PF/data/pdfs - nothing to do."
for x in "${DONE[@]}";    do echo "LOADED:  $x"; done
for x in "${WAITING[@]}"; do echo "WAITING FOR YOUR PAGE CHECK:  $x"; done
for x in "${FAILED[@]}";  do echo "FAILED:  $x"; done
echo "Tell Claude it has finished (log: $LOG)."
