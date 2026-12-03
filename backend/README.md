# CampusVault Backend

Single Python project containing the backend application and AI/DL/NLP intelligence modules. Both modules run in the same project and communicate through direct Python function imports (no separate microservices or independent applications).

## Structure & Ownership Boundaries

```text
backend/
├── app/                  # Backend implementation (FastAPI, PostgreSQL, auth, jobs, APIs)
│   └── __init__.py
├── intelligence/         # Harsh's AI/DL/NLP implementation (OCR, NLP, embeddings, KG inference)
│   └── __init__.py
├── tests/
│   ├── backend/          # Backend tests
│   └── intelligence/     # Intelligence tests
├── models/               # Local AI model assets (git-ignored)
├── storage/              # Private document storage (git-ignored)
├── Backend_Implementation.md
├── Harsh_AI_Intelligence_Implementation.md
├── .gitignore
└── README.md
```

### `app/` (Backend Owner)
- FastAPI application and HTTP endpoints
- PostgreSQL schema, sessions, and persistence
- Authentication, RBAC, and student login
- File uploads and private document storage management
- Background job queue and worker orchestration
- Document management (metadata, versions, archive, deletion)
- Search APIs (lexical, semantic, CSV export)
- Knowledge graph storage and authorized read APIs
- Audit logs

### `intelligence/` (Harsh — AI/DL/NLP Owner)
- OCR and image/PDF preprocessing
- DL/NLP document classification
- Metadata extraction and sensitivity detection
- Vector embeddings (`embed_query`, chunk embeddings)
- Entity resolution and knowledge graph relationship inference (`build_links`, `process_document`)

## Integration

`app/` imports intelligence functions directly from `intelligence` (e.g., `from intelligence import process_document, embed_query, build_links`). See:
- [Backend_Implementation.md](Backend_Implementation.md)
- [Harsh_AI_Intelligence_Implementation.md](Harsh_AI_Intelligence_Implementation.md)
