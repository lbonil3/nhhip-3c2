"""Parse TxDOT's NHHIP 3C-2 Utility Conflict Matrix (pdftotext -layout output) and the SUE
Quality Level A test-hole report into CSV files.

  python parse_ucm.py <ucm.txt> <sue_qla.txt> <out folder>

The matrix is a PDF table; cells that wrap onto a second line (long street names, notes) are
kept only as far as their first line, so a few text cells come out shortened.
"""
import csv
import os
import re
import sys

TAIL = re.compile(
    r'(?P<ssta>\d{3,4}\+\d{2}(?:\.\d+)?)\s+(?P<soff>-?\d+(?:\.\d+)?)\s+'
    r'(?P<esta>\d{3,4}\+\d{2}(?:\.\d+)?)\s+(?P<eoff>-?\d+(?:\.\d+)?)\s+'
    r'(?P<side>L/R|R/L|L|R)\s+(?P<conf>Y|N|A)\b\s*(?P<sue>[A-D](?:/[A-D])?\b)?\s*(?P<notes>.*)$')
HEAD = re.compile(r'^\s{0,6}(?P<id>[A-Z]{1,6}\d*-\d+[A-Za-z]?|[A-Z]\d{1,3})\s{2,}(?P<rest>.+)$')
TYPES = {'telecom': 'Telecom', 'electric': 'Electric', 'gas': 'Gas', 'water': 'Water', 'sewer': 'Wastewater',
         'wastewater': 'Wastewater', 'storm': 'Storm', 'fiber': 'Telecom', 'foc': 'Telecom'}


def sta(s):
    a, b = s.split('+')
    return int(a) * 100 + float(b)


def owner_group(o):
    o = o.lower()
    for k, v in [('at&t', 'AT&T'), ('centerpoint', 'CenterPoint'), ('comcast', 'Comcast'), ('lumen', 'Lumen'),
                 ('verizon', 'Verizon/MCI'), ('mci', 'Verizon/MCI'), ('houston', 'City of Houston'),
                 ('phonoscope', 'Phonoscope'), ('crown', 'Crown Castle'), ('fiberlight', 'FiberLight'),
                 ('cogent', 'Cogent/Sprint'), ('sprint', 'Cogent/Sprint'), ('logix', 'Logix'), ('zayo', 'Zayo'),
                 ('lightwave', 'PS Lightwave'), ('txdot', 'TxDOT'), ('transtar', 'TranStar')]:
        if k in o:
            return v
    return 'Other'


def parse_ucm(path):
    rows = []
    for line in open(path, encoding='utf-8', errors='ignore'):
        m = HEAD.match(line)
        if not m:
            continue
        rest = m.group('rest').rstrip()
        t = TAIL.search(rest)
        if not t:
            continue
        cells = [c.strip() for c in re.split(r'\s{2,}', rest[:t.start()].strip()) if c.strip()]
        if len(cells) < 3:
            continue
        owner, utype = cells[0], cells[1]
        try:
            k = next(i for i, c in enumerate(cells) if c in ('OH', 'UG'))
        except StopIteration:
            k = None
        size = material = ohug = baseline = relation = along = loc_s = loc_e = ''
        if k is not None:
            mid = cells[2:k]
            if len(mid) == 1:
                material = mid[0]
            elif len(mid) >= 2:
                size, material = mid[0], ' '.join(mid[1:])
            ohug = cells[k]
            after = cells[k + 1:]
            baseline, relation, along, loc_s, loc_e = (after + [''] * 5)[:5]
        if utype in ('OH', 'UG'):
            utype = 'Telecom' if owner_group(owner) not in ('CenterPoint', 'City of Houston') else utype
        if utype.lower() in TYPES:
            utype = TYPES[utype.lower()]
        rows.append({
            'utility_id': m.group('id'), 'owner': owner, 'owner_group': owner_group(owner), 'type': utype,
            'size': size, 'material': material, 'oh_ug': ohug, 'baseline': baseline.replace('IH ', 'I-'),
            'relation': relation, 'along': along, 'location_start': loc_s, 'location_end': loc_e,
            'start_station': t.group('ssta'), 'start_sta_ft': round(sta(t.group('ssta')), 2),
            'start_offset_ft': t.group('soff'), 'end_station': t.group('esta'),
            'end_sta_ft': round(sta(t.group('esta')), 2), 'end_offset_ft': t.group('eoff'), 'side': t.group('side'),
            'conflict': {'Y': 'Yes', 'N': 'No', 'A': 'Abandoned'}[t.group('conf')],
            'sue_level': t.group('sue') or '', 'notes': (t.group('notes') or '').strip(),
        })
    seen, out = set(), []
    for r in rows:
        if r['utility_id'] in seen:
            continue
        seen.add(r['utility_id'])
        out.append(r)
    return out


def parse_sue(path):
    text = open(path, encoding='utf-8', errors='ignore').read()
    holes = []
    for block in re.split(r'(?=TEST HOLE # ?\d+)', text)[1:]:
        g = lambda rx: (re.search(rx, block, re.M) or [None, ''])[1].strip()
        holes.append({
            'test_hole': g(r'TEST HOLE # ?(\d+)'),
            'date': g(r'Date Performed:\s+([0-9/]+)'),
            'location': g(r'Test Hole Location:\s+(.+?)\s{2,}'),
            'station_offset': g(r'Test Hole Sta\./Offset:\s+(.+?)\s{2,}'),
            'expected': g(r'Utility Expected:\s+(.+?)\s{2,}'),
            'found': g(r'^Utility Found:\s+(.+?)$'),
            'owner': g(r'Utility Owner:\s+(.+?)(?:\s{2,}|$)'),
            'condition': g(r'Utility Condition:\s+(\w+)'),
            'cover_ft': g(r'Depth of Cover \(Top of Utility\):\s+([0-9.]+)'),
            'top_elev_ft': g(r'Elevation Top of Utility\s+([0-9.\-]+)'),
            'soil': g(r'Soil Type:\s+(.+?)$'),
        })
    for h in holes:
        h['owner'] = re.sub(r'\s*Utility Condition.*', '', h['owner'])
        h['found'] = re.sub(r'\s{2,}.*', '', h['found'])
    return holes


def write(rows, path):
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


if __name__ == '__main__':
    ucm, sue, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    u = parse_ucm(ucm)
    s = parse_sue(sue)
    write(u, os.path.join(out, 'ucm_2026-02-13.csv'))
    write(s, os.path.join(out, 'sue_qla_test_holes.csv'))
    print(len(u), 'matrix rows;', len(s), 'test holes')
