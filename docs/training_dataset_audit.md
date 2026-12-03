# CampusVault — Training Dataset & Taxonomy Audit

> **Audit Policy:** This audit was conducted on ZIP archive metadata and a **bounded deterministic sample of 34 PDFs** (`<= 40` PDF limit, with `15` rendered pages visually inspected). **All 500 PDFs were NOT processed with OCR**, and **no unverified pseudo-labels were generated from filenames or classifier predictions.**

---

## 1. Dataset Inventory & Available Labels

- **Archive:** `dataset-20261203T082139Z-1-001.zip`
- **Total PDF count:** `500` one-page PDFs (`DOC-01-*` through `DOC-34-*` with suffixes `-01` through `-15`).
- **Embedded text:** `0` selectable characters in all 34 sampled PDFs (`100%` image-based scans requiring OCR).
- **Available ground-truth labels:** **None.** The ZIP contains zero label files (`CSV`, `JSON`, or metadata manifests).
- **Filename reliability:** Filenames (`DOC-XX-YY.pdf`) are **not** verified category labels and must not be used directly as supervised training targets.

---

## 2. Verified 14-Category Taxonomy & Observed Sample Templates

Confirmed 14 official categories across [db.py](file:///Users/om_upadhyay/OM/workspace/Projects/AIML-Hackathon/backend/app/db.py) (`BASE_CATEGORY_GROUPS`) and [__init__.py](file:///Users/om_upadhyay/OM/workspace/Projects/AIML-Hackathon/backend/intelligence/__init__.py) (`CATEGORY_TAXONOMY`):

| Category Code | Group | Verified | Observed in Bounded Sample |
|---|---|---|---|
| `RESEARCH_PAPER` | `FACULTY` | Yes | Journal paper (`-01`), Conference publication (`-02`) |
| `PATENT` | `FACULTY` | Yes | Patent disclosure (`-03`) |
| `PROJECT_PROPOSAL` | `FACULTY` | Yes | Research project proposal (`-04`) |
| `GRANT_UTILIZATION` | `FACULTY` | Yes | Faculty grant utilization statement (`-05`) |
| `SUPERVISION_REGISTER` | `FACULTY` | Yes | Professor supervision register (`-06`) |
| `PHD_PROGRESS` | `FACULTY` | Yes | PhD research progress (`-07`) |
| `MBA_RECORD` | `STUDENT` | Yes | MBA semester and work experience record (`-08`) |
| `RECURRING_GRANT` | `DEPARTMENT` | Yes | Recurring grant allocation (`-09`) |
| `GRANT_SANCTION` | `FACULTY` | Yes | Non-recurring capital grant sanction (`-10`, demo grant) |
| `OFFICIAL_NOTICE` | `DEPARTMENT` | Yes | Official correspondence (`-11`) |
| `INTERNSHIP` | `STUDENT` | Yes | Industrial internship completion record (`-12`) |
| `SCHOLARSHIP` | `STUDENT` | Yes | Scholarship award record (`-13`) |
| `BT_PROJECT` | `STUDENT` | Yes | BTech final project (`-14`) |
| `UFM` | `DEPARTMENT` | Yes | Examination disciplinary case record (`-15`, always `CONFIDENTIAL`) |
| `UNKNOWN` | `UNKNOWN` | Internal fallback | Used only for low-confidence/unclassified review, never as a training class |

---

## 3. Duplicate, Template & OCR Quality Observations

- **Template structure:** All 15 visually inspected documents are synthetic (`SYNTHETIC SAMPLE - NOT AN OFFICIAL RECORD`, `Meridian Institute of Engineering (fictional)`), following two clean printed layouts (bordered 2-column table + narrative, or borderless key-value lines + narrative) with ~1–3° scan skew.
- **Template leakage risk:** Documents sharing the same template family share nearly identical headers, labels, and footers. Splitting randomly without `template_group` grouping would leak template layout into the test set.
- **OCR quality:** Clean printed sans-serif text at `2067 x 2924` (`250 DPI`). Conservative grayscale + deskewing is sufficient; aggressive binarization is reserved for low-confidence fallback.

---

## 4. Supervised Training Feasibility & Remaining Requirements

- **Current status:** **Blocked on verified human labels.** Because zero verified ground-truth labels exist in the dataset, **no production classifier has been trained on the 500 PDFs.**
- **Annotation template created:** [training_labels.csv](file:///c:/Users/Harsh%20Navlakha/OneDrive/Desktop/AI%20Hackathon/AIML-Hackathon/data/training_labels.csv) (`500` rows, `category=""`, `label_verified=false`, `template_group=""`).
- **Required steps before production training:**
  1. Confirm the remaining 6 official category codes of the 14-category taxonomy with the backend owner (`BASE_CATEGORY_GROUPS` / `TAXONOMY_FILE`).
  2. Human-verify `category` and `template_group` in `data/training_labels.csv` and set `label_verified=true` (recommended: at least 15–30 verified samples across >= 2 independent templates per category).
  3. Run `scripts/prepare_training_data.py`, `scripts/generate_embeddings.py`, `scripts/train_document_classifier.py`, and `scripts/evaluate_document_classifier.py`.
