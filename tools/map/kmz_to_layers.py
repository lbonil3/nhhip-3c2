"""Convert the TxDOT RID KMZ files (MicroStation exports) into light GeoJSON layers for the web map.

Each KMZ is a tree of Folders (one per MicroStation level) holding MultiGeometry placemarks.
We keep the levels listed in LAYERS, merge them into named layers, simplify lines
(Douglas-Peucker, ~0.6 m) and round coordinates to 6 decimals (~0.1 m).

  python kmz_to_layers.py <folder with the .kmz files> <out folder>
"""
import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

NS = ''  # namespaces are stripped before parsing
TOL = 6e-6  # degrees, about 0.6 m

# layer id: (kmz file prefix, [folder-name regexes], geometry kinds kept, label)
LAYERS = {
    'roadway': ('nhhip-3c2-schematic-kmz', [r'^D_RDWY_A_(ML|CONN|RMP|FR|HOV|ISEC)_EOP_[LR]$'], 'line', 'Proposed edge of pavement'),
    'bridges': ('nhhip-3c2-schematic-kmz', [r'^Bridge', r'^D_BRG_DECK$'], 'any', 'Proposed bridges'),
    'walls': ('nhhip-3c2-schematic-kmz', [r'^D_RDWY_A_RET_[LR]$'], 'line', 'Retaining walls'),
    'noise': ('nhhip-3c2-schematic-kmz', [r'^ProposedBarriers$', r'^EJ_AestheticWalls$'], 'line', 'Noise barriers'),
    'ponds': ('nhhip-3c2-schematic-kmz', [r'^D_Pond$', r'^DetentionROW Shape$', r'^South Canal$'], 'any', 'Ponds and south canal'),
    'drain3b': ('nhhip-3c2-schematic-kmz', [r'^3B-1 Drainage by Others$'], 'line', '3B-1 drainage (by others)'),
    'rail': ('nhhip-3c2-schematic-kmz', [r'^WORK_RAIL_Freight$', r'^Bridge_RR$'], 'any', 'Railroad work'),
    'metro': ('nhhip-3c2-schematic-kmz', [r'^WORK_RAIL_Metro'], 'line', 'METRO rail'),
    'hardy': ('nhhip-3c2-schematic-kmz', [r'^HWY_Future Hardy$'], 'any', 'Future Hardy Toll Road'),
    'sup': ('nhhip-3c2-schematic-kmz', [r'^Prop SUP', r'^D_SHAPE_SUP$'], 'any', 'Shared-use paths'),
    'removals': ('nhhip-3c2-schematic-kmz', [r'^WORK_Removals$'], 'line', 'Removals'),
    'align': ('nhhip-3c2-schematic-kmz', [r'^ALIGN_(CL|CONN)$'], 'line', 'Alignments'),
    'streets': ('nhhip-3c2-schematic-kmz', [r'^ACC_', r'^MISC_Sidewalk$'], 'any', 'Cross streets'),
    'row_prop': ('nhhip-3c2-schematic-kmz', [r'^D_ROW_PROP$'], 'line', 'Proposed ROW'),
    'row_exist': ('nhhip-3c2-schematic-kmz', [r'^EX_ROW_Surveyed'], 'line', 'Existing ROW'),
    'parcel_acq': ('nhhip-seg3c2-row-status-kmz-07-30-2026', [r'^Parcel Acquired Shapes$'], 'any', 'Parcels acquired'),
    'parcel_neg': ('nhhip-seg3c2-row-status-kmz-07-30-2026', [r'^Parcel In Negotiation Shapes$'], 'any', 'Parcels in negotiation'),
    'parcel_hold': ('nhhip-seg3c2-row-status-kmz-07-30-2026', [r'^Parcel - On Hold$'], 'any', 'Parcels on hold'),
    'access_denial': ('nhhip-seg3c2-row-status-kmz-07-30-2026', [r'^Access Denial Parcels$'], 'any', 'Access denial'),
    'rr_easement': ('nhhip-seg3c2-row-status-kmz-07-30-2026', [r'^RR Easement$', r'^Ex_ROW_RR$'], 'any', 'Railroad ROW / easements'),
    'u_electric': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'^Electric -? ?(CenterPoint Energy|TxDOT)$', r'^Electric- TxDOT$', r'^Electric - CenterPoint Energy - OH$'], 'line', 'Electric'),
    'u_gas': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'^Gas - CenterPoint Energy$'], 'line', 'Gas'),
    'u_telecom': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'^Telecom(?!.*Abandoned)'], 'line', 'Telecom / fiber'),
    'u_water': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'^Water - (City of Houston|Private)$'], 'line', 'Water'),
    'u_ww': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'^WW - City of Houston$'], 'line', 'Wastewater'),
    'u_storm': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'^Storm - City of Houston$'], 'line', 'Storm sewer (City)'),
    'u_abandoned': ('nhhip-3c2-2d-utilities-all-2-13-2026', [r'Abandoned'], 'line', 'Abandoned utilities'),
    'sewer_big': ('nhhip-3c2-120in-and-132in-sanitary-sewer-line', [r'^1(20|32)-inch Center Line$'], 'line', '120/132-inch sanitary sewers'),
    'historic': ('nhhip-programmatic-agreement-tshpo-historic-properties', [r'.*'], 'point', 'Historic properties'),
    'historic_dist': ('nhhip-programmatic-agreement-tshpo-historic-districts', [r'.*'], 'any', 'Historic districts'),
}


def dp(pts, tol):
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        den = (dx * dx + dy * dy) ** 0.5 or 1e-12
        best, idx = 0, None
        for i in range(a + 1, b):
            px, py = pts[i]
            d = abs(dy * px - dx * py + bx * ay - by * ax) / den
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep) if k]


def dp_ring(pts, tol):
    """Simplify a closed ring: split at the vertex farthest from the start, simplify both halves."""
    if len(pts) < 5:
        return pts
    x0, y0 = pts[0]
    far = max(range(len(pts) - 1), key=lambda i: (pts[i][0] - x0) ** 2 + (pts[i][1] - y0) ** 2)
    a = dp(pts[:far + 1], tol)
    b = dp(pts[far:], tol)
    ring = a + b[1:]
    return ring if len(ring) >= 4 else pts


def coords(el):
    out = []
    for tok in (el.text or '').split():
        p = tok.split(',')
        if len(p) >= 2:
            out.append((round(float(p[0]), 6), round(float(p[1]), 6)))
    return out


def walk(folder, path, sink):
    name = folder.findtext(NS + 'name') or ''
    here = path + [name] if folder.tag != NS + 'Document' else path
    for pm in folder.findall(NS + 'Placemark'):
        sink(here, pm)
    for sub in folder.findall(NS + 'Folder'):
        walk(sub, here, sink)


def main(src, out):
    os.makedirs(out, exist_ok=True)
    files = {f[:-4]: os.path.join(src, f) for f in os.listdir(src) if f.endswith('.kmz')}
    cache = {}
    manifest = []
    for lid, (prefix, pats, kind, label) in LAYERS.items():
        fname = next((k for k in files if k.startswith(prefix)), None)
        if not fname:
            print('missing', prefix)
            continue
        if fname not in cache:
            z = zipfile.ZipFile(files[fname])
            kml = next(n for n in z.namelist() if n.endswith('.kml'))
            raw = z.read(kml).decode('utf-8', 'ignore')
            raw = re.sub(r'\sxmlns(:\w+)?="[^"]*"', '', raw)
            raw = re.sub(r'<(/?)\w+:', r'<\1', raw)
            raw = re.sub(r'\s\w+:(\w+)=', r' \1=', raw)
            cache[fname] = ET.fromstring(raw)
        root = cache[fname]
        rx = [re.compile(p) for p in pats]
        lines, polys, points = [], [], []

        def sink(path, pm):
            leaf = path[-1] if path else ''
            if not any(r.search(leaf) for r in rx):
                return
            nm = pm.findtext(NS + 'name') or ''
            for ls in pm.iter(NS + 'LineString'):
                c = dp(coords(ls.find(NS + 'coordinates')), TOL)
                if len(c) >= 2:
                    lines.append(c)
            for pg in pm.iter(NS + 'Polygon'):
                ob = pg.find('.//' + NS + 'outerBoundaryIs//' + NS + 'coordinates')
                if ob is not None:
                    c = dp_ring(coords(ob), TOL)
                    if len(c) >= 4:
                        polys.append(c)
            for pt in pm.iter(NS + 'Point'):
                c = coords(pt.find(NS + 'coordinates'))
                if c:
                    points.append({'c': c[0], 'n': nm})

        doc = root.find(NS + 'Document')
        walk(doc if doc is not None else root, [], sink)
        if kind == 'line':
            polys = []
        if kind == 'point':
            lines, polys = [], []
        feats = []
        if lines:
            feats.append({'type': 'Feature', 'properties': {}, 'geometry': {'type': 'MultiLineString', 'coordinates': lines}})
        if polys:
            feats.append({'type': 'Feature', 'properties': {}, 'geometry': {'type': 'MultiPolygon', 'coordinates': [[p] for p in polys]}})
        for p in points:
            feats.append({'type': 'Feature', 'properties': {'name': p['n']}, 'geometry': {'type': 'Point', 'coordinates': p['c']}})
        if not feats:
            print('empty', lid)
            continue
        fn = lid + '.json'
        with open(os.path.join(out, fn), 'w') as f:
            json.dump({'type': 'FeatureCollection', 'features': feats}, f, separators=(',', ':'))
        size = os.path.getsize(os.path.join(out, fn))
        manifest.append({'id': lid, 'label': label, 'file': fn, 'bytes': size,
                         'lines': len(lines), 'polys': len(polys), 'points': len(points)})
        print(f'{lid:14s} {len(lines):6d} lines {len(polys):4d} polys {len(points):3d} pts {size / 1e3:8.0f} KB')
    json.dump(manifest, open(os.path.join(out, 'manifest.json'), 'w'), indent=1)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
