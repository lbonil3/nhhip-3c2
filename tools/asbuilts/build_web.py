"""Step 5 - publish the as-built layers on the project website map (docs/map).

Writes, from out/sheets.json and the out/*.csv files made by analyze.py:
  docs/map/data/ab_cov.json       3C-2 coverage (corridor pieces by status)
  docs/map/data/ab_sets.json      plan-set limits along their corridor
  docs/map/data/ab_sheets.json    one point per located sheet
  docs/map/data/ab_drain.json     drainage sheets (pipe / box sizes, pumps, siphons)
  docs/map/data/ab_struct.json    structures (one point per name / NBI number)
  docs/map/data/ab_overlays.json  draped plan sheets: image + corners
  docs/map/asbuilts/thumb/*.jpg   sheet pictures for the pop-ups
  docs/map/asbuilts/img/*.png     draped sheet images
and adds those layers to docs/map/data/manifest.json.

  python build_web.py --work ~/asbuilts_work [--thumb-px 640] [--overlay-px 1100]
"""
import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
from geo import Corridor, to_ll  # noqa: E402
from build_kmz import overlay_corners, render, set_label, KIND_ES  # noqa: E402

WEB = REPO / 'docs' / 'map'
DATA = WEB / 'data'
ASSETS = WEB / 'asbuilts'


def r6(x):
    return round(x, 6)


def fc(features):
    return {'type': 'FeatureCollection', 'features': features}


def line(coords, props):
    return {'type': 'Feature', 'properties': props,
            'geometry': {'type': 'LineString', 'coordinates': [[r6(a), r6(b)] for a, b in coords]}}


def point(lon, lat, props):
    return {'type': 'Feature', 'properties': props, 'geometry': {'type': 'Point', 'coordinates': [r6(lon), r6(lat)]}}


def thumbnail(pdf, page, px):
    import fitz
    pg = fitz.open(pdf)[page - 1]
    zoom = px / max(pg.rect.width, pg.rect.height)
    return pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY).tobytes('jpeg', jpg_quality=50)


def slug(ps, page):
    return f'{ps[:60]}_p{page}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True, type=Path)
    ap.add_argument('--thumb-px', type=int, default=640)
    ap.add_argument('--overlay-px', type=int, default=1100)
    a = ap.parse_args()

    data = json.load(open(HERE / 'out' / 'sheets.json'))
    sets, sheets = data['sets'], data['sheets']
    gaz = json.load(open(HERE / 'data' / 'gazetteer.json'))
    cors = {c: Corridor(v['lonlat']) for c, v in gaz['corridors'].items()}
    pk = {r['file_name'].replace('.zip', ''): r for r in csv.DictReader(open(REPO / 'data/rid_packages.csv'))}

    if ASSETS.exists():
        shutil.rmtree(ASSETS)
    (ASSETS / 'thumb').mkdir(parents=True)
    (ASSETS / 'img').mkdir(parents=True)
    out = {}

    # coverage: merge consecutive 500-ft pieces with the same status
    cov = [r for r in csv.DictReader(open(HERE / 'out' / 'asbuilt_coverage_3c2.csv')) if r['in_3c2'] == 'sí']
    feats = []
    for cid, cor in cors.items():
        run = []
        rows = [r for r in cov if r['corridor'] == cid]
        for r in rows + [None]:
            if run and (r is None or r['status'] != run[-1]['status'] or float(r['from_ft']) != float(run[-1]['to_ft'])):
                d0, d1 = float(run[0]['from_ft']), float(run[-1]['to_ft'])
                feats.append(line(to_ll(cor.slice(d0, d1)), {
                    'status': run[0]['status'], 'corridor': cid, 'len_ft': round(d1 - d0),
                    'sheets': sum(int(x['located_plan_sheets']) for x in run),
                    'drain': sum(int(x['drainage_sheets']) for x in run),
                    'name': f'{cid} — {run[0]["status"]} ({round(d1 - d0):,} ft)'}))
                run = []
            if r is not None:
                run.append(r)
    out['ab_cov'] = (fc(feats), 'As-built: cobertura 3C-2')

    # plan-set limits
    feats = []
    for ps, st in sorted(sets.items()):
        e = st.get('extent')
        if not e or st['corridor'] not in cors:
            continue
        b = st.get('box')
        feats.append(line(to_ll(cors[st['corridor']].slice(e[0], e[1])), {
            'name': set_label(ps), 'set': ps, 'pages': st['pages'], 'limits': e[2],
            'box': f'https://txdot.app.box.com/s/{pk[b[0]]["box_shared_name"]}' if b and b[0] in pk else '',
            'file': b[1] if b else ''}))
    out['ab_sets'] = (fc(feats), 'As-built: límites de juegos')

    # sheets (+ thumbnails for the useful ones)
    feats, nthumb = [], 0
    for s in sheets:
        if not s['lon']:
            continue
        stc = s.get('structure') or {}
        useful = s['conf'] in ('alta', 'media', 'media-baja') or s.get('drainage') or stc.get('nbi') or \
            (stc.get('names') and not stc.get('standard'))
        thumb = None
        if useful:
            thumb = f'asbuilts/thumb/{slug(s["plan_set"], s["page"])}.jpg'
            (WEB / thumb).write_bytes(thumbnail(str(a.work / 'pdf' / f'{s["plan_set"]}.pdf'), s['page'], a.thumb_px))
            nthumb += 1
        b = sets[s['plan_set']].get('box')
        feats.append(point(s['lon'], s['lat'], {
            'set': set_label(s['plan_set']), 'page': s['page'], 'kind': KIND_ES.get(s['kind'], s['kind']),
            'conf': s['conf'], 'method': s['method'], 'year': s['year'], 'title': s['title'][:160],
            'streets': ', '.join(s['streets'][:8]), 'thumb': thumb,
            'file': b[1] if b else '',
            'box': f'https://txdot.app.box.com/s/{pk[b[0]]["box_shared_name"]}' if b and b[0] in pk else ''}))
    out['ab_sheets'] = (fc(feats), 'As-built: hojas ubicadas')
    print(nthumb, 'thumbnails', file=sys.stderr)
    thumbs = {(f['properties']['set'], f['properties']['page']): f['properties']['thumb'] for f in feats}

    # drainage
    feats = []
    for s in sheets:
        dr = s.get('drainage')
        if not dr or not s['lon']:
            continue
        big = max(dr['maxpipe'] or 0, (dr['maxbox'][1] * 12 if dr['maxbox'] else 0))
        flags = [{'pump': 'bomba', 'siphon': 'sifón', 'outfall': 'descarga'}[k] for k in ('pump', 'siphon', 'outfall') if dr.get(k)]
        feats.append(point(s['lon'], s['lat'], {
            'set': set_label(s['plan_set']), 'page': s['page'], 'conf': s['conf'], 'big_in': big,
            'sizes': dr['list'], 'flags': ', '.join(flags), 'inlets': dr['inlets'],
            'fl': f'{dr["fl"][0]:.2f} – {dr["fl"][1]:.2f}' if dr.get('fl') else '',
            'q': ' '.join(f'Q{q}={v:g}' for q, v in dr.get('q') or []),
            'thumb': thumbs.get((set_label(s['plan_set']), s['page']))}))
    out['ab_drain'] = (fc(feats), 'As-built: drenaje existente')

    # structures (summary rows that have a location)
    feats = []
    for r in csv.DictReader(open(HERE / 'out' / 'asbuilt_structures_summary.csv')):
        if not r['lon']:
            continue
        first = int(r['pages'].split()[0])
        feats.append(point(float(r['lon']), float(r['lat']), {
            'name': r['structure'], 'set': set_label(r['plan_set']), 'pages': r['pages'], 'n': int(r['n_sheets']),
            'types': r['types'], 'years': r['years'], 'conf': r['confidence'],
            'thumb': thumbs.get((set_label(r['plan_set']), first))}))
    out['ab_struct'] = (fc(feats), 'As-built: estructuras')

    # draped sheets
    ovs = []
    for s in sheets:
        if not s['overlay']:
            continue
        st = sets[s['plan_set']]
        r = overlay_corners(s, cors, st['corridor'])
        if not r:
            continue
        crop, quad = r
        img = f'asbuilts/img/{slug(s["plan_set"], s["page"])}.png'
        (WEB / img).write_bytes(render(str(a.work / 'pdf' / f'{s["plan_set"]}.pdf'), s['page'], crop, a.overlay_px))
        ll, lr, ur, ul = quad
        ovs.append({'set': set_label(s['plan_set']), 'page': s['page'], 'corridor': st['corridor'] or 'OTROS',
                    'conf': s['conf'], 'kind': KIND_ES.get(s['kind']), 'img': img,
                    'tl': [r6(ul[1]), r6(ul[0])], 'tr': [r6(ur[1]), r6(ur[0])], 'bl': [r6(ll[1]), r6(ll[0])]})
    print(len(ovs), 'overlays', file=sys.stderr)

    # write + manifest
    man = [m for m in json.load(open(DATA / 'manifest.json')) if not m['id'].startswith('ab_')]
    for lid, (obj, label) in out.items():
        p = DATA / f'{lid}.json'
        p.write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')))
        man.append({'id': lid, 'label': label, 'file': p.name, 'bytes': p.stat().st_size,
                    'lines': sum(1 for f in obj['features'] if f['geometry']['type'] == 'LineString'),
                    'polys': 0, 'points': sum(1 for f in obj['features'] if f['geometry']['type'] == 'Point')})
    img_bytes = {}
    for o in ovs:
        img_bytes[o['corridor']] = img_bytes.get(o['corridor'], 0) + (WEB / o['img']).stat().st_size
    p = DATA / 'ab_overlays.json'
    p.write_text(json.dumps(ovs, ensure_ascii=False, separators=(',', ':')))
    for cid in sorted(img_bytes):
        man.append({'id': f'ab_ov_{cid}', 'label': f'As-built: planos superpuestos {cid}', 'file': p.name,
                    'bytes': img_bytes[cid], 'lines': 0, 'polys': 0,
                    'points': sum(1 for o in ovs if o['corridor'] == cid)})
    json.dump(man, open(DATA / 'manifest.json', 'w'), indent=1)
    total = sum(f.stat().st_size for f in ASSETS.rglob('*') if f.is_file())
    print(f'web layers written; images {total / 1e6:.1f} MB', file=sys.stderr)


if __name__ == '__main__':
    main()
