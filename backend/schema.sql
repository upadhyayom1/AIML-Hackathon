-- CampusVault PostgreSQL 16 + pgvector schema
-- Idempotent initialization: safe to run on an existing database without destroying data.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 1. Users
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('ADMIN', 'FACULTY', 'STAFF', 'VIEWER', 'STUDENT')),
    roll_number TEXT UNIQUE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    identity_verified BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_users_student_roll CHECK (
        role <> 'STUDENT' OR (roll_number IS NOT NULL AND length(btrim(roll_number)) > 0)
    )
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS identity_verified BOOLEAN NOT NULL DEFAULT TRUE;

ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE users ADD CONSTRAINT users_role_check
    CHECK (role IN ('ADMIN', 'FACULTY', 'STAFF', 'VIEWER', 'STUDENT'));

-- 2. Documents (active_version_id / pending_version_id FKs added after document_versions)
CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID NOT NULL REFERENCES users(id),
    active_version_id UUID,
    pending_version_id UUID,
    category TEXT NOT NULL DEFAULT 'UNKNOWN',
    group_name TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (
        group_name IN ('FACULTY', 'DEPARTMENT', 'STUDENT', 'UNKNOWN')
    ),
    title TEXT NOT NULL,
    sensitivity TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (
        sensitivity IN ('PUBLIC', 'INTERNAL', 'RESTRICTED', 'CONFIDENTIAL', 'UNKNOWN')
    ),
    sensitivity_flags JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL DEFAULT 'PROCESSING' CHECK (
        status IN ('PROCESSING', 'READY', 'NEEDS_REVIEW', 'FAILED')
    ),
    review_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    classification_score DOUBLE PRECISION,
    category_scores JSONB NOT NULL DEFAULT '{}'::jsonb,
    classification_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    field_evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    student_roll TEXT,
    document_date DATE,
    amount NUMERIC,
    reference_number TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    student_visible BOOLEAN NOT NULL DEFAULT FALSE,
    uploaded_by UUID REFERENCES users(id),
    uploader_role TEXT,
    owner_student_id UUID REFERENCES users(id),
    recipient_student_id UUID REFERENCES users(id),
    intended_recipient_type TEXT NOT NULL DEFAULT 'DEPARTMENT',
    submission_type TEXT NOT NULL DEFAULT 'DEPARTMENT_RECORD',
    routing_status TEXT NOT NULL DEFAULT 'DEPARTMENT_LIBRARY',
    review_status TEXT NOT NULL DEFAULT 'PENDING',
    review_remarks TEXT,
    internal_remarks TEXT,
    assigned_reviewer_id UUID REFERENCES users(id),
    approved_by UUID REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ,
    detected_student_rolls JSONB NOT NULL DEFAULT '[]'::jsonb,
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_documents_ufm_confidential CHECK (
        category <> 'UFM' OR (sensitivity = 'CONFIDENTIAL' AND student_visible = FALSE)
    ),
    CONSTRAINT chk_documents_student_visible_safe CHECK (
        student_visible = FALSE OR (
            group_name IN ('STUDENT', 'DEPARTMENT')
            AND category IN ('INTERNSHIP', 'SCHOLARSHIP', 'BT_PROJECT', 'MBA_RECORD', 'OFFICIAL_NOTICE')
            AND sensitivity IN ('PUBLIC', 'INTERNAL', 'RESTRICTED')
            AND status = 'READY'
            AND student_roll IS NOT NULL
            AND active_version_id IS NOT NULL
            AND jsonb_array_length(sensitivity_flags) = 0
        )
    )
);

-- Idempotent routing/ownership columns for existing databases
ALTER TABLE documents ADD COLUMN IF NOT EXISTS uploaded_by UUID REFERENCES users(id);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS uploader_role TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS owner_student_id UUID REFERENCES users(id);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS recipient_student_id UUID REFERENCES users(id);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS intended_recipient_type TEXT NOT NULL DEFAULT 'DEPARTMENT';
ALTER TABLE documents ADD COLUMN IF NOT EXISTS submission_type TEXT NOT NULL DEFAULT 'DEPARTMENT_RECORD';
ALTER TABLE documents ADD COLUMN IF NOT EXISTS routing_status TEXT NOT NULL DEFAULT 'DEPARTMENT_LIBRARY';
ALTER TABLE documents ADD COLUMN IF NOT EXISTS review_status TEXT NOT NULL DEFAULT 'PENDING';
ALTER TABLE documents ADD COLUMN IF NOT EXISTS review_remarks TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS internal_remarks TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS assigned_reviewer_id UUID REFERENCES users(id);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS approved_by UUID REFERENCES users(id);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS detected_student_rolls JSONB NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE documents DROP CONSTRAINT IF EXISTS chk_documents_student_visible_safe;
ALTER TABLE documents ADD CONSTRAINT chk_documents_student_visible_safe CHECK (
    student_visible = FALSE OR (
        group_name IN ('STUDENT', 'DEPARTMENT')
        AND category IN ('INTERNSHIP', 'SCHOLARSHIP', 'BT_PROJECT', 'MBA_RECORD', 'OFFICIAL_NOTICE')
        AND sensitivity IN ('PUBLIC', 'INTERNAL', 'RESTRICTED')
        AND status = 'READY'
        AND student_roll IS NOT NULL
        AND active_version_id IS NOT NULL
        AND jsonb_array_length(sensitivity_flags) = 0
    )
);

-- 3. Immutable Document Versions
CREATE TABLE IF NOT EXISTS document_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    original_filename TEXT NOT NULL,
    storage_path TEXT NOT NULL UNIQUE,
    mime_type TEXT NOT NULL,
    size_bytes BIGINT NOT NULL CHECK (size_bytes >= 0),
    sha256 CHAR(64) NOT NULL,
    uploaded_by UUID NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    result JSONB,
    CONSTRAINT uq_document_versions_doc_num UNIQUE (document_id, version_number),
    CONSTRAINT uq_document_versions_doc_id UNIQUE (document_id, id)
);

-- Enforce that active_version_id and pending_version_id belong to the same document
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_documents_active_version'
    ) THEN
        ALTER TABLE documents
            ADD CONSTRAINT fk_documents_active_version
            FOREIGN KEY (id, active_version_id)
            REFERENCES document_versions(document_id, id)
            DEFERRABLE INITIALLY DEFERRED;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_documents_pending_version'
    ) THEN
        ALTER TABLE documents
            ADD CONSTRAINT fk_documents_pending_version
            FOREIGN KEY (id, pending_version_id)
            REFERENCES document_versions(document_id, id)
            DEFERRABLE INITIALLY DEFERRED;
    END IF;
END $$;

-- 4. OCR Pages per Version
CREATE TABLE IF NOT EXISTS document_pages (
    version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    text TEXT NOT NULL DEFAULT '',
    ocr_confidence DOUBLE PRECISION CHECK (
        ocr_confidence IS NULL OR (ocr_confidence >= 0.0 AND ocr_confidence <= 1.0)
    ),
    method TEXT NOT NULL DEFAULT 'UNKNOWN',
    search_vector TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', coalesce(text, ''))) STORED,
    PRIMARY KEY (version_id, page_number)
);

-- 5. Vector Embeddings per Version Chunk (384-d fixed)
CREATE TABLE IF NOT EXISTS document_embeddings (
    version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    text TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,
    PRIMARY KEY (version_id, chunk_index)
);

-- 6. Persistent PostgreSQL Job Queue
CREATE TABLE IF NOT EXISTS jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL UNIQUE REFERENCES document_versions(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'QUEUED' CHECK (
        status IN (
            'QUEUED', 'VALIDATING', 'OCR', 'CLASSIFYING',
            'EXTRACTING', 'EMBEDDING', 'LINKING', 'COMMITTING',
            'COMPLETED', 'FAILED'
        )
    ),
    progress INTEGER NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 100),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_token UUID,
    lease_until TIMESTAMPTZ,
    error_code TEXT,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 7. Knowledge Graph Entities
CREATE TABLE IF NOT EXISTS entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    type TEXT NOT NULL CHECK (
        type IN (
            'STUDENT', 'FACULTY', 'PERSON', 'GRANT', 'PROJECT',
            'ORGANIZATION', 'PATENT', 'PAPER', 'TOPIC'
        )
    ),
    canonical_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    identifier TEXT,
    context JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_entities_type_identifier
    ON entities (type, identifier)
    WHERE identifier IS NOT NULL;

-- 8. Version-Linked Entity Mentions
CREATE TABLE IF NOT EXISTS document_entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    mention_name TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '',
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    status TEXT NOT NULL DEFAULT 'CONFIRMED' CHECK (status IN ('CONFIRMED', 'SUGGESTED')),
    CONSTRAINT uq_document_entities_mention UNIQUE (version_id, entity_id, page_number, evidence)
);

-- 9. Knowledge Graph Relationships
CREATE TABLE IF NOT EXISTS relationships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    target_entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (
        relation_type IN (
            'FUNDS', 'AWARDED_BY', 'LEADS', 'AUTHORED', 'INVENTED',
            'ACKNOWLEDGES_GRANT', 'SUPERVISES', 'WORKED_ON', 'INTERNED_AT',
            'RELATED_TO', 'POSSIBLE_SAME_AS'
        )
    ),
    CONSTRAINT uq_relationships_edge UNIQUE (source_entity_id, target_entity_id, relation_type)
);

-- 10. Relationship Provenance / Evidence
CREATE TABLE IF NOT EXISTS relationship_evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    relationship_id UUID NOT NULL REFERENCES relationships(id) ON DELETE CASCADE,
    version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    evidence TEXT NOT NULL DEFAULT '',
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    status TEXT NOT NULL DEFAULT 'CONFIRMED' CHECK (status IN ('CONFIRMED', 'SUGGESTED')),
    is_user_assertion BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uq_relationship_evidence_item UNIQUE (relationship_id, version_id, page_number, evidence)
);

-- 11. Append-Only Audit Logs (no cascading FKs so entries survive all deletions)
CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id UUID,
    actor_label TEXT NOT NULL,
    action TEXT NOT NULL CHECK (
        action IN (
            'DOCUMENT_UPLOADED', 'OCR_STARTED', 'OCR_COMPLETED', 'OCR_FAILED',
            'DOCUMENT_CLASSIFIED', 'METADATA_UPDATED', 'REVIEWED',
            'VERSION_CREATED', 'VERSION_PROMOTED', 'VERSION_DELETED',
            'DOCUMENT_ARCHIVED', 'DOCUMENT_RESTORED', 'DOCUMENT_DELETED',
            'USER_CREATED', 'ROLE_CHANGED',
            'STUDENT_SUBMISSION_CREATED', 'CORRECTION_UPLOADED',
            'OWNERSHIP_ASSIGNED', 'RECIPIENT_CHANGED',
            'SUBMISSION_APPROVED', 'SUBMISSION_REJECTED', 'CORRECTION_REQUESTED',
            'DOCUMENT_PUBLISHED', 'DOCUMENT_WITHDRAWN', 'DOCUMENT_DOWNLOADED',
            'ROUTING_UPDATED', 'REVIEWER_ASSIGNED'
        )
    ),
    document_id UUID,
    version_id UUID,
    sensitivity_snapshot TEXT,
    owner_id_snapshot UUID,
    group_snapshot TEXT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check CHECK (
    action IN (
        'DOCUMENT_UPLOADED', 'OCR_STARTED', 'OCR_COMPLETED', 'OCR_FAILED',
        'DOCUMENT_CLASSIFIED', 'METADATA_UPDATED', 'REVIEWED',
        'VERSION_CREATED', 'VERSION_PROMOTED', 'VERSION_DELETED',
        'DOCUMENT_ARCHIVED', 'DOCUMENT_RESTORED', 'DOCUMENT_DELETED',
        'USER_CREATED', 'ROLE_CHANGED',
        'STUDENT_SUBMISSION_CREATED', 'CORRECTION_UPLOADED',
        'OWNERSHIP_ASSIGNED', 'RECIPIENT_CHANGED',
        'SUBMISSION_APPROVED', 'SUBMISSION_REJECTED', 'CORRECTION_REQUESTED',
        'DOCUMENT_PUBLISHED', 'DOCUMENT_WITHDRAWN', 'DOCUMENT_DOWNLOADED',
        'ROUTING_UPDATED', 'REVIEWER_ASSIGNED'
    )
);

-- 12. In-App Notifications
CREATE TABLE IF NOT EXISTS notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    document_id UUID REFERENCES documents(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
    ON notifications (user_id, is_read, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_documents_routing_status
    ON documents (routing_status, review_status);

CREATE INDEX IF NOT EXISTS idx_documents_owner_student
    ON documents (owner_student_id) WHERE owner_student_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_documents_recipient_student
    ON documents (recipient_student_id) WHERE recipient_student_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_documents_submission_type
    ON documents (submission_type);

-- Deferred Physical File Deletion Retry Queue
CREATE TABLE IF NOT EXISTS pending_file_deletions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    storage_path TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_document_pages_search_vector
    ON document_pages USING GIN (search_vector);

CREATE INDEX IF NOT EXISTS idx_documents_metadata
    ON documents USING GIN (metadata);

CREATE INDEX IF NOT EXISTS idx_documents_title_trgm
    ON documents USING GIN (title gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_documents_cat_date
    ON documents (category, document_date);

CREATE INDEX IF NOT EXISTS idx_documents_student_roll
    ON documents (student_roll) WHERE student_roll IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_documents_archived_at
    ON documents (archived_at);

CREATE INDEX IF NOT EXISTS idx_documents_group_status
    ON documents (group_name, status);

CREATE INDEX IF NOT EXISTS idx_document_versions_sha256
    ON document_versions (sha256);

CREATE INDEX IF NOT EXISTS idx_document_versions_filename_trgm
    ON document_versions USING GIN (original_filename gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_jobs_status_available
    ON jobs (status, available_at);

CREATE INDEX IF NOT EXISTS idx_jobs_lease_until
    ON jobs (lease_until) WHERE lease_until IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_entities_normalized_name_trgm
    ON entities USING GIN (normalized_name gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_entities_type_norm_name
    ON entities (type, normalized_name);

CREATE INDEX IF NOT EXISTS idx_document_entities_version
    ON document_entities (version_id);

CREATE INDEX IF NOT EXISTS idx_document_entities_entity
    ON document_entities (entity_id);

CREATE INDEX IF NOT EXISTS idx_relationships_source
    ON relationships (source_entity_id);

CREATE INDEX IF NOT EXISTS idx_relationships_target
    ON relationships (target_entity_id);

CREATE INDEX IF NOT EXISTS idx_relationship_evidence_version
    ON relationship_evidence (version_id);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at
    ON audit_logs (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_logs_document_id
    ON audit_logs (document_id) WHERE document_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_audit_logs_action
    ON audit_logs (action);

-- Append-only trigger protection for audit_logs
CREATE OR REPLACE FUNCTION prevent_audit_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs;
CREATE TRIGGER trg_audit_logs_immutable
BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_logs
FOR EACH STATEMENT
EXECUTE FUNCTION prevent_audit_mutation();
