"""I-10 depressed-section pump station check for NHHIP 3C-2.

Scales the 2018 design inflow to new rainfall and compares the required capacity with a pump
configuration, including pumps-out scenarios and a rough storage check.

Basis (CivilTech, NHHIP Segment 3C Drainage Study, Jul 2018, Sec. 1.7 and 7):
  * TxDOT criterion: pump capacity >= 100-yr Q + 25%. TxDOT accepted the 250-yr storm
    (16.2 in / 24 h, pre-Atlas 14) as equivalent.
  * 250-yr peak inflow to the station: 523 cfs (PC SWMM, drainage area on Exhibit 7-2).
  * 2018 configuration: 2 x 7,350 + 18 x 13,050 gpm (1 standby).
The depressed section is almost all pavement, so peak inflow is taken as proportional to rainfall
depth for the same duration (rational-method logic, C ~ 0.9-1.0). That is a screening check,
not a substitute for rerunning the SWMM model with Atlas 14 hyetographs.

  python pump_check.py                      # defaults: TxDOT 2026 pumps vs Atlas 14 at 17.0 in
  python pump_check.py --p100 17.6 --pumps 2x12000,8x24000 --standby 1
  python pump_check.py --pumps 2x7350,18x13050 --standby 1   # the 2018 design
"""
import argparse

GPM_PER_CFS = 448.831


def parse_pumps(s):
    out = []
    for part in s.split(','):
        n, q = part.lower().split('x')
        out += [float(q)] * int(n)
    return sorted(out, reverse=True)


def tri_excess_volume(qp_cfs, pump_cfs, tp_min):
    """Volume (ac-ft) above a constant pump rate under an NRCS triangular hydrograph (Tb = 2.67 Tp)."""
    if qp_cfs <= pump_cfs:
        return 0.0
    tb = 2.67 * tp_min * 60.0
    total = 0.5 * qp_cfs * tb
    frac = (qp_cfs - pump_cfs) / qp_cfs
    return total * frac ** 2 / 43560.0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--qref', type=float, default=523.0, help='reference peak inflow, cfs (2018 250-yr)')
    ap.add_argument('--pref', type=float, default=16.2, help='rainfall depth behind qref, in (2018 250-yr, 24 h)')
    ap.add_argument('--p100', type=float, default=17.0, help='Atlas 14 100-yr depth, same duration, in (verify at NOAA PFDS)')
    ap.add_argument('--p500', type=float, default=None, help='Atlas 14 500-yr depth, same duration, in (optional)')
    ap.add_argument('--factor', type=float, default=1.25, help='TxDOT safety factor on 100-yr Q')
    ap.add_argument('--pumps', default='2x12000,8x24000', help='pump list, e.g. 2x12000,8x24000 (gpm)')
    ap.add_argument('--standby', type=int, default=1, help='installed standby pumps (largest units)')
    ap.add_argument('--tp', type=float, default=30.0, help='time to peak for the storage check, minutes')
    ap.add_argument('--storage', type=float, default=0.0, help='usable wet-well + pipe storage, ac-ft')
    a = ap.parse_args()

    pumps = parse_pumps(a.pumps)
    duty = pumps[a.standby:]
    firm_gpm = sum(duty)
    firm = firm_gpm / GPM_PER_CFS
    q100 = a.qref * a.p100 / a.pref
    req = a.factor * q100

    print('NHHIP 3C-2 I-10 pump station - screening check')
    print(f'  pumps: {a.pumps}  standby: {a.standby}  firm capacity {firm_gpm:,.0f} gpm = {firm:,.0f} cfs')
    print(f'  reference: {a.qref:.0f} cfs at {a.pref} in   ->  {a.qref / a.pref:.1f} cfs per inch')
    print(f'  Atlas 14 100-yr: {a.p100} in  ->  Q100 = {q100:,.0f} cfs')
    print(f'  required (Q100 x {a.factor}) = {req:,.0f} cfs = {req * GPM_PER_CFS:,.0f} gpm')
    print(f'  firm / required = {firm / req:.0%}   ({"OK" if firm >= req else "SHORT by %.0f cfs" % (req - firm)})')
    print()
    print('  scenario                       inflow cfs   pumping cfs   excess vol ac-ft*   net of storage')
    scen = [('Q100, all duty pumps', q100, firm), (f'Q100 x {a.factor} (criterion)', req, firm)]
    for k in range(1, len(duty)):
        lost = sum(duty[:k])
        if k > max(2, len(duty) // 2):
            break
        scen.append((f'Q100, {k} largest duty pump(s) out', q100, (firm_gpm - lost) / GPM_PER_CFS))
    half = sum(duty[len(duty) // 2:]) / GPM_PER_CFS
    scen.append(('Q100, half the pumps out', q100, half))
    if a.p500:
        scen.append(('Q500, all duty pumps', a.qref * a.p500 / a.pref, firm))
    for name, qin, qp in scen:
        v = tri_excess_volume(qin, qp, a.tp)
        print(f'  {name:30s} {qin:10,.0f}   {qp:11,.0f}   {v:17.1f}   {max(0.0, v - a.storage):14.1f}')
    print('\n  * volume above the pump rate under a triangular hydrograph with Tp =', a.tp,
          'min; a rough measure of ponding/storage needed, not a routed result.')


if __name__ == '__main__':
    main()
