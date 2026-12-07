"""Step 4 - write the Google Earth KMZ from out/sheets.json (made by analyze.py).

Folders:
  Cobertura 3C-2          corridor in 500-ft pieces: green = located as-built plan sheets,
                          yellow = only inside a plan set's limits, red = no as-built
  Juegos de planos        one line per plan set along its corridor (limits)
  Hojas                   one point per located sheet, by plan set (title, page, how it was placed)
  Drenaje existente       drainage sheets with pipe / box sizes, inlets, pumps, flowlines
  Estructuras existentes  bridge / wall sheets with NBI numbers and girder types
  Planos superpuestos     plan sheets draped on the ground (off by default; tick a set to see it)

  python build_kmz.py --work ~/asbuilts_work [--out out/asbuilts_3c2.kmz] [--no-overlays]
         [--px 1400] [--split]   (--split writes the draped sheets to a second KMZ, <out>_planos.kmz)
"""
import argparse
import html
import io
import json
import math
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from geo import Corridor, to_ll  # noqa: E402

KIND_ES = {'plan_profile': 'Planta y perfil', 'layout': 'Planta / layout', 'drainage': 'Drenaje', 'other': 'Otra'}
KIND_COLOR = {'plan_profile': 'ff00a5ff', 'layout': 'ff00ffff', 'drainage': 'ffffaa00', 'other': 'ffc0c0c0'}  # aabbggrr
COV_ID = {'con hojas ubicadas': 'ok', 'solo extensión del juego': 'ext', 'sin as-built': 'gap'}
COV_COLOR = {'con hojas ubicadas': 'ff00c000', 'solo extensión del juego': 'ff00d7ff', 'sin as-built': 'ff0000ff'}
SET_COLORS = ['ff1f77b4', 'ff0e7fff', 'ff2ca02c', 'ff2827d6', 'ffbd6794', 'ff4b568c', 'ffc277e3', 'ff7f7f7f',
              'ff22bdbc', 'ffcfbe17', 'ffe8c7ae', 'ff78bbff', 'ff8adf98', 'ff9698ff', 'ffd5b0c5', 'ff949cc4']


def esc(s):
    return html.escape(str(s or ''), quote=True)


def box_link(st):
    b = st.get('box')
    return b


def set_label(ps):
    return ps.replace('-csj-', ' CSJ ').replace('-', ' ')


def sheet_desc(sh, st, pk, thumb=None):
    rows = [('Juego', set_label(sh['plan_set'])), ('Página del PDF', sh['page']),
            ('Tipo', KIND_ES.get(sh['kind'], sh['kind'])), ('Categoría (índice)', sh['category']),
            ('Año del plano', sh['year'] or '—'), ('Ubicación', f"{sh['conf']} — {sh['method']}"),
            ('Calles leídas', ', '.join(sh['streets']) or '—')]
    dr = sh.get('drainage')
    if dr:
        rows.append(('Drenaje', f"{dr['pipes']} tubos, {dr['boxes']} cajones; {dr['list']}"))
        if dr.get('fl'):
            rows.append(('Flowline (FL)', f"{dr['fl'][0]:.2f} – {dr['fl'][1]:.2f} ft"))
        if dr.get('q'):
            rows.append(('Caudales', ' '.join(f"Q{q}={v:g} cfs" for q, v in dr['q'])))
    s = sh.get('structure')
    if s and (s['nbi'] or s['types'] or s['names']):
        rows.append(('Estructura', '; '.join(s['names'][:3])))
        if s['nbi']:
            rows.append(('NBI', ' '.join(s['nbi'])))
        if s['types']:
            rows.append(('Tipo estructural', '; '.join(s['types'])))
    b = st.get('box')
    if b:
        pkg, path = b
        p = pk.get(pkg)
        link = f'https://txdot.app.box.com/s/{p["box_shared_name"]}' if p else ''
        rows.append(('Archivo', f'{esc(path)} (paquete <a href="{link}">{esc(pkg)}.zip</a>)'))
    rows.append(('Texto del rótulo (OCR)', esc(sh['title'][:240])))
    img = f'<a href="{thumb}"><img src="{thumb}" width="560"/></a><br/>' if thumb else ''
    return img + '<table>' + ''.join(f'<tr><td><b>{esc(k)}</b></td><td>{v if k in ("Archivo", "Texto del rótulo (OCR)") else esc(v)}</td></tr>'
                                for k, v in rows) + '</table>'


def styles():
    out = []
    for k, c in KIND_COLOR.items():
        out.append(f'<Style id="k_{k}"><IconStyle><color>{c}</color><scale>0.7</scale><Icon><href>'
                   f'http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>'
                   f'<LabelStyle><scale>0</scale></LabelStyle></Style>')
    for k, c in COV_COLOR.items():
        out.append(f'<Style id="cov_{COV_ID[k]}"><LineStyle><color>{c}</color><width>7</width></LineStyle></Style>')
    for size, (c, sc) in {'s': ('ffffd27f', 0.6), 'm': ('ffff9900', 0.85), 'l': ('ffcc3300', 1.1), 'xl': ('ff800000', 1.4)}.items():
        out.append(f'<Style id="dr_{size}"><IconStyle><color>{c}</color><scale>{sc}</scale><Icon><href>'
                   f'http://maps.google.com/mapfiles/kml/shapes/water.png</href></Icon></IconStyle>'
                   f'<LabelStyle><scale>0.6</scale></LabelStyle></Style>')
    out.append('<Style id="str"><IconStyle><color>ff3c14dc</color><scale>0.8</scale><Icon><href>'
               'http://maps.google.com/mapfiles/kml/shapes/square.png</href></Icon></IconStyle>'
               '<LabelStyle><scale>0.6</scale></LabelStyle></Style>')
    for i, c in enumerate(SET_COLORS):
        out.append(f'<Style id="set{i}"><LineStyle><color>{c}</color><width>4</width></LineStyle></Style>')
    return '\n'.join(out)


def point_pm(name, desc, style, lon, lat, snippet=''):
    return (f'<Placemark><name>{esc(name)}</name>' + (f'<Snippet maxLines="1">{esc(snippet)}</Snippet>' if snippet else '<Snippet maxLines="0"></Snippet>') +
            f'<description><![CDATA[{desc}]]></description><styleUrl>#{style}</styleUrl>'
            f'<Point><coordinates>{lon:.6f},{lat:.6f},0</coordinates></Point></Placemark>')


def line_pm(name, desc, style, coords):
    c = ' '.join(f'{lo:.6f},{la:.6f},0' for lo, la in coords)
    return (f'<Placemark><name>{esc(name)}</name><description><![CDATA[{desc}]]></description>'
            f'<styleUrl>#{style}</styleUrl><LineString><tessellate>1</tessellate><coordinates>{c}</coordinates>'
            f'</LineString></Placemark>')


# ------------------------------------------------------------- overlays
def overlay_corners(sh, cors, corridor):
    """-> (crop rect in page fractions (x0,y0,x1,y1), [LL, LR, UR, UL] lon/lat) or None"""
    ov = sh['overlay']
    asp = sh['asp']
    if ov['type'] == 'sim':
        crop = (0.0, 0.0, 0.86, 1.0)
        a, b, tx, ty = ov['a'], ov['b'], ov['tx'], ov['ty']
        g = lambda x, y: (a * x + b * y * asp + tx, b * x - a * y * asp + ty)
        x0, y0, x1, y1 = crop
        pts = [g(x0, y1), g(x1, y1), g(x1, y0), g(x0, y0)]
        return crop, to_ll(pts)
    L = dict(ov['line'])
    cor = cors[corridor]
    sign, off = ov['sign'], ov['off']
    sm = (L['s_min'] + L['s_max']) / 2
    y_line = L['y0'] + L['uy'] * sm  # iso units
    if sh['kind'] == 'plan_profile':
        crop = (0.02, 0.02, 0.86, 0.53)  # plan view only
        if L['horizontal'] and y_line > 0.55 * asp:
            # labels come from the profile grid; assume the alignment runs across the middle of the plan view
            L['y0'] += 0.27 * asp - y_line
    else:
        crop = (0.02, 0.02, 0.86, 0.97)
    from analyze import s_of
    x0, y0, x1, y1 = crop
    cs = [(x0, y1), (x1, y1), (x1, y0), (x0, y0)]
    sv = [s_of(L, x, y * asp) for x, y in cs]
    s_a, s_b = min(s for s, _ in sv), max(s for s, _ in sv)
    if s_b - s_a < 50 or s_b - s_a > 15000:
        return None
    A = cor.point(sign * s_a + off)[:2]
    B = cor.point(sign * s_b + off)[:2]
    dx, dy = B[0] - A[0], B[1] - A[1]
    n = math.hypot(dx, dy)
    if n < 0.3 * (s_b - s_a):  # sheet runs off the end of the corridor
        return None
    T = (dx / n, dy / n)
    N = (-T[1], T[0])
    pts = [(A[0] + (s - s_a) * T[0] + v * N[0], A[1] + (s - s_a) * T[1] + v * N[1]) for s, v in sv]
    return crop, to_ll(pts)


def render(pdf, page, crop, px):
    import fitz
    from PIL import Image
    doc = fitz.open(pdf)
    pg = doc[page - 1]
    r = pg.rect
    W, H = r.width, r.height
    if pg.rotation in (90, 270):
        W, H = H, W
    clip_unrot = fitz.Rect(crop[0] * W, crop[1] * H, crop[2] * W, crop[3] * H)
    clip = clip_unrot * pg.derotation_matrix
    zoom = px / clip_unrot.width
    pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip.normalize(), colorspace=fitz.csGRAY)
    im = Image.frombytes('L', (pix.width, pix.height), pix.samples)
    # white -> transparent, lines dark blue-black; 16-colour palette keeps files small
    alpha = im.point(lambda v: 0 if v > 200 else min(255, int((235 - v) * 1.6)))
    rgba = Image.merge('RGBA', (im.point(lambda v: v // 3), im.point(lambda v: v // 3), im.point(lambda v: min(255, v // 3 + 60)), alpha))
    q = rgba.quantize(colors=16, method=Image.Quantize.FASTOCTREE)
    buf = io.BytesIO()
    q.save(buf, 'PNG', optimize=True)
    return buf.getvalue()


def thumbnail(pdf, page, px=780):
    import fitz
    doc = fitz.open(pdf)
    pg = doc[page - 1]
    zoom = px / max(pg.rect.width, pg.rect.height)
    pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY)
    return pix.tobytes('jpeg', jpg_quality=50)


def overlay_kml(sh, quad, img_name, visible=0):
    ll = ' '.join(f'{lo:.7f},{la:.7f}' for lo, la in quad)
    lons = [q[0] for q in quad]
    lats = [q[1] for q in quad]
    return (f'<GroundOverlay><name>p.{sh["page"]} {esc(KIND_ES.get(sh["kind"]))}</name><visibility>{visible}</visibility>'
            f'<description><![CDATA[{esc(sh["title"][:200])}<br/>Ubicación {esc(sh["conf"])}: {esc(sh["method"])}]]></description>'
            f'<Region><LatLonAltBox><north>{max(lats):.6f}</north><south>{min(lats):.6f}</south><east>{max(lons):.6f}</east>'
            f'<west>{min(lons):.6f}</west></LatLonAltBox><Lod><minLodPixels>96</minLodPixels></Lod></Region>'
            f'<Icon><href>{img_name}</href></Icon>'
            f'<gx:LatLonQuad><coordinates>{ll}</coordinates></gx:LatLonQuad></GroundOverlay>')


def wrap(name, body, desc=''):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2" '
            'xmlns:gx="http://www.google.com/kml/ext/2.2"><Document>'
            f'<name>{esc(name)}</name><description><![CDATA[{desc}]]></description>{styles()}{body}</Document></kml>')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True, type=Path)
    ap.add_argument('--out', type=Path, default=HERE / 'out' / 'asbuilts_3c2.kmz')
    ap.add_argument('--no-overlays', action='store_true')
    ap.add_argument('--no-thumbs', action='store_true', help='no sheet pictures in the balloons')
    ap.add_argument('--split', action='store_true', help='draped sheets in a second KMZ (<out>_planos.kmz)')
    ap.add_argument('--px', type=int, default=1400, help='overlay image width in pixels')
    ap.add_argument('--conf', default='alta,media,media-baja', help='confidence levels that get an overlay')
    a = ap.parse_args()

    data = json.load(open(HERE / 'out' / 'sheets.json'))
    sets, sheets = data['sets'], data['sheets']
    gaz = json.load(open(HERE / 'data' / 'gazetteer.json'))
    cors = {c: Corridor(v['lonlat']) for c, v in gaz['corridors'].items()}
    import csv
    repo = HERE.parents[1]
    pk = {r['file_name'].replace('.zip', ''): r for r in csv.DictReader(open(repo / 'data/rid_packages.csv'))}
    set_names = sorted(sets)
    set_color = {ps: f'set{i % len(SET_COLORS)}' for i, ps in enumerate(set_names)}

    # ---- coverage
    cov = list(csv.DictReader(open(HERE / 'out' / 'asbuilt_coverage_3c2.csv')))
    cov_body = []
    for cid in cors:
        rows = [r for r in cov if r['corridor'] == cid and r['in_3c2'] == 'sí']
        run, runs = [], []
        for r in rows:
            if run and (r['status'] != run[-1]['status'] or float(r['from_ft']) != float(run[-1]['to_ft'])):
                runs.append(run)
                run = []
            run.append(r)
        if run:
            runs.append(run)
        pms = []
        for run in runs:
            st = run[0]['status']
            d0, d1 = float(run[0]['from_ft']), float(run[-1]['to_ft'])
            coords = to_ll(cors[cid].slice(d0, d1))
            sets_here = sorted({s for r in run for s in (r['sets_with_located_sheets'].split(' | ') + r['sets_by_extent'].split(' | ')) if s})
            desc = (f'<b>{esc(st)}</b><br/>{cid} {d0:.0f}–{d1:.0f} ft ({(d1 - d0):.0f} ft)<br/>'
                    f'Hojas de planta ubicadas: {sum(int(r["located_plan_sheets"]) for r in run)}; de drenaje: '
                    f'{sum(int(r["drainage_sheets"]) for r in run)}<br/>Juegos: ' + '<br/>'.join(esc(set_label(s)) for s in sets_here))
            pms.append(line_pm(f'{cid}: {st}', desc, f'cov_{COV_ID[st]}', coords))
        cov_body.append(f'<Folder><name>{cid}</name>{"".join(pms)}</Folder>')
    legend = ('Tramos del corredor dentro del 3C-2 (alineamientos del esquemático). Verde: hay hojas de planta/drenaje '
              'ubicadas; amarillo: solo cae dentro de los límites de un juego; rojo: no hay as-built.')
    body = [f'<Folder><name>Cobertura 3C-2</name><description>{esc(legend)}</description>{"".join(cov_body)}</Folder>']

    # ---- plan set extents
    ext = []
    for ps in set_names:
        st = sets[ps]
        cals = st.get('calibrations') or []
        cal = '; '.join(f"est. {c['s_lo']//100:.0f}+00–{c['s_hi']//100:.0f}+00 → {c['corridor']} dist = {c['sign']:+d}·est {c['offset']:+.0f} ft "
                        f"({c['method']}{', ' + ', '.join(c['streets'][:5]) if c.get('streets') else ''})" for c in cals)
        e = st.get('extent')
        n_loc = sum(1 for s in sheets if s['plan_set'] == ps and s['lon'])
        years = sorted({s['year'] for s in sheets if s['plan_set'] == ps and s['year']})
        b = st.get('box')
        link = f'https://txdot.app.box.com/s/{pk[b[0]]["box_shared_name"]}' if b and b[0] in pk else ''
        desc = (f'<b>{esc(set_label(ps))}</b><br/>{st["pages"]} páginas, {n_loc} ubicadas<br/>Corredor: {esc(st["corridor"])}<br/>'
                f'Calibración: {esc(cal) if cal else "ninguna (ubicación solo por calles)"}<br/>'
                f'Años en rótulos: {esc(", ".join(map(str, years[:8])))}<br/>'
                + (f'Archivo: {esc(b[1])} — <a href="{link}">paquete {esc(b[0])}.zip</a>' if b else ''))
        if e and st['corridor'] in cors:
            coords = to_ll(cors[st['corridor']].slice(e[0], e[1]))
            ext.append(line_pm(set_label(ps), desc + f'<br/>Límites: {esc(e[2])}', set_color[ps], coords))
    body.append(f'<Folder><name>Juegos de planos (límites)</name>{"".join(ext)}</Folder>')

    # ---- thumbnails for located plan-type / structure sheets (shown in the balloon)
    images = {}
    thumbs = {}
    if not a.no_thumbs:
        for s in sheets:
            if not s['lon']:
                continue
            stc = s.get('structure') or {}
            if s['kind'] == 'other' and not (stc.get('names') or stc.get('nbi')) and not s.get('drainage'):
                continue
            if stc.get('standard'):
                continue
            name = f'thumb/{s["plan_set"][:60]}_p{s["page"]}.jpg'
            images[name] = thumbnail(str(a.work / 'pdf' / f'{s["plan_set"]}.pdf'), s['page'])
            thumbs[(s['plan_set'], s['page'])] = name
        print(len(thumbs), 'thumbnails', file=sys.stderr)

    def desc_of(s):
        return sheet_desc(s, sets[s['plan_set']], pk, thumbs.get((s['plan_set'], s['page'])))

    # ---- sheets
    sf = []
    for ps in set_names:
        pts = [s for s in sheets if s['plan_set'] == ps and s['lon']]
        if not pts:
            continue
        pms = [point_pm(f'p.{s["page"]} {KIND_ES.get(s["kind"])}', desc_of(s), f'k_{s["kind"]}',
                        s['lon'], s['lat'], snippet=f'{s["conf"]}: {s["method"]}') for s in pts]
        sf.append(f'<Folder><name>{esc(set_label(ps))} ({len(pts)})</name><visibility>1</visibility>{"".join(pms)}</Folder>')
    body.append(f'<Folder><name>Hojas (un punto por hoja ubicada)</name>{"".join(sf)}</Folder>')

    # ---- drainage
    dpm = []
    for s in sheets:
        dr = s.get('drainage')
        if not dr or not s['lon']:
            continue
        big = max(dr['maxpipe'] or 0, (dr['maxbox'][1] * 12 if dr['maxbox'] else 0))
        size = 'xl' if big >= 96 else 'l' if big >= 60 else 'm' if big >= 30 else 's'
        label = (f'{dr["maxpipe"]}"' if dr['maxpipe'] else '') + (f' {dr["maxbox"][0]}-{dr["maxbox"][1]}x{dr["maxbox"][2]}' if dr['maxbox'] else '')
        flags = [k for k in ('pump', 'siphon', 'outfall') if dr.get(k)]
        if flags:
            label += ' [' + ','.join({'pump': 'bomba', 'siphon': 'sifón', 'outfall': 'descarga'}[f] for f in flags) + ']'
        dpm.append(point_pm(label.strip() or f'p.{s["page"]}', desc_of(s), f'dr_{size}', s['lon'], s['lat'],
                            snippet=set_label(s['plan_set'])[:60] + f' p.{s["page"]}'))
    body.append('<Folder><name>Drenaje existente</name><description>Hojas con tubos/cajones leídos. Tamaño del ícono = '
                f'conducto más grande en la hoja (&lt;30", 30–60", 60–96", ≥96").</description>{"".join(dpm)}</Folder>')

    # ---- structures
    spm = []
    for s in sheets:
        st_ = s.get('structure')
        if not st_ or st_.get('standard') or not s['lon'] or not (st_['nbi'] or st_['names'] or 'LAYOUT' in s['title'].upper()):
            continue
        name = (st_['names'][0] if st_['names'] else (st_['types'][0] if st_['types'] else 'Estructura'))[:50]
        spm.append(point_pm(name, desc_of(s), 'str', s['lon'], s['lat'],
                            snippet=set_label(s['plan_set'])[:60] + f' p.{s["page"]}'))
    body.append(f'<Folder><name>Estructuras existentes</name>{"".join(spm)}</Folder>')

    # ---- overlays
    ov_by_cor = {}
    if not a.no_overlays:
        confs = set(a.conf.split(','))
        n = 0
        for ps in set_names:
            st = sets[ps]
            items = []
            for s in sheets:
                if s['plan_set'] != ps or not s['overlay'] or s['conf'] not in confs:
                    continue
                r = overlay_corners(s, cors, st['corridor'])
                if not r:
                    continue
                crop, quad = r
                img = f'img/{ps[:60]}_p{s["page"]}.png'
                images[img] = render(str(a.work / 'pdf' / f'{ps}.pdf'), s['page'], crop, a.px)
                items.append(overlay_kml(s, quad, img))
                n += 1
                if n % 50 == 0:
                    print(n, 'overlays', file=sys.stderr)
            if items:
                ov_by_cor.setdefault(st['corridor'] or 'OTROS', []).append(
                    f'<Folder><name>{esc(set_label(ps))} ({len(items)})</name><visibility>0</visibility>{"".join(items)}</Folder>')
        print(n, 'overlays,', sum(len(v) for v in images.values()) // 1_000_000, 'MB of images', file=sys.stderr)

    desc = ('As-built de TxDOT (RID NHHIP 3C-2, paquetes asbuilts 1–3 del 2026-05-01) ubicados automáticamente. '
            'La ubicación es aproximada: estaciones y calles leídas por OCR, calibradas contra calles de Census TIGER. '
            'Úselo para encontrar la hoja correcta, no para medir. Generado por tools/asbuilts en lbonil3/nhhip-3c2.')
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.split or a.no_overlays:
        with zipfile.ZipFile(a.out, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('doc.kml', wrap('As-built NHHIP 3C-2', ''.join(body), desc))
            for k, v in images.items():
                if k.startswith('thumb/'):
                    z.writestr(k, v, compress_type=zipfile.ZIP_STORED)
        print('wrote', a.out, a.out.stat().st_size // 1_000_000, 'MB', file=sys.stderr)
        if ov_by_cor:
            p = a.out.with_name(a.out.stem + '_planos.kmz')
            ov = ''.join(f'<Folder><name>{cid}</name><visibility>0</visibility>{"".join(f)}</Folder>' for cid, f in ov_by_cor.items())
            with zipfile.ZipFile(p, 'w', zipfile.ZIP_STORED) as z:
                z.writestr('doc.kml', wrap('As-built 3C-2: planos superpuestos',
                                           f'<Folder><name>Planos superpuestos (activar por juego)</name>{ov}</Folder>', desc))
                for k, v in images.items():
                    if k.startswith('img/'):
                        z.writestr(k, v)
            print('wrote', p, p.stat().st_size // 1_000_000, 'MB', file=sys.stderr)
    else:
        ov = ''.join(f'<Folder><name>{cid}</name><visibility>0</visibility>{"".join(f)}</Folder>' for cid, f in ov_by_cor.items())
        body.append(f'<Folder><name>Planos superpuestos (activar por juego)</name><visibility>0</visibility>{ov}</Folder>')
        with zipfile.ZipFile(a.out, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('doc.kml', wrap('As-built NHHIP 3C-2', ''.join(body), desc))
            for k, v in images.items():
                z.writestr(k, v, compress_type=zipfile.ZIP_STORED)
        print('wrote', a.out, a.out.stat().st_size // 1_000_000, 'MB', file=sys.stderr)


if __name__ == '__main__':
    main()
