from __future__ import annotations

from app.graph import parse_relationship_intent, score_entity_match


def test_exact_match_outranks_partial_and_fuzzy():
    exact = score_entity_match(
        "DST/2025/104",
        label="Solar Research Grant",
        identifier="DST/2025/104",
    )
    partial = score_entity_match(
        "Solar",
        label="Solar Energy Research",
        identifier=None,
    )
    fuzzy = score_entity_match(
        "Rahull Shrma",
        label="Dr. Rahul Sharma",
        identifier=None,
    )

    assert exact is not None and exact[1] == "exact"
    assert partial is not None and partial[1] == "partial"
    assert fuzzy is not None and fuzzy[1] == "fuzzy"
    assert exact[0] > partial[0] > fuzzy[0]


def test_exact_document_id_and_roll_number_match():
    doc_id = "11111111-2222-3333-4444-555555555555"
    doc_match = score_entity_match(
        doc_id,
        label="AI Research Initiative",
        doc_ids=[doc_id],
        doc_titles=["AI Research Initiative Report"],
        filenames=["ai_research.pdf"],
    )
    roll_match = score_entity_match(
        "22BTCS088",
        label="Rahul Sharma",
        identifier="22BTCS088",
    )
    assert doc_match is not None and doc_match[1] == "exact" and doc_match[0] == 1.0
    assert roll_match is not None and roll_match[1] == "exact" and roll_match[0] == 1.0


def test_parse_relationship_intent_variants():
    res1 = parse_relationship_intent("Projects funded by DST/2025/104")
    assert res1 == (["FUNDS", "AWARDED_BY"], ["PROJECT"], "DST/2025/104")

    res2 = parse_relationship_intent("Research papers written by Dr. Rahul Sharma")
    assert res2 == (["AUTHORED"], ["PAPER"], "Dr. Rahul Sharma")

    res3 = parse_relationship_intent("Students supervised by Dr. Sharma?")
    assert res3 == (["SUPERVISES"], ["STUDENT"], "Dr. Sharma")

    res4 = parse_relationship_intent("Grants connected to Solar Air Heater")
    assert res4 == (["FUNDS", "AWARDED_BY", "ACKNOWLEDGES_GRANT"], ["GRANT"], "Solar Air Heater")

    res5 = parse_relationship_intent("Documents related to AI Research Initiative")
    assert res5 == (None, None, "AI Research Initiative")

    assert parse_relationship_intent("solar") is None
