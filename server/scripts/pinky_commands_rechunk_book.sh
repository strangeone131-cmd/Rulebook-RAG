#!/bin/bash
# pinky_commands_rechunk_book.sh   version 1.1.0   (Pathfinder, 2026-12-15)
# 1.1.0 finds the Pathfinder folder from its own place (no fixed path).
# Re-cuts ONE book's rules into pieces (rule chunks) with the current code, from the pages already stored:
# no LLM, no page sorting. Then meaning-search vectors for the new pieces, links over all books, the quality
# check and the test score. Use it after Claude changes how books are cut (pf_chunk.py). A few minutes a book.
# This script stays here and is used again whenever a book must be re-cut.
#
# HOW TO RUN (one line, as your own user - no sudo). It lists the books and asks which id:
#   bash <Pathfinder folder>/commands/pinky_commands_rechunk_book.sh
# Everything is shown on screen AND written to .../pathfinder/commands/rechunk_book_<date>_<time>.log.
# TOUCHES: the book's rule chunks, entries and vectors in the database; the links of all books.
# NOT touched: the PDFs, the book's settings file, its stored pages and tables.

PF="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"          # the Pathfinder folder (this script is in its commands/)
LOG="$PF/commands/rechunk_book_$(date +%Y%m%d_%H%M).log"
exec > >(tee -a "$LOG") 2>&1
cd "$PF" || { echo "!!! cannot enter $PF"; exit 1; }
echo "===== pinky_commands_rechunk_book.sh 1.1.0 - start $(date '+%Y-%m-%d %H:%M:%S') ====="
echo "Books in the database:"
env/bin/python code/pf_remove_book.py --list
read -r -p "Id of the book to re-cut (Enter alone = stop): " ID
ID=$(echo "$ID" | tr '[:lower:]' '[:upper:]' | tr -cd 'A-Z0-9')
[ -n "$ID" ] || { echo "Stopped: nothing changed."; exit 0; }
SETTINGS=$(env/bin/python - "$ID" <<'EOF'
import json, pathlib, sys
for p in sorted(pathlib.Path("data/books").glob("*.json")):
    if json.loads(p.read_text(encoding="utf-8")).get("book") == sys.argv[1]:
        print(p); break
EOF
)
[ -n "$SETTINGS" ] || { echo "!!! no settings file for $ID in data/books - nothing changed"; exit 1; }
echo "settings: $SETTINGS"
env/bin/python -u code/pf_chunk.py "$SETTINGS" || { echo "!!! re-cut failed - tell Claude"; exit 1; }
env/bin/python -u -c "import sys; sys.path.insert(0, 'code'); from pf_setup_report import quality_problem; \
print('QUALITY:', quality_problem('$ID') or 'OK')"
env/bin/python -u code/pf_score.py
echo "===== end $(date '+%Y-%m-%d %H:%M:%S') - tell Claude it has finished ====="
