# NHHIP 3C-2 — RID analysis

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
