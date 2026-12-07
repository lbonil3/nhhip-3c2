"""Step 2 - build corridors and a street gazetteer from Census TIGER (TIGERweb).

Corridors are single carriageway lines clipped to the project area:
  US59  - I-69 / US 59 (Eastex / Southwest Fwy), from SH 288 to I-610
  I10   - I-10 (Katy / East Fwy), Studemont to east of Gregg/Hahlo
  I45   - I-45 (Pierce elevated / North Fwy)
  ELYSIAN - Elysian St (viaduct), Commerce to Brooks
Distances along each corridor are in feet (NAD83 Texas South Central, EPSG:2278),
measured from the corridor's first vertex.

For every named street we store where it crosses each corridor (distance along it).

  python gazetteer.py            -> tools/asbuilts/data/gazetteer.json
"""
import json
import math
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo import Corridor  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / 'data' / 'gazetteer.json'
BBOX = (-95.41, 29.725, -95.285, 29.835)
TIGER = 'https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/{svc}/MapServer/{layer}/query'

# corridor: (TIGER layer key, feature name, pick longest part, clip bbox)
CORRIDORS = {
    'US59': ('roads', {'I- 69'}, (-95.39, 29.725, -95.32, 29.83)),
    'I10': ('roads', {'I- 10'}, (-95.41, 29.75, -95.285, 29.80)),
    'I45': ('roads', {'I- 45'}, (-95.39, 29.73, -95.35, 29.80)),
    'ELYSIAN': ('roads', {'Elysian St'}, BBOX),
}
SUFFIX = r'\b(St|Ave|Dr|Blvd|Rd|Ln|Pkwy|Fwy|Ct|Pl|Way|Aly|Trl|Cir|Hwy)\b\.?'


def fetch(svc, layer, where='1=1'):
    feats, off = [], 0
    while True:
        r = subprocess.run(['curl', '-sS', '-m', '120', TIGER.format(svc=svc, layer=layer),
                            '--data-urlencode', 'geometry=%s,%s,%s,%s' % BBOX,
                            '-d', 'geometryType=esriGeometryEnvelope', '-d', 'inSR=4326', '-d', 'outSR=4326',
                            '-d', 'spatialRel=esriSpatialRelIntersects', '--data-urlencode', 'where=' + where,
                            '-d', 'outFields=NAME,MTFCC', '-d', 'returnGeometry=true', '-d', 'f=geojson',
                            '-d', f'resultOffset={off}', '-d', 'resultRecordCount=1000'],
                           capture_output=True, text=True, check=True)
        d = json.loads(r.stdout)
        if 'features' not in d:
            break
        feats += d['features']
        if len(d['features']) < 1000:
            break
        off += 1000
    return feats


def parts(geom):
    if geom['type'] == 'LineString':
        return [geom['coordinates']]
    if geom['type'] == 'MultiLineString':
        return geom['coordinates']
    return []


from geo import to_ft  # noqa: E402


def length(pts):
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def clip(line, bb):
    """keep the longest run of vertices inside the bbox (lon/lat)."""
    best, cur = [], []
    for p in line:
        if bb[0] <= p[0] <= bb[2] and bb[1] <= p[1] <= bb[3]:
            cur.append(p)
        else:
            if len(cur) > len(best):
                best = cur
            cur = []
    return max(best, cur, key=len)


def chain(lines):
    """join line parts end-to-end (greedy) into the longest single line."""
    lines = [list(l) for l in lines if len(l) > 1]
    if not lines:
        return []
    lines.sort(key=lambda l: -length(l))
    out = lines.pop(0)
    grown = True
    while grown and lines:
        grown = False
        for i, l in enumerate(lines):
            for a, b, rev, front in ((out[-1], l[0], False, False), (out[-1], l[-1], True, False),
                                     (out[0], l[-1], False, True), (out[0], l[0], True, True)):
                if math.dist(a, b) < 30:
                    seg = l[::-1] if rev else l
                    out = (seg + out[1:]) if front else (out + seg[1:])
                    lines.pop(i)
                    grown = True
                    break
            if grown:
                break
    return out


def seg_intersections(a, b):
    """all intersections of polylines a, b (ft) -> list of distance-along-a."""
    res = []
    cum = 0.0
    for i in range(len(a) - 1):
        p, p2 = a[i], a[i + 1]
        r = (p2[0] - p[0], p2[1] - p[1])
        la = math.hypot(*r)
        bx0 = min(p[0], p2[0]); bx1 = max(p[0], p2[0]); by0 = min(p[1], p2[1]); by1 = max(p[1], p2[1])
        for j in range(len(b) - 1):
            q, q2 = b[j], b[j + 1]
            if max(q[0], q2[0]) < bx0 or min(q[0], q2[0]) > bx1 or max(q[1], q2[1]) < by0 or min(q[1], q2[1]) > by1:
                continue
            s = (q2[0] - q[0], q2[1] - q[1])
            den = r[0] * s[1] - r[1] * s[0]
            if abs(den) < 1e-9:
                continue
            t = ((q[0] - p[0]) * s[1] - (q[1] - p[1]) * s[0]) / den
            u = ((q[0] - p[0]) * r[1] - (q[1] - p[1]) * r[0]) / den
            if 0 <= t <= 1 and 0 <= u <= 1:
                res.append(cum + t * la)
        cum += la
    return res


def street_key(name):
    n = re.sub(r'^(N|S|E|W)\s+', '', name.strip(), flags=re.I)
    n = re.sub(SUFFIX + r'$', '', n, flags=re.I).strip()
    return re.sub(r'[^A-Z0-9 ]', '', n.upper()).strip()


def main():
    roads = fetch('Transportation', 2) + fetch('Transportation', 6) + fetch('Transportation', 8)
    print(len(roads), 'road features', file=sys.stderr)
    src = {'roads': roads}

    corridors = {}
    for cid, (key, names, bb) in CORRIDORS.items():
        cand = [clip(p, bb) for f in src[key] if f['properties'].get('NAME') in names
                for p in parts(f['geometry'])]
        if key == 'roads' and cid != 'ELYSIAN':
            line = max(cand, key=lambda l: length(to_ft(l)) if len(l) > 1 else 0)
        else:
            line = chain(cand)
        if len(line) < 2:
            print('no geometry for', cid, file=sys.stderr)
            continue
        # orient: US59/I45/ELYSIAN south->north, I10/BAYOU west->east
        if cid in ('US59', 'I45', 'ELYSIAN'):
            if line[0][1] > line[-1][1]:
                line = line[::-1]
        elif line[0][0] > line[-1][0]:
            line = line[::-1]
        ft = to_ft(line)
        corridors[cid] = {'lonlat': [[round(x, 6), round(y, 6)] for x, y in line],
                          'length_ft': round(length(ft))}
        print(cid, len(line), 'vertices', round(length(ft)), 'ft', file=sys.stderr)

    streets = {}
    for f in roads:
        name = f['properties'].get('NAME')
        if not name:
            continue
        k = street_key(name)
        if len(k) < 3:
            continue
        s = streets.setdefault(k, {'names': set(), 'lines': []})
        s['names'].add(name)
        s['lines'] += [p for p in parts(f['geometry']) if len(p) > 1]

    # A street "meets" a corridor where it crosses it, or where it comes within NEAR ft of it
    # (streets that stop at the frontage road). Streets that run alongside the corridor
    # (a cluster longer than MAXRUN ft) are skipped: they cannot pin a station.
    NEAR, MAXRUN = 450.0, 900.0
    cobj = {c: Corridor(v['lonlat']) for c, v in corridors.items()}
    out_streets = {}
    for k, s in streets.items():
        cross = {}
        lines_ft = [to_ft(l) for l in s['lines']]
        for c, cor in cobj.items():
            hits = []
            for l in lines_ft:
                hits += [(d, True) for d in seg_intersections(cor.pts, l)]
                for a, b in zip(l, l[1:]):
                    n = max(1, int(math.dist(a, b) / 40))
                    for j in range(n + 1):
                        p = (a[0] + (b[0] - a[0]) * j / n, a[1] + (b[1] - a[1]) * j / n)
                        d, off, _ = cor.project(p)
                        if abs(off) <= NEAR and 0 < d < cor.length:
                            hits.append((d, False))
            hits.sort()
            groups = []
            for d, real in hits:
                if groups and d - groups[-1][-1][0] < 500:
                    groups[-1].append((d, real))
                else:
                    groups.append([(d, real)])
            pts = []
            for g in groups:
                real = [d for d, r in g if r]
                if real:
                    pts.append((round(sum(real) / len(real)), 'x'))
                elif g[-1][0] - g[0][0] <= MAXRUN:
                    pts.append((round(sum(d for d, _ in g) / len(g)), 'near'))
            if pts:
                cross[c] = [list(p) for p in pts]
        if cross:
            out_streets[k] = {'names': sorted(s['names']), 'cross': cross}
    OUT.parent.mkdir(exist_ok=True)
    json.dump({'source': 'US Census TIGERweb Transportation, current vintage',
               'crs_ft': 'EPSG:2278', 'corridors': corridors, 'streets': out_streets},
              open(OUT, 'w'), indent=0)
    print(len(out_streets), 'streets cross a corridor ->', OUT, file=sys.stderr)


if __name__ == '__main__':
    main()
