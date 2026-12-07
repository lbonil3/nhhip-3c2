# NHHIP 3C-2 — RID analysis

Site: https://lbonil3.github.io/nhhip-3c2/ (portal + interactive map, served from `docs/`)

Working repo for analyzing TxDOT's North Houston Highway Improvement Project (NHHIP) Segment 3C-2 design-build procurement (I-10 / I-69 / I-45 interchange, Houston).

- Briefing (live doc): https://claude.ai/artifact/FJdyzF8AVQSGwtrQgFzrbp — tabs: Project briefing, RID analysis, Drainage deep dive, As-built index
- Source pages: [RFQ](https://www.txdot.gov/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/rfq.html) · [Pre-procurement](https://www.txdot.gov/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/pre-procurement.html) · [RIDs](https://www.txdot.gov/business/road-bridge-maintenance/alternative-delivery/nhhip-3c2/rid.html)

## Contents
| Path | What it is |
| --- | --- |
| `data/rid_packages.csv` | The 35 RID Box packages (share id, file id, name, size in MB) as of the Aug 14, 2026 RID index |
| `data/rid_inventory.csv` | Every file inside every RID package (1,186 files): path, type, size, PDF pages, extracted word count |
| `data/asbuilt_sheet_index.csv` | One row per as-built PDF page (8,681): plan set, page, text-layer vs OCR, rough category, title-block text |
| `scripts/proc.py`, `office2txt.py`, `run_all.sh` | Download each RID package, catalog it, extract text from PDFs/Office files |
| `scripts/ocr_tb.py`, `ocr_all.sh` | Title-block OCR of scanned as-built sheets (pdftoppm + tesseract) |
| `scripts/classify.py` | Keyword classifier for sheet categories |

Raw RID files (~16 GB) and extracted text (~800 MB) are not committed; rerun the scripts to rebuild them.
OCR text from 1950s–60s scans is rough — treat titles as pointers.

## Tools
| Tool | Use |
| --- | --- |
| `tools/search/` — full-text search over every RID and procurement doc | `python tools/search/search.py "pump station firm capacity"` (unpacks `data/rid.db.gz` on first run). Filters: `--pkg`, `--doc`, `--kind`, `--csv`. Web UI: `python tools/search/serve.py` → http://localhost:8765. Rebuild with `build_index.py`. |
| `tools/monitor/` — TxDOT page and Box change monitor | `python tools/monitor/monitor.py` (add `--dry-run` to test). Writes `state.json` and `CHANGELOG.md`; exit code 10 = something changed. A daily scheduled task runs it and pushes the result. |
| `tools/map/` — interactive map of the KMZ schematics | Live: https://claude.ai/artifact/BA6VU4rEg9EbzwXVLeAJFT. Local: `cd tools/map/web && python -m http.server` then open http://localhost:8000. Layers rebuilt by `kmz_to_layers.py` from the RID KMZs. |
| `tools/ponds/` — Segment 3 detention pond balance | `Balance_Ponds_Seg3.xlsx` (edit Supuestos: Pond A scenario 450/350/229 ac-ft, Atlas 14 factor). Rebuild with `build_pond_balance.py`. |
| `tools/pump/pump_check.py` — I-10 pump station screening check | `python tools/pump/pump_check.py --p100 17.0` compares firm capacity against Q100 × 1.25 scaled from the 2018 study (523 cfs at 16.2 in), with pumps-out scenarios. Verify the Atlas 14 depth at NOAA PFDS; screening only, not a routed model. |
| `tools/utilities/parse_ucm.py` — utility conflict matrix to CSV | Produces `data/ucm_2026-02-13.csv` (624 utilities) and `data/sue_qla_test_holes.csv` (57 QL-A holes). Dashboard: https://claude.ai/artifact/1NDTu6qaXW5Rq6sxr8rNs3 |
| `tools/asbuilts/` — locate as-built sheets and build a KMZ | `extract.py` (download + OCR) → `analyze.py` (sheet location from stations + street names, existing drainage / structures CSVs, 3C-2 coverage) → `build_kmz.py --split` (Google Earth index + draped plan sheets). See `tools/asbuilts/README.md`. |
