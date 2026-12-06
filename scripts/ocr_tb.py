import sys, os, subprocess, json, tempfile
from PIL import Image

# usage: ocr_tb.py <pdf> <out jsonl>
pdf, out = sys.argv[1], sys.argv[2]
n = int([l for l in subprocess.run(['pdfinfo', pdf], capture_output=True, text=True).stdout.splitlines()
         if l.startswith('Pages:')][0].split()[1])
done = set()
if os.path.exists(out):
    for l in open(out):
        try:
            done.add(json.loads(l)['page'])
        except Exception:
            pass
tmp = tempfile.mkdtemp()
DPI = 130
sizes = {}
for l in subprocess.run(['pdfinfo', '-f', '1', '-l', str(n), pdf], capture_output=True, text=True).stdout.splitlines():
    if l.startswith('Page') and 'size:' in l:
        parts = l.split()
        pg = int(parts[1]); w = float(parts[3]); h = float(parts[5])
        sizes.setdefault(pg, {})['wh'] = (w, h)
    if l.startswith('Page') and 'rot:' in l:
        parts = l.split()
        sizes.setdefault(int(parts[1]), {})['rot'] = int(parts[3])
with open(out, 'a') as fo:
    for p in range(1, n + 1):
        if p in done:
            continue
        # skip pages that already have a text layer
        t = subprocess.run(['pdftotext', '-f', str(p), '-l', str(p), pdf, '-'], capture_output=True, text=True).stdout
        rec = {'page': p}
        if len(t.split()) > 40:
            rec['textlayer'] = True
            rec['full'] = t[:4000]
            fo.write(json.dumps(rec) + '\n')
            continue
        base = os.path.join(tmp, 'pg')
        w, h = sizes.get(p, {}).get('wh', (1224, 792))
        if sizes.get(p, {}).get('rot', 0) in (90, 270):
            w, h = h, w
        W, H = int(w / 72 * DPI), int(h / 72 * DPI)
        if p <= 3:
            subprocess.run(['pdftoppm', '-r', '150', '-gray', '-f', str(p), '-l', str(p), '-png', pdf, base], capture_output=True)
        elif W >= H:
            subprocess.run(['pdftoppm', '-r', str(DPI), '-gray', '-f', str(p), '-l', str(p), '-x', str(int(W*0.70)), '-y', str(int(H*0.68)),
                            '-W', str(W - int(W*0.70)), '-H', str(H - int(H*0.68)), '-png', pdf, base], capture_output=True)
        else:
            subprocess.run(['pdftoppm', '-r', str(DPI), '-gray', '-f', str(p), '-l', str(p), '-x', '0', '-y', str(int(H*0.80)),
                            '-W', str(W), '-H', str(H - int(H*0.80)), '-png', pdf, base], capture_output=True)
        imgs = [f for f in os.listdir(tmp) if f.endswith('.png')]
        if not imgs:
            continue
        img = os.path.join(tmp, imgs[0])
        try:
            if p <= 3:
                im = Image.open(img); w2, h2 = im.size
                if w2 < h2:
                    im.crop((0, int(h2 * 0.80), w2, h2)).save(img + '.tb.png')
                else:
                    im.crop((int(w2 * 0.70), int(h2 * 0.68), w2, h2)).save(img + '.tb.png')
            else:
                os.rename(img, img + '.tb.png')
            rec['tb'] = subprocess.run(['tesseract', img + '.tb.png', '-', '--psm', '6'],
                                       capture_output=True, text=True).stdout
            if p <= 3:
                rec['full'] = subprocess.run(['tesseract', img, '-', '--psm', '11'],
                                             capture_output=True, text=True).stdout
        except Exception as e:
            rec['err'] = str(e)[:100]
        for f in os.listdir(tmp):
            os.remove(os.path.join(tmp, f))
        fo.write(json.dumps(rec) + '\n')
        fo.flush()
print('done', pdf)
