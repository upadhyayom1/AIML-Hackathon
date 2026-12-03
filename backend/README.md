# CampusVault Backend

Offline-first intelligent departmental document management backend built with **Python 3.11**, **FastAPI**, **PostgreSQL 16 + pgvector + pg_trgm**, **SQLAlchemy 2 + psycopg 3**, **Argon2id**, and **PyJWT**.

## 1. Architecture & Ownership Boundaries

CampusVault runs as two Python processes sharing PostgreSQL and a private filesystem volume (no Redis, Celery, RabbitMQ, or Neo4j):

1. **API Service (`app.main:app`)**: Serves `/api/*` endpoints, JWT authentication, RBAC query filtering, streaming multipart uploads, Range-capable protected file serving, lexical + semantic search, CSV exports, knowledge graph queries, and audit logs.
2. **Background Worker (`app.worker`)**: Polls PostgreSQL `jobs` with `FOR UPDATE SKIP LOCKED`, manages lease tokens and an independent heartbeat thread, invokes Harsh's `intelligence` package outside DB transactions, validates outputs strictly against the shared contract, and atomically persists pages, embeddings, graph entities/relationships, and version promotions.

### Ownership
- **`backend/app/`** (Backend Owner): API, PostgreSQL schema, auth, RBAC, storage, job queue, worker, search, exports, graph storage/traversal, audit logs.
- **`backend/intelligence/`** (Harsh — AI/DL/NLP Owner): OCR, PDF text extraction, preprocessing, classification, metadata extraction, sensitivity detection, 384-d embeddings, entity resolution, and relationship inference (`process_document`, `embed_query`, `build_links`).

> **Note:** `backend/intelligence/__init__.py` is owned by Harsh and is not overwritten by the backend. When Harsh's functions are not yet present, the API remains healthy (`intelligence_ready: false`), worker jobs fail cleanly with `INTELLIGENCE_UNAVAILABLE`, and semantic search explicitly falls back to lexical search (`semantic_fallback: true`).

## 2. Folder Structure

```text
backend/
├── app/
│   ├── __init__.py
│   ├── main.py          # FastAPI app, CORS, error handling, /api/health, router wiring
│   ├── db.py            # Settings, SQLAlchemy engine/models, taxonomy, audit helper, init/seed CLI
│   ├── auth.py          # Argon2id, PyJWT, rate limiter, centralized RBAC, /api/auth/* & /api/users/*
│   ├── documents.py     # Streaming upload, SHA-256 duplicates, Range file serving, review, versions, archive, delete
│   ├── search.py        # Flexible date parsing, FTS + semantic RRF search, formula-safe CSV export, /api/audit*
│   ├── graph.py         # Candidate lookup, concurrent-safe entity/edge persistence, bounded recursive CTE traversal
│   └── worker.py        # Persistent queue worker, leases, heartbeat thread, validation, atomic persistence
├── intelligence/
│   └── __init__.py      # Harsh's intelligence module (untouched by backend)
├── tests/
│   ├── backend/
│   │   └── test_backend.py
│   └── intelligence/
├── models/              # Local AI model weights (read-only mount, git-ignored)
├── storage/             # Private document storage (git-ignored)
├── schema.sql           # Idempotent PostgreSQL 16 + pgvector + pg_trgm schema & append-only audit trigger
├── requirements.txt
├── Dockerfile
├── compose.yaml
├── .env.example
└── README.md
```

## 3. Prerequisites & Environment Variables

- **Docker & Docker Compose** (recommended), or Python 3.11 + PostgreSQL 16 with `pgvector` and `pg_trgm` extensions + `tesseract-ocr`.

Copy `.env.example` to `.env` inside `backend/` and customize secrets before production/demo:

```bash
cd backend
cp .env.example .env
```

Key variables:
- `DATABASE_URL`: PostgreSQL connection URI (`postgresql+psycopg://...`).
- `JWT_SECRET`: Secret key for HS256 JWT signing (set a 32+ char random string).
- `JWT_TTL_MINUTES`: Access token lifetime in minutes (default `60`).
- `STORAGE_DIR`: Private local file storage root (default `./storage`).
- `MODEL_DIR`: Local model snapshot root (default `./models`).
- `CORS_ORIGINS`: Comma-separated allowed frontend origins (default `http://localhost:5173`).
- `MAX_FILE_BYTES`: Per-file upload cap in bytes (default `52428800` = 50 MB).
- `MAX_BATCH`: Max files per multipart upload request (default `20`).
- `MAX_PAGES`: Max pages accepted from intelligence output (default `200`).
- `WORKER_POLL_SECONDS`: Worker idle poll interval (default `1`).
- `TAXONOMY_FILE`: Optional path to JSON `{ "CATEGORY_CODE": "GROUP_NAME" }` extending the confirmed taxonomy once Harsh completes dataset audit.

## 4. Docker Compose Setup (Recommended)

Run from the repository root (brings up `db`, `db-init`, `api`, `worker`, and `frontend`):

```bash
cp .env.example .env
docker compose up -d --build
```

Services started:
- `db` (`pgvector/pgvector:pg16`, private to internal network — not exposed publicly, persistent `campusvault_pgdata` volume).
- `db-init` (runs `python -m app.db init` idempotently).
- `api` (exposed on `http://localhost:8000`, mounts `./backend/storage` and read-only `./backend/models`).
- `worker` (independent worker process running `python -m app.worker`, mounts `./backend/storage` and read-only `./backend/models`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`).
- `frontend` (Vite React build served via nginx on `http://localhost:5173`, proxying `/api/*` to `http://api:8000`).

### Database Initialization & Demo Seeding

Schema initialization is non-destructive and safe to re-run:
```bash
docker compose exec api python -m app.db init
```

Seed local demo accounts for all 5 roles:
```bash
docker compose exec api python -m app.db seed
```

Default seeded demo accounts (passwords configurable via `SEED_*_PASSWORD` env vars):
| Username | Role | Roll Number | Default Password (`SEED_*_PASSWORD`) |
|---|---|---|---|
| `admin` | `ADMIN` | — | `AdminDemo!2025` |
| `staff` | `STAFF` | — | `StaffDemo!2025` |
| `faculty` | `FACULTY` | — | `FacultyDemo!2025` |
| `viewer` | `VIEWER` | — | `ViewerDemo!2025` |
| `student1` | `STUDENT` | `22BTCS088` | `StudentDemo!2025` |
| `student2` | `STUDENT` | `22BTCS099` | `StudentDemo!2025` |

## 5. Local Non-Docker Setup

```bash
cd backend
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export DATABASE_URL="postgresql+psycopg://campusvault:campusvault_dev_pw@localhost:5432/campusvault"
export JWT_SECRET="replace-with-strong-local-secret-at-least-32-chars"
python -m app.db init
python -m app.db seed

# Terminal 1: API
uvicorn app.main:app --host 0.0.0.0 --port 8000

# Terminal 2: Worker
python -m app.worker
```

## 6. Running Tests

Tests run with `pytest` and `HTTPX` against a real PostgreSQL 16 + pgvector database (`TEST_DATABASE_URL`):

```bash
cd backend
TEST_DATABASE_URL="postgresql+psycopg://campusvault:campusvault_dev_pw@localhost:5432/campusvault_test" pytest tests/backend/test_backend.py -v
```

Inside Docker Compose (against an isolated `campusvault_test` database):
```bash
docker compose exec db psql -U campusvault -d postgres -c "CREATE DATABASE campusvault_test;"
docker compose exec -e TEST_DATABASE_URL=postgresql+psycopg://campusvault:campusvault_dev_pw@db:5432/campusvault_test api pytest tests/backend/test_backend.py -v
```

## 7. Intelligence Integration (`backend/intelligence/__init__.py`)

The backend imports from `intelligence`:
- `process_document(path: str, progress: Callable[[str, int], None], candidates: Callable[[list[dict]], list[dict]]) -> dict`
- `embed_query(text: str) -> list[float]` (384 finite floats)
- `build_links(mentions: list[dict], metadata: dict, candidates: list[dict]) -> dict`

Confirmed baseline categories currently registered:
- `STUDENT`: `INTERNSHIP`, `SCHOLARSHIP`, `BT_PROJECT`
- `FACULTY`: `RESEARCH_PAPER`, `PATENT`, `GRANT_SANCTION`
- `DEPARTMENT`: `OFFICIAL_NOTICE`, `UFM`
- Internal fallback: `UNKNOWN`

Once Harsh finalizes the full 14-category taxonomy from the official hackathon dataset, update `BASE_CATEGORY_GROUPS` in `app/db.py` or point `TAXONOMY_FILE` to the agreed JSON mapping.

## 8. Frontend Handoff Summary

- **Base URL**: `http://localhost:8000/api`
- **OpenAPI / Swagger UI**: `http://localhost:8000/docs` (`/openapi.json`)
- **Authentication**: `POST /api/auth/login` with `{"username": "...", "password": "..."}` returns `{access_token, token_type: "bearer", expires_in, user}`. Send `Authorization: Bearer <access_token>` on all protected requests.
- **Upload vs Processing**:
  - `POST /api/documents/upload` (multipart `files`, optional `allow_duplicate=true`) streams bytes, persists the file + queued job, and returns **HTTP `202`** immediately with `{items: [{filename, document_id, version_id, job_id, status: "QUEUED"}]}`.
  - Frontend handles upload HTTP transfer progress; afterwards, poll `GET /api/jobs/{job_id}` every 1–2 seconds.
  - Processing stages (`job.status`): `QUEUED`, `VALIDATING`, `OCR`, `CLASSIFYING`, `EXTRACTING`, `EMBEDDING`, `LINKING`, `COMMITTING` (treat as Processing), `COMPLETED`, `FAILED`.
  - Document review states (`document.status`): `PROCESSING`, `READY`, `NEEDS_REVIEW`, `FAILED`.
- **Revisions**: `GET /api/documents/{id}/versions`, `POST /api/documents/{id}/versions` (202), `DELETE /api/documents/{id}/versions/{vid}` (admin only, historical versions).
- **Metadata & Review**: `PATCH /api/documents/{id}/metadata` and `POST /api/documents/{id}/review` require `expected_updated_at` (optimistic concurrency) and `reason`. Student access requires explicit `student_visible: true` via review.
- **Search**: `GET /api/search` supports `q`, `category`, `group`, `date_from`, `date_to` (accepts `YYYY-MM-DD`, `DD/MM/YYYY`, or `Month YYYY`), `amount_min`, `amount_max`, `roll`, `filename`, `reference_number`, `status`, `semantic=true|false`, `sort`, `limit` (max 100), `offset`. `GET /api/search/export` exports authorized CSV with identical filters.
- **Knowledge Graph**: `GET /api/graph?document_id=...&depth=2&max_nodes=100` returns `{nodes: [{id, type, label}], edges: [{id, source, target, type, confidence, status, evidence: [{document_id, page, text}]}]}`. `GET /api/documents/{id}/related` returns related visible documents.
- **Audit**: `GET /api/audit` and `GET /api/audit/export` (`ADMIN` and `STAFF` only; `403` for other roles).
- **Errors**: Consistent JSON `{detail, code}`; unauthorized/hidden documents return `404` to avoid leaking document existence, while disallowed general actions return `403`.

## 9. Offline Preparation & Known Limitations

- **Offline Operation**: Ensure Harsh's HuggingFace/sentence-transformers snapshot is placed in `./models` and `tesseract-ocr` language packs are installed before disabling internet access. `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` are enabled in Docker Compose.
- **Login Rate Limiter**: Implemented in-memory per API process (`login_rate_limit_max` / `login_rate_limit_window_seconds`); if multiple API replicas are deployed behind a load balancer, rate counts are per-replica.
- **Audit Log Protection**: `audit_logs` is protected by a PostgreSQL `BEFORE UPDATE OR DELETE OR TRUNCATE` trigger (`trg_audit_logs_immutable`) and no cascading FKs; note that a PostgreSQL superuser can always bypass triggers via `DISABLE TRIGGER`.
