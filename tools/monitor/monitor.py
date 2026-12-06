"""Watch TxDOT's NHHIP 3C-2 procurement pages and report what changed.

For each page it records:
  * every linked document (TxDOT PDF links and Box shares), with link text
  * for Box shares: the file name, Box file id and size (a new upload changes these)
  * the "(Updated <date>)" notes TxDOT prints next to RID folders
  * a hash of the page's main text, plus the text itself, so prose changes
    (new teams, shortlist, dates) are caught and shown as a diff

Usage:
  python monitor.py                 # compare with state.json, print report, update state + CHANGELOG.md
  python monitor.py --dry-run       # compare and print only
Exit code: 0 = no change, 10 = changes found, 1 = error.
"""
import argparse
import datetime as dt
import difflib
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.request

BASE = 'https://www.txdot.gov'
PAGES = {
    'overview': '/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2.html',
    'pre-procurement': '/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/pre-procurement.html',
    'rfq': '/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/rfq.html',
    'rid': '/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/rid.html',
    # pages TxDOT will add as the procurement moves on; 404 until then
    'rfp': '/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/rfp.html',
    'draft-rfp': '/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/draft-rfp.html',
}
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, 'state.json')
CHANGELOG = os.path.join(HERE, 'CHANGELOG.md')
UA = {'User-Agent': 'Mozilla/5.0 (NHHIP-3C2 monitor; personal research)'}


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode('utf-8', 'ignore')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, ''
            err = e
        except Exception as e:  # network hiccup
            err = e
        time.sleep(3 * (i + 1))
    raise RuntimeError(f'{url}: {err}')


def main_text(page_html):
    t = re.sub(r'(?is)<(script|style|noscript)\b.*?</\1>', ' ', page_html)
    # keep the article body; TxDOT wraps it in <main>
    m = re.search(r'(?is)<main\b.*?</main>', t)
    t = m.group(0) if m else t
    t = re.sub(r'(?i)<br\s*/?>|</(p|li|h\d|tr|div)>', '\n', t)
    t = html.unescape(re.sub(r'<[^>]+>', ' ', t))
    lines = [' '.join(x.split()) for x in t.split('\n')]
    return '\n'.join(x for x in lines if x)


def links(page_html):
    out = {}
    for m in re.finditer(r'(?is)<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page_html):
        href, txt = m.group(1), ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', m.group(2))).split())
        if href.startswith('/'):
            href = BASE + href
        if re.search(r'\.(pdf|xlsx?|docx?|zip)(\?|$)', href, re.I) or 'box.com/s/' in href:
            out[href] = txt
    return out


def box_meta(url):
    status, t = get(url)
    m = re.search(r'"typedID":"(f_\d+)".{0,600}?"name":"([^"]+)".{0,400}?"itemSize":(\d+)', t)
    if not m:
        return {'error': f'no file metadata (status {status})'}
    return {'file_id': m.group(1), 'name': m.group(2), 'bytes': int(m.group(3))}


def snapshot():
    snap = {'taken': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'pages': {}}
    for key, path in PAGES.items():
        status, page = get(BASE + path)
        if status == 404:
            snap['pages'][key] = {'status': 404}
            continue
        text = main_text(page)
        docs = links(page)
        boxes = {}
        for href in docs:
            if 'box.com/s/' in href:
                boxes[href] = box_meta(href)
                time.sleep(0.5)
        snap['pages'][key] = {
            'status': status,
            'hash': hashlib.sha256(text.encode()).hexdigest()[:16],
            'text': text,
            'docs': docs,
            'box': boxes,
            'updated_notes': sorted(set(re.findall(r'\(Updated ([A-Z][a-z]+\.? \d{1,2}, \d{4})\)', text))),
        }
    return snap


def compare(old, new):
    report = []
    for key in PAGES:
        o, n = old.get('pages', {}).get(key, {}), new['pages'][key]
        if o.get('status') != n.get('status'):
            report.append(f'**{key}**: page status {o.get("status", "new")} -> {n.get("status")}')
        if n.get('status') == 404:
            continue
        od, nd = o.get('docs', {}), n.get('docs', {})
        for h in nd.keys() - od.keys():
            label = nd[h] or h.rsplit('/', 1)[-1]
            extra = n['box'].get(h, {}).get('name')
            report.append(f'**{key}**: NEW document - {label}' + (f' ({extra})' if extra else '') + f' <{h}>')
        for h in od.keys() - nd.keys():
            report.append(f'**{key}**: removed document - {od[h] or h}')
        for h, meta in n.get('box', {}).items():
            pm = o.get('box', {}).get(h)
            if pm and (pm.get('file_id') != meta.get('file_id') or pm.get('bytes') != meta.get('bytes')):
                report.append(f'**{key}**: Box file REPLACED - {pm.get("name")} -> {meta.get("name")} '
                              f'({pm.get("bytes", 0) / 1e6:.1f} MB -> {meta.get("bytes", 0) / 1e6:.1f} MB)')
        if set(n.get('updated_notes', [])) - set(o.get('updated_notes', [])):
            report.append(f'**{key}**: new "Updated" dates: '
                          + ', '.join(sorted(set(n['updated_notes']) - set(o.get('updated_notes', [])))))
        if o.get('hash') and o.get('hash') != n.get('hash'):
            diff = [ln for ln in difflib.unified_diff(o.get('text', '').split('\n'), n['text'].split('\n'),
                                                       lineterm='', n=0)
                    if ln[:1] in '+-' and not ln.startswith(('+++', '---'))]
            if diff:
                report.append(f'**{key}**: page text changed:\n```diff\n' + '\n'.join(diff[:60]) + '\n```')
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    old = json.load(open(STATE)) if os.path.exists(STATE) else {}
    try:
        new = snapshot()
    except Exception as e:
        print('ERROR:', e)
        return 1
    if not old:
        report = ['Baseline snapshot recorded.']
    else:
        report = compare(old, new)
    stamp = new['taken'][:16].replace('T', ' ') + ' UTC'
    if report:
        print(f'## {stamp}\n' + '\n'.join('- ' + r for r in report))
    else:
        print(f'{stamp}: no changes.')
    if not a.dry_run:
        json.dump(new, open(STATE, 'w'), indent=1, sort_keys=True)
        if report:
            prev = open(CHANGELOG).read() if os.path.exists(CHANGELOG) else '# TxDOT NHHIP 3C-2 page changes\n'
            head, _, rest = prev.partition('\n')
            entry = f'\n## {stamp}\n' + '\n'.join('- ' + r for r in report) + '\n'
            open(CHANGELOG, 'w').write(head + '\n' + entry + rest)
    return 10 if (report and old) else 0


if __name__ == '__main__':
    sys.exit(main())
