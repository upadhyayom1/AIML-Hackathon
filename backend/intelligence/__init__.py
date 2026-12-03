"""CampusVault Document Intelligence Engine.

Provides offline-capable hybrid document classification, structured metadata
extraction with exact page evidence, independent confidentiality/sensitivity
detection, 384-dimensional MiniLM embeddings, and evidence-backed knowledge
graph entity resolution and relationship inference.

Public backend contract:
    - process_document(path, progress, candidates) -> dict
    - embed_query(text) -> list[float]
    - build_links(mentions, metadata, candidates) -> dict
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Enforce offline Hugging Face / Transformers operation before importing them.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import dateparser
import numpy as np
import spacy
import torch
from rapidfuzz import fuzz

from intelligence.classifier import (
    load_trained_classifier,
    predict_with_trained_classifier,
    reset_classifier_cache,
)
from intelligence.embedding import (
    CHUNK_OVERLAP_TOKENS,
    EMBED_BATCH_SIZE,
    EMBEDDING_DIM,
    TARGET_CHUNK_TOKENS,
    aggregate_chunk_embeddings,
    chunk_text_by_tokens as _chunk_text_by_tokens,
    embed_document_text,
    embed_pages,
    embed_query,
    encode_texts,
    get_embedding_model,
    validate_vector as _validate_vector,
)
from intelligence.ocr import (
    ERROR_ENCRYPTED_PDF,
    ERROR_INVALID_FILE,
    ERROR_MODEL_UNAVAILABLE,
    ERROR_NO_READABLE_TEXT,
    ERROR_OCR_TIMEOUT,
    IntelligenceError,
    find_repeated_header_footer_lines,
    normalize_text_for_inference,
    read_pages,
)

logger = logging.getLogger(__name__)

MIN_CHUNK_TOKENS = 180
MAX_CHUNK_TOKENS = 220

VALID_GROUPS = {"FACULTY", "DEPARTMENT", "STUDENT", "UNKNOWN"}
VALID_SENSITIVITIES = {"PUBLIC", "INTERNAL", "RESTRICTED", "CONFIDENTIAL", "UNKNOWN"}
VALID_STATUSES = {"READY", "NEEDS_REVIEW"}
VALID_LINK_STATUSES = {"CONFIRMED", "SUGGESTED"}

# Confirmed 14-category taxonomy matching the official dataset templates plus UNKNOWN fallback.
# Demo grant sanctions (with PI / GRT-XXX) belong in GRANT_SANCTION -> FACULTY.
CATEGORY_TAXONOMY: dict[str, dict[str, str]] = {
    "RESEARCH_PAPER": {"group": "FACULTY", "label": "Research Paper"},
    "PATENT": {"group": "FACULTY", "label": "Patent"},
    "GRANT_SANCTION": {"group": "FACULTY", "label": "Grant Sanction"},
    "PROJECT_PROPOSAL": {"group": "FACULTY", "label": "Research Project Proposal"},
    "GRANT_UTILIZATION": {"group": "FACULTY", "label": "Grant Utilization Statement"},
    "SUPERVISION_REGISTER": {"group": "FACULTY", "label": "Supervision Register"},
    "PHD_PROGRESS": {"group": "FACULTY", "label": "PhD Research Progress"},
    "OFFICIAL_NOTICE": {"group": "DEPARTMENT", "label": "Official Notice / Circular"},
    "RECURRING_GRANT": {"group": "DEPARTMENT", "label": "Recurring Grant Allocation"},
    "INTERNSHIP": {"group": "STUDENT", "label": "Internship Certificate"},
    "SCHOLARSHIP": {"group": "STUDENT", "label": "Scholarship"},
    "BT_PROJECT": {"group": "STUDENT", "label": "B.Tech Project Report"},
    "MBA_RECORD": {"group": "STUDENT", "label": "MBA Academic & Work Record"},
    "UFM": {"group": "DEPARTMENT", "label": "UFM / Disciplinary"},
    "UNKNOWN": {"group": "UNKNOWN", "label": "Unknown / Unclassified"},
}

CATEGORY_RULES: dict[str, dict[str, Any]] = {
    "RESEARCH_PAPER": {
        "strong_phrases": [
            ("abstract", 8.0),
            ("introduction", 4.0),
            ("keywords", 5.0),
            ("references", 7.0),
            ("literature review", 6.0),
            ("experimental results", 6.0),
            ("research paper", 10.0),
            ("conference publication", 11.0),
            ("presentation abstract", 9.0),
            ("journal of", 8.0),
            ("ieee transactions", 10.0),
            ("proceedings of", 9.0),
            ("conference on", 7.0),
            ("method and results", 7.0),
            ("et al.", 6.0),
        ],
        "secondary_phrases": [
            ("methodology", 3.5),
            ("conclusion", 3.0),
            ("acknowledgment", 3.0),
            ("acknowledgement", 3.0),
            ("volume / issue", 4.5),
            ("proceedings id", 4.5),
            ("dataset", 2.5),
            ("proposed model", 3.5),
            ("citation", 3.0),
            ("preprint", 4.5),
        ],
        "regex_patterns": [
            ("doi", re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b", re.I), 9.0),
            ("issn_isbn", re.compile(r"\b(?:ISSN|ISBN)\s*[:#]?\s*[0-9Xx-]{8,17}\b", re.I), 6.0),
            ("arxiv", re.compile(r"\barXiv\s*:\s*\d{4}\.\d{4,5}(?:v\d+)?\b", re.I), 8.0),
            ("conf_id", re.compile(r"\bSYN-CONF-\d+\b", re.I), 9.0),
        ],
        "negative_signals": [
            (re.compile(r"\binternship\s+completion\s+certificate\b", re.I), 8.0),
            (re.compile(r"\bsanction\s+order\b", re.I), 8.0),
            (re.compile(r"\bunfair\s+means\b", re.I), 10.0),
            (re.compile(r"\bb\.?\s*tech\.?\s+project\s+report\b", re.I), 7.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "An academic research paper with abstract, methodology, experimental results, and bibliographic references.",
            "A scholarly journal or conference publication with authors, DOI, citations, and technical evaluation.",
            "A scientific manuscript presenting research findings, related work, and grant acknowledgments.",
            "Title, Authors, DOI, Keywords, Abstract, Introduction, Methodology, Experimental Results, Conclusion, References.",
            "Journal article Volume Issue Abstract Method and results Conclusion.",
        ],
    },
    "PATENT": {
        "strong_phrases": [
            ("patent application", 12.0),
            ("patent publication", 11.0),
            ("patent disclosure", 12.0),
            ("patent office", 10.0),
            ("letters patent", 10.0),
            ("complete specification", 10.0),
            ("provisional specification", 10.0),
            ("title of invention", 11.0),
            ("technical disclosure", 8.0),
            ("claim summary", 9.0),
            ("field of the invention", 9.0),
            ("what is claimed is", 10.0),
            ("claims", 5.0),
            ("inventor", 8.0),
            ("inventors", 8.0),
            ("applicant", 6.0),
        ],
        "secondary_phrases": [
            ("prior art", 4.5),
            ("embodiment", 4.0),
            ("patentability", 4.0),
            ("application reference", 4.5),
            ("pct", 3.5),
            ("intellectual property", 3.5),
            ("filing date", 4.5),
            ("international classification", 4.5),
        ],
        "regex_patterns": [
            (
                "patent_number",
                re.compile(
                    r"\b(?:Patent|Application)\s*(?:No\.?|Number|Reference|#)\s*[:\-]?\s*(?:IN|US|EP|WO|PCT|SYN-PAT-)?[A-Z0-9/-]{4,20}\b",
                    re.I,
                ),
                10.0,
            ),
            ("syn_pat", re.compile(r"\bSYN-PAT-\d+\b", re.I), 10.0),
            ("ipc_code", re.compile(r"\b[A-H]\d{2}[A-Z]\s*\d{1,3}/\d{2,4}\b"), 7.0),
        ],
        "negative_signals": [
            # Discourage classifying a research paper that merely cites a patent.
            (re.compile(r"\b(?:proceedings\s+of|ieee\s+transactions|journal\s+of)\b", re.I), 7.0),
            (re.compile(r"\b(?:cited\s+in|prior\s+patents?\s+include|patent\s+literature)\b", re.I), 5.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A patent application or granted patent specification listing inventors, claims, and title of invention.",
            "An intellectual property patent filing with patent office application number, filing date, and claims.",
            "A technical invention disclosure and patent specification filed by university inventors.",
        ],
    },
    "GRANT_SANCTION": {
        "strong_phrases": [
            ("sanction order", 12.0),
            ("grant sanction", 12.0),
            ("non-recurring capital grant sanction", 14.0),
            ("capital grant sanction", 12.0),
            ("sanctioned amount", 11.0),
            ("funding agency", 10.0),
            ("release of grant", 10.0),
            ("principal investigator", 9.0),
            ("sponsored research project", 9.0),
            ("financial sanction", 10.0),
            ("grant-in-aid", 10.0),
            ("grant reference", 7.0),
        ],
        "secondary_phrases": [
            ("non-recurring", 4.0),
            ("equipment grant", 4.0),
            ("one-time procurement", 4.0),
            ("installment", 3.0),
            ("duration of project", 4.0),
            ("co-investigator", 4.5),
            ("co-pi", 4.5),
            ("procurement approval", 3.5),
        ],
        "regex_patterns": [
            (
                "grant_ref",
                re.compile(
                    r"\b(?:(?:DST|SERB|AICTE|CSIR|DBT|DRDO|UGC|MEITY|ISRO)[/-][A-Z0-9/-]{3,25}|GRT-\d{2,6})\b",
                    re.I,
                ),
                9.0,
            ),
            (
                "sanction_ref",
                re.compile(
                    r"\b(?:Sanction|Grant)\s*(?:Order\s*)?(?:No\.?|Ref\.?|Reference|ID)\s*[:\-]?\s*[A-Z0-9/-]{4,25}\b",
                    re.I,
                ),
                9.0,
            ),
        ],
        "negative_signals": [
            (re.compile(r"\backnowledges?\s+(?:the\s+)?(?:financial\s+)?support\s+(?:from|of)\b", re.I), 6.0),
            (re.compile(r"\binternship\s+completion\s+certificate\b", re.I), 8.0),
            (re.compile(r"\b(?:grant\s+utilization\s+statement|research\s+project\s+proposal|recurring\s+grant\s+allocation|official\s+correspondence|LTR-\d+)\b", re.I), 16.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A government or agency grant sanction order approving funding for a faculty research project.",
            "A non-recurring capital grant sanction letter specifying sanctioned grant amount, equipment procurement, and principal investigator.",
            "A sponsored research grant release order with grant reference number and financial conditions.",
        ],
    },
    "PROJECT_PROPOSAL": {
        "strong_phrases": [
            ("research project proposal", 14.0),
            ("project proposal", 12.0),
            ("milestones", 7.0),
            ("deliverables", 7.0),
            ("objectives", 6.0),
        ],
        "secondary_phrases": [
            ("budget", 4.5),
            ("duration", 4.0),
            ("months", 3.0),
            ("prototype", 3.5),
            ("project reference", 4.0),
            ("grant reference", 3.5),
        ],
        "regex_patterns": [
            ("proposal_duration", re.compile(r"\bDuration\s*[:\-]\s*\d+\s*months\b", re.I), 6.0),
        ],
        "negative_signals": [
            (re.compile(r"\bsanction\s+order|non-recurring\s+capital\s+grant\b", re.I), 8.0),
            (re.compile(r"\butilization\s+statement\b", re.I), 8.0),
            (re.compile(r"\b(?:official\s+correspondence|LTR-\d+)\b", re.I), 14.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A faculty research project proposal outlining objectives, budget, duration, milestones, and deliverables.",
            "A proposed research study submitted for funding with project reference and milestone timeline.",
        ],
    },
    "GRANT_UTILIZATION": {
        "strong_phrases": [
            ("faculty grant utilization statement", 15.0),
            ("grant utilization statement", 14.0),
            ("utilization certificate", 12.0),
            ("utilization", 7.0),
            ("expenditure", 7.0),
        ],
        "secondary_phrases": [
            ("remains unspent", 5.5),
            ("balance", 4.0),
            ("sanctioned amount", 3.5),
            ("allocated to", 4.0),
        ],
        "regex_patterns": [],
        "negative_signals": [
            (re.compile(r"\bnon-recurring\s+capital\s+grant\s+sanction\b", re.I), 8.0),
            (re.compile(r"\bresearch\s+project\s+proposal\b", re.I), 8.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A faculty grant utilization statement reporting sanctioned amount, expenditure incurred, and unspent balance.",
            "A grant expenditure and utilization certificate detailing funds spent on prototype materials and testing.",
        ],
    },
    "SUPERVISION_REGISTER": {
        "strong_phrases": [
            ("professor supervision register", 15.0),
            ("supervision register", 14.0),
            ("supervision record", 11.0),
            ("btech scholar", 8.0),
            ("mtech scholar", 8.0),
            ("phd scholar", 8.0),
        ],
        "secondary_phrases": [
            ("work packages", 4.5),
            ("complementary work", 4.0),
            ("progress review scheduled", 4.5),
            ("three scholars", 4.5),
        ],
        "regex_patterns": [
            ("multi_scholar", re.compile(r"\bSYN-MT-\d+\b", re.I), 6.0),
        ],
        "negative_signals": [],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A professor supervision register listing BTech, MTech, and PhD scholars supervised under a faculty project.",
            "A faculty advising log tracking student scholars, assigned work packages, and term review schedules.",
        ],
    },
    "PHD_PROGRESS": {
        "strong_phrases": [
            ("phd research progress", 15.0),
            ("research progress", 10.0),
            ("review stage", 9.0),
            ("progress seminar", 10.0),
            ("scholar id", 8.0),
        ],
        "secondary_phrases": [
            ("programme: phd", 5.5),
            ("literature review", 4.0),
            ("next phase", 4.5),
            ("sensitivity analysis", 4.0),
        ],
        "regex_patterns": [
            ("phd_scholar", re.compile(r"\bSYN-PHD-\d+\b", re.I), 9.0),
        ],
        "negative_signals": [
            (re.compile(r"\bsupervision\s+register\b", re.I), 8.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A PhD research progress report tracking a doctoral scholar's progress seminar, literature review, and next research phase.",
            "A doctoral progress evaluation form naming the PhD scholar ID, faculty guide, and review stage.",
        ],
    },
    "MBA_RECORD": {
        "strong_phrases": [
            ("mba semester and work experience record", 16.0),
            ("work experience record", 11.0),
            ("tutorials and practicals", 9.0),
            ("previous employer", 9.0),
        ],
        "secondary_phrases": [
            ("operations management", 4.5),
            ("business analytics", 4.5),
            ("financial management", 4.5),
            ("prior role involved", 4.5),
            ("subjects", 3.5),
        ],
        "regex_patterns": [
            ("mba_id", re.compile(r"\bSYN-MBA-\d+\b", re.I), 10.0),
        ],
        "negative_signals": [],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "An MBA student semester coursework and prior work experience record listing subjects, tutorials, and previous employer.",
            "A management student academic record documenting semester subjects and industry experience.",
        ],
    },
    "RECURRING_GRANT": {
        "strong_phrases": [
            ("recurring grant allocation", 15.0),
            ("allocation id", 11.0),
            ("annual laboratory consumables", 10.0),
            ("financial year", 8.0),
        ],
        "secondary_phrases": [
            ("calibration services", 4.5),
            ("routine maintenance", 4.5),
            ("periodic reporting", 4.0),
            ("internal verification", 4.0),
        ],
        "regex_patterns": [
            ("rec_id", re.compile(r"\bREC-\d{2,6}\b", re.I), 10.0),
        ],
        "negative_signals": [
            (re.compile(r"\bnon-recurring\s+capital\s+grant\b", re.I), 10.0),
            (re.compile(r"\bprincipal\s+investigator\b", re.I), 6.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A department recurring grant allocation for annual laboratory consumables, calibration, and routine maintenance.",
            "An institutional recurring budget allocation notice specifying allocation ID, financial year, and amount.",
        ],
    },
    "OFFICIAL_NOTICE": {
        "strong_phrases": [
            ("official notice", 12.0),
            ("official correspondence", 14.0),
            ("office order", 11.0),
            ("circular", 10.0),
            ("notification", 9.0),
            ("department notice", 11.0),
            ("memorandum", 9.0),
            ("all concerned", 7.0),
            ("it is hereby notified", 10.0),
            ("with the approval of competent authority", 9.0),
            ("copy to", 6.0),
        ],
        "secondary_phrases": [
            ("effective immediately", 4.0),
            ("head of department", 4.0),
            ("letter reference", 4.5),
            ("recipient", 3.5),
            ("registrar", 4.0),
            ("dean", 4.5),
            ("requests approval", 4.5),
            ("academic calendar", 3.5),
            ("timetable", 3.0),
            ("compliance", 3.0),
            ("hereby informed", 4.5),
        ],
        "regex_patterns": [
            (
                "circular_ref",
                re.compile(
                    r"\b(?:(?:Circular|Notice|Office\s+Order|Memo|Letter)\s*(?:No\.?|Ref\.?|Reference)\s*[:\-]?\s*[A-Z0-9/.-]{4,28}|LTR-\d{2,6})\b",
                    re.I,
                ),
                10.0,
            ),
        ],
        "negative_signals": [
            (re.compile(r"\bunfair\s+means|examination\s+malpractice|disciplinary\s+committee\b", re.I), 10.0),
            (re.compile(r"\binternship\s+completion\s+certificate\b", re.I), 7.0),
        ],
        "strong_evidence_target": 18.0,
        "descriptions": [
            "An official university circular, office order, or departmental notice issued by administration.",
            "A formal administrative notification or official correspondence addressed to a dean or department office.",
            "An institutional memorandum announcing schedules, policies, or approval requests.",
            "Official correspondence Letter reference Recipient Subject Body approval request.",
        ],
    },
    "INTERNSHIP": {
        "strong_phrases": [
            ("internship completion certificate", 12.0),
            ("industrial internship completion record", 12.0),
            ("internship certificate", 12.0),
            ("summer internship", 10.0),
            ("industrial training", 9.0),
            ("training period", 8.0),
            ("has successfully completed", 8.0),
            ("worked as an intern", 10.0),
            ("intern at", 9.0),
            ("certificate of internship", 12.0),
            ("to whomsoever it may concern", 7.0),
        ],
        "secondary_phrases": [
            ("stipend", 3.5),
            ("duration", 3.0),
            ("performance was", 4.0),
            ("sincere and hardworking", 4.5),
            ("human resources", 3.5),
            ("hr manager", 4.0),
            ("mentor", 3.0),
            ("internship", 5.0),
        ],
        "regex_patterns": [
            (
                "internship_period",
                re.compile(
                    r"\b(?:internship|training)\s+(?:from|period|duration)\b.{0,50}\b(?:to|\-|20\d{2})\b",
                    re.I,
                ),
                8.0,
            ),
        ],
        "negative_signals": [
            (re.compile(r"\bunfair\s+means|disciplinary\s+committee|show[\s\-]cause\b", re.I), 12.0),
            (re.compile(r"\bsanction\s+order\b", re.I), 8.0),
        ],
        "strong_evidence_target": 18.0,
        "descriptions": [
            "An internship completion certificate issued by a company confirming a student's training period.",
            "A corporate summer internship certificate naming the student intern, roll number, organization, and dates.",
            "An industrial training certificate verifying student internship work at an external organization.",
        ],
    },
    "SCHOLARSHIP": {
        "strong_phrases": [
            ("scholarship award", 12.0),
            ("scholarship award record", 12.0),
            ("scholarship form", 12.0),
            ("scholarship application", 11.0),
            ("merit scholarship", 11.0),
            ("financial assistance", 9.0),
            ("tuition fee waiver", 10.0),
            ("freeship", 9.0),
            ("means-cum-merit", 10.0),
            ("scholarship sanction", 11.0),
        ],
        "secondary_phrases": [
            ("scholarship", 5.0),
            ("annual family income", 4.5),
            ("bank account", 3.0),
            ("ifsc", 3.5),
            ("disbursement", 4.0),
            ("stipend", 2.5),
            ("beneficiary", 3.5),
            ("cgpa", 2.5),
        ],
        "regex_patterns": [
            (
                "scholarship_ref",
                re.compile(
                    r"\b(?:Scholarship|NSP|Fellowship)\s*(?:ID|No\.?|Ref\.?|Application)\s*[:\-]?\s*[A-Z0-9/-]{4,25}\b",
                    re.I,
                ),
                8.0,
            ),
        ],
        "negative_signals": [
            (re.compile(r"\bunfair\s+means|disciplinary\s+committee\b", re.I), 10.0),
            (re.compile(r"\bprincipal\s+investigator\b", re.I), 6.0),
        ],
        "strong_evidence_target": 18.0,
        "descriptions": [
            "A student scholarship application form, merit award letter, or financial assistance sanction.",
            "A university or government scholarship record specifying student details, eligibility, and award amount.",
            "A tuition fee waiver or merit-cum-means scholarship form submitted by a student.",
        ],
    },
    "BT_PROJECT": {
        "strong_phrases": [
            ("b.tech project report", 12.0),
            ("b. tech project report", 12.0),
            ("btech final project", 12.0),
            ("b.tech final project", 12.0),
            ("bachelor of technology", 9.0),
            ("major project report", 11.0),
            ("minor project report", 10.0),
            ("capstone project", 10.0),
            ("submitted in partial fulfillment", 11.0),
            ("under the supervision of", 9.0),
            ("under the guidance of", 9.0),
            ("project supervisor", 9.0),
            ("declaration by the student", 8.0),
        ],
        "secondary_phrases": [
            ("submitted by", 4.5),
            ("bonafide", 4.5),
            ("department of computer science", 3.0),
            ("table of contents", 4.0),
            ("chapter 1", 3.5),
            ("supervisor", 4.0),
            ("certificate", 2.5),
            ("project title", 4.5),
        ],
        "regex_patterns": [
            (
                "degree_fulfillment",
                re.compile(
                    r"\bpartial\s+fulfil?lment\s+of\s+the\s+requirements\s+for\s+the\s+award\s+of\s+(?:the\s+)?degree\b",
                    re.I,
                ),
                10.0,
            ),
        ],
        "negative_signals": [
            (re.compile(r"\binternship\s+completion\s+certificate\b", re.I), 8.0),
            (re.compile(r"\bunfair\s+means\b", re.I), 10.0),
        ],
        "strong_evidence_target": 20.0,
        "descriptions": [
            "A B.Tech undergraduate project report or thesis submitted under a faculty supervisor.",
            "An engineering capstone or major project report with student roll number, supervisor approval, and chapters.",
            "An academic student project report prepared in partial fulfillment of a Bachelor of Technology degree.",
            "B.Tech Major Project Report Title Submitted by Roll No Under the supervision of Department of Engineering.",
        ],
    },
    "UFM": {
        "strong_phrases": [
            ("unfair means", 12.0),
            ("ufm", 11.0),
            ("examination disciplinary case record", 12.0),
            ("examination disciplinary", 11.0),
            ("examination malpractice", 12.0),
            ("exam malpractice", 12.0),
            ("disciplinary committee", 11.0),
            ("disciplinary action", 10.0),
            ("disciplinary proceedings", 11.0),
            ("unauthorized material", 10.0),
            ("show cause notice", 10.0),
            ("show-cause notice", 10.0),
            ("misconduct", 8.0),
            ("debarred from", 9.0),
            ("examination cell", 7.0),
        ],
        "secondary_phrases": [
            ("incriminating material", 5.0),
            ("committee finding", 4.5),
            ("written warning", 4.0),
            ("invigilator", 4.5),
            ("explanation", 3.0),
            ("hearing", 3.5),
            ("penalty", 4.0),
            ("cancellation of paper", 5.0),
            ("rustication", 5.0),
            ("confidential", 4.5),
        ],
        "regex_patterns": [
            (
                "ufm_case",
                re.compile(
                    r"\b(?:(?:UFM|U\.F\.M\.|Malpractice|Disciplinary)\s*(?:Case|Notice|Committee|Ref)?\s*(?:No\.?|#)?\s*[:\-]?\s*[A-Z0-9/-]{0,20}|SYN-UFM-\d+)\b",
                    re.I,
                ),
                9.0,
            ),
        ],
        "negative_signals": [],
        "strong_evidence_target": 18.0,
        "descriptions": [
            "A confidential examination unfair means (UFM) report or student disciplinary committee notice.",
            "An academic misconduct or exam malpractice show-cause notice issued by the examination disciplinary board.",
            "A restricted disciplinary proceedings document recording cheating allegations, invigilator report, and penalty.",
        ],
    },
}

# Patterns for independent sensitivity scanning (applied to every page).
CONFIDENTIAL_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("UFM_EXPLICIT", re.compile(r"\b(?:unfair\s+means|u\.?f\.?m\.?|SYN-UFM-\d+)\b", re.I), "CRITICAL"),
    (
        "EXAM_MALPRACTICE",
        re.compile(
            r"\b(?:exam(?:ination)?\s+malpractice|incriminating\s+material|unauthorized\s+material(?:\s+incident)?|caught\s+copying)\b",
            re.I,
        ),
        "CRITICAL",
    ),
    (
        "DISCIPLINARY_ACTION",
        re.compile(
            r"\b(?:examination\s+disciplinary(?:\s+case)?|disciplinary\s+(?:committee|action|proceeding|board|notice|case)|rusticat(?:e|ed|ion)|debarred\s+from\s+exam)\b",
            re.I,
        ),
        "CRITICAL",
    ),
    (
        "SHOW_CAUSE_NOTICE",
        re.compile(r"\bshow[\s\-]cause\s+notice\b", re.I),
        "HIGH",
    ),
    (
        "FACULTY_EVALUATION",
        re.compile(
            r"\b(?:faculty\s+evaluation|annual\s+confidential\s+report|appraisal\s+report\s+of\s+faculty|peer\s+evaluation\s+confidential)\b",
            re.I,
        ),
        "HIGH",
    ),
    (
        "CONFIDENTIAL_MARKER",
        re.compile(
            r"\b(?:strictly\s+confidential|confidential\s+(?:document|notice|report|record|memo)|top\s+secret|not\s+for\s+student\s+circulation)\b",
            re.I,
        ),
        "HIGH",
    ),
]

RESTRICTED_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "STUDENT_PERSONAL_ID",
        re.compile(r"\b(?:aadhaar|pan\s+card|bank\s+account|ifsc|annual\s+family\s+income|medical\s+certificate)\b", re.I),
        "MEDIUM",
    ),
    (
        "RESTRICTED_MARKER",
        re.compile(r"\b(?:restricted\s+circulation|for\s+internal\s+office\s+use\s+only|private\s+and\s+confidential)\b", re.I),
        "MEDIUM",
    ),
]

PUBLIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("PUBLIC_NOTICE", re.compile(r"\b(?:for\s+wide\s+publicity|public\s+notice|open\s+access|published\s+proceedings)\b", re.I)),
]

# Thread-safe singletons for local pretrained models
_SPACY_LOCK = threading.Lock()
_SPACY_NLP: Any = None
_PROTO_LOCK = threading.Lock()
_CATEGORY_PROTO_EMBEDDINGS: dict[str, np.ndarray] = {}


def get_spacy_nlp() -> Any:
    """Load spaCy en_core_web_sm once per process."""
    global _SPACY_NLP
    if _SPACY_NLP is not None:
        return _SPACY_NLP

    with _SPACY_LOCK:
        if _SPACY_NLP is not None:
            return _SPACY_NLP
        try:
            _SPACY_NLP = spacy.load("en_core_web_sm", disable=["lemmatizer"])
            return _SPACY_NLP
        except Exception as exc:
            raise IntelligenceError(
                ERROR_MODEL_UNAVAILABLE,
                f"spaCy model 'en_core_web_sm' unavailable offline: {exc}",
            ) from exc


def _get_category_prototypes(model: Any) -> dict[str, np.ndarray]:
    """Compute and cache normalized prototype embeddings for every taxonomy category."""
    with _PROTO_LOCK:
        missing = [
            cat
            for cat in CATEGORY_RULES
            if cat not in _CATEGORY_PROTO_EMBEDDINGS
        ]
        if missing:
            for cat in missing:
                descriptions = CATEGORY_RULES[cat].get("descriptions", [])
                if not descriptions:
                    continue
                vecs = encode_texts(descriptions, batch_size=len(descriptions))
                _CATEGORY_PROTO_EMBEDDINGS[cat] = np.asarray(vecs, dtype=np.float32)
        return dict(_CATEGORY_PROTO_EMBEDDINGS)


def register_category(
    code: str,
    *,
    group: str,
    label: str,
    rules: dict[str, Any],
) -> None:
    """Register or update an official category taxonomy & rules entry cleanly."""
    norm_code = code.strip().upper()
    norm_group = group.strip().upper()
    if norm_group not in {"FACULTY", "DEPARTMENT", "STUDENT"}:
        raise ValueError(f"Invalid group '{group}'; expected FACULTY, DEPARTMENT, or STUDENT.")
    CATEGORY_TAXONOMY[norm_code] = {"group": norm_group, "label": label}
    CATEGORY_RULES[norm_code] = rules
    with _PROTO_LOCK:
        _CATEGORY_PROTO_EMBEDDINGS.pop(norm_code, None)


def _bound_excerpt(text: str, start: int, end: int, radius: int = 75, max_len: int = 220) -> str:
    """Extract a clean single-line substring from raw page text around [start, end]."""
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    # Snap outward to line boundaries when close
    newline_before = text.rfind("\n", lo, start)
    if newline_before != -1:
        lo = newline_before + 1
    newline_after = text.find("\n", end, hi)
    if newline_after != -1:
        hi = newline_after
    snippet = re.sub(r"\s+", " ", text[lo:hi]).strip()
    if len(snippet) > max_len:
        snippet = snippet[: max_len - 3].rstrip() + "..."
    return snippet


def _chunk_text_by_tokens(
    text: str,
    tokenizer: Any,
    *,
    target_tokens: int = TARGET_CHUNK_TOKENS,
    overlap_tokens: int = CHUNK_OVERLAP_TOKENS,
    max_seq_len: int = 256,
) -> list[str]:
    """Split text into overlapping token-bounded chunks within model max_seq_length."""
    if not text or not text.strip():
        return []

    effective_max = min(target_tokens, max(64, max_seq_len - 8))
    effective_overlap = min(overlap_tokens, effective_max // 3)
    stride = max(32, effective_max - effective_overlap)

    encoded = tokenizer(
        text,
        add_special_tokens=False,
        truncation=False,
        return_attention_mask=False,
        return_token_type_ids=False,
    )
    input_ids: list[int] = encoded["input_ids"]
    if not input_ids:
        return []

    chunks: list[str] = []
    pos = 0
    while pos < len(input_ids):
        window = input_ids[pos : pos + effective_max]
        decoded = tokenizer.decode(window, skip_special_tokens=True).strip()
        if decoded:
            chunks.append(decoded)
        if pos + effective_max >= len(input_ids):
            break
        pos += stride
    return chunks


def _validate_vector(vec: np.ndarray | list[float]) -> list[float]:
    """Ensure vector is a finite, nonzero-norm, L2-normalized 384-element Python list."""
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.shape[0] != EMBEDDING_DIM:
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            f"Invalid embedding length {arr.shape[0]} (expected {EMBEDDING_DIM}).",
        )
    if not np.all(np.isfinite(arr)):
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            "Embedding model produced non-finite (NaN/Inf) values.",
        )
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-8:
        raise IntelligenceError(
            ERROR_MODEL_UNAVAILABLE,
            "Embedding model produced a zero-norm vector.",
        )
    arr = arr / norm
    return [float(x) for x in arr.tolist()]


def embed_query(text: str) -> list[float]:
    """Generate a normalized 384-dimensional embedding vector for a search query."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Query text must be a non-empty string.")

    cleaned = normalize_text_for_inference(text)
    if not cleaned:
        raise ValueError("Query text must contain readable characters.")

    # Bound query length to avoid pathological tokenization on massive pastes
    bounded = cleaned[:2000]
    model = get_embedding_model()
    vec = model.encode(
        bounded,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return _validate_vector(vec)


def embed_pages(
    pages: list[dict[str, Any]],
    progress: Callable[[str, int], None] | None = None,
) -> list[dict[str, Any]]:
    """Generate page-bounded 384-d embeddings for all readable document pages."""
    if not pages:
        return []

    model = get_embedding_model()
    tokenizer = model.tokenizer
    max_seq_len = int(getattr(model, "max_seq_length", 256) or 256)
    repeated_lines = find_repeated_header_footer_lines(pages)

    chunk_specs: list[dict[str, Any]] = []
    chunk_texts: list[str] = []
    chunk_idx = 0

    for page in pages:
        page_num = int(page["page_number"])
        raw_text = page.get("text") or ""
        norm_text = normalize_text_for_inference(raw_text, repeated_lines=repeated_lines)
        if not norm_text:
            continue
        page_chunks = _chunk_text_by_tokens(
            norm_text,
            tokenizer,
            target_tokens=TARGET_CHUNK_TOKENS,
            overlap_tokens=CHUNK_OVERLAP_TOKENS,
            max_seq_len=max_seq_len,
        )
        for c_text in page_chunks:
            chunk_specs.append(
                {
                    "chunk_index": chunk_idx,
                    "page_number": page_num,
                    "text": c_text,
                }
            )
            chunk_texts.append(c_text)
            chunk_idx += 1

    if not chunk_texts:
        return []

    embeddings_out: list[dict[str, Any]] = []
    total = len(chunk_texts)
    for start in range(0, total, EMBED_BATCH_SIZE):
        batch = chunk_texts[start : start + EMBED_BATCH_SIZE]
        vecs = model.encode(
            batch,
            batch_size=len(batch),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        for offset, vec in enumerate(vecs):
            spec = chunk_specs[start + offset]
            embeddings_out.append(
                {
                    "chunk_index": spec["chunk_index"],
                    "page_number": spec["page_number"],
                    "text": spec["text"],
                    "embedding": _validate_vector(vec),
                }
            )
        if progress is not None:
            pct = 76 + int(9 * min(total, start + len(batch)) / total)
            progress("EMBEDDING", max(76, min(85, pct)))

    return embeddings_out


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    """Build a word-boundary regex for a phrase."""
    escaped = re.escape(phrase.strip())
    # Allow flexible whitespace inside multi-word phrases
    escaped = re.sub(r"\\ ", r"\\s+", escaped)
    prefix = r"\b" if phrase[0].isalnum() else ""
    suffix = r"\b" if phrase[-1].isalnum() else ""
    return re.compile(f"{prefix}{escaped}{suffix}", re.I)


_COMPILED_PHRASE_CACHE: dict[str, re.Pattern[str]] = {}


def _get_phrase_regex(phrase: str) -> re.Pattern[str]:
    pat = _COMPILED_PHRASE_CACHE.get(phrase)
    if pat is None:
        pat = _phrase_pattern(phrase)
        _COMPILED_PHRASE_CACHE[phrase] = pat
    return pat


def classify(pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify document pages using weighted rules + MiniLM semantic similarity."""
    if not pages:
        return {
            "category": "UNKNOWN",
            "group": "UNKNOWN",
            "classification_score": 0.0,
            "category_scores": {},
            "classification_evidence": [],
            "status": "NEEDS_REVIEW",
            "review_reasons": ["NO_READABLE_TEXT"],
        }

    repeated_lines = find_repeated_header_footer_lines(pages)

    # 1. Rule-based scoring with page-1 / heading emphasis and anti-repetition
    rule_scores: dict[str, float] = {}
    rule_positive_totals: dict[str, float] = {}
    evidence_by_cat: dict[str, list[dict[str, Any]]] = {}

    for cat, cfg in CATEGORY_RULES.items():
        pos_score = 0.0
        neg_score = 0.0
        matched_rules: set[str] = set()
        cat_evidence: list[dict[str, Any]] = []

        # Track best match per phrase/pattern across pages (count each once)
        phrase_groups = [
            ("title_phrase", cfg.get("strong_phrases", [])),
            ("secondary_phrase", cfg.get("secondary_phrases", [])),
        ]

        for rule_kind, items in phrase_groups:
            for phrase, base_weight in items:
                pat = _get_phrase_regex(phrase)
                best_weight = 0.0
                best_ev: dict[str, Any] | None = None

                for page in pages:
                    raw_text = page.get("text") or ""
                    page_num = int(page["page_number"])
                    norm_page = normalize_text_for_inference(raw_text, repeated_lines=repeated_lines)
                    match = pat.search(norm_page)
                    if not match:
                        continue
                    # Position weighting: page 1 top lines get boost; repeated footer lines discounted
                    lines = norm_page.splitlines()
                    top_block = "\n".join(lines[:12])
                    in_top = bool(page_num == 1 and pat.search(top_block))
                    if page_num == 1 and in_top:
                        pos_mult = 1.30 if rule_kind == "title_phrase" else 1.15
                    elif page_num == 1:
                        pos_mult = 1.15 if rule_kind == "title_phrase" else 1.05
                    else:
                        pos_mult = 0.85

                    weighted = base_weight * pos_mult
                    if weighted > best_weight:
                        best_weight = weighted
                        raw_match = pat.search(raw_text)
                        if raw_match:
                            excerpt = _bound_excerpt(raw_text, raw_match.start(), raw_match.end())
                        else:
                            excerpt = _bound_excerpt(norm_page, match.start(), match.end())
                        best_ev = {
                            "page_number": page_num,
                            "text": excerpt,
                            "rule": f"{rule_kind}:{phrase}",
                        }

                if best_ev is not None and phrase not in matched_rules:
                    matched_rules.add(phrase)
                    pos_score += best_weight
                    cat_evidence.append(best_ev)

        for pat_name, regex_pat, base_weight in cfg.get("regex_patterns", []):
            for page in pages:
                raw_text = page.get("text") or ""
                page_num = int(page["page_number"])
                m = regex_pat.search(raw_text)
                if m:
                    pos_mult = 1.15 if page_num == 1 else 0.90
                    pos_score += base_weight * pos_mult
                    cat_evidence.append(
                        {
                            "page_number": page_num,
                            "text": _bound_excerpt(raw_text, m.start(), m.end()),
                            "rule": f"regex:{pat_name}",
                        }
                    )
                    break

        for neg_pat, penalty in cfg.get("negative_signals", []):
            for page in pages:
                raw_text = page.get("text") or ""
                if neg_pat.search(raw_text):
                    neg_score += penalty
                    break

        target = float(cfg.get("strong_evidence_target", 18.0))
        r_score = max(0.0, min(1.0, (pos_score - neg_score) / max(1.0, target)))
        rule_scores[cat] = r_score
        rule_positive_totals[cat] = pos_score
        evidence_by_cat[cat] = cat_evidence[:8]

    # 2. If a trained Logistic Regression classifier artifact is loaded, use
    #    Frozen MiniLM -> 384-d Document Embedding -> Trained LogisticRegression.
    trained_clf = load_trained_classifier()
    if trained_clf is not None:
        try:
            doc_vec, _chunks = embed_document_text(pages)
            top_rule_cat = max(rule_scores.items(), key=lambda kv: kv[1])[0] if rule_scores else "UNKNOWN"
            lr_res = predict_with_trained_classifier(
                doc_vec,
                trained_clf,
                category_taxonomy=CATEGORY_TAXONOMY,
                pages=pages,
                rule_evidence=evidence_by_cat.get(top_rule_cat, []),
            )
            if lr_res["category"] in evidence_by_cat:
                lr_res["classification_evidence"] = evidence_by_cat[lr_res["category"]]
            return lr_res
        except ValueError:
            pass

    # 3. Fallback when no trained artifact exists: Hybrid Rule + MiniLM Semantic Similarity
    model = get_embedding_model()
    prototypes = _get_category_prototypes(model)
    tokenizer = model.tokenizer
    max_seq_len = int(getattr(model, "max_seq_length", 256) or 256)

    semantic_chunks: list[str] = []
    chunk_weights: list[float] = []

    page1_raw = pages[0].get("text") or ""
    page1_norm = normalize_text_for_inference(page1_raw, repeated_lines=repeated_lines)
    if page1_norm:
        # Heading + first-page lead chunk gets higher semantic importance
        p1_chunks = _chunk_text_by_tokens(
            page1_norm,
            tokenizer,
            target_tokens=TARGET_CHUNK_TOKENS,
            overlap_tokens=CHUNK_OVERLAP_TOKENS,
            max_seq_len=max_seq_len,
        )
        for idx, ch in enumerate(p1_chunks[:3]):
            semantic_chunks.append(ch)
            chunk_weights.append(1.5 if idx == 0 else 1.1)

    for page in pages[1:8]:
        norm_p = normalize_text_for_inference(page.get("text") or "", repeated_lines=repeated_lines)
        if not norm_p:
            continue
        p_chunks = _chunk_text_by_tokens(
            norm_p,
            tokenizer,
            target_tokens=TARGET_CHUNK_TOKENS,
            overlap_tokens=CHUNK_OVERLAP_TOKENS,
            max_seq_len=max_seq_len,
        )
        for ch in p_chunks[:2]:
            semantic_chunks.append(ch)
            chunk_weights.append(0.9)

    semantic_scores: dict[str, float] = {cat: 0.0 for cat in CATEGORY_RULES}
    if semantic_chunks:
        chunk_embs = model.encode(
            semantic_chunks,
            batch_size=min(EMBED_BATCH_SIZE, len(semantic_chunks)),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        chunk_embs = np.asarray(chunk_embs, dtype=np.float32)
        weights_arr = np.asarray(chunk_weights, dtype=np.float32)

        for cat, proto_mat in prototypes.items():
            # Similarity matrix: (num_chunks, num_descriptions)
            sim_mat = np.matmul(chunk_embs, proto_mat.T)
            per_chunk_max = np.max(sim_mat, axis=1)
            # Weighted average of top chunks + overall best chunk match
            best_sim = float(np.max(per_chunk_max))
            weighted_sim = float(np.sum(per_chunk_max * weights_arr) / max(1e-6, float(np.sum(weights_arr))))
            combined_cos = 0.65 * best_sim + 0.35 * weighted_sim
            m_score = max(0.0, min(1.0, (combined_cos - 0.18) / 0.42))
            semantic_scores[cat] = m_score

    # 3. Hybrid combination
    combined_scores: dict[str, float] = {}
    for cat in CATEGORY_RULES:
        score = 0.60 * rule_scores[cat] + 0.40 * semantic_scores[cat]
        combined_scores[cat] = round(max(0.0, min(1.0, score)), 4)

    ranked = sorted(combined_scores.items(), key=lambda kv: kv[1], reverse=True)
    top_cat, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = round(top_score - second_score, 4)

    # Readability check across OCR pages
    ocr_confs = [
        float(p["ocr_confidence"])
        for p in pages
        if p.get("method") == "OCR" and p.get("ocr_confidence") is not None
    ]
    any_ocr_failed = any(bool(p.get("ocr_failed")) for p in pages)
    avg_ocr_conf = (sum(ocr_confs) / len(ocr_confs)) if ocr_confs else None

    review_reasons: list[str] = []
    if top_score < 0.60:
        review_reasons.append("LOW_CLASSIFICATION_SCORE")
        chosen_cat = "UNKNOWN"
    else:
        chosen_cat = top_cat
        pos_rule = rule_positive_totals.get(chosen_cat, 0.0)
        strong_decisive = top_score >= 0.60 and margin >= 0.30 and pos_rule >= 14.0
        if top_score < 0.80 and not strong_decisive:
            review_reasons.append("LOW_CLASSIFICATION_SCORE")
        if margin < 0.15:
            review_reasons.append("LOW_CLASSIFICATION_MARGIN")
        if pos_rule < 6.0:
            review_reasons.append("INSUFFICIENT_CLASSIFICATION_EVIDENCE")

    if any_ocr_failed:
        review_reasons.append("PARTIAL_OCR_FAILURE")
    elif avg_ocr_conf is not None and avg_ocr_conf < 0.65:
        review_reasons.append("LOW_OCR_CONFIDENCE")

    group = CATEGORY_TAXONOMY.get(chosen_cat, {}).get("group", "UNKNOWN")
    status = "READY" if (not review_reasons and chosen_cat != "UNKNOWN") else "NEEDS_REVIEW"

    return {
        "category": chosen_cat,
        "group": group,
        "classification_score": top_score,
        "category_scores": {k: v for k, v in ranked},
        "classification_evidence": evidence_by_cat.get(top_cat, []),
        "status": status,
        "review_reasons": review_reasons,
    }


# ---------------------------------------------------------------------------
# Module 3 — Metadata Extraction
# ---------------------------------------------------------------------------

_ROLL_LABELED_RE = re.compile(
    r"(?:Roll[ \t]*(?:No\.?|Number)|Enrollment[ \t]*(?:No\.?|Number)|Reg(?:istration)?\.?[ \t]*(?:No\.?|Number)|PRN|USN|Student[ \t]*ID|Scholar[ \t]*ID|(?:BTech|MTech|PhD)[ \t]+scholar)[ \t]*[:\-|]?[ \t]*(?:[A-Z][A-Za-z.'-]+[ \t]+[A-Z][A-Za-z.'-]+[ \t]*\()?(SYN-[A-Z]+-(?:STU-)?\d+|[A-Z0-9][A-Z0-9/-]{4,18})",
    re.I,
)
_ROLL_INDIAN_RE = re.compile(r"\b(\d{2}[A-Z]{2,5}\d{2,4}|SYN-(?:BT|MT|PHD|MBA|CASE-STU)-\d{2,6})\b", re.I)
_ROLL_NUMERIC_YEAR_RE = re.compile(r"\b(20\d{2}\d{3,6})\b")

_STUDENT_NAME_LABEL_RE = re.compile(
    r"(?:Student(?:'s)?[ \t]*Name|Name[ \t]+of[ \t]+(?:the[ \t]+)?Student|Student(?!\s*(?:ID|No\.?|Number|Roll)\b)|Candidate[ \t]*Name|Intern[ \t]*Name|Scholar[ \t]*Name|BTech[ \t]+scholar|Submitted[ \t]+by|This[ \t]+is[ \t]+to[ \t]+certify[ \t]+that)[ \t]*[:\-|]?[ \t]*(?:Mr\.?|Ms\.?|Miss|Shri|Smt\.?)?[ \t]*([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,3})",
)
_FACULTY_LABEL_RE = re.compile(
    r"(?:Principal[ \t]+Investigator|Co-?PI|(?:Under[ \t]+(?:the[ \t]+)?)?(?:Supervision|Guidance)[ \t]+of|Supervisor|Guided[ \t]+by|Faculty[ \t]+(?:Mentor|Advisor|Guide)|Faculty|Project[ \t]+Guide|Inventor(?:s)?)[ \t]*[:\-|]?[ \t]*(?:\n[ \t]*)?((?:Prof\.?|Dr\.?|Mr\.?|Ms\.?)?[ \t]*[A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,3})(?:[ \t]*\((FAC-\d+)\))?",
    re.I,
)
_FACULTY_WITH_ID_RE = re.compile(
    r"\b([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){1,3})[ \t]*\((FAC-\d{2,6})\)"
)
_FACULTY_ID_RE = re.compile(r"\b(FAC-\d{2,6})\b", re.I)
_PROJECT_REF_RE = re.compile(
    r"(?:Project[ \t]*(?:Reference|Ref\.?|ID)[ \t]*[:\-|]?[ \t]*)\b(PRJ-\d{2,6})\b",
    re.I,
)
_DOC_REF_RE = re.compile(
    r"(?:Document[ \t]*(?:Reference|Ref\.?|ID)[ \t]*[:\-|]?[ \t]*)\b(DOC-\d{2}-\d{2})\b",
    re.I,
)
_JOURNAL_RE = re.compile(r"(?:^|\n)[ \t]*Journal[ \t]*[:\-|]?[ \t]*([^\n]{3,90})", re.I)
_VOL_ISSUE_RE = re.compile(r"Volume[ \t]*/[ \t]*issue[ \t]*[:\-|]?[ \t]*(\d+)[ \t]*/[ \t]*(\d+)", re.I)
_DEPARTMENT_RE = re.compile(r"\b(Department[ \t]+of[ \t]+[A-Z][A-Za-z&.,' -]{3,65})", re.I)
_ABSTRACT_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:Presentation[ \t]+)?Abstract[ \t]*\n+([^\n]{15,500})",
    re.I,
)
_HONORIFIC_FACULTY_RE = re.compile(
    r"\b((?:Prof\.?|Dr\.)[ \t]*[A-Z][A-Za-z.'-]+(?:[ \t]+[A-Z][A-Za-z.'-]+){0,3})\b"
)

_DATE_LABELED_RE = re.compile(
    r"(?:(Sanction\s+Date|Date\s+of\s+Issue|Issue\s+Date|Completion\s+Date|Filing\s+Date|Dated|Date))\s*[:\-]?\s*([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{2,4}|[0-9]{1,2}\s+[A-Za-z]{3,9},?\s+[0-9]{4}|[A-Za-z]{3,9}\s+[0-9]{1,2},?\s+[0-9]{4}|[A-Za-z]{3,9}\s+[0-9]{4})",
    re.I,
)
_DATE_ISO_RE = re.compile(r"\b(20\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]))\b")
_DATE_DMY_RE = re.compile(r"\b((?:0?[1-9]|[12]\d|3[01])[/-](?:0?[1-9]|1[0-2])[/-](?:19|20)\d{2})\b")
_DATE_TEXT_FULL_RE = re.compile(
    r"\b((?:0?[1-9]|[12]\d|3[01])\s+(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s+(?:19|20)\d{2})\b",
    re.I,
)
_DATE_MONTH_ONLY_RE = re.compile(
    r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s+(?:19|20)\d{2})\b",
    re.I,
)

_AMOUNT_RE = re.compile(
    r"(?:(Sanctioned\s+Amount|Approved\s+Amount|Grant\s+Amount|Scholarship\s+Amount|Total\s+Amount|Requested\s+Amount|Estimated\s+Cost|Budget|Expenditure|Amount)\s*[:\-]?\s*)?"
    r"(₹|Rs\.?|INR|\$|USD|EUR|€|£|GBP)\s*"
    r"([0-9]{1,3}(?:,[0-9]{2,3})*(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)"
    r"(?:\s*(crores?|crore|cr\.?|lakhs?|lakh|lacs?|lac|thousands?|k|millions?|mn))?",
    re.I,
)

_GRANT_REF_RE = re.compile(
    r"(?:(?:Sanction\s*(?:Order)?\s*No\.?|Grant\s*(?:No\.?|ID|Ref\.?|Reference)|Allocation\s*ID|Ref\.?\s*No\.?)\s*[:\-]?\s*)?\b((?:DST|SERB|AICTE|CSIR|DBT|DRDO|UGC|MEITY|ISRO)[/-][A-Z0-9/-]{3,28}|(?:GRT|REC)-\d{2,6})\b",
    re.I,
)
_PATENT_REF_RE = re.compile(
    r"(?:(?:Patent|Application)\s*(?:No\.?|Number|Reference|#)\s*[:\-]?\s*)\b(SYN-PAT-\d{2,6}|[A-Z]{0,3}[0-9][A-Z0-9/-]{5,20})\b",
    re.I,
)
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b", re.I)
_GENERAL_REF_RE = re.compile(
    r"(?:(?:Circular|Notice|Office\s*Order|Memo)\s*No\.?|Case\s*(?:No\.?|ID)|Proceedings\s*ID|Letter\s*Reference|Reference\s*No\.?|Ref\.?\s*No\.?)[ \t]*[:\-|]?[ \t]*([A-Z0-9][A-Z0-9/.-]{3,28})|\b(LTR-\d{2,6}|SYN-CONF-\d{2,6})\b",
    re.I,
)

_ORG_LABELED_RE = re.compile(
    r"(?:Funding\s+Agency|Organization|Company|Previous\s+employer|Institution|Department|University|Issued\s+by|Sponsored\s+by|Interned\s+at|Internship\s+at)\s*[:\-]?\s*([A-Z][A-Za-z0-9&.,'() -]{2,70})",
)
_AT_ORG_RE = re.compile(
    r"\b(?:internship|training|worked\s+as\s+an?\s+intern)\s+(?:at|with)\s+([A-Z][A-Za-z0-9&.,' -]{2,60}?)(?=\s+(?:from|during|between|on|for)\b|[.,;\n]|$)",
    re.I,
)
_TITLE_LABELED_RE = re.compile(
    r"(?:Project\s+Title|Title\s+of\s+(?:the\s+)?(?:Project|Invention|Paper|Thesis)|Entitled)\s*[:\-]?\s*[\"“]?([^\n\"”]{6,160})[\"”]?",
    re.I,
)

_NAME_STOPWORDS = {
    "certificate",
    "internship",
    "department",
    "university",
    "institute",
    "college",
    "sanction",
    "sanctioned",
    "order",
    "report",
    "project",
    "notice",
    "circular",
    "scholarship",
    "grant",
    "faculty",
    "student",
    "principal",
    "investigator",
    "roll",
    "number",
    "date",
    "dated",
    "subject",
    "amount",
    "expenditure",
    "budget",
    "duration",
    "programme",
    "company",
    "supervisor",
    "purpose",
    "eligibility",
    "decision",
    "status",
    "reference",
    "allocation",
    "id",
    "syn",
    "mba",
    "phd",
    "bt",
    "mt",
    "february",
    "august",
    "january",
}


def _clean_person_name(raw: str) -> str | None:
    """Sanitize a candidate person name and discard boilerplate/label artifacts."""
    cleaned = re.sub(r"\s+", " ", raw).strip(" .,:;-")
    # Cut trailing non-name clauses if regex over-captured
    cleaned = re.split(
        r"\b(?:Roll\s*No|Bearing|Registration|Enrollment|Student\s+of|Department\s+of|from\s+\d|dated|has\s+successfully|who\s+worked)\b",
        cleaned,
        maxsplit=1,
        flags=re.I,
    )[0].strip(" .,:;-")
    if len(cleaned) < 3 or len(cleaned) > 65:
        return None
    words = [w.strip(".") for w in cleaned.split() if w.strip(".")]
    if not words or len(words) > 5:
        return None
    if any(w.casefold() in _NAME_STOPWORDS for w in words):
        return None
    if sum(1 for ch in cleaned if ch.isdigit()) > 0:
        return None
    return cleaned


def _normalize_currency(symbol: str) -> str:
    s = symbol.strip().upper().rstrip(".")
    if s in ("₹", "RS", "INR"):
        return "INR"
    if s in ("$", "USD"):
        return "USD"
    if s in ("€", "EUR"):
        return "EUR"
    if s in ("£", "GBP"):
        return "GBP"
    return s


def _parse_decimal_amount(num_str: str, multiplier: str | None) -> str | None:
    """Convert Indian/standard number + unit into a 2-decimal string using Decimal."""
    try:
        val = Decimal(num_str.replace(",", ""))
    except InvalidOperation:
        return None

    mult = (multiplier or "").strip().lower().rstrip(".")
    factor = Decimal("1")
    if mult in ("thousand", "thousands", "k"):
        factor = Decimal("1000")
    elif mult in ("lakh", "lakhs", "lac", "lacs"):
        factor = Decimal("100000")
    elif mult in ("crore", "crores", "cr"):
        factor = Decimal("10000000")
    elif mult in ("million", "millions", "mn"):
        factor = Decimal("1000000")

    scaled = (val * factor).quantize(Decimal("0.01"))
    if scaled <= Decimal("0"):
        return None
    return f"{scaled:.2f}"


def _parse_date_candidate(raw: str) -> tuple[str | None, str]:
    """Parse date candidate returning (iso_value, precision: 'DAY' | 'MONTH')."""
    txt = raw.strip().rstrip(".,;")
    if _DATE_MONTH_ONLY_RE.fullmatch(txt):
        dt = dateparser.parse(
            txt,
            settings={"DATE_ORDER": "DMY", "PREFER_DAY_OF_MONTH": "first"},
        )
        if dt is not None and 1990 <= dt.year <= 2100:
            return f"{dt.year:04d}-{dt.month:02d}", "MONTH"
        return None, "MONTH"

    dt = dateparser.parse(
        txt,
        settings={"DATE_ORDER": "DMY", "STRICT_PARSING": True},
    )
    if dt is not None and 1990 <= dt.year <= 2100:
        return dt.strftime("%Y-%m-%d"), "DAY"
    return None, "DAY"


def _normalize_roll_candidate(raw: str) -> tuple[str, bool]:
    """Normalize roll string; return (normalized, was_ocr_repaired)."""
    cleaned = re.sub(r"\s+", "", raw.strip().upper())
    # Cautious OCR digit-position fix only on 2-digit year prefix or trailing digits
    repaired = False
    chars = list(cleaned)
    if len(chars) >= 6:
        for idx in (0, 1):
            if chars[idx] == "O":
                chars[idx] = "0"
                repaired = True
            elif chars[idx] in ("I", "L"):
                chars[idx] = "1"
                repaired = True
        for idx in range(len(chars) - 2, len(chars)):
            if chars[idx] == "O":
                chars[idx] = "0"
                repaired = True
            elif chars[idx] in ("I", "L"):
                chars[idx] = "1"
                repaired = True
    return "".join(chars), repaired


def extract_metadata(
    pages: list[dict[str, Any]],
    category: str,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[str]]:
    """Extract structured metadata fields, exact page evidence, and review reasons."""
    metadata: dict[str, Any] = {
        "student_name": None,
        "student_roll": None,
        "faculty_name": None,
        "faculty_id": None,
        "document_date": None,
        "amount": None,
        "currency": None,
        "reference_number": None,
        "document_reference": None,
        "project_reference": None,
        "organization": None,
        "project_title": None,
        "department": None,
        "journal_name": None,
        "volume": None,
        "issue": None,
        "abstract": None,
    }
    field_evidence: dict[str, dict[str, Any]] = {}
    review_reasons: list[str] = []

    if not pages:
        return metadata, field_evidence, review_reasons

    # 1. Student Roll extraction
    roll_candidates: list[dict[str, Any]] = []
    for page in pages:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])
        for m in _ROLL_LABELED_RE.finditer(raw_text):
            val, repaired = _normalize_roll_candidate(m.group(1))
            if len(val) >= 5 and any(ch.isdigit() for ch in val):
                conf = 0.84 if repaired else 0.97
                roll_candidates.append(
                    {
                        "value": val,
                        "confidence": conf,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                        "repaired": repaired,
                    }
                )
        for m in _ROLL_INDIAN_RE.finditer(raw_text):
            val = m.group(1).upper()
            roll_candidates.append(
                {
                    "value": val,
                    "confidence": 0.88 if page_num == 1 else 0.80,
                    "page_number": page_num,
                    "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    "repaired": False,
                }
            )

    if roll_candidates:
        distinct_rolls: dict[str, dict[str, Any]] = {}
        for cand in roll_candidates:
            prev = distinct_rolls.get(cand["value"])
            if prev is None or cand["confidence"] > prev["confidence"]:
                distinct_rolls[cand["value"]] = cand

        if len(distinct_rolls) > 1:
            review_reasons.append("CONFLICTING_STUDENT_ROLL")
            # Preserve the highest-confidence candidate for review UI only; do not auto-approve
            best_roll = max(distinct_rolls.values(), key=lambda c: c["confidence"])
            metadata["student_roll"] = best_roll["value"]
            field_evidence["student_roll"] = {
                "value": best_roll["value"],
                "confidence": round(min(0.65, best_roll["confidence"]), 4),
                "page_number": best_roll["page_number"],
                "text": best_roll["text"],
                "candidates": sorted(distinct_rolls.keys()),
            }
        else:
            best_roll = next(iter(distinct_rolls.values()))
            metadata["student_roll"] = best_roll["value"]
            field_evidence["student_roll"] = {
                "value": best_roll["value"],
                "confidence": round(best_roll["confidence"], 4),
                "page_number": best_roll["page_number"],
                "text": best_roll["text"],
            }
            if best_roll["repaired"]:
                review_reasons.append("OCR_REPAIRED_IDENTIFIER")

    # 2. Names (Student & Faculty) using labels + spaCy NER fallback
    student_cands: list[dict[str, Any]] = []
    faculty_cands: list[dict[str, Any]] = []
    nlp = get_spacy_nlp()

    for page in pages[:5]:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])

        for m in _STUDENT_NAME_LABEL_RE.finditer(raw_text):
            name = _clean_person_name(m.group(1))
            if name:
                student_cands.append(
                    {
                        "value": name,
                        "confidence": 0.94,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

        for m in _FACULTY_LABEL_RE.finditer(raw_text):
            name = _clean_person_name(m.group(1))
            if name:
                faculty_cands.append(
                    {
                        "value": name,
                        "confidence": 0.94,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

        for m in _FACULTY_WITH_ID_RE.finditer(raw_text):
            name = _clean_person_name(m.group(1))
            if name and not any(c["value"] == name for c in student_cands):
                faculty_cands.append(
                    {
                        "value": name,
                        "confidence": 0.90,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

        for m in _HONORIFIC_FACULTY_RE.finditer(raw_text):
            name = _clean_person_name(m.group(1))
            if name:
                faculty_cands.append(
                    {
                        "value": name,
                        "confidence": 0.86 if page_num == 1 else 0.78,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

        # spaCy PERSON NER supporting fallback on page 1-2
        if page_num <= 2 and nlp is not None:
            doc_sp = nlp(raw_text[:8000])
            for ent in doc_sp.ents:
                if ent.label_ != "PERSON":
                    continue
                name = _clean_person_name(ent.text)
                if not name:
                    continue
                ctx_before = raw_text[max(0, ent.start_char - 45) : ent.start_char].lower()
                if any(tok in ctx_before for tok in ("prof", "dr", "supervisor", "investigator", "guide", "mentor", "inventor")):
                    faculty_cands.append(
                        {
                            "value": name,
                            "confidence": 0.76,
                            "page_number": page_num,
                            "text": _bound_excerpt(raw_text, ent.start_char, ent.end_char),
                        }
                    )
                elif any(tok in ctx_before for tok in ("student", "certify", "awarded", "submitted by", "intern", "roll")):
                    student_cands.append(
                        {
                            "value": name,
                            "confidence": 0.76,
                            "page_number": page_num,
                            "text": _bound_excerpt(raw_text, ent.start_char, ent.end_char),
                        }
                    )

    if student_cands:
        best_stu = max(student_cands, key=lambda c: c["confidence"])
        metadata["student_name"] = best_stu["value"]
        field_evidence["student_name"] = best_stu

    if faculty_cands:
        best_fac = max(faculty_cands, key=lambda c: c["confidence"])
        metadata["faculty_name"] = best_fac["value"]
        field_evidence["faculty_name"] = best_fac

    # 3. Dates (prefer category-specific labels; never fabricate day for month-only dates)
    date_cands: list[dict[str, Any]] = []
    preferred_date_labels = {
        "GRANT": ("sanction date", "dated", "issue date", "date"),
        "GRANT_SANCTION": ("sanction date", "dated", "issue date", "date"),
        "INTERNSHIP": ("completion date", "date of issue", "issue date", "dated", "date"),
        "PATENT": ("filing date", "publication date", "date"),
        "OFFICIAL_NOTICE": ("dated", "date of issue", "date"),
    }.get(category, ("date of issue", "issue date", "sanction date", "dated", "date"))

    for page in pages[:5]:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])

        for m in _DATE_LABELED_RE.finditer(raw_text):
            label_str = m.group(1).strip().lower()
            parsed, precision = _parse_date_candidate(m.group(2))
            if parsed:
                label_bonus = 0.05 if any(lbl in label_str for lbl in preferred_date_labels[:2]) else 0.0
                date_cands.append(
                    {
                        "value": parsed,
                        "precision": precision,
                        "confidence": min(0.98, 0.91 + label_bonus),
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

        for pat, base_conf in (
            (_DATE_ISO_RE, 0.86),
            (_DATE_DMY_RE, 0.84),
            (_DATE_TEXT_FULL_RE, 0.85),
            (_DATE_MONTH_ONLY_RE, 0.72),
        ):
            for m in pat.finditer(raw_text):
                parsed, precision = _parse_date_candidate(m.group(1))
                if parsed:
                    date_cands.append(
                        {
                            "value": parsed,
                            "precision": precision,
                            "confidence": base_conf if page_num == 1 else base_conf - 0.05,
                            "page_number": page_num,
                            "text": _bound_excerpt(raw_text, m.start(), m.end()),
                        }
                    )

    if date_cands:
        day_cands = [c for c in date_cands if c["precision"] == "DAY"]
        if day_cands:
            best_date = max(day_cands, key=lambda c: c["confidence"])
            unique_high_dates = {
                c["value"] for c in day_cands if c["confidence"] >= 0.90
            }
            if len(unique_high_dates) > 1:
                review_reasons.append("AMBIGUOUS_DATE")
            metadata["document_date"] = best_date["value"]
            field_evidence["document_date"] = best_date
        else:
            # Month-only date: never fabricate a day!
            best_month = max(date_cands, key=lambda c: c["confidence"])
            metadata["document_date"] = None
            metadata["document_date_partial"] = best_month["value"]
            metadata["document_date_precision"] = "MONTH"
            field_evidence["document_date"] = best_month
            review_reasons.append("MONTH_ONLY_DATE")

    # 4. Financial Amounts (Decimal, Indian formatting, sanctioned prioritized)
    amount_cands: list[dict[str, Any]] = []
    for page in pages[:6]:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])
        for m in _AMOUNT_RE.finditer(raw_text):
            label = (m.group(1) or "").strip().lower()
            currency = _normalize_currency(m.group(2))
            dec_str = _parse_decimal_amount(m.group(3), m.group(4))
            if not dec_str:
                continue
            conf = 0.82
            if any(k in label for k in ("sanction", "approved", "grant", "scholarship")):
                conf = 0.96
            elif any(k in label for k in ("requested", "estimated")):
                conf = 0.72
            elif label:
                conf = 0.89
            amount_cands.append(
                {
                    "value": dec_str,
                    "currency": currency,
                    "confidence": conf if page_num == 1 else conf - 0.04,
                    "page_number": page_num,
                    "text": _bound_excerpt(raw_text, m.start(), m.end()),
                }
            )

    if amount_cands:
        best_amt = max(amount_cands, key=lambda c: c["confidence"])
        high_amts = {c["value"] for c in amount_cands if c["confidence"] >= 0.92}
        if len(high_amts) > 1:
            review_reasons.append("CONFLICTING_AMOUNT")
        metadata["amount"] = best_amt["value"]
        metadata["currency"] = best_amt["currency"]
        field_evidence["amount"] = {
            "value": best_amt["value"],
            "currency": best_amt["currency"],
            "confidence": round(best_amt["confidence"], 4),
            "page_number": best_amt["page_number"],
            "text": best_amt["text"],
        }

    # 5. Reference Numbers (namespace-aware)
    ref_cands: list[dict[str, Any]] = []
    for page in pages[:5]:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])
        for ns, pat, conf in (
            ("GRANT", _GRANT_REF_RE, 0.96),
            ("PATENT", _PATENT_REF_RE, 0.95),
            ("DOI", _DOI_RE, 0.96),
            ("REF", _GENERAL_REF_RE, 0.90),
        ):
            for m in pat.finditer(raw_text):
                raw_val = next((g for g in m.groups() if g), None)
                if not raw_val:
                    continue
                val = re.sub(r"\s+", "", raw_val.strip().rstrip(".,;)"))
                if len(val) < 4:
                    continue
                cat_boost = 0.02 if (
                    (category in ("GRANT_SANCTION", "GRANT_UTILIZATION", "PROJECT_PROPOSAL", "RECURRING_GRANT") and ns == "GRANT")
                    or (category == "PATENT" and ns == "PATENT")
                    or (category == "RESEARCH_PAPER" and ns == "DOI")
                    or (category == "OFFICIAL_NOTICE" and val.upper().startswith("LTR-"))
                ) else 0.0
                # Discount incidental grant refs inside official correspondence
                cat_penalty = -0.08 if (category == "OFFICIAL_NOTICE" and ns == "GRANT") else 0.0
                ref_cands.append(
                    {
                        "value": val,
                        "namespace": ns,
                        "confidence": max(0.50, min(0.99, conf + cat_boost + cat_penalty)),
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

    if ref_cands:
        best_ref = max(ref_cands, key=lambda c: c["confidence"])
        metadata["reference_number"] = best_ref["value"]
        field_evidence["reference_number"] = best_ref

    # 6. Organization / Funding Agency
    org_cands: list[dict[str, Any]] = []
    for page in pages[:3]:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])
        for m in _ORG_LABELED_RE.finditer(raw_text):
            val = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;-")
            if 3 <= len(val) <= 75:
                org_cands.append(
                    {
                        "value": val,
                        "confidence": 0.92,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )
        for m in _AT_ORG_RE.finditer(raw_text):
            val = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;-")
            if 2 <= len(val) <= 65:
                org_cands.append(
                    {
                        "value": val,
                        "confidence": 0.90,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )
        if page_num == 1 and nlp is not None:
            doc_sp = nlp(raw_text[:6000])
            for ent in doc_sp.ents:
                if ent.label_ == "ORG":
                    val = re.sub(r"\s+", " ", ent.text).strip(" .,:;-")
                    if 3 <= len(val) <= 75 and val.casefold() not in _NAME_STOPWORDS:
                        org_cands.append(
                            {
                                "value": val,
                                "confidence": 0.74,
                                "page_number": page_num,
                                "text": _bound_excerpt(raw_text, ent.start_char, ent.end_char),
                            }
                        )

    if org_cands:
        best_org = max(org_cands, key=lambda c: c["confidence"])
        metadata["organization"] = best_org["value"]
        field_evidence["organization"] = best_org

    # 7. Project / Document Title
    title_cands: list[dict[str, Any]] = []
    for page in pages[:2]:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])
        for m in _TITLE_LABELED_RE.finditer(raw_text):
            val = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;-")
            if 6 <= len(val) <= 160:
                title_cands.append(
                    {
                        "value": val,
                        "confidence": 0.93,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

    if title_cands:
        best_title = max(title_cands, key=lambda c: c["confidence"])
        metadata["project_title"] = best_title["value"]
        field_evidence["project_title"] = best_title
    elif category in ("BT_PROJECT", "RESEARCH_PAPER", "PATENT", "PROJECT_PROPOSAL", "PHD_PROGRESS", "OFFICIAL_NOTICE"):
        # Fallback: first non-boilerplate substantive line on page 1
        p1_lines = [
            re.sub(r"\s+", " ", ln).strip()
            for ln in (pages[0].get("text") or "").splitlines()
            if ln.strip()
        ]
        for ln in p1_lines[:8]:
            low = ln.casefold()
            if (
                12 <= len(ln) <= 150
                and not any(
                    bad in low
                    for bad in (
                        "department of",
                        "institute of",
                        "university",
                        "page ",
                        "roll no",
                        "abstract",
                        "synthetic sample",
                        "not an official record",
                        "fictional data",
                    )
                )
                and sum(1 for c in ln if c.isalpha()) >= 8
            ):
                metadata["project_title"] = ln
                field_evidence["project_title"] = {
                    "value": ln,
                    "confidence": 0.75,
                    "page_number": 1,
                    "text": ln[:220],
                }
                break

    # 8. Extended dataset fields (separate namespaces: DOC, FAC, PRJ, Journal, Dept, Abstract)
    p1_raw = pages[0].get("text") or ""
    if m_doc := _DOC_REF_RE.search(p1_raw):
        val = m_doc.group(1).upper()
        metadata["document_reference"] = val
        field_evidence["document_reference"] = {
            "value": val,
            "confidence": 0.96,
            "page_number": 1,
            "text": _bound_excerpt(p1_raw, m_doc.start(), m_doc.end()),
        }
    if m_fac_id := _FACULTY_ID_RE.search(p1_raw):
        val = m_fac_id.group(1).upper()
        metadata["faculty_id"] = val
        field_evidence["faculty_id"] = {
            "value": val,
            "confidence": 0.96,
            "page_number": 1,
            "text": _bound_excerpt(p1_raw, m_fac_id.start(), m_fac_id.end()),
        }
    if m_prj := _PROJECT_REF_RE.search(p1_raw):
        val = m_prj.group(1).upper()
        metadata["project_reference"] = val
        field_evidence["project_reference"] = {
            "value": val,
            "confidence": 0.96,
            "page_number": 1,
            "text": _bound_excerpt(p1_raw, m_prj.start(), m_prj.end()),
        }
    if m_dept := _DEPARTMENT_RE.search(p1_raw):
        val = re.sub(r"\s+", " ", m_dept.group(1)).strip(" .,:;-")
        metadata["department"] = val
        field_evidence["department"] = {
            "value": val,
            "confidence": 0.92,
            "page_number": 1,
            "text": _bound_excerpt(p1_raw, m_dept.start(), m_dept.end()),
        }
    if m_jrn := _JOURNAL_RE.search(p1_raw):
        val = re.sub(r"\s+", " ", m_jrn.group(1)).strip(" .,:;-")
        metadata["journal_name"] = val
        field_evidence["journal_name"] = {
            "value": val,
            "confidence": 0.92,
            "page_number": 1,
            "text": _bound_excerpt(p1_raw, m_jrn.start(), m_jrn.end()),
        }
    if m_vi := _VOL_ISSUE_RE.search(p1_raw):
        metadata["volume"] = m_vi.group(1)
        metadata["issue"] = m_vi.group(2)
    if m_abs := _ABSTRACT_RE.search(p1_raw):
        val = re.sub(r"\s+", " ", m_abs.group(1)).strip()
        metadata["abstract"] = val[:400]
        field_evidence["abstract"] = {
            "value": metadata["abstract"],
            "confidence": 0.90,
            "page_number": 1,
            "text": _bound_excerpt(p1_raw, m_abs.start(), m_abs.end()),
        }

    # 9. Category-specific mandatory field review checks
    if category in ("INTERNSHIP", "SCHOLARSHIP", "BT_PROJECT", "MBA_RECORD") and not metadata["student_roll"]:
        review_reasons.append("MISSING_STUDENT_ROLL")
    if category in ("GRANT_SANCTION", "GRANT_UTILIZATION", "RECURRING_GRANT") and not metadata["reference_number"] and not metadata["amount"]:
        review_reasons.append("MISSING_GRANT_DETAILS")

    return metadata, field_evidence, review_reasons


# ---------------------------------------------------------------------------
# Module 4 — Independent Sensitivity & Confidentiality Detector
# ---------------------------------------------------------------------------

def detect_sensitivity(
    pages: list[dict[str, Any]],
    category_scores: dict[str, float] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Scan every page independently of classification to detect confidential/sensitive content.

    Never grants student access or clears confidentiality using high non-UFM classification scores.
    """
    flags: list[dict[str, Any]] = []
    review_reasons: list[str] = []

    if not pages:
        return {
            "sensitivity": "UNKNOWN",
            "sensitivity_flags": [],
            "review_reasons": ["SENSITIVITY_UNKNOWN"],
        }

    has_confidential = False
    has_restricted = False
    has_public = False
    any_ocr_failed = False
    ocr_confs: list[float] = []

    for page in pages:
        page_num = int(page["page_number"])
        raw_text = page.get("text") or ""
        if page.get("ocr_failed"):
            any_ocr_failed = True
        if page.get("method") == "OCR" and page.get("ocr_confidence") is not None:
            ocr_confs.append(float(page["ocr_confidence"]))

        for code, pat, severity in CONFIDENTIAL_PATTERNS:
            for m in pat.finditer(raw_text):
                has_confidential = True
                flags.append(
                    {
                        "code": code,
                        "severity": severity,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )
                break

        for code, pat, severity in RESTRICTED_PATTERNS:
            m = pat.search(raw_text)
            if m:
                has_restricted = True
                flags.append(
                    {
                        "code": code,
                        "severity": severity,
                        "page_number": page_num,
                        "text": _bound_excerpt(raw_text, m.start(), m.end()),
                    }
                )

        for _code, pat in PUBLIC_PATTERNS:
            if pat.search(raw_text):
                has_public = True

    top_cat = max(category_scores.items(), key=lambda kv: kv[1])[0] if category_scores else "UNKNOWN"
    avg_ocr = (sum(ocr_confs) / len(ocr_confs)) if ocr_confs else None

    if has_confidential or top_cat == "UFM":
        sensitivity = "CONFIDENTIAL"
        if any(f["code"] in ("UFM_EXPLICIT", "EXAM_MALPRACTICE", "DISCIPLINARY_ACTION") for f in flags) or top_cat == "UFM":
            review_reasons.append("CONFIDENTIAL_UFM_DETECTED")
        else:
            review_reasons.append("CONFIDENTIAL_CONTENT_DETECTED")
    elif any_ocr_failed or (avg_ocr is not None and avg_ocr < 0.50):
        # Fail closed when pages are unreadable or degraded
        sensitivity = "UNKNOWN"
        review_reasons.append("SENSITIVITY_UNKNOWN")
    elif has_restricted or (metadata and (metadata.get("student_roll") or metadata.get("student_name"))) or top_cat in ("INTERNSHIP", "SCHOLARSHIP", "BT_PROJECT", "MBA_RECORD"):
        sensitivity = "RESTRICTED"
    elif has_public and top_cat in ("RESEARCH_PAPER", "PATENT", "OFFICIAL_NOTICE"):
        sensitivity = "PUBLIC"
    elif top_cat == "UNKNOWN":
        sensitivity = "UNKNOWN"
        review_reasons.append("SENSITIVITY_UNKNOWN")
    else:
        sensitivity = "INTERNAL"

    # Deduplicate flags preserving order
    seen_flags: set[tuple[str, int]] = set()
    unique_flags: list[dict[str, Any]] = []
    for f in flags:
        k = (f["code"], f["page_number"])
        if k not in seen_flags:
            seen_flags.add(k)
            unique_flags.append(f)

    return {
        "sensitivity": sensitivity,
        "sensitivity_flags": unique_flags,
        "review_reasons": review_reasons,
    }


# ---------------------------------------------------------------------------
# Module 6 — Knowledge Graph Entity Extraction, Resolution & Linking
# ---------------------------------------------------------------------------

def _normalize_entity_name(name: str, entity_type: str) -> str:
    """Normalize entity names for matching (strip honorifics only in matching copy)."""
    norm = unicodedata.normalize("NFKC", name).casefold()
    if entity_type in ("FACULTY", "STUDENT", "PERSON"):
        norm = re.sub(r"\b(?:prof|dr|mr|ms|mrs|shri|smt)\.?\b", " ", norm)
    norm = re.sub(r"[^a-z0-9\s/-]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm


def _normalize_identifier(identifier: str | None) -> str | None:
    if not identifier:
        return None
    return re.sub(r"\s+", "", identifier.strip().upper())


def _infer_identifier_namespace(entity_type: str, identifier: str | None) -> str:
    if not identifier:
        return "NONE"
    if entity_type == "STUDENT":
        return "ROLL"
    if entity_type == "FACULTY":
        return "FACULTY_ID"
    if entity_type == "PROJECT":
        return "PROJECT_ID"
    if entity_type == "GRANT":
        return "GRANT"
    if entity_type == "PATENT":
        return "PATENT"
    if entity_type == "PAPER":
        return "DOI"
    return entity_type


def extract_entities(
    pages: list[dict[str, Any]],
    metadata: dict[str, Any],
    field_evidence: dict[str, dict[str, Any]],
    *,
    category: str = "UNKNOWN",
) -> list[dict[str, Any]]:
    """Extract grounded entity mentions with keys, identifiers, and exact page evidence."""
    mentions: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    counter = 1

    def _add_mention(
        *,
        entity_type: str,
        canonical_name: str,
        identifier: str | None,
        confidence: float,
        page_number: int,
        evidence: str,
        role_hint: str | None = None,
    ) -> None:
        nonlocal counter
        clean_name = re.sub(r"\s+", " ", canonical_name).strip()
        if not clean_name:
            return
        norm_name = _normalize_entity_name(clean_name, entity_type)
        norm_id = _normalize_identifier(identifier)
        dedup_key = (entity_type, norm_id or norm_name, role_hint or "")
        if dedup_key in seen:
            return
        seen.add(dedup_key)
        mentions.append(
            {
                "key": f"e{counter}",
                "type": entity_type,
                "canonical_name": clean_name,
                "normalized_name": norm_name,
                "identifier": norm_id,
                "identifier_namespace": _infer_identifier_namespace(entity_type, norm_id),
                "confidence": round(max(0.0, min(1.0, float(confidence))), 4),
                "page_number": max(1, int(page_number)),
                "evidence": evidence[:220],
                "role_hint": role_hint,
            }
        )
        counter += 1

    # Student entity from metadata
    stu_name = metadata.get("student_name")
    stu_roll = metadata.get("student_roll")
    if stu_name or stu_roll:
        ev_stu = field_evidence.get("student_roll") or field_evidence.get("student_name") or {}
        _add_mention(
            entity_type="STUDENT",
            canonical_name=stu_name or stu_roll,
            identifier=stu_roll,
            confidence=float(ev_stu.get("confidence", 0.85)),
            page_number=int(ev_stu.get("page_number", 1)),
            evidence=str(ev_stu.get("text") or f"{stu_name or ''} {stu_roll or ''}".strip()),
            role_hint="student",
        )

    # Faculty entity from metadata (preserve FAC-XXX namespace if present)
    fac_name = metadata.get("faculty_name")
    fac_id = metadata.get("faculty_id")
    if fac_name or fac_id:
        ev_fac = field_evidence.get("faculty_name") or field_evidence.get("faculty_id") or {}
        fac_txt = str(ev_fac.get("text") or fac_name or fac_id)
        role_hint = "faculty"
        if re.search(r"\b(?:principal\s+investigator|co-?pi)\b", fac_txt, re.I):
            role_hint = "pi"
        elif re.search(r"\b(?:supervis\w*|guide|guided|guidance|mentor)\b", fac_txt, re.I):
            role_hint = "supervisor"
        elif re.search(r"\binventor\b", fac_txt, re.I):
            role_hint = "inventor"
        _add_mention(
            entity_type="FACULTY",
            canonical_name=fac_name or fac_id,
            identifier=fac_id,
            confidence=float(ev_fac.get("confidence", 0.85)),
            page_number=int(ev_fac.get("page_number", 1)),
            evidence=fac_txt,
            role_hint=role_hint,
        )

    # Organization entity
    org_name = metadata.get("organization")
    if org_name:
        ev_org = field_evidence.get("organization") or {}
        _add_mention(
            entity_type="ORGANIZATION",
            canonical_name=org_name,
            identifier=None,
            confidence=float(ev_org.get("confidence", 0.82)),
            page_number=int(ev_org.get("page_number", 1)),
            evidence=str(ev_org.get("text") or org_name),
            role_hint="organization",
        )

    # Project entity (preserve PRJ-XXX namespace if present)
    proj_title = metadata.get("project_title")
    proj_ref = metadata.get("project_reference")
    if (proj_title or proj_ref) and category in (
        "GRANT_SANCTION",
        "GRANT_UTILIZATION",
        "PROJECT_PROPOSAL",
        "SUPERVISION_REGISTER",
        "PHD_PROGRESS",
        "BT_PROJECT",
        "PATENT",
        "RESEARCH_PAPER",
        "UNKNOWN",
    ):
        ev_proj = field_evidence.get("project_title") or field_evidence.get("project_reference") or {}
        _add_mention(
            entity_type="PROJECT",
            canonical_name=proj_title or f"Project {proj_ref}",
            identifier=proj_ref,
            confidence=float(ev_proj.get("confidence", 0.84)),
            page_number=int(ev_proj.get("page_number", 1)),
            evidence=str(ev_proj.get("text") or proj_title or proj_ref),
            role_hint="project",
        )

    # Category-specific primary document entities (GRANT, PATENT, PAPER)
    ref_num = metadata.get("reference_number")
    ev_ref = field_evidence.get("reference_number") or {}
    if (
        (category == "GRANT_SANCTION" and ref_num)
        or (category in ("GRANT_UTILIZATION", "PROJECT_PROPOSAL", "RECURRING_GRANT") and ref_num and ev_ref.get("namespace") == "GRANT")
    ):
        _add_mention(
            entity_type="GRANT",
            canonical_name=f"Grant {ref_num}",
            identifier=ref_num,
            confidence=float(ev_ref.get("confidence", 0.90)),
            page_number=int(ev_ref.get("page_number", 1)),
            evidence=str(ev_ref.get("text") or ref_num),
            role_hint="grant",
        )
    elif category == "PATENT":
        pat_title = proj_title or (f"Patent {ref_num}" if ref_num else None)
        if pat_title:
            _add_mention(
                entity_type="PATENT",
                canonical_name=pat_title,
                identifier=ref_num,
                confidence=float((ev_ref or field_evidence.get("project_title") or {}).get("confidence", 0.85)),
                page_number=int((ev_ref or field_evidence.get("project_title") or {}).get("page_number", 1)),
                evidence=str((ev_ref or field_evidence.get("project_title") or {}).get("text") or pat_title),
                role_hint="patent",
            )
    elif category == "RESEARCH_PAPER":
        paper_title = proj_title or (f"Paper {ref_num}" if ref_num else None)
        if paper_title:
            _add_mention(
                entity_type="PAPER",
                canonical_name=paper_title,
                identifier=ref_num if (ev_ref.get("namespace") == "DOI") else None,
                confidence=float((field_evidence.get("project_title") or ev_ref or {}).get("confidence", 0.84)),
                page_number=int((field_evidence.get("project_title") or ev_ref or {}).get("page_number", 1)),
                evidence=str((field_evidence.get("project_title") or ev_ref or {}).get("text") or paper_title),
                role_hint="paper",
            )

    # Scan pages for explicit grant acknowledgments and multi-author/inventor mentions
    for page in pages:
        raw_text = page.get("text") or ""
        page_num = int(page["page_number"])
        for m in _GRANT_REF_RE.finditer(raw_text):
            g_id = _normalize_identifier(m.group(1))
            if g_id and not (category == "GRANT_SANCTION" and g_id == _normalize_identifier(ref_num)):
                _add_mention(
                    entity_type="GRANT",
                    canonical_name=f"Grant {g_id}",
                    identifier=g_id,
                    confidence=0.92,
                    page_number=page_num,
                    evidence=_bound_excerpt(raw_text, m.start(), m.end()),
                    role_hint="acknowledged_grant",
                )

        if page_num <= 2 and category in ("RESEARCH_PAPER", "PATENT", "GRANT_SANCTION", "BT_PROJECT"):
            for m in _HONORIFIC_FACULTY_RE.finditer(raw_text):
                extra_fac = _clean_person_name(m.group(1))
                if extra_fac and extra_fac != fac_name:
                    ctx_window = raw_text[max(0, m.start() - 40) : min(len(raw_text), m.end() + 40)].casefold()
                    role = "inventor" if "inventor" in ctx_window else (
                        "supervisor" if any(k in ctx_window for k in ("supervis", "guide", "mentor")) else (
                            "pi" if "principal investigator" in ctx_window else "faculty"
                        )
                    )
                    _add_mention(
                        entity_type="FACULTY",
                        canonical_name=extra_fac,
                        identifier=None,
                        confidence=0.84,
                        page_number=page_num,
                        evidence=_bound_excerpt(raw_text, m.start(), m.end()),
                        role_hint=role,
                    )

        # Explicit keyword / topic extraction
        kw_match = re.search(r"\bKeywords\s*[:\-]\s*([^\n]{5,180})", raw_text, re.I)
        if kw_match and page_num <= 2:
            raw_topics = [t.strip(" .;") for t in re.split(r"[,;]", kw_match.group(1)) if t.strip()]
            for topic in raw_topics[:4]:
                if 3 <= len(topic) <= 50:
                    _add_mention(
                        entity_type="TOPIC",
                        canonical_name=topic,
                        identifier=None,
                        confidence=0.78,
                        page_number=page_num,
                        evidence=_bound_excerpt(raw_text, kw_match.start(), kw_match.end()),
                        role_hint="topic",
                    )

    return mentions


def _types_compatible(m_type: str, c_type: str) -> bool:
    if m_type == c_type:
        return True
    person_types = {"STUDENT", "FACULTY", "PERSON"}
    return m_type in person_types and c_type in person_types


_CORROBORATION_STOPWORDS = {
    "lab",
    "labs",
    "department",
    "university",
    "institute",
    "college",
    "school",
    "center",
    "centre",
    "research",
    "project",
    "engineering",
    "science",
    "technology",
    "india",
    "pvt",
    "ltd",
    "the",
    "and",
    "for",
    "with",
}


def _resolve_single_mention(
    mention: dict[str, Any],
    candidates: list[dict[str, Any]],
    metadata: dict[str, Any],
) -> tuple[str | None, str, float]:
    """Resolve one mention against backend candidates.

    Returns (existing_id, status, confidence).
    """
    m_type = str(mention.get("type", "")).upper()
    m_id = _normalize_identifier(mention.get("identifier"))
    m_ns = mention.get("identifier_namespace") or _infer_identifier_namespace(m_type, m_id)
    m_norm = mention.get("normalized_name") or _normalize_entity_name(
        str(mention.get("canonical_name", "")), m_type
    )
    base_conf = float(mention.get("confidence", 0.75))

    if not candidates:
        status = "CONFIRMED" if (m_id and base_conf >= 0.85) else "SUGGESTED"
        if m_type in ("ORGANIZATION", "PROJECT") and base_conf >= 0.88:
            status = "CONFIRMED"
        return None, status, base_conf

    # Corroborating context tokens from current document (excluding generic boilerplate words)
    corroboration_tokens = set()
    for val in (metadata.get("organization"), metadata.get("project_title"), metadata.get("reference_number")):
        if val:
            corroboration_tokens.update(
                tok
                for tok in re.findall(r"[a-z0-9]{3,}", str(val).casefold())
                if tok not in _CORROBORATION_STOPWORDS
            )

    best_cand_id: str | None = None
    best_status = "CONFIRMED" if (m_id and base_conf >= 0.85) else "SUGGESTED"
    best_score = 0.0

    for cand in candidates:
        c_id_raw = cand.get("id")
        if not c_id_raw:
            continue
        c_type = str(cand.get("type", "")).upper()
        if not _types_compatible(m_type, c_type):
            continue

        c_ident = _normalize_identifier(cand.get("identifier"))
        c_ns = _infer_identifier_namespace(c_type, c_ident)
        c_norm = cand.get("normalized_name") or _normalize_entity_name(
            str(cand.get("canonical_name", "")), c_type
        )
        c_ctx = str(cand.get("context") or "").casefold()

        # 1. Exact authoritative identifier match in compatible namespace
        if m_id and c_ident and m_ns == c_ns and m_id == c_ident:
            # Verify corroborating name similarity or non-conflicting identity
            name_sim = fuzz.token_set_ratio(m_norm, c_norm) if (m_norm and c_norm) else 100.0
            if m_type in ("STUDENT", "FACULTY", "PERSON") and m_norm and c_norm and name_sim < 60.0 and m_norm != m_id.casefold():
                # Same roll number but completely different name -> do not blindly confirm
                return str(c_id_raw), "SUGGESTED", min(base_conf, 0.75)
            return str(c_id_raw), "CONFIRMED", max(base_conf, 0.95)

        # If both have identifiers in the same namespace and they differ -> distinct entities!
        if m_id and c_ident and m_ns == c_ns and m_id != c_ident:
            continue

        # 2. Name matching (requires corroborating context for people; never merge on name alone)
        if not m_norm or not c_norm:
            continue
        sim = fuzz.token_set_ratio(m_norm, c_norm)
        if sim < 90.0:
            continue

        has_corroboration = any(tok in c_ctx for tok in corroboration_tokens) if c_ctx else False
        if m_type in ("STUDENT", "FACULTY", "PERSON"):
            if has_corroboration and m_type == c_type:
                if sim > best_score:
                    best_score = sim
                    best_cand_id = str(c_id_raw)
                    best_status = "SUGGESTED"
        else:
            # Non-person entities (e.g. ORGANIZATION, PROJECT) with exact/near-exact name + context
            if sim >= 95.0 and (has_corroboration or m_norm == c_norm):
                if sim > best_score:
                    best_score = sim
                    best_cand_id = str(c_id_raw)
                    best_status = "SUGGESTED"

    if best_cand_id is not None:
        return best_cand_id, best_status, min(base_conf, 0.84)

    status = "CONFIRMED" if (m_id and base_conf >= 0.85) else "SUGGESTED"
    return None, status, base_conf


def build_links(
    mentions: list[dict[str, Any]],
    metadata: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Resolve extracted entities against backend candidates and infer evidence-backed relationships."""
    entities: list[dict[str, Any]] = []
    key_to_entity: dict[str, dict[str, Any]] = {}

    for idx, mention in enumerate(mentions, start=1):
        key = str(mention.get("key") or f"e{idx}")
        m_type = str(mention.get("type", "PERSON")).upper()
        canon = str(mention.get("canonical_name") or "").strip()
        if not canon:
            continue
        norm_name = str(mention.get("normalized_name") or _normalize_entity_name(canon, m_type))
        ident = _normalize_identifier(mention.get("identifier"))

        existing_id, status, conf = _resolve_single_mention(mention, candidates or [], metadata or {})
        ent_obj = {
            "key": key,
            "type": m_type,
            "canonical_name": canon,
            "normalized_name": norm_name,
            "identifier": ident,
            "existing_id": existing_id,
            "confidence": round(max(0.0, min(1.0, conf)), 4),
            "status": status,
            "page_number": max(1, int(mention.get("page_number", 1))),
            "evidence": str(mention.get("evidence") or canon)[:220],
        }
        entities.append(ent_obj)
        key_to_entity[key] = ent_obj

    # Keep role hints accessible by key without polluting output entity schema
    role_hints: dict[str, str] = {
        str(m.get("key") or f"e{idx}"): str(m.get("role_hint") or "")
        for idx, m in enumerate(mentions, start=1)
    }

    by_type: dict[str, list[dict[str, Any]]] = {}
    for ent in entities:
        by_type.setdefault(ent["type"], []).append(ent)

    relationships: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()

    def _add_edge(
        src: dict[str, Any],
        tgt: dict[str, Any],
        rel_type: str,
        rule_reliability: float,
        evidence: str,
        page_number: int,
        *,
        force_suggested: bool = False,
    ) -> None:
        if src["key"] == tgt["key"]:
            return
        edge_id = (src["key"], tgt["key"], rel_type)
        if edge_id in seen_edges:
            return
        conf = round(
            max(0.0, min(1.0, min(src["confidence"], tgt["confidence"], rule_reliability))),
            4,
        )
        status = "SUGGESTED" if (force_suggested or conf < 0.85) else "CONFIRMED"
        seen_edges.add(edge_id)
        relationships.append(
            {
                "source_key": src["key"],
                "target_key": tgt["key"],
                "relation_type": rel_type,
                "confidence": conf,
                "status": status,
                "page_number": max(1, int(page_number)),
                "evidence": evidence[:220],
            }
        )

    grants = by_type.get("GRANT", [])
    projects = by_type.get("PROJECT", [])
    orgs = by_type.get("ORGANIZATION", [])
    faculties = by_type.get("FACULTY", [])
    students = by_type.get("STUDENT", [])
    papers = by_type.get("PAPER", [])
    patents = by_type.get("PATENT", [])
    topics = by_type.get("TOPIC", [])

    # 1. GRANT -> PROJECT (FUNDS) & GRANT -> ORGANIZATION (AWARDED_BY)
    primary_grants = [g for g in grants if role_hints.get(g["key"]) == "grant"]
    ack_grants = [g for g in grants if role_hints.get(g["key"]) == "acknowledged_grant"]

    for grant in primary_grants:
        for proj in projects:
            _add_edge(
                grant,
                proj,
                "FUNDS",
                0.92,
                f"{grant['evidence']} | {proj['evidence']}",
                proj["page_number"],
            )
        for org in orgs:
            _add_edge(
                grant,
                org,
                "AWARDED_BY",
                0.92,
                f"{grant['evidence']} | {org['evidence']}",
                org["page_number"],
            )

    # 2. FACULTY relationships (LEADS, SUPERVISES, AUTHORED, INVENTED)
    for fac in faculties:
        hint = role_hints.get(fac["key"], "")
        fac_ev_low = fac["evidence"].casefold()
        for proj in projects:
            if hint == "pi" or "principal investigator" in fac_ev_low or "project lead" in fac_ev_low:
                _add_edge(fac, proj, "LEADS", 0.92, fac["evidence"], fac["page_number"])
            elif hint == "supervisor" or any(k in fac_ev_low for k in ("supervis", "guide", "mentor")):
                _add_edge(fac, proj, "SUPERVISES", 0.90, fac["evidence"], fac["page_number"])
        for stu in students:
            if hint == "supervisor" or any(k in fac_ev_low for k in ("supervis", "guide", "mentor")):
                _add_edge(fac, stu, "SUPERVISES", 0.90, fac["evidence"], fac["page_number"])
        for paper in papers:
            _add_edge(fac, paper, "AUTHORED", 0.88, fac["evidence"], fac["page_number"])
        for pat in patents:
            if hint == "inventor" or "inventor" in fac_ev_low:
                _add_edge(fac, pat, "INVENTED", 0.92, fac["evidence"], fac["page_number"])

    # 3. PAPER -> GRANT (ACKNOWLEDGES_GRANT)
    for paper in papers:
        for grant in ack_grants:
            _add_edge(
                paper,
                grant,
                "ACKNOWLEDGES_GRANT",
                0.92,
                grant["evidence"],
                grant["page_number"],
            )

    # 4. STUDENT -> PROJECT (WORKED_ON) & STUDENT -> ORGANIZATION (INTERNED_AT)
    for stu in students:
        for proj in projects:
            _add_edge(
                stu,
                proj,
                "WORKED_ON",
                0.90,
                f"{stu['evidence']} | {proj['evidence']}",
                stu["page_number"],
            )
        for org in orgs:
            if any(k in (org["evidence"] + " " + stu["evidence"]).casefold() for k in ("intern", "training", "certificate", "company")):
                _add_edge(
                    stu,
                    org,
                    "INTERNED_AT",
                    0.91,
                    f"{stu['evidence']} | {org['evidence']}",
                    org["page_number"],
                )

    # 5. PROJECT/PAPER -> TOPIC (RELATED_TO — always SUGGESTED)
    for topic in topics:
        for container in papers + projects:
            _add_edge(
                container,
                topic,
                "RELATED_TO",
                0.78,
                topic["evidence"],
                topic["page_number"],
                force_suggested=True,
            )

    return {
        "entities": entities,
        "relationships": relationships,
    }


# ---------------------------------------------------------------------------
# Result Assembly, Validation, and Main Orchestration
# ---------------------------------------------------------------------------

def _to_json_safe(obj: Any) -> Any:
    """Recursively convert NumPy/Decimal/tuple values into JSON-safe native Python types."""
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise IntelligenceError(ERROR_MODEL_UNAVAILABLE, "Non-finite float encountered in result.")
        return obj
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        val = float(obj)
        if not math.isfinite(val):
            raise IntelligenceError(ERROR_MODEL_UNAVAILABLE, "Non-finite numpy float encountered.")
        return val
    if isinstance(obj, np.ndarray):
        return [_to_json_safe(x) for x in obj.tolist()]
    if isinstance(obj, Decimal):
        return f"{obj:.2f}"
    if isinstance(obj, dict):
        return {str(k): _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_json_safe(v) for v in obj]
    return str(obj)


_UUID_STEM_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)


def _derive_title(
    path: str | Path,
    classification: dict[str, Any],
    metadata: dict[str, Any],
    pages: list[dict[str, Any]] | None = None,
) -> str:
    """Choose a clean human-readable document title without inventing personal metadata."""
    if metadata.get("project_title"):
        return str(metadata["project_title"])[:160]
    cat_label = CATEGORY_TAXONOMY.get(classification["category"], {}).get("label", "Document")
    if metadata.get("reference_number"):
        return f"{cat_label} ({metadata['reference_number']})"[:160]
    if metadata.get("organization") and classification["category"] == "INTERNSHIP":
        return f"{cat_label} - {metadata['organization']}"[:160]
    if classification["category"] != "UNKNOWN":
        return cat_label
    if metadata.get("document_reference"):
        return f"Document ({metadata['document_reference']})"[:160]
    if pages:
        for ln in (pages[0].get("text") or "").splitlines():
            clean_ln = re.sub(r"\s+", " ", ln).strip()
            low = clean_ln.casefold()
            if (
                8 <= len(clean_ln) <= 140
                and not any(
                    bad in low
                    for bad in (
                        "synthetic sample",
                        "not an official record",
                        "meridian institute",
                        "department of",
                        "fictional data",
                    )
                )
                and sum(1 for c in clean_ln if c.isalpha()) >= 6
            ):
                return clean_ln[:140]
    stem = Path(path).stem[:120]
    if stem and not _UUID_STEM_RE.fullmatch(stem):
        return stem
    return "Untitled Document"


def assemble_result(
    path: str | Path,
    pages: list[dict[str, Any]],
    classification: dict[str, Any],
    metadata: dict[str, Any],
    field_evidence: dict[str, dict[str, Any]],
    extraction_reasons: list[str],
    sensitivity_info: dict[str, Any],
    embeddings: list[dict[str, Any]],
    graph: dict[str, Any],
) -> dict[str, Any]:
    """Combine pipeline stage outputs into the exact shared result contract."""
    reasons: list[str] = []
    seen_reasons: set[str] = set()

    def _add_reason(r: str) -> None:
        if r and r not in seen_reasons:
            seen_reasons.add(r)
            reasons.append(r)

    for r in classification.get("review_reasons", []):
        _add_reason(r)
    for r in extraction_reasons:
        _add_reason(r)
    for r in sensitivity_info.get("review_reasons", []):
        _add_reason(r)

    category = classification["category"]
    group = classification["group"]
    sensitivity = sensitivity_info["sensitivity"]

    if group == "STUDENT" or category in ("INTERNSHIP", "SCHOLARSHIP", "BT_PROJECT"):
        roll_ev = field_evidence.get("student_roll") or {}
        roll_conf = float(roll_ev.get("confidence", 0.0)) if metadata.get("student_roll") else 0.0
        if not metadata.get("student_roll") or roll_conf < 0.85 or "CONFLICTING_STUDENT_ROLL" in reasons:
            _add_reason("STUDENT_OWNER_CONFIRMATION")

    # Never allow READY if sensitivity is unknown/confidential, category is unknown,
    # or any review reason exists.
    status = (
        "READY"
        if (
            not reasons
            and category != "UNKNOWN"
            and sensitivity not in ("UNKNOWN", "CONFIDENTIAL")
            and classification.get("status") == "READY"
        )
        else "NEEDS_REVIEW"
    )

    clean_pages = [
        {
            "page_number": int(p["page_number"]),
            "text": str(p.get("text") or ""),
            "ocr_confidence": (
                None if p.get("ocr_confidence") is None else round(float(p["ocr_confidence"]), 4)
            ),
            "method": str(p.get("method", "OCR")),
        }
        for p in pages
    ]

    result = {
        "category": category,
        "group": group,
        "classification_score": float(classification["classification_score"]),
        "category_scores": dict(classification["category_scores"]),
        "classification_evidence": list(classification["classification_evidence"]),
        "sensitivity": sensitivity,
        "sensitivity_flags": list(sensitivity_info["sensitivity_flags"]),
        "status": status,
        "review_reasons": reasons,
        "title": _derive_title(path, classification, metadata, pages),
        "metadata": metadata,
        "field_evidence": field_evidence,
        "pages": clean_pages,
        "embeddings": embeddings,
        "entities": graph.get("entities", []),
        "relationships": graph.get("relationships", []),
    }
    return _to_json_safe(result)


def validate_result(result: dict[str, Any]) -> None:
    """Validate result contract invariants before returning to backend worker."""
    if result["category"] not in CATEGORY_TAXONOMY:
        raise IntelligenceError(ERROR_INVALID_FILE, f"Unknown category '{result['category']}'.")
    if result["group"] not in VALID_GROUPS:
        raise IntelligenceError(ERROR_INVALID_FILE, f"Invalid group '{result['group']}'.")
    if result["sensitivity"] not in VALID_SENSITIVITIES:
        raise IntelligenceError(ERROR_INVALID_FILE, f"Invalid sensitivity '{result['sensitivity']}'.")
    if result["status"] not in VALID_STATUSES:
        raise IntelligenceError(ERROR_INVALID_FILE, f"Invalid status '{result['status']}'.")

    pages = result.get("pages", [])
    if not pages:
        raise IntelligenceError(ERROR_NO_READABLE_TEXT, "Result contains zero pages.")
    max_page = len(pages)
    for idx, p in enumerate(pages, start=1):
        if p["page_number"] != idx:
            raise IntelligenceError(ERROR_INVALID_FILE, "Page numbers must be sequential 1-based.")
        if p["method"] not in ("DIGITAL", "OCR"):
            raise IntelligenceError(ERROR_INVALID_FILE, f"Invalid page method '{p['method']}'.")
        if p["method"] == "DIGITAL" and p["ocr_confidence"] is not None:
            raise IntelligenceError(ERROR_INVALID_FILE, "DIGITAL page ocr_confidence must be None.")
        if p["ocr_confidence"] is not None and not (0.0 <= p["ocr_confidence"] <= 1.0):
            raise IntelligenceError(ERROR_INVALID_FILE, "ocr_confidence out of [0, 1] bounds.")

    for emb in result.get("embeddings", []):
        if not (1 <= emb["page_number"] <= max_page):
            raise IntelligenceError(ERROR_INVALID_FILE, "Embedding page_number out of range.")
        vec = emb["embedding"]
        if len(vec) != EMBEDDING_DIM or not all(isinstance(v, float) and math.isfinite(v) for v in vec):
            raise IntelligenceError(ERROR_MODEL_UNAVAILABLE, "Invalid embedding vector in result.")

    entity_keys = set()
    for ent in result.get("entities", []):
        entity_keys.add(ent["key"])
        if not (1 <= ent["page_number"] <= max_page):
            raise IntelligenceError(ERROR_INVALID_FILE, "Entity page_number out of range.")
        if not (0.0 <= ent["confidence"] <= 1.0):
            raise IntelligenceError(ERROR_INVALID_FILE, "Entity confidence out of bounds.")

    for rel in result.get("relationships", []):
        if rel["source_key"] not in entity_keys or rel["target_key"] not in entity_keys:
            raise IntelligenceError(ERROR_INVALID_FILE, "Relationship references unknown entity key.")
        if rel["status"] not in VALID_LINK_STATUSES:
            raise IntelligenceError(ERROR_INVALID_FILE, "Invalid relationship status.")
        if not (1 <= rel["page_number"] <= max_page):
            raise IntelligenceError(ERROR_INVALID_FILE, "Relationship page_number out of range.")

    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise IntelligenceError(ERROR_INVALID_FILE, f"Result is not strictly JSON-compatible: {exc}") from exc


def process_document(
    path: str,
    progress: Callable[[str, int], None],
    candidates: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
) -> dict[str, Any]:
    """Run the full offline Document Intelligence pipeline on a single file."""
    t_start = time.monotonic()

    progress("VALIDATING", 5)
    pages = read_pages(path, progress=progress)

    progress("CLASSIFYING", 60)
    classification = classify(pages)

    progress("EXTRACTING", 65)
    metadata, field_evidence, extraction_reasons = extract_metadata(
        pages, classification["category"]
    )
    sensitivity_info = detect_sensitivity(
        pages, classification["category_scores"], metadata
    )
    progress("EXTRACTING", 72)
    mentions = extract_entities(
        pages,
        metadata,
        field_evidence,
        category=classification["category"],
    )
    progress("EXTRACTING", 75)

    progress("EMBEDDING", 76)
    embeddings = embed_pages(pages, progress=progress)
    progress("EMBEDDING", 85)

    progress("LINKING", 86)
    candidate_list = candidates(mentions) if candidates is not None else []
    graph = build_links(mentions, metadata, candidate_list)

    result = assemble_result(
        path,
        pages,
        classification,
        metadata,
        field_evidence,
        extraction_reasons,
        sensitivity_info,
        embeddings,
        graph,
    )
    validate_result(result)
    progress("LINKING", 95)

    elapsed = time.monotonic() - t_start
    logger.info(
        "Processed document pages=%d category=%s sensitivity=%s status=%s duration_s=%.3f",
        len(pages),
        result["category"],
        result["sensitivity"],
        result["status"],
        elapsed,
    )
    return result


__all__ = [
    "CATEGORY_RULES",
    "CATEGORY_TAXONOMY",
    "EMBEDDING_DIM",
    "ERROR_ENCRYPTED_PDF",
    "ERROR_INVALID_FILE",
    "ERROR_MODEL_UNAVAILABLE",
    "ERROR_NO_READABLE_TEXT",
    "ERROR_OCR_TIMEOUT",
    "IntelligenceError",
    "assemble_result",
    "build_links",
    "classify",
    "detect_sensitivity",
    "embed_pages",
    "embed_query",
    "extract_entities",
    "extract_metadata",
    "process_document",
    "read_pages",
    "register_category",
    "validate_result",
]
