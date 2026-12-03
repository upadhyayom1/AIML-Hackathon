# CampusVault — Backend implementation specification
**Owner:** Backend developer (you) | **Delivery:** one complete integrated product | **Database:** PostgreSQL

## 1. Ownership and architecture
Build all infrastructure, authentication, authorization, upload/storage, durable job queue, persistence, search, graph APIs, document revisions, archive/restore, audit, export, deployment and integration tests. Harsh owns all OCR, NLP, ML, semantic similarity, extraction and graph inference. Do not implement a second intelligence engine. No frontend work here. No microservices, Redis, Celery, repository/service/controller layers, generic base classes, or separate graph database. One FastAPI app and one separate Python worker process share PostgreSQL and a protected filesystem. Keep business logic in the relevant module; split files only when genuinely necessary.

```text
backend/
  app/
    __init__.py
    main.py          # FastAPI, auth endpoints, health, startup configuration
    db.py            # SQLAlchemy engine, sessions, ORM models, transaction helpers
    auth.py          # password hashing, JWT, access policy, user admin
    documents.py     # upload, file serving, metadata, versions, archive, deletion
    search.py        # filters, FTS, semantic search, CSV
    graph.py         # persist graph and authorized read endpoints
    worker.py        # queue polling, leases, processing, result commit
  intelligence/
    __init__.py      # Harsh's public interface and implementation
  tests/
    backend/
      test_backend.py
    intelligence/
      test_intelligence.py
  models/            # local model assets, ignored by git
  storage/           # private volume, ignored by git
  schema.sql         # initial schema + indexes; apply before startup
  requirements.txt
  Dockerfile
  compose.yaml
  .env.example
  README.md
```
Use Python 3.11, FastAPI, Uvicorn, SQLAlchemy 2 + psycopg 3, PostgreSQL 16 with pgvector, Pydantic 2, python-multipart, PyJWT, argon2-cffi, pytest/httpx. Harsh adds dependencies to the same requirements file; pin tested versions. Use sync SQLAlchemy and sync routes for blocking operations (FastAPI threadpool); never run OCR on API event loop. Worker uses its own process and DB sessions. Use one worker initially, with lease-based multi-worker compatibility. No need for Alembic scaffolding during the hackathon: maintain one checked-in initial schema; do not destroy existing data to apply changes. Document subsequent SQL migrations if necessary.

## 2. Upload and background processing (critical)
HTTP cannot acknowledge bytes it has not received. Upload transfer progress belongs to the client; once a file is fully received and durably staged, immediately commit a job and return HTTP 202. All expensive validation, PDF page rendering, OCR, classification, extraction, embeddings and graph inference run in the worker, never in the upload request. API remains responsive during processing. Use separate batch items or one multipart request with per-file results. Streaming staging in bounded chunks, not reading whole file into RAM.

1. Authenticate and authorize upload; accept multipart `files` (PDF, PNG, JPG/JPEG, TIFF/TIF, WEBP); default max 50 MB/file, 20 files/batch, 200 pages/file, configurable. Stream each to a private temp path with UUID filename, byte limit and SHA-256; validate allowed extension and basic magic bytes; never trust filename or path. Move atomically to private final path. No public static mount.
2. In a transaction create document, immutable version 1, queued job, UPLOAD audit record. Return only after commit. On failure delete staged file; periodically clean orphan files. Duplicate check using SHA-256, do not disclose unauthorized matching document IDs/names. Authorized duplicates return warning and allow explicit `allow_duplicate=true`; unauthorized duplicates are processed normally to avoid existence leaks. Each accepted file gets its own job. Version uploads use same queue.
3. Worker polls with `FOR UPDATE SKIP LOCKED` and commits claim immediately. Performs expensive processing outside transactions. Stages: `QUEUED`, `VALIDATING`, `OCR`, `CLASSIFYING`, `EXTRACTING`, `EMBEDDING`, `LINKING`, `COMMITTING`, `COMPLETED` or `FAILED`; frontend can treat all nonterminal stages as Processing. Document review state is separate: `PROCESSING`, `READY`, `NEEDS_REVIEW`, `FAILED`.
4. Worker calls Harsh's `process_document(path, progress, candidates)`; callback updates stage and percentage in short transactions. Candidate lookup happens via callback only when needed, not by Harsh writing DB queries. Worker commits pages, classification, metadata, embeddings, graph, OCR audit and job completion together. A worker processing an old revision must never overwrite newer current metadata. Only one pending revision per document; promote successful revision atomically, retain previous active revision until promotion. Failed revision remains recorded and old revision stays active.
5. API returns status via GET /api/jobs/{id}; frontend polls every 1–2 seconds while pending. No WebSocket needed. Failure gives sanitized error and retry endpoint; detailed stack traces only in logs. A low-confidence result is successful processing with NEEDS_REVIEW, not a failed job.

Queue claim example (transaction):
```sql
WITH picked AS (
 SELECT id FROM jobs WHERE status='QUEUED' AND available_at<=now()
 ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
)
UPDATE jobs j SET status='VALIDATING', attempts=attempts+1,
 lease_token=gen_random_uuid(), lease_until=now()+interval '2 minutes',
 updated_at=now() FROM picked WHERE j.id=picked.id RETURNING j.*;
```
Heartbeat every 20 seconds independently of OCR progress (thread with separate session); all progress and final writes fenced by lease_token. Reclaim expired leases into QUEUED or FAILED if attempts >=3; exponential retry delay for transient errors; unsupported/corrupt input fails permanently. Worker timeout/resource limits, graceful shutdown; no open transaction during OCR. Final commit verifies job token, document not deleted/archived, revision still pending. Unique job per version; idempotent upserts/replacement for derived rows. Retry explicitly resets failed job within policy. Do not claim a job was scheduled unless commit succeeds.

## 3. PostgreSQL schema (implement in schema.sql and matching ORM)
Use UUID PKs (`gen_random_uuid()`), timestamptz UTC, foreign keys and CHECK constraints; amounts numeric, not float. Use text + CHECK for enums to keep initial SQL simple. Enable `CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;`. Use pgvector-enabled image; 384 dimensions fixed to agreed model. Tables and minimum columns:

| Table | Required columns / constraints |
|---|---|
| users | id, username unique, password_hash, display_name, role (ADMIN/FACULTY/STAFF/VIEWER/STUDENT), roll_number unique nullable (required for STUDENT), active, created_at |
| documents | id, owner_id FK users, active_version_id nullable FK versions, pending_version_id nullable FK versions, category, group_name, title, sensitivity, status, student_roll nullable, document_date date nullable, amount numeric nullable, reference_number nullable, metadata jsonb default {}, archived_at, created_at, updated_at |
| document_versions | id, document_id FK, version_number int, original_filename, storage_path, mime_type, size_bytes, sha256, uploaded_by, created_at, result jsonb (immutable extraction snapshot after completion), unique(document_id,version_number) |
| document_pages | version_id FK, page_number int, text, ocr_confidence nullable, search_vector generated from to_tsvector('simple',coalesce(text,'')), PK(version_id,page_number) |
| document_embeddings | version_id FK, chunk_index, page_number, text, embedding vector(384), PK(version_id,chunk_index) |
| jobs | id, version_id unique FK, status, progress int check 0..100, attempts, available_at, lease_token, lease_until, error_code, error_message, created_at, updated_at |
| entities | id, type, canonical_name, normalized_name, identifier nullable, created_at; partial unique(type,identifier) where identifier not null |
| document_entities | id, version_id FK, entity_id FK, page_number, evidence, confidence, status; unique as appropriate for repeated mentions |
| relationships | id, source_entity_id FK, target_entity_id FK, relation_type, unique(source_entity_id,target_entity_id,relation_type) |
| relationship_evidence | id, relationship_id FK, version_id FK, page_number, evidence, confidence, status (CONFIRMED/SUGGESTED) |
| audit_logs | id, actor_id nullable (system), actor_label snapshot, action, document_id nullable UUID **without cascading FK**, version_id nullable UUID, details jsonb, created_at |

Indexes: GIN pages.search_vector; GIN documents.metadata; btree documents(category,document_date), student_roll, archived_at; versions.sha256; jobs(status,available_at), jobs.lease_until; entity normalized_name trigram; relationship source/target; evidence version_id; audit created_at/document_id. Use exact vector cosine search initially, no HNSW required for small dataset. Add generated/search index for title, original filename and metadata strings if useful; metadata/date/amount fields typed for filters. Document active/pending version FK must belong to same document (enforce composite FK or transactional check). Cascade derived rows on version deletion; prune orphan graph rows. Audit entries survive all deletions.

## 4. RBAC and authentication
Use Argon2id password hashes, signed JWT with sub, exp, iat; secret via environment, expiry e.g. 1 hour; fetch active user and current role on every request. No self-selected roles or public admin signup. Seed demo accounts through explicit local command/env (never hardcode production secrets). Student account provisioned by admin with canonical roll number; never accept client-provided roll as authority. Normalize uppercase/whitespace consistently with Harsh. Login failure generic; rate-limit login (simple in-memory per process acceptable for demo, document limitation). Restrict CORS to teammate frontend origin. Never return hashes, local paths, raw unrestricted OCR or stack traces.

Proposed conservative permission matrix (adjust only if actual problem statement specifies different staff/faculty scope):

| Action | ADMIN | STAFF | FACULTY | VIEWER | STUDENT |
|---|---|---|---|---|---|
| Read regular faculty/department/student docs | all | all | faculty + department + authorized student docs* | approved nonrestricted faculty/department only | own approved student categories only |
| Read UFM/confidential | yes | no by default | no | no | never |
| Upload | yes | yes | faculty documents only (review gated) | no | no |
| Review/edit/version/archive/restore | yes | regular docs | own permitted faculty docs only | no | no |
| Permanent delete | yes | no | no | no | no |
| Audit view/export | yes | yes, authorized scope | no | no | never |
| User admin | yes | no | no | no | no |

*For faculty, default deny student records unless explicit authorization is implemented; for demo simply deny. Staff cannot access UFM unless explicitly authorized by challenge requirements. All student visibility requires category in INTERNSHIP/SCHOLARSHIP/BT_PROJECT (map exact category keys once taxonomy confirmed), group STUDENT, matching verified roll, READY, active version, nonarchived, explicitly approved student visibility, sensitivity not confidential, no sensitivity flag. Add `student_visible boolean default false` to documents; set only after authorized human confirms owner/category/sensitivity. This fail-closed policy prevents OCR misclassification from exposing confidential files. All unclassified or sensitive-uncertain docs restricted to admin review; staff/faculty can see their own job status but not raw uncertain content unless authorized. UFM always confidential regardless of classification. Manual override cannot silently clear sensitivity: admin review required, audit reason mandatory. Unknown student owner remains hidden.

Implement `visible_documents(user, include_archived=False)` as reusable SQL predicate and action checks in auth.py. Apply before fetching data, counting, ranking, snippets, exports, graph traversal, versions, downloads, duplicates, jobs and audit. Return 404 for inaccessible document IDs; 403 for disallowed general actions. Never filter unauthorized results only in frontend or after top-k. If using PostgreSQL RLS, set per-transaction user context and non-owner runtime role; API policy is mandatory even without RLS. Do not claim RLS is present unless implemented/tested. Use separate migration owner/runtime DB role; runtime audit table INSERT/SELECT only (no UPDATE/DELETE/TRUNCATE), trigger rejects mutation as additional defense. DB owner can still tamper: call it append-only under app privileges, not absolutely immutable.

## 5. API contract for frontend
All paths prefix `/api`; JSON UUID strings, UTC ISO timestamps; pagination `limit` max 100, offset; consistent errors `{detail,code}`. Share OpenAPI `/docs` with teammate. Define request/response models near route functions; no separate schemas directory.

| Method/path | Purpose |
|---|---|
| POST /auth/login | JSON username/password -> access_token, token_type, user |
| GET /auth/me | current safe user + role |
| GET/POST /users; PATCH /users/{id} | admin account provisioning/role/active changes |
| POST /documents/upload | multipart files, allow_duplicate; 202 per-item accepted job or rejection |
| GET /jobs/{id} | stage/progress/review status, authorized |
| POST /jobs/{id}/retry | authorized failed job retry |
| GET /documents | visible list/filter/pagination |
| GET /documents/{id} | metadata/current version/processing state |
| GET /documents/{id}/file | authorized inline original (or version query); Range support if needed |
| GET /documents/{id}/pages/{n} | authorized OCR text and evidence; never leak hidden pages |
| PATCH /documents/{id}/metadata | validated fields, optimistic version/update timestamp, reason; audit old/new |
| POST /documents/{id}/review | approve/correct category, roll, sensitivity, student visibility; reason |
| GET/POST /documents/{id}/versions | list / upload new immutable file version, 202 |
| DELETE /documents/{id}/versions/{vid} | admin only; reject active/pending deletion unless safely replaced |
| POST /documents/{id}/archive; POST /documents/{id}/restore | soft archive/restore |
| DELETE /documents/{id} | admin permanent deletion, explicit confirmation/reason |
| GET /search | q, category/group, date_from/date_to, amount_min/max, roll, filename, semantic flag |
| GET /search/export | same filters, authorized CSV |
| GET /graph?document_id=...&depth=2 | authorized nodes/edges, bounded depth/max nodes |
| GET /documents/{id}/related | related visible documents and evidence |
| GET /audit; GET /audit/export | authorized audit filters and CSV |
| GET /health | DB and worker readiness; no secrets |

Upload response example:
```json
{"items":[{"filename":"DOC-01.pdf","document_id":"uuid","version_id":"uuid","job_id":"uuid","status":"QUEUED"}]}
```
Job response `{id,document_id,version_id,status,progress,document_status,error_code,error_message}`. Do not promise exact progress; stages weighted by worker. Document response includes `id,title,category,group,sensitivity,status,metadata,document_date,student_roll,active_version,archived_at,student_visible`. Graph response `{nodes:[{id,type,label}],edges:[{id,source,target,type,confidence,status,evidence:[{document_id,page,text}]}]}`. Only include edges backed by at least one visible active version; compute labels from authorized mentions, not confidential canonical data; omit entities without visible evidence. Do not reveal hidden degree/counts, cross-scope identity merges or evidence.

## 6. Search and document lifecycle
Use parameterized PostgreSQL `websearch_to_tsquery('simple', :q)`, `ts_rank_cd`, `ts_headline` for OCR, filename/title/metadata matching via ILIKE or trigram. Search only active authorized versions; return document-level results with best page snippets and page number. Escape all snippet HTML on frontend; safer return text with highlight offsets or markers. Parse exact dates (2025-08-14, 14/08/2025) as date; August 2025 as inclusive month range; explicitly use day-first for ambiguous numeric dates. Support q plus independent filters; don't remove unrelated text when parsing dates. Store document date separately from upload date. Semantic search calls Harsh `embed_query(q)` (cached local model, CPU, timeout; optional fallback lexical when unavailable), SQL cosine distance `<=>` on visible embeddings, aggregate best chunks per doc, combine lexical/semantic via rank fusion. Never return private matches or global counts. CSV filters identical to UI, UTF-8, neutralize spreadsheet formula prefixes (=,+,-,@, tab, CR), paginate/stream and authorize.

Metadata corrections update current metadata (not original extraction snapshot), record field-level old/new, reviewer, reason, timestamp. Any correction to identity/category invalidates affected graph evidence; rebuild/reconcile from corrected metadata using Harsh's graph function or remove stale links until rebuilt. Clear student visibility when owner/category/sensitivity changes or new revision promotes; reapprove. Immutable original file versions remain separately downloadable by authorized roles; student may only see active approved version, never historic versions by default. Archive removes all normal search/graph visibility; restore does not bypass review. Permanent deletion: lock record, cancel/fence jobs, remove derived rows/versions/document in transaction, insert DOCUMENT_DELETED audit with safe identifiers, then unlink private files; record failed unlink for cleanup/retry, never expose file after DB deletion. Admin-only historical version deletion similarly audits VERSION_DELETED. Do not cascade audit deletion. Audit list redact or deny sensitive entries to staff, including deleted documents whose permission cannot be established; preserve sensitivity snapshot in audit details.

Audit events minimum: DOCUMENT_UPLOADED, OCR_STARTED, OCR_COMPLETED/FAILED, DOCUMENT_CLASSIFIED, METADATA_UPDATED (old/new fields), REVIEWED, VERSION_CREATED/PROMOTED/DELETED, DOCUMENT_ARCHIVED/RESTORED/DELETED, USER_CREATED/ROLE_CHANGED. Use same transaction for mutation and audit. No blockchain or hash chain required; append-only DB privileges + trigger suffice for demo.

## 7. Shared intelligence contract (do not change unilaterally)
`intelligence` (`intelligence/__init__.py`) provides `process_document(path: str, progress: Callable[[str,int],None], candidates: Callable[[list[dict]],list[dict]]) -> dict`, `embed_query(text: str) -> list[float]`, `build_links(mentions: list[dict], metadata: dict, candidates: list[dict]) -> dict` (pure inference; no writes). Harsh document contains exact return shape. Worker owns mapping temporary entity keys to persisted IDs, DB lookup/candidate retrieval, graph writes, ACLs, version promotion, errors and transaction fencing. Candidate callback receives mention list; backend finds candidates by exact type/identifier or bounded trigram names, returns `[{id,type,canonical_name,normalized_name,identifier,context}]` (max 10 per mention, deduplicated, no unauthorized document content sent externally; all processing local). Harsh may propose existing IDs only from candidate list; backend validates type and exact identifier before automatic merge, otherwise keeps suggested match separate. All uncertain graph edges labeled SUGGESTED, not fact. Persist evidence referencing version/page. `process_document` output validated server-side (page bounds, finite numeric values, vector dimensions, known taxonomy, sensitivity/status). Missing model or OCR executable -> clear worker failure or documented lexical fallback; no silent fake results.

## 8. Build order — complete product, not release phases
Start by agreeing category codes, permission matrix, API payloads and intelligence interface with Harsh. Implement schema + compose + auth first, then upload/queue/status with a temporary deterministic test stub only in tests. In parallel Harsh implements real intelligence. Implement document reads, edit/review/version/archive/delete, audit, search/CSV, graph candidate lookup and graph persistence/read. Integrate real worker, run end-to-end dataset checks, then frontend handoff. No fake production classifiers. Docker compose services db/api/worker use same private storage volume; model files mounted read-only, database private, API port exposed only; run one initialization step to apply schema. Model assets and OCR language packs must be preloaded before offline demo. Environment keys: DATABASE_URL, JWT_SECRET, JWT_TTL_MINUTES, STORAGE_DIR, MODEL_DIR, CORS_ORIGINS, MAX_FILE_BYTES, MAX_PAGES, MAX_BATCH, WORKER_POLL_SECONDS. Use health checks and restart policy. No secrets in git.

## 9. Acceptance tests (must pass before demo)
- Upload PDF, scan and image; immediate 202 after transfer; worker processes independently; API health/login/search remain responsive during deliberately slow OCR; batch partial failure isolated.
- Kill worker mid-OCR; lease expiry retries; stale worker cannot commit; no duplicate graph/page rows; failed jobs retry safely.
- Password hashing, expired JWT, disabled account, role change, unauthenticated 401; nonadmin cannot create admins/delete; students cannot self-assign roll or role.
- Student A sees only approved own allowed docs; Student B cannot access A; direct URL/file/pages/versions/jobs/search/CSV/graph attempts blocked; UFM/unknown/archived/processing docs hidden even when text matches; no hidden counts/snippets/graph edges.
- OCR text and metadata/date formats search; filters combine correctly; CSV escapes formulas; duplicate warning doesn't leak hidden IDs.
- v2 retains v1 bytes, correct promotion, failure keeps v1; metadata old/new audit; archive/restore; admin delete leaves audit and no retrievable bytes.
- Graph exact identifier linking, suggested links not factual, evidence provenance, deleted/archived/old revision evidence excluded, student graph cannot leak confidential node labels.
- Offline full demo with network disabled after dependencies/models installed; no external requests.

## 10. Definition of done and unresolved inputs
Working complete backend, real intelligence integrated, documented OpenAPI, runnable compose, seeded demo users, tests and source. The exact 14 category names and role details must be copied from the official problem statement/dataset; current known categories are examples and conservative policy defaults. Individual dataset documents have not been inspected in this planning session. Document v1/v2 means **file revision history required by the challenge**, not phased product delivery. Keep that feature even though the entire product ships at once.
