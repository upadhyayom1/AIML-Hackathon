# CampusVault — Bounded Dataset Optimization Report

> **Scope & Honesty Notice:** This report is based strictly on ZIP metadata inspection and a **bounded deterministic sample of 34 PDFs** (<= 40 PDF limit), with visual inspection of 15 representative rendered pages spanning all observed filename suffix groups (`-01` through `-15`). **All 500 PDFs were NOT exhaustively processed or audited.**

---

## 1. Dataset & Bounded Sample Summary

- **Source archive:** `dataset-20261203T082139Z-1-001.zip` (`500` files, `100%` `.pdf`, sizes `26,614` to `65,511` bytes, median `42,031` bytes).
- **Filename pattern:** `DOC-XX-YY.pdf` where `XX` spans `01..34` and `YY` spans `01..15`. Filenames are **not** treated as ground-truth category labels.
- **Bounded sample size:** `34` PDFs selected deterministically across all `15` `YY` suffix groups (smallest + largest file per group) and size quantiles.
- **Structural metrics on the 34-PDF sample:**
  - Page count: `100%` (34/34) are **1-page PDFs**.
  - Embedded text: `0` selectable characters across all 34 sampled PDFs (`max_embedded_chars = 0`). All sampled documents are image-only PDFs requiring OCR.
  - Rendered dimensions at `250 DPI`: uniformly `2067 x 2924` pixels (~6.04 MP), average PyMuPDF render time `0.1476 s/page`.

---

## 2. Document Authenticity & Ground-Truth Label Availability

- **Synthetic vs. Official:** Every visually inspected document in the sample (`15/15`) is explicitly synthetic, containing:
  - Top banner: `SYNTHETIC SAMPLE - NOT AN OFFICIAL RECORD`
  - Institution header: `Meridian Institute of Engineering (fictional)` — `Department of Mechanical Engineering`
  - Footer: `Fictional data for parser evaluation only`
- **Ground-Truth Labels:** No label manifest (`CSV`/`JSON`) exists in the ZIP archive. While the `YY` suffix (`01..15`) correlates with distinct document templates in the inspected sample, filename patterns are **unverified** and must not be used as supervised training ground truth without human verification.

---

## 3. Observed Document Structures & Candidate Categories

Two primary visual layouts were observed:
1. **Bordered 2-column metadata table + narrative sections** (e.g., `DOC-11-01`, `DOC-19-02`, `DOC-05-04`, `DOC-06-06`, `DOC-09-09`, `DOC-10-11`, `DOC-12-15`).
2. **Borderless key-value metadata lines + narrative sections** (e.g., `DOC-26-03`, `DOC-05-05`, `DOC-03-07`, `DOC-08-08`, `DOC-07-10`, `DOC-22-12`, `DOC-01-13`, `DOC-03-14`).

Observed document types across the 15 representative rendered pages:

| Sample File | Observed Document Heading / Type | Mapping to Verified Taxonomy / Candidate Status |
|---|---|---|
| `DOC-11-01` | Journal Research Paper (`Journal`, `Volume / issue`, `Abstract`) | Verified: `RESEARCH_PAPER` (`FACULTY`) |
| `DOC-19-02` | Conference Publication (`Conference`, `Proceedings ID`) | Verified: `RESEARCH_PAPER` (`FACULTY`) |
| `DOC-26-03` | Patent Disclosure (`Application reference`, `Inventors`, `Claim summary`) | Verified: `PATENT` (`FACULTY`) |
| `DOC-05-04` | Research Project Proposal (`Grant reference`, `Budget`, `Milestones`) | Candidate (awaiting 14-category confirmation) |
| `DOC-05-05` | Faculty Grant Utilization Statement (`Grant reference`, `Sanctioned amount`, `Expenditure`) | Verified: `GRANT` (`DEPARTMENT`) |
| `DOC-06-06` | Professor Supervision Register (`BTech/MTech/PhD scholar`) | Candidate (awaiting 14-category confirmation) |
| `DOC-03-07` | PhD Research Progress (`Scholar ID`, `Programme: PhD`, `Review stage`) | Candidate (awaiting 14-category confirmation) |
| `DOC-08-08` | MBA Semester and Work Experience Record (`Student ID`, `Previous employer`) | Candidate (awaiting 14-category confirmation) |
| `DOC-09-09` | Recurring Grant Allocation (`Allocation ID`, `Financial year`, `Amount`) | Verified: `GRANT` (`DEPARTMENT`) |
| `DOC-07-10` | Non-Recurring Capital Grant Sanction (`Grant reference`, `Sanctioned amount`) | Verified: `GRANT` (`DEPARTMENT`) |
| `DOC-10-11` | Official Correspondence (`Letter reference`, `Recipient`, `Subject`, `Body`) | Verified: `OFFICIAL_NOTICE` (`DEPARTMENT`) |
| `DOC-22-12` | Industrial Internship Completion Record (`Student`, `Supervisor`, `Company`, `Duration`) | Verified: `INTERNSHIP` (`STUDENT`) |
| `DOC-01-13` | Scholarship Award Record (`Student`, `Supervisor`, `Scheme`, `Amount`) | Verified: `SCHOLARSHIP` (`STUDENT`) |
| `DOC-03-14` | BTech Final Project (`Student`, `Supervisor`, `Programme`, `Team`) | Verified: `BT_PROJECT` (`STUDENT`) |
| `DOC-12-15` | Examination Disciplinary Case Record (`Case ID: SYN-UFM-012`, `unauthorized material`) | Verified: `UFM` (`DEPARTMENT`, `CONFIDENTIAL`) |

---

## 4. OCR & Preprocessing Observations

- **Scan quality:** Clean white background, crisp dark-gray/black sans-serif printed text, minimal noise, and **slight intentional rotation/skew (~1–3°)**.
- **Table borders:** Many templates use light-gray table gridlines around metadata keys/values. Aggressive morphological dilation or heavy thresholding can damage borders or thin characters; conservative grayscale + reliable skew correction (`0.6°–15°`) is preferred, reserving adaptive thresholding strictly for low-confidence fallback.
- **One-page fast path:** All 34 sampled PDFs are 1-page documents; optimizing the single-page OCR path avoids multi-page aggregation overhead while keeping multipage PDF/TIFF support intact.
- **Environment note:** On the Windows development host, `tesseract.exe` requires admin UAC elevation to install, so live Tesseract OCR execution must be verified on a machine/container with `tesseract-ocr` installed.

---

## 5. Extractable Metadata & Namespace Findings

Additional structured fields observed in the sample beyond the initial 9-field baseline:

| Field | Observed Format(s) | Separate Namespace |
|---|---|---|
| `document_reference` | `DOC-11-01` | `DOC` |
| `faculty_name` & `faculty_id` | `Rudra Agate (FAC-011)` (no `Dr.`/`Prof.` prefix) | `FAC` |
| `project_reference` | `PRJ-011` | `PRJ` |
| `student_id` / `student_roll` | `SYN-BT-022`, `SYN-PHD-003`, `SYN-MBA-008`, `SYN-MT-006`, `SYN-CASE-STU-012` | `ROLL` / `SYN_STU` |
| `grant_reference` / `allocation_id` | `GRT-005`, `REC-009` | `GRANT` |
| `patent_application_ref` | `SYN-PAT-026` | `PATENT` |
| `proceedings_id` / `letter_ref` / `case_id` | `SYN-CONF-019`, `LTR-010`, `SYN-UFM-012` | `CONF` / `LTR` / `UFM` |
| `journal_name`, `volume`, `issue` | `Synthetic Journal of Mechanical Systems`, `21 / 2` | — |
| `department` | `Department of Mechanical Engineering` | — |
| `abstract` | Multi-sentence `Abstract` / `Presentation abstract` section | — |
| `document_title` | Large bold heading below department name | — |

---

## 6. Repeated Templates & Leakage Risk

- Every document in a given `YY` template shares nearly identical boilerplate headings, field labels, and footer text (`Meridian Institute of Engineering (fictional)`, `Fictional data for parser evaluation only`).
- **Supervised ML implication:** Random train/test splitting on these documents would leak template structure. Any future supervised `MiniLM + LogisticRegression` model **must** use human-verified labels and **template/group-aware splitting** (`GroupKFold` or held-out templates) rather than filename-derived pseudo-labels.

---

## 7. Recommendations Implemented

1. **OCR (`ocr.py`):** Optimize single-page rendering (`250 DPI`, pixel-budgeted) and conservative grayscale + deskew preprocessing; avoid destructive binarization on clean scans; keep multipage PDF/TIFF support.
2. **Classification (`__init__.py`):** Expand `CATEGORY_RULES` and semantic prototypes with observed labels (`conference publication`, `patent disclosure`, `grant utilization statement`, `recurring grant allocation`, `official correspondence`, `industrial internship completion record`, `scholarship award record`, `btech final project`, `examination disciplinary case record`), while keeping unverified categories in `UNKNOWN` (`NEEDS_REVIEW`) until taxonomy confirmation.
3. **Metadata (`__init__.py`):** Support `Faculty: Name (FAC-XXX)` without honorifics, `Student: Name (SYN-BT-XXX)` / `Scholar ID` / `Student ID`, `Project reference` (`PRJ-XXX`), `Grant reference` (`GRT-XXX`), `Document reference` (`DOC-XX-YY`), `Journal`, `Volume`, `Issue`, `Department`, `Abstract`, and `Company` — preserving separate identifier namespaces and storing extended fields cleanly in `metadata` / `field_evidence` without breaking existing backend keys.
4. **Sensitivity (`__init__.py`):** Add `examination disciplinary case`, `unauthorized material`, `written warning`, and `SYN-UFM-` patterns to `CONFIDENTIAL_PATTERNS` so UFM records fail closed independently of classification.
5. **Knowledge Graph (`__init__.py`):** Extract `FAC-XXX` and `PRJ-XXX` as authoritative identifiers for `FACULTY` and `PROJECT` entities in separate namespaces, improving cross-document linking (e.g., linking a paper, grant utilization, proposal, and BTech project sharing `PRJ-005` or `FAC-005`).
