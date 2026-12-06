import sys, os, zipfile, subprocess, json, io, shutil

# usage: proc.py <zip path> <package name> <out dir>
zp, pkg, out = sys.argv[1], sys.argv[2], sys.argv[3]
txtdir = os.path.join(out, 'txt', pkg)
os.makedirs(txtdir, exist_ok=True)
inv = []
TEXT_EXT = {'.pdf', '.docx', '.xlsx', '.xls', '.txt', '.csv', '.doc', '.msg'}


def safe(n):
    return n.replace('/', '__').replace(' ', '_')[-180:]


def pdf_info(path):
    try:
        r = subprocess.run(['pdfinfo', path], capture_output=True, text=True, timeout=60)
        for l in r.stdout.splitlines():
            if l.startswith('Pages:'):
                return int(l.split()[1])
    except Exception:
        pass
    return None


def handle(name, data, depth):
    ext = os.path.splitext(name)[1].lower()
    rec = {'pkg': pkg, 'path': name, 'bytes': len(data), 'ext': ext}
    if ext == '.zip' and depth < 3:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                rec['children'] = len(z.infolist())
                inv.append(rec)
                for i in z.infolist():
                    if i.is_dir():
                        continue
                    if i.file_size > 1.2e9:
                        inv.append({'pkg': pkg, 'path': name + '!' + i.filename, 'bytes': i.file_size,
                                    'ext': os.path.splitext(i.filename)[1].lower(), 'skipped': 'too big'})
                        continue
                    handle(name + '!' + i.filename, z.read(i), depth + 1)
            return
        except Exception as e:
            rec['err'] = str(e)[:100]
    if ext in TEXT_EXT:
        tmp = os.path.join('/tmp', 'w' + str(os.getpid()) + ext)
        with open(tmp, 'wb') as f:
            f.write(data)
        tout = os.path.join(txtdir, safe(name) + '.txt')
        try:
            if ext == '.pdf':
                rec['pages'] = pdf_info(tmp)
                subprocess.run(['pdftotext', '-layout', tmp, tout], timeout=300, capture_output=True)
            elif ext in ('.docx', '.xlsx', '.xls', '.doc', '.csv', '.txt', '.msg'):
                if ext in ('.txt', '.csv'):
                    shutil.copy(tmp, tout)
                else:
                    r = subprocess.run(['python3', '-I', '/home/claude/scripts/office2txt.py', tmp],
                                       capture_output=True, text=True, timeout=300)
                    open(tout, 'w').write(r.stdout)
            if os.path.exists(tout):
                w = len(open(tout, errors='ignore').read().split())
                rec['words'] = w
                if w == 0:
                    os.remove(tout)
        except Exception as e:
            rec['err'] = str(e)[:100]
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    inv.append(rec)


with zipfile.ZipFile(zp) as z:
    for i in z.infolist():
        if i.is_dir():
            continue
        if i.file_size > 1.2e9:
            inv.append({'pkg': pkg, 'path': i.filename, 'bytes': i.file_size,
                        'ext': os.path.splitext(i.filename)[1].lower(), 'skipped': 'too big'})
            continue
        handle(i.filename, z.read(i), 0)

with open(os.path.join(out, 'inv', pkg + '.json'), 'w') as f:
    json.dump(inv, f)
print(pkg, len(inv), 'entries')
