"""Step 3 - read the extracted words of every as-built sheet and work out:

  * where the sheet is (station labels + street names, or State Plane coordinates)
  * a page->ground transform for plan-type sheets, used to drape them in Google Earth
  * existing drainage items (pipes, boxes, inlets, manholes, outfalls, pumps, flowlines)
  * existing structures (bridges, walls, NBI numbers, girder types, plan year)

How location works
------------------
1. Station labels ("247+00", "Sta 551+68") and the hundred-foot numbers printed under
   profile grids ("550 551 552") are fitted to a straight line on the page (RANSAC), which
   gives station <-> page position and the drawing scale.
2. Street names written on the plan ("PINE STREET", "McKEE ST") are projected onto that
   line, giving the station where the street crosses. Census TIGER gives the distance
   along the freeway where that street really crosses (gazetteer.py). Votes from all the
   sheets in a plan set give the set's station->distance offset and direction.
3. Sheets with Texas South Central State Plane coordinates written on them (N 13,8xx,xxx
   / E 3,1xx,xxx - modern sets) are placed directly from those.
4. Manual fixes: data/calibration.csv (plan_set, corridor, sign, offset_ft) overrides the
   automatic offset; data/manual_sheets.csv (plan_set, page, lon, lat) pins single sheets.

Accuracy is approximate: TIGER lines are one carriageway, old plans re-stationed, OCR of
1950s-60s lettering is rough. Use it to find the right sheet, not to measure.

  python analyze.py --work ~/asbuilts_work      -> tools/asbuilts/out/*.csv + sheets.json
"""
import argparse
import csv
import gzip
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
from geo import Corridor, FWD, to_ll  # noqa: E402

OUT = HERE / 'out'

# ---------------------------------------------------------------- plan sets
SET_CORRIDOR = [  # (substring, corridor)
    ('elysian', 'ELYSIAN'), ('i-10-', 'I10'), ('us-59-', 'US59'), ('bikeway', None),
]


def set_corridor(ps):
    for k, c in SET_CORRIDOR:
        if k in ps:
            return c
    return None


def set_limits(ps):
    """'...-franklin-to-jensen' -> ('FRANKLIN', 'JENSEN'); 'i-45-to-us59' -> ('I45', 'US59')"""
    m = re.search(r'\d{3}-([a-z0-9-]+?)-to-([a-z0-9-]+)', ps.replace('(', '-('))
    if not m:
        return None
    fix = {'sanjacinto': 'SAN JACINTO', 'buffalobayou': 'BUFFALO BAYOU', 'us59': 'US59', 'us90a': 'US90A'}

    def name(part, last):
        h = re.search(r'i-(\d+)$' if last else r'^i-(\d+)', part)
        if h:
            return 'I' + h.group(1)
        toks = [t for t in part.split('-') if t not in ('st', 'from')]
        if not toks:
            return None
        t = toks[-1] if last else toks[0]
        return fix.get(t, t.upper())
    return name(m.group(1), True), name(m.group(2), False)


# ---------------------------------------------------------------- words
def read_words(path):
    src, words = 'ocr', []
    with gzip.open(path, 'rt') as f:
        for line in f:
            if line.startswith('#source'):
                src = line.split('\t')[1].strip()
                continue
            p = line.rstrip('\n').split('\t')
            if len(p) < 6:
                continue
            words.append((float(p[0]), float(p[1]), float(p[2]), float(p[3]), int(p[4]), p[5]))
    return src, words


def lines_of(words):
    """group words into text lines (reading order) -> list of strings"""
    ws = sorted(words, key=lambda w: (round((w[1] + w[3]) / 2 / 0.006), w[0]))
    out, cur, cy = [], [], None
    for w in ws:
        y = (w[1] + w[3]) / 2
        if cy is not None and abs(y - cy) > 0.006:
            out.append(' '.join(cur))
            cur = []
        cur.append(w[5])
        cy = y
    if cur:
        out.append(' '.join(cur))
    return out


def in_title_block(w):
    cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
    return cx > 0.80 and cy > 0.62


# ---------------------------------------------------------------- stations
PLUS = re.compile(r'^(?:STA\.?|Sta\.?|STA)?(\d{1,4})\+(\d{2}(?:\.\d{1,3})?)$')
INT = re.compile(r'^(\d{2,4})$')
PLUS_OCR = re.compile(r'^(\d{2,4})[71tT4](00)$')  # OCR often reads the '+' of 484+00 as 7, 1, t or 4


def station_candidates(words, asp):
    cands = []
    for w in words:
        t = w[5].strip('.,;:()[]{}|\'"`~')
        cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2 * asp
        m = PLUS.match(t)
        if m:
            cands.append((int(m.group(1)) * 100 + float(m.group(2)), cx, cy, 'plus'))
            continue
        m = INT.match(t)
        if m and w[4] >= 60 and not in_title_block(w):
            cands.append((int(m.group(1)) * 100.0, cx, cy, 'grid'))
            continue
        m = PLUS_OCR.match(t)
        if m and not in_title_block(w):
            cands.append((int(m.group(1)) * 100.0, cx, cy, 'grid'))
    return cands


KMAX = 8000  # ft per page width: 1"=200' on a half-size 11x17 sheet is 6,800


def fit_station_line(cands):
    """RANSAC: s -> (x, y) linear. returns dict or None"""
    if len(cands) < 3:
        return None
    if len(cands) > 160:  # keep plus-stations, thin grid ints
        plus = [c for c in cands if c[3] == 'plus']
        grid = [c for c in cands if c[3] == 'grid'][:160 - len(plus[:80])]
        cands = plus[:80] + grid
    best = None
    n = len(cands)
    for i in range(n):
        for j in range(i + 1, n):
            a, b = cands[i], cands[j]
            ds = b[0] - a[0]
            if abs(ds) < 1:
                continue
            ux, uy = (b[1] - a[1]) / ds, (b[2] - a[2]) / ds
            un = math.hypot(ux, uy)
            if un == 0:
                continue
            k = 1 / un  # ft per page-width unit
            if not (300 <= k <= KMAX):
                continue
            x0, y0 = a[1] - ux * a[0], a[2] - uy * a[0]
            tol_s = max(15.0, 0.006 * k)
            inl = []
            for c in cands:
                # along-line error (ft) and across-line distance (page units)
                px, py = c[1] - x0, c[2] - y0
                sp = (px * ux + py * uy) / (un * un)
                across = abs(px * uy - py * ux) / un
                if abs(sp - c[0]) < tol_s and across < 0.015:
                    inl.append(c)
            vals = {round(c[0], 1) for c in inl}
            nplus = len({round(c[0], 1) for c in inl if c[3] == 'plus'})
            if len(vals) < 4 and not (nplus >= 3 and len(vals) >= 3):
                continue
            horiz = abs(uy) / un < 0.05
            if abs(uy) / un > 0.97:
                continue  # a vertical run of station values is a list / table column, not an alignment
            if nplus == 0 and not horiz:
                continue  # integer-only lines must be a horizontal profile grid
            score = len(vals) + nplus
            if best is None or score > best[0]:
                best = (score, inl)
    if not best:
        return None
    inl = best[1]
    # least squares refit x(s), y(s)
    S = [c[0] for c in inl]
    ms = statistics.fmean(S)
    vs = sum((s - ms) ** 2 for s in S) or 1
    fx = lambda idx: (sum((c[0] - ms) * (c[idx] - statistics.fmean([d[idx] for d in inl])) for c in inl) / vs,
                      statistics.fmean([d[idx] for d in inl]))
    ux, mx = fx(1)
    uy, my = fx(2)
    un = math.hypot(ux, uy)
    if un == 0:
        return None
    return {'ux': ux, 'uy': uy, 'x0': mx - ux * ms, 'y0': my - uy * ms, 'ft_per_unit': 1 / un,
            's_min': min(S), 's_max': max(S), 'n': len(inl),
            'n_plus': sum(1 for c in inl if c[3] == 'plus'), 'horizontal': abs(uy) / un < 0.05}


def fmt_sta(s):
    return f'{int(s // 100)}+{s % 100:05.2f}'.replace('.00', '')


def s_of(line, x, y):
    """project a page point (iso units) onto the station line -> (station, left offset ft)"""
    ux, uy = line['ux'], line['uy']
    un2 = ux * ux + uy * uy
    s = ((x - line['x0']) * ux + (y - line['y0']) * uy) / un2
    px, py = line['x0'] + ux * s, line['y0'] + uy * s
    un = math.sqrt(un2)
    tx, ty = ux / un, uy / un
    v = ((x - px) * ty + (y - py) * -tx) * line['ft_per_unit']  # visual left (y down)
    return s, v


# ---------------------------------------------------------------- streets
SUFFIXES = {'ST', 'ST.', 'STREET', 'STR', 'AVE', 'AVE.', 'AVENUE', 'DR', 'DR.', 'DRIVE', 'BLVD', 'BLVD.', 'RD', 'RD.',
            'ROAD', 'AV', 'AV.', 'ST,', 'ST)'}
NOT_STREETS = {'TEXAS', 'HARRIS', 'HOUSTON', 'STATE', 'COUNTY', 'MAIN', 'CENTER', 'CENTRAL', 'NORTH', 'SOUTH', 'EAST',
               'WEST', 'FRONTAGE', 'RAMP', 'SERVICE', 'CONTROL', 'BRIDGE', 'PROPOSED', 'EXISTING', 'TYPE', 'LINE',
               'MATCH', 'SHEET', 'PLAN', 'PROFILE', 'BEGIN', 'END', 'PROJECT', 'HIGHWAY', 'FREEWAY', 'EASTEX', 'KATY',
               'SIDEWALK', 'CURB', 'DRIVEWAY', 'ALLEY', 'GULF', 'PIERCE', 'COMMERCE', 'FRANKLIN', 'JACKSON',
               'HARDY', 'MARKET', 'PINE', 'BELL', 'CLAY', 'POLK', 'LYONS'}
# common words above are still accepted when followed by ST / STREET / AVE ...


def norm(t):
    return re.sub(r'[^A-Z0-9]', '', t.upper())


def street_hits(words, gaz_keys):
    """-> list of (key, x, y_iso_unscaled, has_suffix, in_title)"""
    ws = [w for w in words if w[5].strip()]
    ws.sort(key=lambda w: (round(w[1] / 0.008), w[0]))
    hits = []
    for i, w in enumerate(ws):
        t1 = norm(w[5])
        if len(t1) < 3:
            continue
        nxt = [v for v in ws[i + 1:i + 4]
               if abs((v[1] + v[3]) / 2 - (w[1] + w[3]) / 2) < 0.008 and 0 <= v[0] - w[2] < 0.04]
        cand = [(t1, nxt)]
        if nxt:
            cand.insert(0, (t1 + ' ' + norm(nxt[0][5]), nxt[1:]))
        if t1.startswith('MC') and nxt:
            cand.insert(0, (t1 + norm(nxt[0][5]), nxt[1:]))
        for key, rest in cand:
            if key not in gaz_keys:
                continue
            suf = bool(rest) and rest[0][5].upper().strip('.,') in {s.strip('.,') for s in SUFFIXES}
            if not suf and (key in NOT_STREETS or len(key) < 6):
                continue
            hits.append((key, (w[0] + w[2]) / 2, (w[1] + w[3]) / 2, suf, in_title_block(w)))
            break
    return hits


# ---------------------------------------------------------------- coordinates
NUM = re.compile(r'(\d{1,2},?\d{3},?\d{3}(?:\.\d+)?)')


def coord_points(words, asp):
    """State Plane (ft) labels: Northing 13.80-13.90 M, Easting 3.08-3.16 M. Pair N with nearest E."""
    Ns, Es = [], []
    for w in words:
        for m in NUM.finditer(w[5].replace(' ', '')):
            v = float(m.group(1).replace(',', ''))
            cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2 * asp
            if 13_800_000 <= v <= 13_900_000:
                Ns.append((v, cx, cy))
            elif 3_080_000 <= v <= 3_160_000:
                Es.append((v, cx, cy))
    pts = []
    used = set()
    for n in Ns:
        best = None
        for j, e in enumerate(Es):
            d = math.hypot(n[1] - e[1], n[2] - e[2])
            if d < 0.05 and j not in used and (best is None or d < best[0]):
                best = (d, j, e)
        if best:
            used.add(best[1])
            e = best[2]
            pts.append(((n[1] + e[1]) / 2, (n[2] + e[2]) / 2, e[0], n[0]))
    return pts


def fit_similarity(pts):
    """page (x, y-down) -> ground (E, N), no reflection. pts: (x, y, E, N). returns (a, b, tx, ty, rms)"""
    # ground = [a -b; b a] * (x, -y) + t   (flip y so page-up is north-ish)
    if len(pts) < 2:
        return None
    X = [(p[0], -p[1]) for p in pts]
    G = [(p[2], p[3]) for p in pts]
    mx = statistics.fmean(x for x, _ in X); my = statistics.fmean(y for _, y in X)
    gx = statistics.fmean(x for x, _ in G); gy = statistics.fmean(y for _, y in G)
    sxx = sum((x - mx) ** 2 + (y - my) ** 2 for x, y in X)
    if sxx == 0:
        return None
    a = sum((x - mx) * (u - gx) + (y - my) * (v - gy) for (x, y), (u, v) in zip(X, G)) / sxx
    b = sum((x - mx) * (v - gy) - (y - my) * (u - gx) for (x, y), (u, v) in zip(X, G)) / sxx
    tx, ty = gx - (a * mx - b * my), gy - (b * mx + a * my)
    res = [math.hypot(a * x - b * y + tx - u, b * x + a * y + ty - v) for (x, y), (u, v) in zip(X, G)]
    return a, b, tx, ty, math.sqrt(statistics.fmean(r * r for r in res))


def robust_similarity(pts):
    if len(pts) < 2:
        return None
    best = None
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            m = fit_similarity([pts[i], pts[j]])
            if not m:
                continue
            a, b, tx, ty, _ = m
            k = math.hypot(a, b)
            if not (300 <= k <= 20000):
                continue
            inl = [p for p in pts if math.hypot(a * p[0] + b * p[1] + tx - p[2], b * p[0] - a * p[1] + ty - p[3]) < 25]
            if best is None or len(inl) > len(best):
                best = inl
    if not best or len(best) < 2:
        return None
    m = fit_similarity(best)
    return m + (len(best),) if m else None


# ---------------------------------------------------------------- drainage / structures
PIPE = re.compile(r'(\d{2,3})\s*(?:"|”|IN\.?|INCH|-IN\.?)\s*(?:DIA\.?\s*)?(R\.?C\.?P\.?|C\.?M\.?P\.?|RCP|CMP|PIPE|STORM SEWER|CONC\.? PIPE|SEWER|S\.S\.|HDPE|P\.V\.C\.|PVC)', re.I)
BOX = re.compile(r'(?:(\d)\s*[-–]\s*)?(\d{1,2})\s*[\'’`]?\s*(?:-\s*\d{1,2}"?)?\s*[X×x]\s*(\d{1,2})\s*[\'’`]?\s*(?:-\s*\d{1,2}"?)?\s*(R\.?C\.?B\.?|M\.?B\.?C\.?|S\.?B\.?C\.?|BOX|CONC\.? BOX|BOX CULVERT|BOX SEWER|STORM SEWER)', re.I)
FL = re.compile(r'\bF\.?\s?L\.?\s*(?:EL\.?|ELEV\.?)?\s*[=:]?\s*(-?\d{1,3}\.\d{1,2})\b', re.I)
QCFS = re.compile(r'\bQ\s*(\d{1,3})?\s*=\s*(\d{1,5}(?:\.\d+)?)\s*C\.?F\.?S', re.I)
FREQ = re.compile(r'\b(2|5|10|25|50|100|500)\s*[- ]?(?:YR|YEAR)\b', re.I)
KEYS_DR = {
    'inlets': re.compile(r'\bINLETS?\b', re.I), 'manholes': re.compile(r'\bMAN ?HOLES?\b|\bM\.?H\.?\b', re.I),
    'junction_boxes': re.compile(r'JUNCTION BOX|\bJ\.?B\.?\b', re.I), 'headwalls': re.compile(r'HEADWALL|WINGWALL|SAFETY END', re.I),
    'outfall': re.compile(r'OUTFALL|OUT-FALL|OUTLET', re.I), 'pump': re.compile(r'PUMP', re.I),
    'siphon': re.compile(r'SIPHON|SYPHON', re.I), 'detention': re.compile(r'DETENTION|POND', re.I),
    'channel': re.compile(r'CHANNEL|DITCH|BAYOU', re.I),
}
KEY_LINES = re.compile(r'PUMP|SIPHON|SYPHON|OUTFALL|DETENTION|BAYOU', re.I)
NBI = re.compile(r'\b12[- ]?102[- ]?(\d{4})[- ]?(\d{2})[- ]?(\d{3})\b')
STR_TYPES = [
    ('prestressed I-girder / beam', re.compile(r'PRESTR\w*\.?\s+CONC\w*\.?\s+(?:I-?\s?)?(?:GIRDER|BEAM)|\bI-?GIRDER|TYPE [ACIV]+ BEAM|\bTX\d{2}\b', re.I)),
    ('steel plate girder', re.compile(r'STEEL (?:PLATE )?GIRDER|PLATE GIRDER|WELDED GIRDER', re.I)),
    ('steel beam / W-section', re.compile(r'STEEL BEAM|ROLLED BEAM|\bW\s?\d{2}\s?X\s?\d{2,3}\b|\bWF\b', re.I)),
    ('concrete slab span', re.compile(r'(?:CONC\w*\.?|FLAT) SLAB SPAN|SLAB SPANS?\b|PAN FORM', re.I)),
    ('box beam', re.compile(r'BOX BEAM|\bB\d{2}\b BOX', re.I)),
    ('U-beam', re.compile(r'U-?BEAM|\bU54\b|\bU40\b', re.I)),
    ('steel box girder', re.compile(r'STEEL BOX GIRDER|TUB GIRDER', re.I)),
    ('concrete segmental', re.compile(r'SEGMENTAL', re.I)),
    ('retaining wall', re.compile(r'RETAINING WALL|\bMSE\b|SOIL NAIL|CANTILEVER WALL|SPREAD FOOTING WALL', re.I)),
    ('sound wall', re.compile(r'SOUND WALL|NOISE WALL|NOISE BARRIER', re.I)),
]
STR_KIND = re.compile(
    r"((?:LEFT |RIGHT |NB |SB |EB |WB |N\.B\. |S\.B\. )?(?:MAIN ?LANES?|FRONTAGE (?:ROAD|STREET|RD|ST)\.?|RAMP [A-Z0-9-]{1,4}|"
    r"(?:DIRECT )?CONNECTOR [A-Z0-9-]{1,4}|CONN\.? [A-Z0-9-]{1,4}|[A-Z]{3,} (?:ST|STREET|AVE|AVENUE|BLVD|DR)\.?|"
    r"I\.?H\.? ?\d+|U\.?S\.? ?\d+|ELYSIAN(?: ST\.?| STREET| VIADUCT)?|BIKEWAY|PEDESTRIAN BRIDGE|HIKE AND BIKE TRAIL)"
    r" OVER ([A-Z0-9][A-Z0-9 .&'-]{2,28}?)(?=\s{2}|$|,|;|\| | AND |\. |\.$))")
STR_OTHER = re.compile(r"\b(RETAINING WALL (?:NO\.? ?)?[A-Z]{0,3}-?\d{1,3}[A-Z]?|WALL NO\.? ?[A-Z0-9-]{1,5}|RW ?\d{1,3}[A-Z]?|"
                       r"SOUND WALL [A-Z0-9-]{1,5}|(?:DIRECT )?CONNECTOR [A-Z0-9-]{1,4}|PUMP STATION)\b")
STANDARD = re.compile(r"STANDARD|\b[A-Z]{2,6}\(\d|\b(?:IGD|IGEB|IGMS|IGND|FD|BIG-|CSAB|SIG-)\b|\.dgn\b", re.I)


YEAR = re.compile(r'\b(19[3-9]\d|20[0-2]\d)\b')


def plan_year(words, title_txt):
    tb = ' '.join(w[5] for w in words if in_title_block(w)) + ' ' + (title_txt or '')
    ys = [int(y) for y in YEAR.findall(tb) if 1935 <= int(y) <= 2026]
    return Counter(ys).most_common(1)[0][0] if ys else None


NOT_PLAN = re.compile(r'SUMMARY|QUANTIT|TABULAT|SCHEDULE|INDEX OF|ESTIMATE|STANDARD|DETAILS|CROSS.?SECTION|'
                      r'TYPICAL SECTION|GENERAL NOTES|SEQUENCE|DATA SHEET|COMPUTATION|BORING|LOG OF', re.I)


NO_OVERLAY = re.compile(r'ILLUMIN|LIGHT|SIGNING|SIGN |SIGNAL|TRAFFIC|STRIPING|MARKING|BARRICADE|\bTCP\b|\bITS\b|CTMS|'
                        r'Signing|Illumination|Traffic control', re.I)


def sheet_kind(title, cat):
    t = (title or '').upper()
    if re.search(r'PLAN ?& ?PROFILE|PLAN AND PROFILE|PLAN-PROFILE', t):
        return 'plan_profile'
    if re.search(r'DRAINAGE (AREA|PLAN|LAYOUT)|STORM SEWER|LATERAL|INLET|CULVERT|OUTFALL|PUMP', t) or cat == 'Drainage':
        return 'drainage'
    if 'LAYOUT' in t or re.search(r'GEOMETRIC|ALIGNMENT|ROADWAY PLAN', t) or cat == 'Roadway plan / profile':
        return 'layout'
    return 'other'


# ---------------------------------------------------------------- calibration
SELF = {'ELYSIAN': {'ELYSIAN'}, 'US59': {'EASTEX', 'EASTEX FWY'}, 'I10': {'EAST FWY', 'KATY FWY'}}


def calibrate(set_name, cor_id, sheets, gaz, cors, manual):
    """-> list of calibrations, one per stationing found in the set (mainlanes, ramps, cross streets...)"""
    if set_name in manual:
        m = manual[set_name]
        return [{'corridor': m['corridor'], 'sign': int(m['sign']), 'offset': float(m['offset_ft']),
                 'votes': 0, 'streets': [], 'method': 'manual', 's_lo': -1e9, 's_hi': 1e9}]
    if not cor_id:
        return []
    cor = cors[cor_id]
    votes = []
    for sh in sheets:
        L = sh.get('line')
        if not L:
            continue
        for key, x, y, suf, tb in sh['streets']:
            if tb or key in SELF.get(cor_id, ()):
                continue
            cr = gaz['streets'].get(key, {}).get('cross', {}).get(cor_id)
            if not cr:
                continue
            s, v = s_of(L, x, y * sh['asp'])
            if abs(v) > 2500:
                continue
            for d, kind in cr:
                for sign in (1, -1):
                    votes.append((sign, d - sign * s, key, sh['page']))
    lines = {sh['page']: sh['line'] for sh in sheets if sh.get('line')}
    cals = []
    used_pages = set()
    for _ in range(4):
        best = None
        for sign in (1, -1):
            vs = sorted(v for v in votes if v[0] == sign and v[3] not in used_pages)
            for i, v in enumerate(vs):
                win = [w for w in vs[i:] if w[1] - v[1] <= 300]
                streets = {w[2] for w in win}
                pages = {w[3] for w in win}
                score = len(streets) * 2 + len(pages)
                if len(streets) >= 2 and len(win) >= 3 and (best is None or score > best[0]):
                    best = (score, sign, statistics.median(w[1] for w in win), len(win), sorted(streets), pages)
        if not best:
            break
        _, sign, off, n, streets, pages = best
        used_pages |= pages
        s_lo = min(lines[p]['s_min'] for p in pages)
        s_hi = max(lines[p]['s_max'] for p in pages)
        mid = sign * (s_lo + s_hi) / 2 + off
        if not (-2000 <= mid <= cor.length + 2000):
            continue
        if any(c['s_lo'] - 500 <= s_hi and s_lo <= c['s_hi'] + 500 for c in cals):
            continue  # same station range as a stronger calibration: a conflicting reading
        strong = len(streets) >= 3 or (len(streets) >= 2 and len(pages) >= 3)
        cals.append({'corridor': cor_id, 'sign': sign, 'offset': round(off, 1), 'votes': n, 'streets': streets,
                     'pages': len(pages), 'strong': strong,
                     'method': 'streets', 's_lo': round(s_lo), 's_hi': round(s_hi)})
    return cals


def pick_cal(cals, lo, hi):
    """calibration whose station range covers [lo, hi] (with 1,500 ft of slack)"""
    ok = [c for c in cals if hi >= c['s_lo'] - 1500 and lo <= c['s_hi'] + 1500]
    return max(ok, key=lambda c: (c['method'] != 'pooled', c['votes'])) if ok else None


def sheet_offset(sh, cor_id, gaz):
    """offset from this sheet's own street labels: needs 2+ streets that agree within 300 ft"""
    L = sh.get('line')
    if not L or not cor_id:
        return None
    votes = []
    for key, x, y, suf, tb in sh['streets']:
        if tb or key in SELF.get(cor_id, ()):
            continue
        cr = gaz['streets'].get(key, {}).get('cross', {}).get(cor_id)
        if not cr:
            continue
        s, v = s_of(L, x, y * sh['asp'])
        if abs(v) > 2000 or not (L['s_min'] - 1500 <= s <= L['s_max'] + 1500):
            continue
        for d, kind in cr:
            for sign in (1, -1):
                votes.append((sign, d - sign * s, key))
    best = None
    for sign in (1, -1):
        vs = sorted(v for v in votes if v[0] == sign)
        for i, v in enumerate(vs):
            win = [w for w in vs[i:] if w[1] - v[1] <= 300]
            st = {w[2] for w in win}
            if len(st) >= 2 and (best is None or len(st) > best[0]):
                best = (len(st), sign, statistics.median(w[1] for w in win), sorted(st))
    if not best:
        return None
    return {'sign': best[1], 'offset': best[2], 'streets': best[3]}


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True, type=Path)
    a = ap.parse_args()
    import fitz

    gaz = json.load(open(HERE / 'data/gazetteer.json'))
    cors = {c: Corridor(v['lonlat']) for c, v in gaz['corridors'].items()}
    gaz_keys = set(gaz['streets'])
    manual = {}
    mf = HERE / 'data/calibration.csv'
    if mf.exists():
        for r in csv.DictReader(open(mf)):
            if r.get('plan_set') and not r['plan_set'].startswith('#'):
                manual[r['plan_set']] = r
    pins = {}
    pf = HERE / 'data/manual_sheets.csv'
    if pf.exists():
        for r in csv.DictReader(open(pf)):
            if r.get('plan_set') and not r['plan_set'].startswith('#'):
                pins[(r['plan_set'], int(r['page']))] = (float(r['lon']), float(r['lat']))

    index = {}
    for r in csv.DictReader(open(REPO / 'data/asbuilt_sheet_index.csv')):
        index[(r['plan_set'].replace('.pdf', ''), int(r['pdf_page']))] = r
    # box links
    pk = {r['file_name'].replace('.zip', ''): r for r in csv.DictReader(open(REPO / 'data/rid_packages.csv'))}
    inv = {}
    for r in csv.DictReader(open(REPO / 'data/rid_inventory.csv')):
        if 'asbuilt' in r['package'] and r['path'].lower().endswith('.pdf'):
            b = Path(r['path']).name
            while b.lower().endswith('.pdf'):
                b = b[:-4]
            inv.setdefault(b.replace(' ', '-'), (r['package'], r['path']))

    sets = {}
    all_sheets = []
    for pdf in sorted((a.work / 'pdf').glob('*.pdf')):
        ps = pdf.stem
        doc = fitz.open(pdf)
        cor_id = set_corridor(ps)
        sheets = []
        for pno in range(1, len(doc) + 1):
            page = doc[pno - 1]
            W, H = page.rect.width, page.rect.height
            if page.rotation in (90, 270):
                W, H = H, W
            asp = H / W
            idx = index.get((ps, pno), {})
            title = idx.get('title_block_text', '')
            cat = idx.get('category', '')
            wf = a.work / 'words' / ps / f'{pno}.tsv.gz'
            src, words = read_words(wf) if wf.exists() else ('none', [])
            sh = {'plan_set': ps, 'page': pno, 'asp': asp, 'src': src, 'category': cat,
                  'title': title, 'kind': sheet_kind(title + ' ' + ' '.join(w[5] for w in words if in_title_block(w)), cat),
                  'read': bool(words)}
            tb_text = title + ' ' + ' '.join(w[5] for w in words if in_title_block(w))
            tableish = bool(NOT_PLAN.search(tb_text)) and not re.search(r'PLAN|LAYOUT', tb_text, re.I)
            sh['line'] = fit_station_line(station_candidates(words, asp)) if words and not tableish else None
            sh['streets'] = street_hits(words, gaz_keys) if words else []
            sh['coords'] = coord_points(words, asp) if words else []
            sh['plus'] = [c[0] for c in station_candidates(words, asp) if c[3] == 'plus'] if words else []
            sh['year'] = plan_year(words, title)
            text = '\n'.join(lines_of(words)) if words else title
            sh['text'] = text
            sheets.append(sh)
        cals = calibrate(ps, cor_id, sheets, gaz, cors, manual)
        sets[ps] = {'corridor': cals[0]['corridor'] if cals else cor_id, 'calibrations': cals, 'pages': len(doc),
                    'limits': set_limits(ps), 'box': inv.get(ps)}
        cal = cals
        print(f'{ps}: {len(doc)} pages, {sum(1 for s in sheets if s["line"])} with station line, '
              f'{sum(1 for s in sheets if len(s["coords"]) >= 2)} with coords, calibration={cal}', file=sys.stderr)
        all_sheets += sheets

    # pooled calibration: plan sets of the same control-section on the same corridor share their
    # stationings (e.g. Elysian vol 1 / vol 2), for station ranges the set has no calibration of its own for
    own = {ps: list(st['calibrations']) for ps, st in sets.items()}
    for ps, st in sets.items():
        ctrl = re.search(r'csj-0*(\d+)-(\d+)', ps)
        for ps2, cals2 in own.items():
            ctrl2 = re.search(r'csj-0*(\d+)-(\d+)', ps2)
            if ps2 == ps or not ctrl or not ctrl2 or ctrl.groups() != ctrl2.groups():
                continue
            for c2 in cals2:
                if c2['corridor'] != st['corridor'] or c2['method'] == 'manual':
                    continue
                if any(c['s_lo'] - 500 <= c2['s_hi'] and c2['s_lo'] <= c['s_hi'] + 500 for c in st['calibrations']):
                    continue
                c = dict(c2)
                c.update(method='pooled', from_set=ps2)
                st['calibrations'].append(c)

    # plan-set limits from the file name, as distances along the set's corridor
    def limit_d(name, cid):
        if name in cors and name != cid:  # another freeway: where the two corridors cross
            from gazetteer import seg_intersections
            x = seg_intersections(cors[cid].pts, cors[name].pts)
            return x[0] if x else None
        cr = gaz['streets'].get(name, {}).get('cross', {}).get(cid)
        return cr[0][0] if cr else None
    for ps, st in sets.items():
        st['limits_d'] = None
        if st['limits'] and st['corridor']:
            ds = [limit_d(n, st['corridor']) for n in st['limits'] if n]
            if len(ds) == 2 and None not in ds:
                st['limits_d'] = (min(ds), max(ds))
    # consensus: two or more plan sets of one control-section whose own street calibrations agree (same
    # sign, offsets within 100 ft) share one mainline stationing; it is used for any sheet of that
    # control-section that lands inside its plan set's limits (+-2,000 ft)
    consensus = {}
    groups = defaultdict(list)
    for ps, st in sets.items():
        ctrl = re.search(r'csj-0*(\d+)-(\d+)', ps)
        for c in st['calibrations']:
            if c['method'] == 'streets' and ctrl and c.get('strong'):
                groups[(ctrl.groups(), c['corridor'], c['sign'])].append((c['offset'], ps))
    for key, offs in groups.items():
        offs.sort()
        for i in range(len(offs)):
            win = [o for o in offs[i:] if o[0] - offs[i][0] <= 100]
            if len({p for _, p in win}) >= 2 and (key[:2] not in consensus or len(win) > consensus[key[:2]]['n']):
                consensus[key[:2]] = {'sign': key[2], 'offset': statistics.median(o for o, _ in win), 'n': len(win),
                                      'sets': sorted({p for _, p in win})}
    for k, v in consensus.items():
        print('consensus', k, v, file=sys.stderr)

    def ctrl_cons(ps):
        m = re.search(r'csj-0*(\d+)-(\d+)', ps)
        return consensus.get((m.groups(), sets[ps]['corridor'])) if m else None

    # ---- place sheets
    for sh in all_sheets:
        st = sets[sh['plan_set']]
        cals = st['calibrations']
        cor = cors.get(st['corridor']) if st['corridor'] else None
        sh.update(lon=None, lat=None, conf='', method='', d_from=None, d_to=None, overlay=None)
        asp = sh['asp']
        # 1. pinned by hand
        if (sh['plan_set'], sh['page']) in pins:
            sh['lon'], sh['lat'] = pins[(sh['plan_set'], sh['page'])]
            sh['conf'], sh['method'] = 'alta', 'manual'
            continue
        # 2. State Plane coordinates on the sheet
        sim = robust_similarity(sh['coords']) if len(sh['coords']) >= 2 else None
        if sim:
            a_, b_, tx, ty, rms, n = sim
            cx, cy = 0.45, 0.45 * asp
            g = lambda x, y: (a_ * x - b_ * (-y) + tx, b_ * x + a_ * (-y) + ty)
            E, N = g(cx, cy)
            (lon, lat), = to_ll([(E, N)])
            sh['lon'], sh['lat'] = lon, lat
            sh['conf'], sh['method'] = 'alta', f'coordenadas ({n} pts, rms {rms:.0f} ft)'
            sh['overlay'] = {'type': 'sim', 'a': a_, 'b': b_, 'tx': tx, 'ty': ty}
            if cor:
                d, off, _ = cor.project((E, N))
                if abs(off) < 1500:
                    sh['d_from'] = sh['d_to'] = d
            continue
        if not cor:
            continue
        L = sh['line']
        # 3. station line: offset from this sheet's own streets, else the set calibration
        #    (only when the sheet's stations fall in the range of the sheets that calibrated the set)
        if L:
            so = sheet_offset(sh, st['corridor'], gaz)
            cal = pick_cal(cals, L['s_min'], L['s_max'])
            use = None
            if cal and cal['method'] == 'manual':
                use = (cal['sign'], cal['offset'], 'media', 'estaciones + calibración manual')
            elif so:
                use = (so['sign'], so['offset'], 'media', 'estaciones + calles de la hoja (' + ', '.join(so['streets']) + ')')
            elif cal:
                how = 'calibración del juego' if cal['method'] == 'streets' else 'calibración de ' + cal['from_set'][:40]
                if cal.get('strong'):
                    use = (cal['sign'], cal['offset'], 'media-baja', 'estaciones + ' + how)
                else:
                    use = (cal['sign'], cal['offset'], 'baja', 'estaciones + ' + how + ' (débil: ' + ', '.join(cal['streets']) + ')')
            elif ctrl_cons(sh['plan_set']) and sets[sh['plan_set']]['limits_d']:
                cc = ctrl_cons(sh['plan_set'])
                lo_, hi_ = sets[sh['plan_set']]['limits_d']
                dd = cc['sign'] * (L['s_min'] + L['s_max']) / 2 + cc['offset']
                if lo_ - 2000 <= dd <= hi_ + 2000:
                    use = (cc['sign'], cc['offset'], 'media-baja',
                           f'estaciones + estacionamiento común de {len(cc["sets"])} juegos del mismo control')
            if not use and not so and not cal and cals:
                # extrapolate the nearest stationing of the set / control-section: point only, no overlay
                near = min(cals, key=lambda c: min(abs(L['s_min'] - c['s_hi']), abs(c['s_lo'] - L['s_max'])))
                gap = min(abs(L['s_min'] - near['s_hi']), abs(near['s_lo'] - L['s_max']))
                if gap <= 15000 and near['method'] != 'manual':
                    use = (near['sign'], near['offset'], 'baja',
                           f'estaciones extrapoladas ({gap/5280:.1f} mi) de la calibración {fmt_sta(near["s_lo"])}–{fmt_sta(near["s_hi"])}'
                           + (f' de {near["from_set"][:40]}' if near.get('from_set') else ''))
            if use:
                sign, off, conf, how = use
                sm = (L['s_min'] + L['s_max']) / 2
                d = sign * sm + off
                if -500 <= d <= cor.length + 500:
                    x, y, _ = cor.point(d)
                    (lon, lat), = to_ll([(x, y)])
                    sh['lon'], sh['lat'] = lon, lat
                    sh['d_from'], sh['d_to'] = sorted((sign * L['s_min'] + off, sign * L['s_max'] + off))
                    sh['conf'] = conf
                    sh['method'] = (f'{how}; est. {fmt_sta(L["s_min"])} a '
                                    f'{fmt_sta(L["s_max"])}, escala ~1"={L["ft_per_unit"]/17:.0f}\'')
                    spread = (L['s_max'] - L['s_min']) / L['ft_per_unit']  # page-width fraction the labels cover
                    if sh['kind'] in ('plan_profile', 'layout', 'drainage') and conf != 'baja' and spread >= 0.25 \
                            and not NO_OVERLAY.search(sh['title'] + ' ' + sh['category']):
                        sh['overlay'] = {'type': 'line', 'line': L, 'sign': sign, 'off': off}
                    continue
        # 4. a few station labels, no line
        cal = pick_cal(cals, statistics.median(sh['plus']), statistics.median(sh['plus'])) if sh['plus'] else None
        if cal:
            sm = statistics.median(sh['plus'])
            d = cal['sign'] * sm + cal['offset']
            if 0 <= d <= cor.length:
                x, y, _ = cor.point(d)
                (lon, lat), = to_ll([(x, y)])
                sh['lon'], sh['lat'] = lon, lat
                sh['d_from'] = sh['d_to'] = d
                sh['conf'], sh['method'] = 'baja', f'etiqueta de estación {fmt_sta(sm)}'
                continue
        # 5. street names on the sheet
        ds = []
        for key, *_ in sh['streets']:
            cr = gaz['streets'].get(key, {}).get('cross', {}).get(st['corridor'])
            if cr:
                ds.append((key, cr[0][0]))
        if ds:
            dd = [d for _, d in ds]
            med = statistics.median(dd)
            close = [k for k, d in ds if abs(d - med) < 1500]
            if close:
                d = statistics.fmean(d for k, d in ds if abs(d - med) < 1500)
                x, y, _ = cor.point(d)
                (lon, lat), = to_ll([(x, y)])
                sh['lon'], sh['lat'] = lon, lat
                sh['d_from'] = sh['d_to'] = d
                sh['conf'], sh['method'] = 'baja', 'calles: ' + ', '.join(sorted(set(close)))
    # set extents
    for ps, st in sets.items():
        cor = cors.get(st['corridor']) if st['corridor'] else None
        st['extent'] = None
        if not cor:
            continue
        lim = st['limits']
        dl = []
        if lim:
            for nm in lim:
                cr = gaz['streets'].get(nm, {}).get('cross', {}).get(st['corridor'])
                if cr:
                    dl.append(cr[0][0])
        dsh = sorted(d for sh in all_sheets if sh['plan_set'] == ps and sh['conf'] in ('media', 'media-baja', 'alta')
                     for d in (sh['d_from'], sh['d_to']) if d is not None)
        if st.get('limits_d'):
            st['extent'] = (st['limits_d'][0], st['limits_d'][1], 'límites del nombre del juego')
        elif len(dsh) >= 6:
            lo, hi = dsh[int(len(dsh) * 0.05)], dsh[int(len(dsh) * 0.95) - 1]
            st['extent'] = (max(0, lo), min(cor.length, hi), 'hojas ubicadas')

    # ---- outputs
    OUT.mkdir(exist_ok=True)
    write_outputs(all_sheets, sets, gaz, cors)


def write_outputs(sheets, sets, gaz, cors):
    # sheets
    with open(OUT / 'asbuilt_sheets_located.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['plan_set', 'page', 'kind', 'category', 'year', 'text_source', 'lon', 'lat', 'confidence', 'method',
                    'corridor', 'dist_from_ft', 'dist_to_ft', 'streets_on_sheet', 'title_block_text'])
        for sh in sheets:
            st = sets[sh['plan_set']]
            w.writerow([sh['plan_set'], sh['page'], sh['kind'], sh['category'], sh['year'] or '', sh['src'],
                        f'{sh["lon"]:.6f}' if sh['lon'] else '', f'{sh["lat"]:.6f}' if sh['lat'] else '',
                        sh['conf'], sh['method'], st['corridor'] or '',
                        round(sh['d_from']) if sh['d_from'] is not None else '',
                        round(sh['d_to']) if sh['d_to'] is not None else '',
                        ' | '.join(sorted({k for k, *_ in sh['streets']})), sh['title'][:300]])

    # drainage
    drows, items = [], []
    for sh in sheets:
        t = sh['text']
        if not t:
            continue
        pipes = [(int(m.group(1)), re.sub(r'\W', '', m.group(2)).upper()) for m in PIPE.finditer(t) if 6 <= int(m.group(1)) <= 144]
        boxes = []
        for m in BOX.finditer(t):
            nb = int(m.group(1) or 1)
            sp, ri = int(m.group(2)), int(m.group(3))
            if 2 <= sp <= 20 and 2 <= ri <= 16 and nb <= 8:
                boxes.append((nb, sp, ri, re.sub(r'\W', '', m.group(4)).upper()))
        fls = [float(x) for x in FL.findall(t) if -30 <= float(x) <= 120]
        qs = [(q or '', float(v)) for q, v in QCFS.findall(t)]
        freq = sorted({int(x) for x in FREQ.findall(t)})
        flags = {k: len(rx.findall(t)) for k, rx in KEYS_DR.items()}
        is_dr = sh['kind'] == 'drainage' or pipes or boxes or flags['inlets'] >= 2
        if not is_dr:
            continue
        st = sets[sh['plan_set']]
        maxpipe = max((p for p, _ in pipes), default=0)
        maxbox = max(boxes, key=lambda b: b[1] * b[2], default=None)
        drows.append([sh['plan_set'], sh['page'], sh['kind'], sh['year'] or '',
                      f'{sh["lon"]:.6f}' if sh['lon'] else '', f'{sh["lat"]:.6f}' if sh['lat'] else '', sh['conf'],
                      len(pipes), maxpipe or '', ' '.join(f'{p}"{t_}' for p, t_ in sorted(set(pipes), reverse=True)[:12]),
                      len(boxes), f'{maxbox[0]}-{maxbox[1]}x{maxbox[2]}' if maxbox else '',
                      ' '.join(f'{n}-{s}x{r}' for n, s, r, _ in sorted(set(boxes), key=lambda b: -b[1] * b[2])[:10]),
                      flags['inlets'], flags['manholes'], flags['junction_boxes'], flags['headwalls'],
                      flags['outfall'], flags['pump'], flags['siphon'], flags['detention'],
                      min(fls) if fls else '', max(fls) if fls else '',
                      ' '.join(f'Q{q}={v:g}' for q, v in qs[:8]), ' '.join(f'{x}-yr' for x in freq),
                      ' // '.join(l.strip()[:140] for l in t.split('\n') if KEY_LINES.search(l))[:600],
                      sh['title'][:200]])
        for p, t_ in pipes:
            items.append([sh['plan_set'], sh['page'], 'pipe', f'{p}"', t_, f'{sh["lon"]:.6f}' if sh['lon'] else '',
                          f'{sh["lat"]:.6f}' if sh['lat'] else '', sh['conf']])
        for nb, sp, ri, t_ in boxes:
            items.append([sh['plan_set'], sh['page'], 'box', f'{nb}-{sp}x{ri}', t_, f'{sh["lon"]:.6f}' if sh['lon'] else '',
                          f'{sh["lat"]:.6f}' if sh['lat'] else '', sh['conf']])
        sh['drainage'] = {'pipes': len(pipes), 'maxpipe': maxpipe, 'maxbox': maxbox, 'boxes': len(boxes),
                          'inlets': flags['inlets'], 'pump': flags['pump'], 'siphon': flags['siphon'],
                          'outfall': flags['outfall'], 'fl': (min(fls), max(fls)) if fls else None,
                          'q': qs[:6], 'freq': freq,
                          'list': ' '.join(f'{p}"' for p in sorted({p for p, _ in pipes}, reverse=True)[:8]) +
                                  ('  ' + ' '.join(f'{n}-{s}x{r}' for n, s, r, _ in sorted(set(boxes), key=lambda b: -b[1] * b[2])[:6]) if boxes else '')}
    with open(OUT / 'asbuilt_drainage_sheets.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['plan_set', 'page', 'kind', 'year', 'lon', 'lat', 'confidence', 'n_pipe_callouts', 'max_pipe_in',
                    'pipe_sizes', 'n_box_callouts', 'largest_box', 'box_sizes', 'inlet_mentions', 'manhole_mentions',
                    'junction_box_mentions', 'headwall_mentions', 'outfall_mentions', 'pump_mentions', 'siphon_mentions',
                    'detention_mentions', 'min_flowline_el', 'max_flowline_el', 'flows_cfs', 'design_frequencies',
                    'pump_siphon_outfall_lines', 'title_block_text'])
        w.writerows(drows)
    with open(OUT / 'asbuilt_drainage_items.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['plan_set', 'page', 'item', 'size', 'type', 'lon', 'lat', 'confidence'])
        w.writerows(items)

    # structures
    srows = []
    for sh in sheets:
        t = sh['text'] or ''
        T = t.upper()
        nbi = sorted({'12-102-' + '-'.join(m) for m in NBI.findall(t)})
        types = [name for name, rx in STR_TYPES if rx.search(t)]
        if not (sh['category'] in ('Bridge / structures', 'Retaining / sound walls') or nbi or
                re.search(r'BRIDGE LAYOUT|BRIDGE|RETAINING WALL|OVERPASS|VIADUCT|DIRECT CONNECTOR', (sh['title'] or '').upper())):
            continue
        names = []
        for line in (sh['title'] or '').split('|') + [l for l in t.split('\n') if len(l) < 120]:
            u = re.sub(r'\s+', ' ', line.upper())
            for m in STR_KIND.finditer(u):
                nm = re.sub(r'\s+', ' ', m.group(0)).strip(' .-')
                if nm not in names:
                    names.append(nm)
            for m in STR_OTHER.finditer(u):
                if m.group(1).split()[-1] in ('AND', 'TO', 'OF', 'THE', 'FOR', 'IS', 'AT'):
                    continue
                if m.group(1) not in names:
                    names.append(m.group(1))
        is_std = bool(STANDARD.search(sh['title'] or '')) or bool(STANDARD.search(' '.join(t.split('\n')[-15:])))
        spans = [int(x) for x in re.findall(r'(\d{2,3})\s*[\'’]\s*(?:-\s*\d{1,2}"?\s*)?SPANS?\b', T) if 20 <= int(x) <= 400]
        srows.append([sh['plan_set'], sh['page'], sh['category'], sh['year'] or '',
                      f'{sh["lon"]:.6f}' if sh['lon'] else '', f'{sh["lat"]:.6f}' if sh['lat'] else '', sh['conf'],
                      ' '.join(nbi), '; '.join(types), '; '.join(names[:6]),
                      max(spans) if spans else '', 'BRIDGE LAYOUT' in T or 'BRIDGE LAYOUT' in (sh['title'] or '').upper(),
                      'sí' if is_std else '', sh['title'][:200]])
        sh['structure'] = {'nbi': nbi, 'types': types, 'names': names[:4], 'standard': is_std}
    with open(OUT / 'asbuilt_structures.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['plan_set', 'page', 'category', 'year', 'lon', 'lat', 'confidence', 'nbi_numbers', 'types',
                    'names_found', 'max_span_ft', 'is_bridge_layout', 'is_standard_sheet', 'title_block_text'])
        w.writerows(srows)
    # one row per structure (name or NBI number) per plan set
    groups = defaultdict(list)
    for sh in sheets:
        stc = sh.get('structure')
        if not stc or stc['standard']:
            continue
        for key in stc['nbi'] + [n for n in stc['names'] if ' OVER ' in n or n.startswith(('RETAINING', 'WALL', 'RW', 'SOUND', 'CONN', 'DIRECT', 'PUMP'))]:
            groups[(sh['plan_set'], key)].append(sh)
    with open(OUT / 'asbuilt_structures_summary.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['plan_set', 'structure', 'n_sheets', 'pages', 'lon', 'lat', 'confidence', 'types', 'years', 'nbi_on_same_sheets'])
        for (ps, key), shs in sorted(groups.items(), key=lambda kv: (kv[0][0], -len(kv[1]))):
            if len(shs) < 2 and not key.startswith('12-102'):
                continue  # names read once are mostly OCR noise
            loc = [s_ for s_ in shs if s_['lon']]
            lon = statistics.median(s_['lon'] for s_ in loc) if loc else None
            lat = statistics.median(s_['lat'] for s_ in loc) if loc else None
            confs = [s_['conf'] for s_ in loc]
            types = Counter(t_ for s_ in shs for t_ in s_['structure']['types']).most_common(3)
            years = sorted({s_['year'] for s_ in shs if s_['year']})
            nbis = sorted({n for s_ in shs for n in s_['structure']['nbi']} - {key})
            w.writerow([ps, key, len(shs), ' '.join(str(s_['page']) for s_ in shs[:40]),
                        f'{lon:.6f}' if lon else '', f'{lat:.6f}' if lat else '',
                        Counter(confs).most_common(1)[0][0] if confs else '',
                        '; '.join(t_ for t_, _ in types), ' '.join(map(str, years[:6])), ' '.join(nbis[:6])])

    # coverage vs 3C-2 (proposed alignments from the schematic)
    align = json.load(open(REPO / 'tools/map/web/data/align.json'))
    cov_rows = []
    coverage = {}
    BIN = 500.0
    for cid, cor in cors.items():
        nb = int(cor.length // BIN) + 1
        in3c2 = [False] * nb
        for f in align['features']:
            g = f['geometry']
            for part in (g['coordinates'] if g['type'] == 'MultiLineString' else [g['coordinates']]):
                xs, ys = FWD.transform([p[0] for p in part], [p[1] for p in part])
                pts = list(zip(xs, ys))
                for p, q in zip(pts, pts[1:]):
                    n = max(1, int(math.dist(p, q) / 100))
                    for k in range(n + 1):
                        pt = (p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n)
                        d, off, _ = cor.project(pt)
                        if abs(off) < 350 and 0 < d < cor.length:
                            in3c2[int(d // BIN)] = True
        plan_sets = [defaultdict(int) for _ in range(nb)]
        drain = [0] * nb
        for sh in sheets:
            if sets[sh['plan_set']]['corridor'] != cid or sh['d_from'] is None or sh['conf'] not in ('alta', 'media', 'media-baja'):
                continue
            lo, hi = sh['d_from'], sh['d_to']
            if sh['kind'] not in ('plan_profile', 'layout', 'drainage'):
                continue
            for b in range(max(0, int(lo // BIN)), min(nb - 1, int(hi // BIN)) + 1):
                plan_sets[b][sh['plan_set']] += 1
                if sh['kind'] == 'drainage' or sh.get('drainage'):
                    drain[b] += 1
        ext_sets = [[] for _ in range(nb)]
        for ps, st in sets.items():
            if st['corridor'] == cid and st['extent']:
                lo, hi, _ = st['extent']
                for b in range(max(0, int(lo // BIN)), min(nb - 1, int(hi // BIN)) + 1):
                    ext_sets[b].append(ps)
        for b in range(nb):
            d0, d1 = b * BIN, min(cor.length, (b + 1) * BIN)
            (lon0, lat0), (lon1, lat1) = to_ll([cor.point(d0)[:2], cor.point(d1)[:2]])
            status = ('con hojas ubicadas' if plan_sets[b] else 'solo extensión del juego' if ext_sets[b] else 'sin as-built')
            cov_rows.append([cid, round(d0), round(d1), f'{lon0:.6f}', f'{lat0:.6f}', f'{lon1:.6f}', f'{lat1:.6f}',
                             'sí' if in3c2[b] else 'no', status, sum(plan_sets[b].values()), drain[b],
                             ' | '.join(sorted(plan_sets[b])), ' | '.join(sorted(ext_sets[b]))])
        coverage[cid] = in3c2
    with open(OUT / 'asbuilt_coverage_3c2.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['corridor', 'from_ft', 'to_ft', 'lon_from', 'lat_from', 'lon_to', 'lat_to', 'in_3c2', 'status',
                    'located_plan_sheets', 'drainage_sheets', 'sets_with_located_sheets', 'sets_by_extent'])
        w.writerows(cov_rows)

    # json for the KMZ builder
    slim = []
    for sh in sheets:
        d = {k: sh.get(k) for k in ('plan_set', 'page', 'kind', 'category', 'year', 'src', 'lon', 'lat', 'conf', 'method',
                                    'd_from', 'd_to', 'asp', 'overlay', 'drainage', 'structure')}
        d['title'] = (sh['title'] or '')[:240]
        d['streets'] = sorted({k for k, *_ in sh['streets']})
        slim.append(d)
    json.dump({'sets': sets, 'sheets': slim}, open(OUT / 'sheets.json', 'w'), default=str)
    n = len(sheets)
    loc = sum(1 for s in sheets if s['lon'])
    print(f'{n} sheets, {loc} located ({sum(1 for s in sheets if s["conf"] in ("alta", "media"))} alta/media), '
          f'{sum(1 for s in sheets if s["overlay"])} overlays, {len(drows)} drainage sheets, {len(srows)} structure sheets',
          file=sys.stderr)


if __name__ == '__main__':
    main()
