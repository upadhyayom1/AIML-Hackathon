# CampusVault — OCR, DL/NLP and knowledge graph implementation
**Owner:** Harsh | **Delivery:** full product in one integration | **Backend:** FastAPI + PostgreSQL, owned by teammate

## 1. Responsibility and constraints
Build the actual document intelligence: digital/scanned PDF and image reading, OCR, classification across all official categories, metadata extraction, entity recognition/resolution, semantic embeddings, sensitivity detection, graph relationship inference, confidence/review decisions and intelligence tests. The backend developer owns API, authentication, RBAC, DB schema and persistence, upload storage, jobs, retries, version history, audit logs and exports. Do not create a separate FastAPI service, queue, database, repository layer or frontend. Your functions run inside the existing worker process. No cloud API required; internet disabled after installation. Optional AI Vision is not a dependency or default. Do not train a deep model from scratch; use local pretrained inference and dataset-specific rules.

Keep code in `backend/intelligence/__init__.py` initially, with clearly named functions and constants. If this grows beyond a manageable size, split into submodules inside `backend/intelligence/` (e.g. `ocr.py` and `__init__.py`); preserve the public `intelligence` import path. Store model weights in `models/` (ignored by git). Category rules may be a dictionary in code; use one JSON file only if editing rules is materially easier. Add tests in `tests/intelligence/test_intelligence.py` and dependencies to common requirements.txt; no competing Docker setup.

## 2. Stack and offline preparation
- PyMuPDF for PDF text extraction and page rendering; Pillow for multipage TIFF/images; OpenCV headless + NumPy for image preprocessing; pytesseract and system Tesseract with `eng` and any necessary installed language packs.
- sentence-transformers with `sentence-transformers/all-MiniLM-L6-v2` local snapshot (384 dimensions), torch CPU build if appropriate; spaCy `en_core_web_sm` installed offline; RapidFuzz, dateparser, regex via Python re. Use Python 3.11. Evaluate actual model memory and speed on demo laptop.
- Before event network is disabled, fetch packages, model snapshots and OCR language data; store model at MODEL_DIR/minilm, spaCy model as installed package or local path. Load model/tokenizer once per process; `local_files_only=True`, disable remote code; `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`. No runtime downloads. Use CPU threads conservatively (e.g. 2) to leave API responsive. Coordinate Docker dependency installation with backend owner.
- Fast path for digital PDFs and short text. Do not OCR every page if reliable embedded text exists. Never substitute dummy embeddings/classifications if dependencies fail; raise actionable errors or explicit partial-review state. No LLM required; exact patterns are usually better for IDs and dates. Optional local LLM only if all mandatory functionality already works and available resources justify it.

## 3. Dataset audit — first concrete task
Inspect supplied randomly named DOC PDFs. Build a small private evaluation table (filename, true category, expected student roll/date/reference, sensitivity, scan/digital, text quality). Identify all 14 official category codes and group mapping; confirm with backend owner before coding. Known examples: research paper, patent, grant sanction, official notice, internship certificate, scholarship form, B.Tech project report, UFM. Do not invent remaining six official labels. Agree uppercase stable codes (`INTERNSHIP`, `SCHOLARSHIP`, `BT_PROJECT`, `UFM` etc.) and groups `FACULTY`, `DEPARTMENT`, `STUDENT`; add `UNKNOWN` internal fallback, not an official category. Determine actual roll/employee/reference formats from samples. Keep representative labeled examples separate from evaluation samples, especially nearly identical templates. Never commit confidential dataset text or real names to public source. Build synthetic fixtures for regression tests.

## 4. Exact shared Python interface
Backend imports these functions from `intelligence` (`from intelligence import process_document, embed_query, build_links`). Do not change names/shape without coordinating. Functions return JSON-compatible Python dictionaries/lists (no NumPy values, NaN, datetime objects). No DB writes, API calls, auth checks or file deletion here.

```python
from collections.abc import Callable

def process_document(
    path: str,
    progress: Callable[[str, int], None],
    candidates: Callable[[list[dict]], list[dict]],
) -> dict:
    ...

def embed_query(text: str) -> list[float]:
    ...

def build_links(mentions: list[dict], metadata: dict,
                candidates: list[dict]) -> dict:
    ...
```
`progress(stage, percent)` is provided by worker and performs short DB update. Emit monotonic approximate progress; stage strings `VALIDATING` 5, `OCR` 10–55, `CLASSIFYING` 60, `EXTRACTING` 65–75, `EMBEDDING` 76–85, `LINKING` 86–95. Backend owns QUEUED/COMMITTING/COMPLETED/FAILED. Callback exception (lease lost etc.) must propagate and stop job; do not swallow. Candidate callback receives extracted mentions and returns a bounded list of existing entity candidates as `{id,type,canonical_name,normalized_name,identifier,context}`. No external API. `build_links` returns `{entities, relationships}` using same element schema below; it can be called again on corrections. Backend resolves/persists keys, validates IDs and controls visibility.

Illustrative `process_document` result (values are synthetic; vectors abbreviated in example, actual vectors exactly 384 floats):
```python
{
  "category": "INTERNSHIP", "group": "STUDENT",
  "classification_score": 0.89,
  "category_scores": {"INTERNSHIP": 0.89, "SCHOLARSHIP": 0.31},
  "classification_evidence": [{"page_number": 1, "text": "Internship completion certificate", "rule": "title_phrase"}],
  "sensitivity": "RESTRICTED", # PUBLIC / INTERNAL / RESTRICTED / CONFIDENTIAL / UNKNOWN
  "sensitivity_flags": [],
  "status": "NEEDS_REVIEW", # READY or NEEDS_REVIEW; backend alone grants student visibility
  "review_reasons": ["STUDENT_OWNER_CONFIRMATION"],
  "title": "Internship Certificate",
  "metadata": {
    "student_name": "Example Student", "student_roll": "22BTCS088",
    "document_date": "2025-08-14", "amount": None,
    "reference_number": None, "organization": "Example Labs",
    "faculty_name": None, "project_title": None
  },
  "field_evidence": {
    "student_roll": {"value": "22BTCS088", "confidence": 0.98, "page_number": 1, "text": "Roll No: 22BTCS088"}
  },
  "pages": [{"page_number": 1, "text": "...", "ocr_confidence": 0.92, "method": "OCR"}],
  "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "...", "embedding": [0.01, 0.02]}],
  "entities": [{"key": "e1", "type": "STUDENT", "canonical_name": "Example Student", "normalized_name": "example student", "identifier": "22BTCS088", "existing_id": None, "confidence": 0.98, "status": "CONFIRMED", "page_number": 1, "evidence": "Roll No: 22BTCS088"}],
  "relationships": []
}
```
Relationship item: `{source_key, target_key, relation_type, confidence, status, page_number, evidence}`. Keys refer to entities in result. `existing_id` may reference only candidate IDs returned to this invocation; absent/null otherwise. Repeated mentions of same entity may reuse same key if consistent type/identifier, backend persists each mention. For inferred relationship spanning documents, include source-version evidence from current document; only assert facts directly supported by that evidence, otherwise SUGGESTED. Do not fabricate page numbers or excerpts; page numbers 1-based. Missing values null, not empty strings or guessed facts. Amount use decimal string such as `"2500000.00"` (INR unless actual currency indicated) and backend parses Decimal; include currency in metadata. All confidence values bounded [0,1], not calibrated probabilities. Include reasons and method where useful. `status=READY` is not approval to disclose to students. Backend validates contract.

## 5. OCR and ingestion implementation
Implement `read_pages(path, progress)`:
1. Validate actual file format, max pages (default 200), image dimensions and total decoded pixels (e.g. 25 MP/page), encrypted/password PDF handling, corrupt/truncated images. Raise typed error or ValueError with safe error code; backend translates. Use context managers; no shell=True; no unsafe filename interpolation. PDF parsing/rendering happens in worker, not HTTP route. Tesseract per-page timeout e.g. 45 seconds, configurable worker total deadline. Avoid loading all rendered pages into memory. Ignore embedded scripts/attachments; never execute content.
2. Open PDF with fitz; for each page get text sorted in reading order. Evaluate non-whitespace printable characters, alphabetic ratio and replacement characters (initial threshold 50 characters, adjust using dataset). If adequate, return text with `method=DIGITAL`, `ocr_confidence=None` (unknown, not 1.0). If mixed or low-quality, render at 250–300 DPI, cap pixels; OCR if needed. Preserve page boundaries. If embedded layer is poor, choose higher-quality OCR text rather than duplicate concatenation. For images use PIL ImageSequence.Iterator and EXIF orientation for JPEG; RGB conversion. TIFF all frames, not just first.
3. Preprocess grayscale, contrast enhancement (CLAHE), deskew when reliable, adaptive/Otsu threshold where beneficial, denoise modestly. Avoid destroying thin text or stamps. Test original versus preprocessed on hard examples. Tesseract OSD or rotation trial 0/90/180/270 on difficult pages only; avoid four OCR passes per good page. Use `image_to_data` for tokens/confidences (exclude -1), reconstruct lines; mean/median confidence weighted by word count; empty -> 0.0. Try PSM 6/11 on sparse pages, PSM 3 default. Keep raw extracted text for evidence, normalized copy for inference. Record page method, confidence, errors. Partial OCR failure => NEEDS_REVIEW, not confidently READY; total unreadable => failure or UNKNOWN review with explicit reason; agree backend policy.
4. Report progress per page; check worker lease via progress callback. Limit temporary disk and clean intermediates using tempfile.TemporaryDirectory.

Text normalization: Unicode NFKC, whitespace collapse, casefold for matching; preserve original text/evidence, preserve hyphens/slashes in identifiers; remove repeated headers only in model input, not stored OCR. Do not globally replace O with 0; apply OCR correction only within known ID pattern and mark uncertainty. Use first page/title plus representative chunks for classification, scan every page for confidentiality signals.

## 6. Hybrid classification: implementation details
Build a rule dictionary per official category containing strong heading phrases (weight 8–12), secondary terms (2–5), regex signals (e.g. grant IDs, DOI), negative/conflicting signals and reference descriptions. Examples: patent: patent application, inventor, patent office; paper: abstract, DOI, references; grant: sanction order, funding agency, sanctioned amount; internship: internship completion certificate, training period; scholarship: scholarship award, financial assistance; project: project report, supervisor, submitted by; UFM: unfair means, malpractice, disciplinary committee. Distinguish mention from document purpose (a paper citing a patent is not a patent). Heading/first-page signals weighted more than footer/repeated text. Count each phrase once or cap frequency. Use word boundaries. Negative evidence discounts, never rules out confidentiality.

Implement `classify(pages)`:
- Compute rule score per category normalized using category-specific attainable threshold/cap, not max over categories (otherwise one weak match becomes 1.0). Example `R=clip((positive-negative)/strong_evidence_target,0,1)`; use 12–20 initial target then tune.
- Precompute normalized embeddings of 3–5 diverse descriptions per category. Tokenize with model tokenizer and split document into chunks <= model max sequence length (typically 256 tokens for this model; check at runtime; use 180–220 with 30 overlap). Embed heading/first page and selected informative chunks in batches. Semantic score via cosine against descriptions, using top matches or weighted average; calibrate meaningful ranges using labeled samples (initial `M=clip((cosine-0.25)/0.55,0,1)`, not arbitrary probability). Do not pass full long document and silently truncate.
- Combine `score=0.60*R+0.40*M`; sort categories. Initial auto-classify top >=0.80, top-minus-second >=0.15, readable OCR and sufficient positive evidence. Otherwise NEEDS_REVIEW; if top below 0.60 use UNKNOWN and retain suggested category/scores. Thresholds intentionally provisional; evaluate and tune. If model unavailable, explicit error or approved rule-only degraded mode with review; never silently treat score as calibrated.
- Return category, group, scores, matched rule evidence, review reason. Hard UFM patterns trigger confidential independently of class; classification cannot clear sensitivity. Include candidate categories for review UI.

## 7. Metadata extraction
Implement `extract_metadata(pages, category)` returning values, per-field confidence/evidence and missing/ambiguous fields. Run general extraction plus category-specific patterns. Prefer explicit labels/headings, then spaCy NER; use positional proximity and page priority. Extract candidates before choosing; preserve raw evidence (bounded excerpt) and 1-based page. Normalize only validated values.

| Field | Strategy |
|---|---|
| Student roll | Actual dataset regex; e.g. `(?i)\b\d{2}BT[A-Z]{2}\d{3}\b` only illustrative; label proximity, uppercase, remove known separators; conflicting candidates => review, never assign guessed roll |
| Student/faculty name | `Name`, `Submitted by`, `Principal Investigator`, `Supervisor`, `Inventor` labels; spaCy PERSON fallback; distinguish author vs recipient |
| Date | explicit label priority by category (issue/sanction/completion); dateparser with day-first, strict validation; ISO date; month-only stored separately with precision, not fake day; ambiguous date => review |
| Amount | ₹/Rs/INR labels, Indian comma grouping, lakh/crore multipliers; Decimal; prioritize sanctioned amount vs requested/total; retain currency and evidence |
| Reference/grant/patent/DOI | category-specific regex and label; normalize safe case/whitespace; preserve slash/hyphen; never conflate IDs of different namespaces |
| Organization/funder | label rules + spaCy ORG; normalize aliases only supported by data |
| Project title | title blocks and explicit project labels; avoid generic headings |
| Research authors/topics | author line/keywords/NER; preserve list; topic similarity only suggests relationship |

Required field policy per category: student docs require verified student_roll and intended category before any student approval; grants require reference/amount where present; dates may be absent, not fabricated. Missing essential fields => review. Student documents with multiple rolls may be group reports: do not assign arbitrary owner; backend currently single roll, require review and coordinate extension only if necessary. Do not infer student roll from username, filename or document uploader.

## 8. Independent sensitivity detector (mandatory security)
`detect_sensitivity(pages, category_scores, metadata)` runs on all pages, independent of classification. Check UFM/unfair means, examination misconduct, disciplinary committee, confidential, show cause, malpractice, restricted/private notices, relevant patterns learned from actual dataset. Distinguish benign contexts only after human review. Strong signals/UFM => CONFIDENTIAL; weak/conflicting/unreadable => UNKNOWN + review; student personal docs => RESTRICTED; normal faculty/department => INTERNAL unless explicitly public. Return flags with code/page/evidence (coordinate shape with backend). Never mark sensitivity clear solely because internship score is high. Unknown or partial OCR means fail-closed. Backend sets `student_visible=false` until authorized approval, and RBAC always blocks UFM. Your output never sets access permissions. Test adversarial example: internship-looking first page with UFM text on last page. Do not send sensitive content to external inference providers or logs.

## 9. Embeddings and semantic search
`embed_query(text)` uses same local model and preprocessing family as document chunks; normalized float32 vector -> Python list, length 384, finite, nonzero norm. Reject empty text, use bounded query length. `embed_pages` creates page-bounded chunks (180–220 tokens, overlap 30), sequential chunk_index, page_number, source text, vector. Batch e.g. 16–32, tune RAM; avoid repeated model loading. Include title/metadata in classification but keep embedding evidence tied to actual page. Cache category prototype embeddings in memory. PostgreSQL stores vectors and performs cosine search, Harsh does not query DB or implement ranking API. Backend may run query embedding in API threadpool; coordinate model warmup and CPU limits; lexical fallback if model unavailable. Do not store a second vector database. Evaluate semantic queries paraphrasing document terms, compare top results against labels.

## 10. Knowledge graph — actual algorithm
Graph is evidence-driven, not decorative. Nodes: `STUDENT`, `FACULTY`, `PERSON`, `GRANT`, `PROJECT`, `ORGANIZATION`, `PATENT`, `PAPER`, `TOPIC` as supported by data. Documents themselves are represented by version-linked mentions in backend; don't invent document UUIDs. `extract_entities` maps metadata and explicit text mentions to entities with type, identifier (if authoritative), canonical and normalized name, evidence, confidence. Use stable per-result keys e1/e2 etc. Distinguish identifier namespaces (grant number vs patent number vs roll). Keep person roles separate unless trustworthy identity evidence. Normalize titles and names (casefold, punctuation/whitespace, remove honorifics in matching copy only). Never infer personal identities from initials alone.

Call `candidates(mentions)` once/batched. `resolve_entities` compares same type and identifier namespace. Exact canonical ID match with corroborating text => confirmed existing_id; exact name without ID or RapidFuzz token_set_ratio >=90 and corroborating department/project/org => SUGGESTED, no auto-merge. Similar names alone or similarity below threshold => new entity/possible match, never overwrite. Backend enforces exact-ID merge guard. Return explicit `POSSIBLE_SAME_AS` suggested edge only if evidence and candidate representation are available; otherwise omit. Cross-document connection emerges automatically when both documents link to same exact entity. Example grant `DST/2025/104` appears on sanction letter and paper acknowledgment: both mentions link to same GRANT; paper has `ACKNOWLEDGES_GRANT` evidence, sanction has `FUNDS` project evidence. This is stronger than generic similarity.

Implement relation extraction as small explicit pattern rules over metadata and local text spans:

| Relation | Source -> target | Evidence required |
|---|---|---|
| FUNDS | GRANT -> PROJECT | sanction explicitly names project and grant |
| AWARDED_BY | GRANT -> ORGANIZATION | explicit funding agency |
| LEADS | FACULTY -> PROJECT | PI/project lead label |
| AUTHORED | FACULTY/PERSON -> PAPER | author list |
| INVENTED | FACULTY/PERSON -> PATENT | inventor list |
| ACKNOWLEDGES_GRANT | PAPER -> GRANT | acknowledgment with matching reference |
| SUPERVISES | FACULTY -> STUDENT/PROJECT | supervisor and student/project in report |
| WORKED_ON | STUDENT -> PROJECT | submitted by/team label |
| INTERNED_AT | STUDENT -> ORGANIZATION | internship certificate names both |
| RELATED_TO | PROJECT/PAPER -> TOPIC or related entity | thematic similarity only, SUGGESTED |

Rules use proximity, label and role, not every pair of entities in same file. Confidence = minimum of relevant field confidence and relation rule reliability, optionally adjusted for OCR quality. CONFIRMED requires explicit evidence and sufficiently high score (initial >=0.85); lower quality -> SUGGESTED or omit. Relationship item evidence is exact page excerpt, not generated explanation. Do not assert funding/participation based solely on same keyword or vector similarity. Semantic related-document recommendations are separate from factual edges; optional backend computes cosine similarity after ACLs. No Neo4j, graph neural network or LLM necessary. This is a real knowledge graph using entity resolution plus typed relationships.

Graph integration: backend persists nodes/edges and evidence with version IDs, deduplicates and filters permissions. If metadata corrected, `build_links` re-evaluates corrected values using valid evidence; manually confirmed values without page evidence must be explicitly labeled user assertion and handled by backend, not fabricated OCR. Backend removes obsolete edges or rebuilds; graph can never bypass authorization.

## 11. Orchestration pseudocode
```python
def process_document(path, progress, candidates):
    progress('VALIDATING', 5)
    pages = read_pages(path, progress)
    progress('CLASSIFYING', 60)
    classification = classify(pages)
    progress('EXTRACTING', 65)
    metadata, evidence, reasons = extract_metadata(pages, classification['category'])
    sensitivity = detect_sensitivity(pages, classification['category_scores'], metadata)
    mentions = extract_entities(pages, metadata, evidence)
    progress('EMBEDDING', 76)
    embeddings = embed_pages(pages)
    progress('LINKING', 86)
    graph = build_links(mentions, metadata, candidates(mentions))
    result = assemble_result(pages, classification, metadata, evidence,
                             reasons, sensitivity, embeddings, graph)
    validate_result(result)
    progress('LINKING', 95)
    return result
```
`assemble_result` unions review reasons (low score, low margin, partial OCR, missing mandatory field, sensitivity flag, student owner confirmation). `validate_result` checks valid groups/categories, page evidence indices, scores, key references, vector lengths, null handling. Backend persists only after validation; no DB connections in Harsh module. Raise errors with meaningful codes e.g. INVALID_FILE, ENCRYPTED_PDF, OCR_TIMEOUT, MODEL_UNAVAILABLE, NO_READABLE_TEXT. Do not catch lease/cancellation callback errors. Logs contain document/job IDs (worker adds) and timing only, not OCR text/PII.

## 12. Testing and measurable acceptance
Use pytest, local fixtures, no internet. Tests:
- digital PDF avoids unnecessary OCR; scanned PDF all pages; PNG/JPEG/WEBP and multi-page TIFF; rotated/noisy scans; corrupted/encrypted file; empty page; max page/image limit; timeout.
- all 14 official categories represented in labeled evaluation when available; score top category, macro F1, confusion matrix, review rate, automatic classification accuracy and coverage. Report actual numbers; do not promise accuracy without tests. Avoid threshold tuning on held-out set. Prioritize UFM false-negative prevention and student false-owner avoidance above coverage.
- extract labeled dates (day-first, ISO, month only), Indian currency comma/lakh/crore, real roll formats, references; ambiguous/missing fields not invented; evidence exact substring of original page or documented normalized representation. Measure field exact match and missing precision.
- embeddings 384 finite normalized floats; query paraphrases retrieve relevant docs; no model downloads during runtime.
- same grant ID across documents links; same name different person doesn't auto-merge; weak semantic similarity never yields factual funding; relation evidence valid; every edge references valid keys; repeated processing deterministic enough for idempotent persistence.
- UFM on last page, OCR unreadable, mixed doc, student roll conflicting, misleading title; all flagged review/restricted. No `student_visible` grant from AI.
- contract test with worker callback, monotonic progress, candidate lookup mock, callback cancellation propagation. End-to-end run actual dataset with backend owner and confirm no API blocking while CPU worker runs.

Track processing time/page, total job time, peak RAM, category confusion and review reasons. Compare against baseline rules only; retain hybrid if it improves actual evaluation. Tune on sample data, not guesses. Deliver model setup notes, exact taxonomy dictionary, representative synthetic fixtures, real processing module, and measured evaluation summary.

## 13. Parallel execution checklist and handoff
Immediately agree official category codes, metadata key names, sensitivity enums, error codes, progress stages, candidates and result shape. Harsh implements OCR and taxonomy rules first while backend owner builds DB/auth/queue. Then semantic classifier, extraction, sensitivity, embeddings and graph inference; backend owner simultaneously builds APIs, persistence, permissions and search. Integrate once core contract passes, then test full required scenarios including offline run and student privacy. This is a build dependency order, not a phased product release. Do not drop mandatory functions for graph extras. Exact 14 labels and actual dataset patterns have not yet been verified in these planning documents; fill from official material, don't assume examples are complete. No claim of tested accuracy or completed code is made by this specification.
