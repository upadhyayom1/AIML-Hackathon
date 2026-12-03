from __future__ import annotations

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
    DocumentEntity,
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
    for row in mention_rows:
        if row.entity_id not in node_map:
            label = (row.mention_name or row.identifier or "").strip() or row.type
            node_map[row.entity_id] = GraphNodeOut(
                id=str(row.entity_id),
                type=row.type,
                label=label,
            )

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
