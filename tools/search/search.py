"""Search the NHHIP 3C-2 document index.

Examples:
  python search.py "pond A"                     # phrase-ish search (all words)
  python search.py '"inverted siphon"'          # exact phrase
  python search.py "pump NEAR station" --pkg drainage
  python search.py "1093+00" --limit 50
  python search.py "groundwater piezometer" --doc geotech --csv hits.csv

Query syntax is SQLite FTS5: AND / OR / NOT, "exact phrase", prefix*, NEAR(a b, 10).
Station numbers like 1093+00 are matched as a phrase automatically.
"""
import argparse
import csv
import os
import re
import sqlite3
import sys

DB = os.environ.get('NHHIP_DB', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rid.db'))


def ensure_db(db=DB):
    """Unpack rid.db from data/rid.db.gz the first time."""
    if os.path.exists(db):
        return
    gz = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'rid.db.gz')
    if not os.path.exists(gz):
        sys.exit(f'Index not found: {db}. Build it with build_index.py or add data/rid.db.gz.')
    import gzip
    import shutil
    print('Unpacking search index (first run only)...', file=sys.stderr)
    with gzip.open(gz, 'rb') as fi, open(db, 'wb') as fo:
        shutil.copyfileobj(fi, fo)


def to_fts(q):
    # quote tokens with punctuation FTS5 would choke on (stations, sizes like 10'x5')
    if any(op in q for op in ('"', ' AND ', ' OR ', ' NOT ', 'NEAR(')):
        return q
    toks = []
    for t in q.split():
        if re.search(r'[^\w*]', t):
            toks.append('"' + re.sub(r'[^\w]+', ' ', t).strip() + '"')
        else:
            toks.append(t)
    return ' '.join(toks)


def search(q, limit=20, pkg=None, doc=None, kind=None, db=DB):
    con = sqlite3.connect(db)
    sql = ("SELECT d.package, d.doc, p.page, p.kind, "
           "snippet(pages, 0, '[', ']', ' ... ', 18) AS snip, bm25(pages) AS score "
           "FROM pages p JOIN docs d ON d.id = p.doc_id WHERE pages MATCH ?")
    args = [to_fts(q)]
    if pkg:
        sql += ' AND d.package LIKE ?'
        args.append('%' + pkg + '%')
    if doc:
        sql += ' AND d.doc LIKE ?'
        args.append('%' + doc + '%')
    if kind:
        sql += ' AND p.kind = ?'
        args.append(kind)
    sql += ' ORDER BY score LIMIT ?'
    args.append(limit)
    rows = con.execute(sql, args).fetchall()
    total = con.execute('SELECT count(*) FROM pages WHERE pages MATCH ?', [to_fts(q)]).fetchone()[0]
    con.close()
    return total, rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('query')
    ap.add_argument('--limit', type=int, default=20)
    ap.add_argument('--pkg', help='filter by package name, e.g. drainage, utilities, as-builts, txdot')
    ap.add_argument('--doc', help='filter by document name substring')
    ap.add_argument('--kind', choices=['text', 'ocr'])
    ap.add_argument('--csv', help='write all returned hits to this CSV file')
    ap.add_argument('--db', default=DB)
    a = ap.parse_args()
    ensure_db(a.db)
    total, rows = search(a.query, a.limit, a.pkg, a.doc, a.kind, a.db)
    print(f'{total} matching pages (showing {len(rows)})\n')
    for pkg, doc, page, kind, snip, _ in rows:
        snip = ' '.join(snip.split())
        print(f'{pkg} / {doc}  p.{page}{"  (OCR)" if kind == "ocr" else ""}\n    {snip}\n')
    if a.csv:
        with open(a.csv, 'w', newline='') as f:
            w = csv.writer(f)
            w.writerow(['package', 'document', 'page', 'kind', 'snippet'])
            for r in rows:
                w.writerow(r[:5])
        print('wrote', a.csv)


if __name__ == '__main__':
    main()
