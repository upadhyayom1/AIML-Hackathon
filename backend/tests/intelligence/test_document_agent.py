"""Tests for the CampusVault Agentic Document Assistant (`app.document_agent`)."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import document_agent as agent  # noqa: E402


def _make_user(role: str = "ADMIN", roll: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        username=f"user_{role.lower()}",
        role=role,
        roll_number=roll,
        active=True,
    )


def test_intent_routing_categories() -> None:
    assert agent.classify_question_intent("Summarize this research paper.", 1) == "SUMMARIZE"
    assert agent.classify_question_intent("Compare the grant amounts in these two PDFs.", 2) == "COMPARE"
    assert agent.classify_question_intent("Which project is funded by this grant?", 1) == "GRAPH_RELATIONSHIP"
    assert agent.classify_question_intent("What is the sanction date and roll number?", 1) == "METADATA_QUERY"
    assert agent.classify_question_intent("What methodology was used?", 1) == "TOPIC_ANALYSIS"


def test_extractive_answer_grounding_and_insufficient_evidence() -> None:
    doc_id = str(uuid.uuid4())
    docs_meta = [
        {
            "document_id": doc_id,
            "filename": "DOC-11-01.pdf",
            "title": "Waste Heat Recovery Study",
            "category": "RESEARCH_PAPER",
            "metadata": {
                "faculty_name": "Rudra Agate",
                "faculty_id": "FAC-011",
                "project_reference": "PRJ-011",
                "journal_name": "Synthetic Journal of Mechanical Systems",
            },
            "field_evidence": {
                "faculty_name": {"page_number": 1, "text": "Faculty: Rudra Agate (FAC-011)"},
            },
        }
    ]
    chunks = [
        {
            "document_id": doc_id,
            "filename": "DOC-11-01.pdf",
            "title": "Waste Heat Recovery Study",
            "page_number": 1,
            "text": "Acknowledgment: Supported by grant DST/2025/104 for waste heat recovery.",
            "score": 0.78,
            "source_type": "ocr",
        }
    ]

    ans, insuf, cites = agent._build_extractive_answer(
        question="Who is the faculty member and what grant is acknowledged?",
        intent="METADATA_QUERY",
        docs_meta=docs_meta,
        chunks=chunks,
        page_ones=[],
        graph_rels=[],
    )
    assert not insuf
    assert "Rudra Agate" in ans
    assert "DST/2025/104" in ans
    assert len(cites) >= 1
    assert all(c.document_id == doc_id and c.page_number == 1 for c in cites)

    # Unrelated question with no matching terms/score -> must return insufficient evidence
    ans_no, insuf_no, cites_no = agent._build_extractive_answer(
        question="What is the quantum cryptography key length?",
        intent="FACTUAL_QA",
        docs_meta=docs_meta,
        chunks=[{**chunks[0], "score": 0.05}],
        page_ones=[],
        graph_rels=[],
    )
    assert insuf_no is True
    assert "couldn't find sufficient evidence" in ans_no.lower()
    assert cites_no == []


def test_compare_contradiction_and_confirmed_vs_suggested_graph() -> None:
    d1, d2 = str(uuid.uuid4()), str(uuid.uuid4())
    docs_meta = [
        {
            "document_id": d1,
            "filename": "GRANT-A.pdf",
            "title": "Grant A",
            "category": "GRANT_SANCTION",
            "metadata": {"amount": "250000.00", "document_date": "2025-08-14"},
            "field_evidence": {"amount": {"page_number": 1, "text": "Sanctioned Amount: INR 250,000"}},
        },
        {
            "document_id": d2,
            "filename": "GRANT-B.pdf",
            "title": "Grant B",
            "category": "GRANT_SANCTION",
            "metadata": {"amount": "325000.00", "document_date": "2025-09-01"},
            "field_evidence": {"amount": {"page_number": 1, "text": "Sanctioned Amount: INR 325,000"}},
        },
    ]
    rels = [
        {
            "source_label": "Grant GRT-005",
            "source_type": "GRANT",
            "relation_type": "FUNDS",
            "target_label": "Project PRJ-005",
            "target_type": "PROJECT",
            "status": "CONFIRMED",
            "confidence": 0.92,
            "document_id": d1,
            "title": "Grant A",
            "filename": "GRANT-A.pdf",
            "page_number": 1,
            "evidence": "Grant GRT-005 funds PRJ-005",
        },
        {
            "source_label": "Project PRJ-005",
            "source_type": "PROJECT",
            "relation_type": "RELATED_TO",
            "target_label": "Thermal Systems",
            "target_type": "TOPIC",
            "status": "SUGGESTED",
            "confidence": 0.72,
            "document_id": d1,
            "title": "Grant A",
            "filename": "GRANT-A.pdf",
            "page_number": 1,
            "evidence": "Keywords: Thermal Systems",
        },
    ]
    ans, insuf, cites = agent._build_extractive_answer(
        question="Compare amounts and show how these are connected",
        intent="COMPARE",
        docs_meta=docs_meta,
        chunks=[],
        page_ones=[],
        graph_rels=rels,
    )
    assert not insuf
    assert "different amounts" in ans.lower()
    assert "Confirmed Knowledge Graph" in ans
    assert "Suggested (unverified)" in ans
    assert any(c.relationship_status == "CONFIRMED" for c in cites)
    assert any(c.relationship_status == "SUGGESTED" for c in cites)


def test_rbac_blocks_unauthorized_document_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    student = _make_user(role="STUDENT", roll="22BTCS088")
    # Simulate _authorized_documents_map filtering out unauthorized/UFM document IDs
    monkeypatch.setattr(agent, "_authorized_documents_map", lambda *_a, **_kw: {})
    res = agent.query_document_assistant(
        agent.AssistantQueryRequest(
            question="Show UFM disciplinary details",
            document_ids=[str(uuid.uuid4())],
        ),
        current_user=student,
        db=SimpleNamespace(),
    )
    assert res.insufficient_evidence is True
    assert res.scoped_documents == []
    assert res.citations == []
