import json, glob, re, os, collections, sys

CATS = [
    ('Drainage', r'DRAIN|STORM ?SEWER|CULVERT|INLET|MANHOLE|HYDRAUL|DITCH|OUTFALL|SIPHON|PUMP|DETENTION|CHANNEL'),
    ('Bridge / structures', r'BRIDGE|BENT|ABUTMENT|GIRDER|BEAM|DECK|SPAN|PIER|SLAB|DRILLED SHAFT|PILING|FOUNDATION|TRUNNION|COUNTERWEIGHT|RAILROAD BR'),
    ('Retaining / sound walls', r'RETAINING|WALL|MSE|SOUND|NOISE'),
    ('Geotech / borings', r'BORING|SOIL|LOG OF'),
    ('Utilities', r'UTILIT|WATER ?LINE|SANITARY|GAS LINE|DUCT|CONDUIT'),
    ('Traffic control / phasing', r'TRAFFIC CONTROL|SEQUENCE|PHASE|DETOUR|T\.?C\.?P|BARRICADE'),
    ('Illumination / ITS / signals', r'ILLUMINAT|LIGHT|ELECTRIC|SIGNAL|CTMS|ITS|CCTV|CAMERA|COMMUNICATION'),
    ('Signing / markings', r'SIGN|PAVEMENT MARK|STRIPING|PAV MRK'),
    ('Roadway plan / profile', r'PLAN ?(AND|&) ?PROFILE|PROFILE|ALIGNMENT|GEOMETR|TYPICAL SECTION|RAMP|LAYOUT|INTERSECTION'),
    ('Cross sections', r'CROSS ?SECTION'),
    ('Quantities / index / notes', r'QUANTIT|SUMMARY|INDEX|GENERAL NOTES|TITLE SHEET|ESTIMATE'),
    ('Removals / demolition', r'REMOV|DEMOLI'),
    ('Standards', r'STANDARD'),
]
CRE = [(n, re.compile(p)) for n, p in CATS]


def classify(text):
    u = (text or '').upper()
    for n, rx in CRE:
        if rx.search(u):
            return n
    return 'Unread / other'


def run(files):
    out = {}
    for f in files:
        L = [json.loads(l) for l in open(f)]
        c = collections.Counter()
        for r in L:
            t = r.get('tb') if not r.get('textlayer') else (r.get('full') or '')[-1500:]
            r['cat'] = classify(t)
            c[r['cat']] += 1
        out[os.path.basename(f)[:-6]] = (len(L), c, L)
    return out


if __name__ == '__main__':
    res = run(sorted(glob.glob(sys.argv[1] + '/*.jsonl')))
    for k, (n, c, L) in res.items():
        print(f'\n{k} ({n} pages)')
        for cat, v in c.most_common():
            print(f'   {cat:32s} {v}')
