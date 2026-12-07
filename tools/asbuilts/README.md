# As-built locator → KMZ

Locates every sheet of TxDOT's as-built plan sets (RID packages `nhhip3c2-asbuilts-rid-1of3/2of3/3of3`, 23 PDFs, 8,681 pages), drapes the plan sheets on the ground in Google Earth, and extracts existing drainage and structure data.

```
python tools/asbuilts/extract.py   --work ~/asbuilts_work   # download (~1.3 GB) + words with positions (text layer or OCR)
python tools/asbuilts/gazetteer.py                          # corridors + street crossings from Census TIGER (already in data/)
python tools/asbuilts/analyze.py   --work ~/asbuilts_work   # locate sheets, drainage, structures, coverage -> out/
python tools/asbuilts/build_kmz.py --work ~/asbuilts_work --split   # out/asbuilts_3c2.kmz + out/asbuilts_3c2_planos.kmz
python tools/asbuilts/build_web.py --work ~/asbuilts_work           # as-built layers on the website map (docs/map)
```

Needs `pdftoppm`, `tesseract`, and `pip install pymupdf pyproj pillow`. By default `extract.py` OCRs only plan-type sheets (plan & profile, layouts, drainage, culverts, storm sewer, geometrics: about 1,650 scanned pages, roughly 1.5 hours on 2 cores) plus every page with a text layer. Add `--all` to OCR the rest (traffic control, signing, standards...), which takes several hours.

## How a sheet gets located

1. **Station line.** Station labels (`247+00`, `Sta 551+68`) and the hundred-foot numbers under profile grids (`550 551 552`) are fitted to a straight line on the page (RANSAC). The fit gives station ↔ page position and the drawing scale. Tables and lists are rejected.
2. **Streets.** Street names on the plan (`PINE STREET`, `McKEE ST`) are projected onto that line, which gives the station where each street crosses. Census TIGER gives the distance along the freeway where that street crosses today (`data/gazetteer.json`).
   * When 2 or more streets on the same sheet agree, the sheet is located on its own (**media**).
   * Otherwise it uses the plan set's calibration: votes from all its sheets. That is only applied to sheets whose stations fall in the range of the sheets that voted (**media-baja**), because one set often has several alignments (mainlanes, frontage roads, ramps).
3. **Coordinates.** Modern sets with Texas South Central State Plane values written on the sheet (N 13,8xx,xxx / E 3,1xx,xxx) are placed directly from those values (**alta**).
4. **Fallbacks.** A sheet with only a few station labels or only street names gets a point but no overlay (**baja**).
5. **Manual fixes.** `data/calibration.csv` sets a plan set's station → distance (`distance = sign × station_ft + offset_ft`). `data/manual_sheets.csv` pins a single sheet. Both override the automatic result on the next `analyze.py` run.

Overlays use a similarity transform: the sheet's horizontal axis follows the corridor between the sheet's first and last station. For plan & profile sheets, only the plan view (top half) is draped. Expect ±50–150 ft. TIGER lines are a single carriageway, 1950s–60s stationing was redone in later projects, and OCR of hand lettering is rough. Use the overlays to find the right sheet and see what was there, not to measure.

## Outputs (`out/`)

| File | Content |
| --- | --- |
| `asbuilts_3c2.kmz` | Google Earth index. Folders: 3C-2 coverage, plan-set limits, one point per located sheet (the balloon shows a picture of the sheet), existing drainage, existing structures |
| `asbuilts_3c2_planos.kmz` | Plan sheets draped on the ground, by corridor and plan set (off by default; turn on one set at a time). Without `--split`, both go in one KMZ |
| `asbuilt_sheets_located.csv` | Every page: type, plan year, lon/lat, confidence, method (stations, streets, coordinates), corridor distance range |
| `asbuilt_drainage_sheets.csv` | One row per drainage-related sheet: pipe sizes, box sizes (barrels-span×rise), inlet/manhole/junction box/headwall/outfall/pump/siphon/detention mentions, flowline range, Q (cfs), design frequencies |
| `asbuilt_drainage_items.csv` | Each pipe or box callout read, with its sheet location |
| `asbuilt_structures_summary.csv` | One row per structure name or NBI number per plan set: sheets, location, types, years |
| `asbuilt_structures.csv` | Bridge, wall and structure sheets: NBI numbers (12-102-…), structure type (prestressed I-girder, steel plate girder, slab span, U-beam, MSE / retaining wall...), names read (`… OVER …`, `DIRECT CONNECTOR`, `RAMP`), max span, plan year |
| `asbuilt_coverage_3c2.csv` | Each corridor in 500-ft pieces: whether it is inside 3C-2 (schematic alignments), and whether as-built plan sheets are located there, only a plan set's limits reach it, or there is nothing |
| `sheets.json` | Everything above, used by `build_kmz.py` |

Numbers read by OCR (pipe sizes, flowlines, NBI numbers) need checking against the sheet before they are used for design.

Validation run (Dec 2026): three US-59 sets (0177-11-085, -091, -119) calibrated on their own to the same stationing within 55 ft (distance = station + 2,340 ft). The two Elysian volumes agreed within 55 ft. Sheets placed only by street names (**baja**) can be off by a block or more. Box culvert sizes are poorly read (too many ways of writing them); pipe sizes are better.
