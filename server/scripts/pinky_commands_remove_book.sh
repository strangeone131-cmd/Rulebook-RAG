#!/bin/bash
# pinky_commands_remove_book.sh   version 1.1.0   (Pathfinder, 2026-12-15)
# 1.1.0 finds the Pathfinder folder from its own place (no fixed path).
# Takes ONE book out of the database (pages, tables, rule chunks, vectors; links rebuilt over the rest).
# Its settings file and drafts move to data/books/removed/ (kept). The PDF is NOT touched:
#   - PDF left in data/pdfs/  -> the next load_new_pdfs.sh loads the book afresh (use this to redo a bad book)
#   - PDF taken out of data/pdfs/ -> the book stays out
# This script stays here and is used again whenever a book must go.
#
# HOW TO RUN (one line, as your own user - no sudo). It lists the books and asks which id, then asks y/n:
#   bash <Pathfinder folder>/data/pdfs/Commands/pinky_commands_remove_book.sh
# Everything is shown on screen AND written to .../pathfinder/commands/remove_book_<date>_<time>.log.

PF="$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)"    # the Pathfinder folder (this script is in data/pdfs/Commands/)
LOG="$PF/commands/remove_book_$(date +%Y%m%d_%H%M).log"
exec > >(tee -a "$LOG") 2>&1
cd "$PF" || { echo "!!! cannot enter $PF"; exit 1; }
echo "===== pinky_commands_remove_book.sh 1.1.0 - start $(date '+%Y-%m-%d %H:%M:%S') ====="
echo "Books in the database:"
env/bin/python code/pf_remove_book.py --list
read -r -p "Id of the book to remove (Enter alone = stop): " ID
[ -n "$ID" ] || { echo "Stopped: nothing changed."; exit 0; }
env/bin/python -u code/pf_remove_book.py "$ID"
echo; echo "Books now:"; env/bin/python code/pf_remove_book.py --list
echo "===== end $(date '+%Y-%m-%d %H:%M:%S') - tell Claude it has finished ====="
