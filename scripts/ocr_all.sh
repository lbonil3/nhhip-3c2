#!/bin/bash
cd /home/claude/asb
cat pdfs.txt | xargs -P 2 -I{} bash -c 'f="{}"; o="ocr/$(basename "$f" .pdf).jsonl"; python3 -I /home/claude/scripts/ocr_tb.py "$f" "$o" >> ocr/progress.log 2>&1'
echo ALLDONE >> ocr/progress.log
