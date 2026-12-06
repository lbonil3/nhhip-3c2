"""Tiny local web page for searching the NHHIP 3C-2 index.

  python serve.py            then open http://localhost:8765
Uses only the Python standard library.
"""
import html
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from search import DB, search, ensure_db  # noqa: E402

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>NHHIP 3C-2 search</title>
<style>body{font:15px/1.45 system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#1d2329}
input,select{font:inherit;padding:6px 8px}input[name=q]{width:55%}button{font:inherit;padding:6px 14px}
.hit{border-bottom:1px solid #e3e6ea;padding:10px 0}.meta{color:#5b6670;font-size:13px}mark{background:#ffe58a}
.ocr{background:#eef;border-radius:3px;padding:0 4px;font-size:12px}</style></head><body>
<h2>NHHIP 3C-2 document search</h2>
<form><input name="q" value="@@q@@" placeholder='e.g. "pond A", pump station, 1093+00, siphon'>
<select name="pkg"><option value="">All sources</option>@@opts@@</select>
<button>Search</button></form><p class="meta">@@summary@@</p>@@hits@@
<p class="meta">Syntax: words are ANDed; "exact phrase"; OR; NOT; prefix*. OCR hits come from scanned as-built title blocks.</p>
</body></html>"""

GROUPS = ['txdot', 'drainage', 'utilities', 'row', 'railroad', 'environmental', 'geotech', 'schematic',
          'agreements', 'iajr', 'adjacent', 'as-builts']


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.parse_qs(u.query)
        q = (p.get('q') or [''])[0]
        pkg = (p.get('pkg') or [''])[0]
        hits, summary = '', ''
        if q:
            try:
                total, rows = search(q, 60, pkg or None)
                summary = f'{total} matching pages; showing {len(rows)}'
                for package, doc, page, kind, snip, _ in rows:
                    s = html.escape(' '.join(snip.split())).replace('[', '<mark>').replace(']', '</mark>')
                    tag = ' <span class="ocr">OCR</span>' if kind == 'ocr' else ''
                    hits += (f'<div class="hit"><b>{html.escape(doc)}</b> &middot; p.{page}{tag}'
                             f'<div class="meta">{html.escape(package)}</div><div>{s}</div></div>')
            except Exception as e:  # bad FTS syntax etc.
                summary = 'Query error: ' + html.escape(str(e))
        opts = ''.join(f'<option value="{g}"{" selected" if g == pkg else ""}>{g}</option>' for g in GROUPS)
        body = (PAGE.replace('@@q@@', html.escape(q)).replace('@@opts@@', opts)
                .replace('@@summary@@', summary).replace('@@hits@@', hits)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    ensure_db(DB)
    port = int(os.environ.get('PORT', 8765))
    print(f'Open http://localhost:{port}')
    HTTPServer(('127.0.0.1', port), H).serve_forever()
