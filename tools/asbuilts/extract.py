"""Step 1 - download the as-built RID packages and extract every word with its position.

For each PDF page we write one gzip TSV of words: x0 y0 x1 y1 (0-1, fraction of page
width/height, origin top-left), confidence (100 for text-layer words), text.
Pages with a usable text layer are read with PyMuPDF; scanned pages are OCR'd with
tesseract (psm 11, sparse text) after rendering to ~5000 px wide.

  python extract.py --work ~/asbuilts_work            # download + extract all
  python extract.py --work ... --only us-59-csj-0177-11-119   # one plan set
  python extract.py --work ... --jobs 2
  python extract.py --work ... --all          # also the non-plan sheets (hours of OCR)

By default only plan-type sheets are read (plan & profile, layouts, drainage, culverts,
storm sewer, geometrics: ~1,650 scanned pages plus every page that has a text layer...
text-layer pages are cheap). Page selection uses data/asbuilt_sheet_index.csv.

Outputs (in --work): zips/, pdf/<plan_set>.pdf, words/<plan_set>/<page>.tsv.gz
Re-running skips pages already done.
"""
import argparse
import csv
import gzip
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOX = 'https://txdot.app.box.com/index.php?rm=box_download_shared_file&shared_name={s}&file_id={f}'
MAX_PX = 5000  # render width for OCR
OCR_TIMEOUT = 75  # seconds per page


def slug(name):
    b = os.path.basename(name)
    while b.lower().endswith('.pdf'):
        b = b[:-4]
    return b.replace(' ', '-')


def download(work):
    zdir = work / 'zips'
    zdir.mkdir(parents=True, exist_ok=True)
    pdir = work / 'pdf'
    pdir.mkdir(exist_ok=True)
    for row in csv.DictReader(open(REPO / 'data/rid_packages.csv')):
        if 'asbuilt' not in row['file_name']:
            continue
        z = zdir / row['file_name']
        ok = z.exists() and zipfile.is_zipfile(z)
        if not ok:
            print('downloading', z.name, row['size_mb'], 'MB', flush=True)
            subprocess.run(['curl', '-sS', '-L', '--retry', '3', '-o', str(z),
                            BOX.format(s=row['box_shared_name'], f=row['box_file_id'])], check=True)
        with zipfile.ZipFile(z) as zf:
            for info in zf.infolist():
                if not info.filename.lower().endswith('.pdf'):
                    continue
                out = pdir / (slug(info.filename) + '.pdf')
                # two copies of 0177-11-085 exist; keep the one with a text layer (the larger one)
                if out.exists() and out.stat().st_size >= info.file_size:
                    continue
                with zf.open(info) as src, open(out, 'wb') as dst:
                    while True:
                        b = src.read(1 << 20)
                        if not b:
                            break
                        dst.write(b)
                print('  ', out.name, flush=True)


def text_words(page):
    import fitz  # noqa
    W, H = page.rect.width, page.rect.height
    rot = page.rotation_matrix
    out = []
    for x0, y0, x1, y1, t, *_ in page.get_text('words'):
        r = fitz.Rect(x0, y0, x1, y1) * rot
        out.append((r.x0 / W, r.y0 / H, r.x1 / W, r.y1 / H, 100, t))
    return out


def ocr_words(pdf, pno, tmp):
    png = os.path.join(tmp, 'p')
    subprocess.run(['pdftoppm', '-f', str(pno), '-l', str(pno), '-gray', '-png',
                    '-scale-to', str(MAX_PX), '-singlefile', pdf, png], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    png += '.png'
    from PIL import Image
    try:
        r = subprocess.run(['tesseract', png, '-', '--psm', '11', '-c', 'tessedit_do_invert=0', 'tsv'],
                           capture_output=True, text=True, timeout=OCR_TIMEOUT)
    except subprocess.TimeoutExpired:
        # some scans (hatching, halftone) make sparse-text OCR crawl: retry smaller, then give up
        im = Image.open(png)
        im.thumbnail((MAX_PX * 3 // 5, MAX_PX * 3 // 5))
        im.save(png)
        try:
            r = subprocess.run(['tesseract', png, '-', '--psm', '11', '-c', 'tessedit_do_invert=0', 'tsv'],
                               capture_output=True, text=True, timeout=OCR_TIMEOUT)
        except subprocess.TimeoutExpired:
            os.remove(png)
            return []
    w, h = Image.open(png).size
    out = []
    for line in r.stdout.splitlines()[1:]:
        f = line.split('\t')
        if len(f) < 12 or not f[11].strip():
            continue
        conf = float(f[10])
        if conf < 30:
            continue
        x, y, ww, hh = map(int, f[6:10])
        out.append((x / w, y / h, (x + ww) / w, (y + hh) / h, int(conf), f[11].strip()))
    os.remove(png)
    return out


def has_text_layer(page):
    t = page.get_text('text')
    return len(re.findall(r'[A-Za-z]{3,}', t)) >= 25


def do_pages(args):
    pdf, pages, outdir = args
    import fitz
    doc = fitz.open(pdf)
    done = 0
    with tempfile.TemporaryDirectory() as tmp:
        for pno in pages:
            out = Path(outdir) / f'{pno}.tsv.gz'
            if out.exists():
                continue
            page = doc[pno - 1]
            if has_text_layer(page):
                words, src = text_words(page), 'text'
            else:
                words, src = ocr_words(pdf, pno, tmp), 'ocr'
            with gzip.open(str(out) + '.tmp', 'wt') as f:
                f.write(f'#source\t{src}\n')
                for w in words:
                    f.write('%.5f\t%.5f\t%.5f\t%.5f\t%d\t%s\n' % (*w[:5], w[5].replace('\t', ' ')))
            os.replace(str(out) + '.tmp', out)
            done += 1
    return pdf, done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True, type=Path)
    ap.add_argument('--only', help='substring of plan-set name')
    ap.add_argument('--pages', help='only these page numbers, e.g. 1-20,35')
    ap.add_argument('--jobs', type=int, default=os.cpu_count() or 2)
    ap.add_argument('--no-download', action='store_true')
    ap.add_argument('--all', action='store_true',
                    help='also OCR the non-plan sheets (traffic control, signing, standards...); slow')
    a = ap.parse_args()
    if not a.no_download:
        download(a.work)
    import fitz
    # plan-type sheets (layouts, plan & profile, drainage) first, everything else after
    prio, textp = set(), set()
    K = re.compile(r'PLAN ?& ?PROFILE|PLAN AND PROFILE|LAYOUT|STORM|INLET|CULVERT|LATERAL|PUMP|DRAINAGE|OUTFALL|SEWER|'
                   r'ROADWAY PLAN|GEOMETRIC|ALIGNMENT', re.I)
    for r in csv.DictReader(open(REPO / 'data/asbuilt_sheet_index.csv')):
        if r['category'] in ('Roadway plan / profile', 'Drainage') or K.search(r['title_block_text']):
            prio.add((r['plan_set'].replace('.pdf', ''), int(r['pdf_page'])))
        if r['source'] == 'text':
            textp.add((r['plan_set'].replace('.pdf', ''), int(r['pdf_page'])))
    first, later = [], []
    for pdf in sorted((a.work / 'pdf').glob('*.pdf')):
        name = pdf.stem
        if a.only and a.only not in name:
            continue
        n = len(fitz.open(pdf))
        pages = list(range(1, n + 1))
        if a.pages:
            want = set()
            for part in a.pages.split(','):
                lo, _, hi = part.partition('-')
                want.update(range(int(lo), int(hi or lo) + 1))
            pages = [p for p in pages if p in want]
        outdir = a.work / 'words' / name
        outdir.mkdir(parents=True, exist_ok=True)
        key = name.replace('.pdf', '')
        hi = [p for p in pages if (key, p) in prio or (key, p) in textp]
        lo = [p for p in pages if (key, p) not in prio and (key, p) not in textp]
        # chunks of 20 pages so both workers stay busy on big sets
        for lst, dest in ((hi, first), (lo, later)):
            for i in range(0, len(lst), 20):
                dest.append((str(pdf), lst[i:i + 20], str(outdir)))
    tasks = first + (later if a.all else [])
    total = 0
    with ProcessPoolExecutor(a.jobs) as ex:
        for pdf, done in ex.map(do_pages, tasks):
            total += done
            if done:
                print(f'{total} pages done ({Path(pdf).stem})', flush=True)
    print('extract finished,', total, 'new pages')


if __name__ == '__main__':
    sys.exit(main())
