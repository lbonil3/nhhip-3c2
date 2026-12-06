"""Build a page-level full-text index (SQLite FTS5) of every NHHIP 3C-2 document.

Sources (any that exist are indexed):
  --rid-txt   folder of per-package folders of .txt files made by scripts/proc.py
              (pdftotext -layout output; pages separated by form feeds)
  --doc-txt   folder of .txt files for the TxDOT RFQ / pre-procurement PDFs
  --ocr       folder of as-built OCR .jsonl files made by scripts/ocr_tb.py

Usage:
  python build_index.py --out rid.db --rid-txt ../../work/rid/txt --doc-txt ../../work/dl/txt --ocr ../../work/asb/ocr
"""
import argparse
import glob
import json
import os
import re
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY, source TEXT, package TEXT, doc TEXT, npages INTEGER);
CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
  text, doc_id UNINDEXED, page UNINDEXED, kind UNINDEXED,
  tokenize='porter unicode61');
"""


def clean(t):
    t = re.sub(r'[ \t]{2,}', '  ', t)
    t = re.sub(r'\n\s*\n+', '\n', t)
    return t.strip()


def add_doc(cur, source, package, doc, pages, kind):
    cur.execute('INSERT INTO docs(source, package, doc, npages) VALUES (?,?,?,?)',
                (source, package, doc, len(pages)))
    did = cur.lastrowid
    n = 0
    for i, t in enumerate(pages, 1):
        t = clean(t)
        if len(t.split()) < 3:
            continue
        cur.execute('INSERT INTO pages(text, doc_id, page, kind) VALUES (?,?,?,?)', (t, did, i, kind))
        n += 1
    return n


def index_txt_folder(cur, folder, source, nested):
    total = 0
    files = glob.glob(os.path.join(folder, '*', '*.txt')) if nested else glob.glob(os.path.join(folder, '*.txt'))
    for f in sorted(files):
        package = os.path.basename(os.path.dirname(f)) if nested else source
        doc = os.path.basename(f)[:-4]
        if doc.lower().endswith('.pdf'):
            doc = doc[:-4]
        text = open(f, encoding='utf-8', errors='ignore').read()
        pages = text.split('\f') if '\f' in text else [text]
        total += add_doc(cur, source, package, doc.replace('__', '/'), pages, 'text')
    return total


def index_ocr(cur, folder):
    total = 0
    for f in sorted(glob.glob(os.path.join(folder, '*.jsonl'))):
        recs = {}
        for line in open(f):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            recs[r['page']] = r
        n = max(recs) if recs else 0
        pages = []
        kinds = set()
        for p in range(1, n + 1):
            r = recs.get(p, {})
            if r.get('textlayer'):
                pages.append(r.get('full') or '')
                kinds.add('text')
            else:
                pages.append('\n'.join(x for x in [r.get('tb') or '', r.get('full') or ''] if x))
                kinds.add('ocr')
        kind = 'ocr' if 'ocr' in kinds else 'text'
        total += add_doc(cur, 'as-builts', 'as-builts', os.path.basename(f)[:-6], pages, kind)
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='rid.db')
    ap.add_argument('--rid-txt')
    ap.add_argument('--doc-txt')
    ap.add_argument('--ocr')
    a = ap.parse_args()
    if os.path.exists(a.out):
        os.remove(a.out)
    con = sqlite3.connect(a.out)
    con.executescript(SCHEMA)
    cur = con.cursor()
    if a.doc_txt:
        print('TxDOT procurement docs:', index_txt_folder(cur, a.doc_txt, 'txdot', nested=False), 'pages')
    if a.rid_txt:
        print('RID packages:', index_txt_folder(cur, a.rid_txt, 'rid', nested=True), 'pages')
    if a.ocr:
        print('As-built pages:', index_ocr(cur, a.ocr), 'pages')
    con.commit()
    cur.execute("INSERT INTO pages(pages) VALUES('optimize')")
    con.commit()
    print('docs:', cur.execute('select count(*) from docs').fetchone()[0])
    con.close()


if __name__ == '__main__':
    main()
