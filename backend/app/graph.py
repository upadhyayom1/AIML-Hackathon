from __future__ import annotations

import difflib
import re
import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_visible_document_or_404, visible_documents
from app.db import (
    ENTITY_TYPES,
    RELATION_TYPES,
    Document,
    DocumentEmbedding,
    DocumentEntity,
    DocumentVersion,
    Entity,
    Relationship,
    RelationshipEvidence,
    User,
    get_db,
    get_intelligence_callable,
    normalize_identifier,
    normalize_name,
    parse_uuid,
)

graph_router = APIRouter(tags=["graph"])


class GraphNodeOut(BaseModel):
    id: str
    type: str
    label: str
    identifier: str | None = None
    document_ids: list[str] = []


class GraphEvidenceOut(BaseModel):
    document_id: str
    page: int
    text: str


class GraphEdgeOut(BaseModel):
    id: str
    source: str
    target: str
    type: str
    confidence: float
    status: str
    evidence: list[GraphEvidenceOut]


class GraphResponse(BaseModel):
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]


class RelatedEntityInfo(BaseModel):
    id: str
    type: str
    label: str
    page_number: int
    evidence: str


class RelatedDocumentOut(BaseModel):
    document_id: str
    title: str
    category: str
    group: str
    document_date: str | None
    shared_entities: list[RelatedEntityInfo]


class GraphSearchResultOut(BaseModel):
    node_id: str
    type: str
    label: str
    identifier: str | None = None
    category: str | None = None
    distinction: str | None = None
    match_type: str
    score: float
    document_ids: list[str] = []
    document_title: str | None = None
    filename: str | None = None


class GraphSearchPathOut(BaseModel):
    id: str
    label: str
    node_ids: list[str]
    edge_ids: list[str]
    relation_types: list[str]
    target_node_id: str
    confirmed: bool


class GraphSearchResponse(BaseModel):
    query: str
    results: list[GraphSearchResultOut]
    paths: list[GraphSearchPathOut]
    semantic_used: bool = False


def find_candidates(
    db: Session,
    mentions: list[dict[str, Any]],
    max_per_mention: int = 10,
) -> list[dict[str, Any]]:
    """Retrieve bounded entity candidates from PostgreSQL for Harsh's entity resolution."""
    seen_ids: set[uuid.UUID] = set()
    results: list[dict[str, Any]] = []

    for mention in mentions:
        if not isinstance(mention, dict):
            continue
        ent_type = str(mention.get("type") or "").strip().upper()
        if ent_type not in ENTITY_TYPES:
            continue

        norm_ident = normalize_identifier(mention.get("identifier"))
        raw_name = str(mention.get("normalized_name") or mention.get("canonical_name") or "").strip()
        norm_name = normalize_name(raw_name) if raw_name else ""

        mention_matches: list[Entity] = []
        if norm_ident:
            exact_id_rows = db.scalars(
                sa.select(Entity)
                .where(Entity.type == ent_type, Entity.identifier == norm_ident)
                .limit(max_per_mention)
            ).all()
            mention_matches.extend(exact_id_rows)

        if norm_name and len(mention_matches) < max_per_mention:
            remaining = max_per_mention - len(mention_matches)
            exact_name_rows = db.scalars(
                sa.select(Entity)
                .where(Entity.type == ent_type, Entity.normalized_name == norm_name)
                .limit(remaining)
            ).all()
            mention_matches.extend(exact_name_rows)

        if norm_name and len(mention_matches) < max_per_mention:
            remaining = max_per_mention - len(mention_matches)
            sim_expr = sa.func.similarity(Entity.normalized_name, norm_name)
            trgm_rows = db.scalars(
                sa.select(Entity)
                .where(Entity.type == ent_type, sim_expr >= 0.3)
                .order_by(sim_expr.desc())
                .limit(remaining)
            ).all()
            mention_matches.extend(trgm_rows)

        for entity in mention_matches[:max_per_mention]:
            if entity.id in seen_ids:
                continue
            seen_ids.add(entity.id)
            results.append(
                {
                    "id": str(entity.id),
                    "type": entity.type,
                    "canonical_name": entity.canonical_name,
                    "normalized_name": entity.normalized_name,
                    "identifier": entity.identifier,
                    "context": entity.context or {},
                }
            )

    return results


def _resolve_or_create_entity(
    db: Session,
    ent: dict[str, Any],
    allowed_candidates: dict[str, dict[str, Any]],
) -> uuid.UUID:
    ent_type = str(ent["type"]).strip().upper()
    canonical_name = str(ent["canonical_name"]).strip()
    norm_name = normalize_name(str(ent.get("normalized_name") or canonical_name))
    norm_ident = normalize_identifier(ent.get("identifier"))
    existing_id_raw = ent.get("existing_id")

    # Trusted merge guard: existing_id must belong to candidate list returned to this invocation
    # AND satisfy exact type + exact normalized identifier match.
    if existing_id_raw is not None:
        cand = allowed_candidates.get(str(existing_id_raw))
        if (
            cand is not None
            and cand.get("type") == ent_type
            and norm_ident is not None
            and normalize_identifier(cand.get("identifier")) == norm_ident
        ):
            return uuid.UUID(str(existing_id_raw))

    # Concurrent-safe deduplication for authoritative identifiers
    if norm_ident is not None:
        stmt = (
            pg_insert(Entity)
            .values(
                type=ent_type,
                canonical_name=canonical_name,
                normalized_name=norm_name,
                identifier=norm_ident,
                context={},
            )
            .on_conflict_do_update(
                index_elements=["type", "identifier"],
                index_where=Entity.identifier.is_not(None),
                set_={"canonical_name": Entity.canonical_name},
            )
            .returning(Entity.id)
        )
        return db.execute(stmt).scalar_one()

    # For TOPIC without identifier, exact normalized name reuse is safe;
    # never auto-merge people/orgs/projects solely by similar name.
    if ent_type == "TOPIC" and norm_name:
        existing_topic_id = db.scalar(
            sa.select(Entity.id).where(Entity.type == "TOPIC", Entity.normalized_name == norm_name)
        )
        if existing_topic_id is not None:
            return existing_topic_id

    created = Entity(
        type=ent_type,
        canonical_name=canonical_name,
        normalized_name=norm_name,
        identifier=None,
        context={},
    )
    db.add(created)
    db.flush()
    return created.id


def persist_version_graph(
    db: Session,
    version_id: uuid.UUID,
    entities_in: list[dict[str, Any]],
    relationships_in: list[dict[str, Any]],
    allowed_candidates: dict[str, dict[str, Any]],
    *,
    is_user_assertion: bool = False,
) -> dict[str, uuid.UUID]:
    """Persist entities, mentions, relationships, and provenance for a document version."""
    key_to_entity_id: dict[str, uuid.UUID] = {}

    for ent in entities_in:
        key = str(ent["key"])
        if key not in key_to_entity_id:
            entity_id = _resolve_or_create_entity(db, ent, allowed_candidates)
            key_to_entity_id[key] = entity_id
        else:
            entity_id = key_to_entity_id[key]

        # If Harsh proposed an existing candidate as SUGGESTED (e.g., name + context without
        # authoritative identifier merge), preserve them as distinct entities and link via
        # POSSIBLE_SAME_AS SUGGESTED edge.
        existing_id_raw = ent.get("existing_id")
        if existing_id_raw is not None:
            cand_id_str = str(existing_id_raw)
            if cand_id_str in allowed_candidates and uuid.UUID(cand_id_str) != entity_id:
                cand_uuid = uuid.UUID(cand_id_str)
                possible_rel_id = db.execute(
                    pg_insert(Relationship)
                    .values(
                        source_entity_id=entity_id,
                        target_entity_id=cand_uuid,
                        relation_type="POSSIBLE_SAME_AS",
                    )
                    .on_conflict_do_update(
                        constraint="uq_relationships_edge",
                        set_={"relation_type": Relationship.relation_type},
                    )
                    .returning(Relationship.id)
                ).scalar_one()
                db.execute(
                    pg_insert(RelationshipEvidence)
                    .values(
                        relationship_id=possible_rel_id,
                        version_id=version_id,
                        page_number=int(ent["page_number"]),
                        evidence=str(ent.get("evidence") or ""),
                        confidence=min(float(ent["confidence"]), 0.84),
                        status="SUGGESTED",
                        is_user_assertion=is_user_assertion,
                    )
                    .on_conflict_do_nothing(constraint="uq_relationship_evidence_item")
                )

        mention_stmt = (
            pg_insert(DocumentEntity)
            .values(
                version_id=version_id,
                entity_id=entity_id,
                page_number=int(ent["page_number"]),
                mention_name=str(ent["canonical_name"]).strip(),
                evidence=str(ent.get("evidence") or ""),
                confidence=float(ent["confidence"]),
                status=str(ent["status"]),
            )
            .on_conflict_do_nothing(constraint="uq_document_entities_mention")
        )
        db.execute(mention_stmt)

    for rel in relationships_in:
        source_id = key_to_entity_id[str(rel["source_key"])]
        target_id = key_to_entity_id[str(rel["target_key"])]
        rel_type = str(rel["relation_type"]).strip().upper()

        rel_stmt = (
            pg_insert(Relationship)
            .values(
                source_entity_id=source_id,
                target_entity_id=target_id,
                relation_type=rel_type,
            )
            .on_conflict_do_update(
                constraint="uq_relationships_edge",
                set_={"relation_type": Relationship.relation_type},
            )
            .returning(Relationship.id)
        )
        rel_id = db.execute(rel_stmt).scalar_one()

        ev_stmt = (
            pg_insert(RelationshipEvidence)
            .values(
                relationship_id=rel_id,
                version_id=version_id,
                page_number=int(rel["page_number"]),
                evidence=str(rel.get("evidence") or ""),
                confidence=float(rel["confidence"]),
                status=str(rel["status"]),
                is_user_assertion=is_user_assertion,
            )
            .on_conflict_do_nothing(constraint="uq_relationship_evidence_item")
        )
        db.execute(ev_stmt)

    return key_to_entity_id


def prune_orphan_graph_rows(db: Session) -> None:
    """Remove relationships with no evidence and entities with no mentions or edges."""
    db.execute(
        sa.delete(Relationship).where(
            sa.not_(
                sa.exists(
                    sa.select(RelationshipEvidence.id).where(
                        RelationshipEvidence.relationship_id == Relationship.id
                    )
                )
            )
        )
    )
    db.execute(
        sa.delete(Entity).where(
            sa.and_(
                sa.not_(
                    sa.exists(sa.select(DocumentEntity.id).where(DocumentEntity.entity_id == Entity.id))
                ),
                sa.not_(
                    sa.exists(
                        sa.select(Relationship.id).where(
                            sa.or_(
                                Relationship.source_entity_id == Entity.id,
                                Relationship.target_entity_id == Entity.id,
                            )
                        )
                    )
                ),
            )
        )
    )


def reconcile_document_graph(
    db: Session,
    doc: Document,
    *,
    identity_or_category_changed: bool,
) -> None:
    """Reconcile graph edges after metadata/review edits without fabricating OCR evidence."""
    version_id = doc.active_version_id
    if version_id is None:
        return

    if not identity_or_category_changed:
        return

    # Remove previous user assertions and outdated relationship evidence prior to rebuild
    db.execute(
        sa.delete(RelationshipEvidence).where(
            RelationshipEvidence.version_id == version_id,
            RelationshipEvidence.is_user_assertion.is_(True),
        )
    )

    mention_rows = db.execute(
        sa.select(DocumentEntity, Entity)
        .join(Entity, Entity.id == DocumentEntity.entity_id)
        .where(DocumentEntity.version_id == version_id)
    ).all()

    mentions: list[dict[str, Any]] = []
    for idx, (de, ent) in enumerate(mention_rows, start=1):
        mentions.append(
            {
                "key": f"m{idx}",
                "type": ent.type,
                "canonical_name": de.mention_name or ent.canonical_name,
                "normalized_name": ent.normalized_name,
                "identifier": ent.identifier,
                "existing_id": str(ent.id),
                "confidence": de.confidence,
                "status": de.status,
                "page_number": de.page_number,
                "evidence": de.evidence,
            }
        )

    build_links_fn = get_intelligence_callable("build_links")
    if build_links_fn is not None and mentions:
        try:
            candidates = find_candidates(db, mentions)
            allowed_candidates = {str(c["id"]): c for c in candidates}
            updated_meta = {
                **(doc.metadata_json or {}),
                "category": doc.category,
                "group": doc.group_name,
                "student_roll": doc.student_roll,
                "document_date": doc.document_date.isoformat() if doc.document_date else None,
                "amount": str(doc.amount) if doc.amount is not None else None,
                "reference_number": doc.reference_number,
            }
            rebuilt = build_links_fn(mentions, updated_meta, candidates)
            if isinstance(rebuilt, dict) and isinstance(rebuilt.get("entities"), list) and isinstance(
                rebuilt.get("relationships"), list
            ):
                # Validate rebuilt entities/relationships cleanly before replacing
                valid_entities = [
                    e
                    for e in rebuilt["entities"]
                    if isinstance(e, dict)
                    and str(e.get("type", "")).upper() in ENTITY_TYPES
                    and e.get("key")
                    and e.get("canonical_name")
                    and isinstance(e.get("page_number"), int)
                    and e["page_number"] >= 1
                ]
                valid_keys = {str(e["key"]) for e in valid_entities}
                valid_rels = [
                    r
                    for r in rebuilt["relationships"]
                    if isinstance(r, dict)
                    and str(r.get("relation_type", "")).upper() in RELATION_TYPES
                    and str(r.get("source_key")) in valid_keys
                    and str(r.get("target_key")) in valid_keys
                    and isinstance(r.get("page_number"), int)
                    and r["page_number"] >= 1
                ]
                db.execute(sa.delete(RelationshipEvidence).where(RelationshipEvidence.version_id == version_id))
                persist_version_graph(db, version_id, valid_entities, valid_rels, allowed_candidates)
                prune_orphan_graph_rows(db)
                return
        except Exception:
            # Fall through to conservative stale-link removal without fabricating evidence
            pass

    # If build_links is unavailable or fails, conservatively invalidate automated edges
    # whose referenced identifier no longer matches corrected metadata, then prune orphans.
    if doc.reference_number is not None or doc.student_roll is not None:
        db.execute(sa.delete(RelationshipEvidence).where(RelationshipEvidence.version_id == version_id))
    prune_orphan_graph_rows(db)


@graph_router.get("/graph", response_model=GraphResponse)
def get_knowledge_graph(
    document_id: str | None = Query(default=None),
    depth: int = Query(default=2, ge=1, le=4),
    max_nodes: int = Query(default=100, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphResponse:
    vis_pred = visible_documents(current_user, include_archived=False)
    vis_docs_rows = db.execute(
        sa.select(Document.id, Document.active_version_id).where(
            vis_pred,
            Document.active_version_id.is_not(None),
        )
    ).all()
    if not vis_docs_rows:
        if document_id is not None:
            get_visible_document_or_404(db, current_user, parse_uuid(document_id, "document_id"))
        return GraphResponse(nodes=[], edges=[])

    version_to_doc: dict[uuid.UUID, uuid.UUID] = {r.active_version_id: r.id for r in vis_docs_rows}
    visible_version_ids = list(version_to_doc.keys())

    if document_id is not None:
        target_doc = get_visible_document_or_404(db, current_user, parse_uuid(document_id, "document_id"))
        if target_doc.active_version_id is None:
            return GraphResponse(nodes=[], edges=[])
        seed_entity_ids = list(
            db.scalars(
                sa.select(DocumentEntity.entity_id)
                .where(DocumentEntity.version_id == target_doc.active_version_id)
                .distinct()
                .limit(max_nodes)
            ).all()
        )
        if not seed_entity_ids:
            return GraphResponse(nodes=[], edges=[])

        # Bounded recursive traversal over authorized edges ONLY (cycle-safe via path array)
        cte_sql = sa.text(
            """
            WITH RECURSIVE
            authorized_edges AS (
                SELECT DISTINCT r.id, r.source_entity_id, r.target_entity_id
                FROM relationships r
                JOIN relationship_evidence re ON re.relationship_id = r.id
                WHERE re.version_id = ANY(:vis_versions)
            ),
            walk(entity_id, hop, path) AS (
                SELECT e_id, 0, ARRAY[e_id]
                FROM unnest(CAST(:seed_ids AS uuid[])) AS e_id
                UNION ALL
                SELECT
                    CASE
                        WHEN ae.source_entity_id = w.entity_id THEN ae.target_entity_id
                        ELSE ae.source_entity_id
                    END AS next_id,
                    w.hop + 1,
                    w.path || CASE
                        WHEN ae.source_entity_id = w.entity_id THEN ae.target_entity_id
                        ELSE ae.source_entity_id
                    END
                FROM walk w
                JOIN authorized_edges ae
                  ON ae.source_entity_id = w.entity_id OR ae.target_entity_id = w.entity_id
                WHERE w.hop < :max_depth
                  AND NOT (
                    (CASE
                        WHEN ae.source_entity_id = w.entity_id THEN ae.target_entity_id
                        ELSE ae.source_entity_id
                    END) = ANY(w.path)
                  )
            ),
            bounded_nodes AS (
                SELECT entity_id, MIN(hop) AS min_hop
                FROM walk
                GROUP BY entity_id
                ORDER BY min_hop ASC
                LIMIT :max_nodes
            )
            SELECT entity_id FROM bounded_nodes
            """
        )
        node_ids = list(
            db.execute(
                cte_sql,
                {
                    "vis_versions": visible_version_ids,
                    "seed_ids": seed_entity_ids,
                    "max_depth": depth,
                    "max_nodes": max_nodes,
                },
            ).scalars().all()
        )
    else:
        node_ids = list(
            db.scalars(
                sa.select(DocumentEntity.entity_id)
                .where(DocumentEntity.version_id.in_(visible_version_ids))
                .distinct()
                .limit(max_nodes)
            ).all()
        )

    if not node_ids:
        return GraphResponse(nodes=[], edges=[])

    # Derive node labels strictly from authorized mentions so hidden confidential names never leak
    mention_rows = db.execute(
        sa.select(
            DocumentEntity.entity_id,
            DocumentEntity.version_id,
            Entity.type,
            Entity.identifier,
            DocumentEntity.mention_name,
            DocumentEntity.confidence,
        )
        .join(Entity, Entity.id == DocumentEntity.entity_id)
        .where(
            DocumentEntity.version_id.in_(visible_version_ids),
            DocumentEntity.entity_id.in_(node_ids),
        )
        .order_by(DocumentEntity.confidence.desc())
    ).all()

    node_map: dict[uuid.UUID, GraphNodeOut] = {}
    node_doc_ids: dict[uuid.UUID, list[str]] = {}
    for row in mention_rows:
        doc_id_for_ver = version_to_doc.get(row.version_id)
        if doc_id_for_ver is not None:
            docs_list = node_doc_ids.setdefault(row.entity_id, [])
            doc_id_str = str(doc_id_for_ver)
            if doc_id_str not in docs_list:
                docs_list.append(doc_id_str)
        if row.entity_id not in node_map:
            label = (row.mention_name or row.identifier or "").strip() or row.type
            node_map[row.entity_id] = GraphNodeOut(
                id=str(row.entity_id),
                type=row.type,
                label=label,
                identifier=row.identifier,
                document_ids=[],
            )
    for eid, gnode in node_map.items():
        gnode.document_ids = node_doc_ids.get(eid, [])

    authorized_node_ids = list(node_map.keys())
    if not authorized_node_ids:
        return GraphResponse(nodes=[], edges=[])

    edge_rows = db.execute(
        sa.select(
            Relationship.id,
            Relationship.source_entity_id,
            Relationship.target_entity_id,
            Relationship.relation_type,
            RelationshipEvidence.version_id,
            RelationshipEvidence.page_number,
            RelationshipEvidence.evidence,
            RelationshipEvidence.confidence,
            RelationshipEvidence.status,
        )
        .join(RelationshipEvidence, RelationshipEvidence.relationship_id == Relationship.id)
        .where(
            RelationshipEvidence.version_id.in_(visible_version_ids),
            Relationship.source_entity_id.in_(authorized_node_ids),
            Relationship.target_entity_id.in_(authorized_node_ids),
        )
        .order_by(RelationshipEvidence.confidence.desc())
    ).all()

    edges_acc: dict[uuid.UUID, dict[str, Any]] = {}
    for er in edge_rows:
        doc_id = version_to_doc.get(er.version_id)
        if doc_id is None:
            continue
        if er.id not in edges_acc:
            edges_acc[er.id] = {
                "id": str(er.id),
                "source": str(er.source_entity_id),
                "target": str(er.target_entity_id),
                "type": er.relation_type,
                "confidence": float(er.confidence),
                "status": er.status,
                "evidence": [],
            }
        else:
            edges_acc[er.id]["confidence"] = max(edges_acc[er.id]["confidence"], float(er.confidence))
            if er.status == "CONFIRMED":
                edges_acc[er.id]["status"] = "CONFIRMED"

        edges_acc[er.id]["evidence"].append(
            GraphEvidenceOut(
                document_id=str(doc_id),
                page=int(er.page_number),
                text=er.evidence,
            )
        )

    edges_out = [GraphEdgeOut(**data) for data in edges_acc.values()]
    return GraphResponse(nodes=list(node_map.values()), edges=edges_out)


@graph_router.get("/documents/{doc_id}/related", response_model=list[RelatedDocumentOut])
def get_related_documents(
    doc_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RelatedDocumentOut]:
    target_uuid = parse_uuid(doc_id, "document_id")
    target_doc = get_visible_document_or_404(db, current_user, target_uuid)
    if target_doc.active_version_id is None:
        return []

    target_entity_ids = list(
        db.scalars(
            sa.select(DocumentEntity.entity_id)
            .where(DocumentEntity.version_id == target_doc.active_version_id)
            .distinct()
        ).all()
    )
    if not target_entity_ids:
        return []

    vis_pred = visible_documents(current_user, include_archived=False)
    rows = db.execute(
        sa.select(
            Document.id,
            Document.title,
            Document.category,
            Document.group_name,
            Document.document_date,
            Entity.id.label("entity_id"),
            Entity.type.label("entity_type"),
            Entity.identifier.label("entity_identifier"),
            DocumentEntity.mention_name,
            DocumentEntity.page_number,
            DocumentEntity.evidence,
            DocumentEntity.confidence,
        )
        .join(DocumentEntity, DocumentEntity.version_id == Document.active_version_id)
        .join(Entity, Entity.id == DocumentEntity.entity_id)
        .where(
            vis_pred,
            Document.id != target_doc.id,
            Document.active_version_id.is_not(None),
            DocumentEntity.entity_id.in_(target_entity_ids),
        )
        .order_by(DocumentEntity.confidence.desc())
    ).all()

    grouped: dict[uuid.UUID, dict[str, Any]] = {}
    for row in rows:
        if row.id not in grouped:
            grouped[row.id] = {
                "document_id": str(row.id),
                "title": row.title,
                "category": row.category,
                "group": row.group_name,
                "document_date": row.document_date.isoformat() if row.document_date else None,
                "shared_entities": [],
                "_seen_entities": set(),
            }
        if row.entity_id not in grouped[row.id]["_seen_entities"]:
            grouped[row.id]["_seen_entities"].add(row.entity_id)
            label = (row.mention_name or row.entity_identifier or "").strip() or row.entity_type
            grouped[row.id]["shared_entities"].append(
                RelatedEntityInfo(
                    id=str(row.entity_id),
                    type=row.entity_type,
                    label=label,
                    page_number=int(row.page_number),
                    evidence=row.evidence,
                )
            )

    sorted_docs = sorted(
        grouped.values(),
        key=lambda d: len(d["shared_entities"]),
        reverse=True,
    )[:limit]

    return [
        RelatedDocumentOut(
            document_id=d["document_id"],
            title=d["title"],
            category=d["category"],
            group=d["group"],
            document_date=d["document_date"],
            shared_entities=d["shared_entities"],
        )
        for d in sorted_docs
    ]


# --- Smart Knowledge Graph Search & Relationship Traversal ---


_REL_INTENT_PATTERNS: list[tuple[re.Pattern[str], list[str] | None, list[str] | None]] = [
    (
        re.compile(r"(?:projects?|work)\s+(?:funded|supported|sponsored)\s+by\s+(.+)", re.IGNORECASE),
        ["FUNDS", "AWARDED_BY"],
        ["PROJECT"],
    ),
    (
        re.compile(r"(?:grants?|funding)\s+(?:connected\s+to|acknowledg(?:ed|ing)\s+by|for|of)\s+(.+)", re.IGNORECASE),
        ["FUNDS", "AWARDED_BY", "ACKNOWLEDGES_GRANT"],
        ["GRANT"],
    ),
    (
        re.compile(r"(?:research\s+papers?|papers?|publications?)\s+(?:written|authored|published)\s+by\s+(.+)", re.IGNORECASE),
        ["AUTHORED"],
        ["PAPER"],
    ),
    (
        re.compile(r"(?:patents?)\s+(?:invented|filed|authored)\s+by\s+(.+)", re.IGNORECASE),
        ["INVENTED"],
        ["PATENT"],
    ),
    (
        re.compile(r"(?:students?)\s+(?:supervised|guided|advised|mentored)\s+by\s+(.+)", re.IGNORECASE),
        ["SUPERVISES"],
        ["STUDENT"],
    ),
    (
        re.compile(r"(?:projects?)\s+(?:led|headed|directed)\s+by\s+(.+)", re.IGNORECASE),
        ["LEADS"],
        ["PROJECT"],
    ),
    (
        re.compile(r"(?:internships?|interns?)\s+(?:at|with|in)\s+(.+)", re.IGNORECASE),
        ["INTERNED_AT"],
        ["STUDENT", "ORGANIZATION"],
    ),
    (
        re.compile(r"(?:documents?|records?|entities|items)\s+(?:related|connected|linked)\s+to\s+(.+)", re.IGNORECASE),
        None,
        None,
    ),
]


def parse_relationship_intent(query: str) -> tuple[list[str] | None, list[str] | None, str] | None:
    """Detect natural-language relationship queries and return (relation_types, target_types, anchor_term)."""
    cleaned = query.strip().rstrip("?.!")
    if not cleaned:
        return None
    for pattern, rel_types, target_types in _REL_INTENT_PATTERNS:
        m = pattern.search(cleaned)
        if m:
            anchor = m.group(1).strip()
            if anchor:
                return rel_types, target_types, anchor
    return None


def score_entity_match(
    query: str,
    *,
    label: str,
    identifier: str | None = None,
    doc_titles: list[str] | None = None,
    filenames: list[str] | None = None,
    doc_ids: list[str] | None = None,
) -> tuple[float, str] | None:
    """Rank exact, partial, and fuzzy matches across entity labels, identifiers, and linked documents."""
    q_raw = query.strip()
    if not q_raw:
        return None
    q_norm = normalize_name(q_raw)
    q_id = normalize_identifier(q_raw) or ""
    q_lower = q_raw.lower()

    label_norm = normalize_name(label)
    ident_norm = normalize_identifier(identifier) or ""

    # 1. Exact matches (highest priority)
    if ident_norm and q_id and ident_norm == q_id:
        return 1.0, "exact"
    if any(did.lower() == q_lower for did in (doc_ids or [])):
        return 1.0, "exact"
    if label_norm == q_norm:
        return 0.98, "exact"
    if any(normalize_name(t) == q_norm for t in (doc_titles or [])):
        return 0.96, "exact"
    if any(f.lower() == q_lower for f in (filenames or [])):
        return 0.95, "exact"

    # 2. Prefix / partial substring matches
    if ident_norm and q_id and q_id in ident_norm:
        return 0.91 if ident_norm.startswith(q_id) else 0.87, "partial"
    if any(q_lower in did.lower() for did in (doc_ids or [])) and len(q_lower) >= 4:
        return 0.90, "partial"
    if q_norm in label_norm:
        return 0.88 if label_norm.startswith(q_norm) else 0.83, "partial"
    if any(q_norm in normalize_name(t) for t in (doc_titles or [])):
        return 0.81, "partial"
    if any(q_lower in f.lower() for f in (filenames or [])):
        return 0.80, "partial"

    # 3. Fuzzy matching for minor spelling differences
    if len(q_norm) >= 3:
        best_ratio = difflib.SequenceMatcher(None, q_norm, label_norm).ratio()
        for token in label_norm.split():
            if len(token) >= 3:
                best_ratio = max(best_ratio, difflib.SequenceMatcher(None, q_norm, token).ratio())
        for title in doc_titles or []:
            best_ratio = max(best_ratio, difflib.SequenceMatcher(None, q_norm, normalize_name(title)).ratio())
        if best_ratio >= 0.72:
            return round(0.60 + (best_ratio - 0.72) * 0.65, 4), "fuzzy"

    return None


@graph_router.get("/graph/search", response_model=GraphSearchResponse)
def search_knowledge_graph(
    q: str = Query(min_length=1, max_length=300),
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphSearchResponse:
    """RBAC-enforced intelligent search over authorized graph entities, documents, and relationship paths."""
    query = q.strip()
    if not query:
        return GraphSearchResponse(query=q, results=[], paths=[], semantic_used=False)

    vis_pred = visible_documents(current_user, include_archived=False)
    vis_docs = db.execute(
        sa.select(
            Document.id,
            Document.active_version_id,
            Document.title,
            Document.category,
            Document.student_roll,
            Document.reference_number,
            DocumentVersion.original_filename,
        )
        .join(DocumentVersion, DocumentVersion.id == Document.active_version_id)
        .where(vis_pred, Document.active_version_id.is_not(None))
    ).all()

    if not vis_docs:
        return GraphSearchResponse(query=query, results=[], paths=[], semantic_used=False)

    ver_to_doc_info: dict[uuid.UUID, dict[str, Any]] = {}
    visible_version_ids: list[uuid.UUID] = []
    for row in vis_docs:
        visible_version_ids.append(row.active_version_id)
        ver_to_doc_info[row.active_version_id] = {
            "document_id": str(row.id),
            "title": row.title,
            "category": row.category,
            "student_roll": row.student_roll,
            "reference_number": row.reference_number,
            "filename": row.original_filename,
        }

    # Fetch all authorized entity mentions
    mention_rows = db.execute(
        sa.select(
            DocumentEntity.entity_id,
            DocumentEntity.version_id,
            Entity.type,
            Entity.identifier,
            DocumentEntity.mention_name,
            DocumentEntity.confidence,
        )
        .join(Entity, Entity.id == DocumentEntity.entity_id)
        .where(DocumentEntity.version_id.in_(visible_version_ids))
        .order_by(DocumentEntity.confidence.desc())
    ).all()

    entities_idx: dict[uuid.UUID, dict[str, Any]] = {}
    for row in mention_rows:
        dinfo = ver_to_doc_info.get(row.version_id)
        if not dinfo:
            continue
        entry = entities_idx.get(row.entity_id)
        if entry is None:
            label = (row.mention_name or row.identifier or "").strip() or row.type
            entry = {
                "node_id": str(row.entity_id),
                "type": row.type,
                "label": label,
                "identifier": row.identifier,
                "doc_ids": [],
                "doc_titles": [],
                "filenames": [],
                "categories": [],
            }
            entities_idx[row.entity_id] = entry
        if dinfo["document_id"] not in entry["doc_ids"]:
            entry["doc_ids"].append(dinfo["document_id"])
            entry["doc_titles"].append(dinfo["title"])
            if dinfo["filename"]:
                entry["filenames"].append(dinfo["filename"])
            if dinfo["category"] and dinfo["category"] not in entry["categories"]:
                entry["categories"].append(dinfo["category"])

    # Score direct entity + document matches
    scored: dict[uuid.UUID, GraphSearchResultOut] = {}
    for eid, info in entities_idx.items():
        res = score_entity_match(
            query,
            label=info["label"],
            identifier=info["identifier"],
            doc_titles=info["doc_titles"],
            filenames=info["filenames"],
            doc_ids=info["doc_ids"],
        )
        if res is not None:
            sc, mtype = res
            cat = info["categories"][0] if info["categories"] else None
            distinction = info["identifier"] or (info["doc_titles"][0] if info["doc_titles"] else None)
            scored[eid] = GraphSearchResultOut(
                node_id=info["node_id"],
                type=info["type"],
                label=info["label"],
                identifier=info["identifier"],
                category=cat,
                distinction=distinction,
                match_type=mtype,
                score=sc,
                document_ids=info["doc_ids"],
                document_title=info["doc_titles"][0] if info["doc_titles"] else None,
                filename=info["filenames"][0] if info["filenames"] else None,
            )

    # Natural-language relationship intent traversal over authorized edges
    paths_out: list[GraphSearchPathOut] = []
    intent = parse_relationship_intent(query)
    if intent is not None:
        rel_types, target_types, anchor_term = intent
        anchor_candidates: list[tuple[float, uuid.UUID]] = []
        for eid, info in entities_idx.items():
            m = score_entity_match(
                anchor_term,
                label=info["label"],
                identifier=info["identifier"],
                doc_titles=info["doc_titles"],
                filenames=info["filenames"],
                doc_ids=info["doc_ids"],
            )
            if m is not None:
                anchor_candidates.append((m[0], eid))
        anchor_candidates.sort(key=lambda x: x[0], reverse=True)
        anchor_ids = [eid for _, eid in anchor_candidates[:5]]

        if anchor_ids:
            edge_rows = db.execute(
                sa.select(
                    Relationship.id,
                    Relationship.source_entity_id,
                    Relationship.target_entity_id,
                    Relationship.relation_type,
                    RelationshipEvidence.status,
                )
                .join(RelationshipEvidence, RelationshipEvidence.relationship_id == Relationship.id)
                .where(RelationshipEvidence.version_id.in_(visible_version_ids))
            ).all()

            adj: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID, str, bool]]] = {}
            for er in edge_rows:
                if er.source_entity_id not in entities_idx or er.target_entity_id not in entities_idx:
                    continue
                is_conf = er.status == "CONFIRMED"
                adj.setdefault(er.source_entity_id, []).append((er.target_entity_id, er.id, er.relation_type, is_conf))
                adj.setdefault(er.target_entity_id, []).append((er.source_entity_id, er.id, er.relation_type, is_conf))

            seen_path_keys: set[str] = set()
            for anchor_id in anchor_ids:
                anchor_info = entities_idx[anchor_id]
                # 1-hop and 2-hop BFS
                queue: list[tuple[list[uuid.UUID], list[uuid.UUID], list[str], bool]] = [
                    ([anchor_id], [], [], True)
                ]
                while queue:
                    npath, epath, rpath, all_conf = queue.pop(0)
                    cur = npath[-1]
                    if len(epath) >= 1:
                        cur_info = entities_idx[cur]
                        rel_ok = rel_types is None or any(r in rel_types for r in rpath)
                        type_ok = target_types is None or cur_info["type"] in target_types
                        if rel_ok and type_ok:
                            pkey = "->".join(str(x) for x in npath)
                            if pkey not in seen_path_keys:
                                seen_path_keys.add(pkey)
                                label_parts = [entities_idx[npath[0]]["label"]]
                                for idx_r, rtype in enumerate(rpath):
                                    label_parts.append(rtype)
                                    label_parts.append(entities_idx[npath[idx_r + 1]]["label"])
                                paths_out.append(
                                    GraphSearchPathOut(
                                        id=pkey,
                                        label=" → ".join(label_parts),
                                        node_ids=[str(x) for x in npath],
                                        edge_ids=[str(x) for x in epath],
                                        relation_types=rpath,
                                        target_node_id=str(cur),
                                        confirmed=all_conf,
                                    )
                                )
                                if cur not in scored:
                                    scored[cur] = GraphSearchResultOut(
                                        node_id=cur_info["node_id"],
                                        type=cur_info["type"],
                                        label=cur_info["label"],
                                        identifier=cur_info["identifier"],
                                        category=cur_info["categories"][0] if cur_info["categories"] else None,
                                        distinction=f"Via {anchor_info['label']} ({' → '.join(rpath)})",
                                        match_type="relationship",
                                        score=0.86 if len(epath) == 1 else 0.78,
                                        document_ids=cur_info["doc_ids"],
                                        document_title=cur_info["doc_titles"][0] if cur_info["doc_titles"] else None,
                                        filename=cur_info["filenames"][0] if cur_info["filenames"] else None,
                                    )
                    if len(epath) < 2:
                        for nxt, eid_edge, rtype, is_conf in adj.get(cur, []):
                            if nxt not in npath:
                                queue.append((npath + [nxt], epath + [eid_edge], rpath + [rtype], all_conf and is_conf))

    # Semantic matching via MiniLM embeddings when available
    semantic_used = False
    embed_fn = get_intelligence_callable("embed_query")
    if embed_fn is not None and len(query) >= 3:
        try:
            q_vec = embed_fn(query)
            if isinstance(q_vec, list) and len(q_vec) == 384:
                semantic_used = True
                dist_expr = DocumentEmbedding.embedding.cosine_distance(q_vec)
                sem_rows = db.execute(
                    sa.select(
                        DocumentEmbedding.version_id,
                        (1.0 - dist_expr).label("sim"),
                    )
                    .where(DocumentEmbedding.version_id.in_(visible_version_ids))
                    .order_by(dist_expr.asc())
                    .limit(10)
                ).all()
                top_ver_sim: dict[uuid.UUID, float] = {}
                for srow in sem_rows:
                    sim = float(srow.sim)
                    if sim >= 0.35:
                        top_ver_sim[srow.version_id] = max(top_ver_sim.get(srow.version_id, 0.0), sim)
                if top_ver_sim:
                    sem_entities = db.execute(
                        sa.select(DocumentEntity.entity_id, DocumentEntity.version_id)
                        .where(DocumentEntity.version_id.in_(list(top_ver_sim.keys())))
                    ).all()
                    for se in sem_entities:
                        if se.entity_id not in scored and se.entity_id in entities_idx:
                            info = entities_idx[se.entity_id]
                            sim = top_ver_sim.get(se.version_id, 0.4)
                            scored[se.entity_id] = GraphSearchResultOut(
                                node_id=info["node_id"],
                                type=info["type"],
                                label=info["label"],
                                identifier=info["identifier"],
                                category=info["categories"][0] if info["categories"] else None,
                                distinction=f"Semantic match · {info['doc_titles'][0]}" if info["doc_titles"] else "Semantic match",
                                match_type="semantic",
                                score=round(min(0.75, sim), 4),
                                document_ids=info["doc_ids"],
                                document_title=info["doc_titles"][0] if info["doc_titles"] else None,
                                filename=info["filenames"][0] if info["filenames"] else None,
                            )
        except Exception:
            semantic_used = False

    sorted_results = sorted(scored.values(), key=lambda r: (-r.score, r.label.lower()))[:limit]
    return GraphSearchResponse(
        query=query,
        results=sorted_results,
        paths=paths_out[:12],
        semantic_used=semantic_used,
    )
