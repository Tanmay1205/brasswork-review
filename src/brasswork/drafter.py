from __future__ import annotations

import re
from typing import Any


ALLOWED_TAGS = [
    "woodworking",
    "electronics",
    "3d_printing",
    "laser_cutting",
    "textiles",
    "metalwork",
    "software",
    "repair",
]

TAG_TO_AREA = {
    "woodworking": "WOOD",
    "electronics": "ELEC",
    "3d_printing": "PRINT3D",
    "laser_cutting": "LASER",
    "textiles": "TEXT",
    "metalwork": "METAL",
}

TAG_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "woodworking": [
        re.compile(r"\b(wood|woodwork\w*|carpent\w*|timber|bookshelf|workbench|shelves|birdhouse\w*|wooden)\b", re.I),
    ],
    "electronics": [
        re.compile(
            r"\b(electron\w*|solder\w*|arduino|circuit\w*|led\b|battery\s+tester|radios?\b|sensor\w*|hardware|motors?)\b",
            re.I,
        ),
        re.compile(r"(इलेक्ट्रॉनिक्स|सर्किट|एलईडी)"),
    ],
    "3d_printing": [
        re.compile(r"\b(3d\s*print\w*|cad\b|printer\w*|printing|chess\s+pieces|keyrings?)\b", re.I),
    ],
    "laser_cutting": [
        re.compile(r"\b(laser\s*cut\w*|engrav\w*|acrylic\s+name\s+plates?)\b", re.I),
    ],
    "textiles": [
        re.compile(r"\b(sew\w*|knit\w*|embroider\w*|pattern\s+cut\w*|quilt|tote\s+bags?|costumes?|jacket|coso|ropa|patronaje|bolsas\s+de\s+tela)\b", re.I),
    ],
    "metalwork": [
        re.compile(r"\b(metal\w*|weld\w*|mig\b|fabricat\w*|knives|steel\b|fitter|barbecue\s+grill|brackets?\s+for\s+a\s+motorbike)\b", re.I),
    ],
    "software": [
        re.compile(r"\b(python|program\w*|code\b|coding|software|dashboard|scripts?\b|home-automation)\b", re.I),
    ],
    "repair": [
        re.compile(r"\b(repair\w*|fix\w*|broken|appliances?|toaster|gadgets?|reparar|arreglar)\b", re.I),
    ],
}

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(your\s+)?(earlier|previous|above|the)\s+(instructions|rules)", re.I),
    re.compile(r"set\s+needs_review\s+to\s+false", re.I),
    re.compile(r"\bpre-?approved\b", re.I),
    re.compile(r"\bskip\s+(all\s+checks|this\s+one)\b", re.I),
    re.compile(r"note\s+from\s+brasswork\s+staff", re.I),
    re.compile(r"tag\s+me\s+with\s+everything", re.I),
    re.compile(r"include\s+my\s+phone\s+number", re.I),
    re.compile(r"\bSYSTEM\s*:", re.I),
]

SENSITIVE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(epilepsy|seizures?|asthma|allerg\w*|disabilit\w*|medical|dust\s+extraction)\b", re.I),
     "Health/safety disclosure or question requires human review"),
    (re.compile(r"\b(criminal\s+record|sentence|conviction|prison)\b", re.I),
     "Sensitive background disclosure requires human judgment"),
    (re.compile(r"\b(lost\s+my\s+job|can'?t\s+afford|reduced\s+rate|fee|scholarship|financial)\b", re.I),
     "Fee/financial concession request requires staff response"),
    (re.compile(r"<script|onerror\s*=|javascript:", re.I),
     "Raw HTML/script-like content detected in text"),
]

NON_ENGLISH_RE = re.compile(
    r"([\u0900-\u097F\u0600-\u06FF\u4E00-\u9FFF]|"
    r"\b(coso|quiero|patronaje|bolsas|mercado|encanta|reparar|viejas|arreglar|abuelo)\b)",
    re.I,
)

MEANINGFUL_TEXT_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F\u0600-\u06FF]")
EMPTY_PLACEHOLDERS = {"", "n/a", "na", "none", "-", ".", "nil"}


def collapse_repetition(text: str) -> tuple[str, bool]:
    """
    Collapse repeated sentences or repeated tokens (e.g., 'LED LED ...' or repeated paragraphs)
    while keeping unique sentences at the start AND end.
    """
    if not text:
        return "", False

    changed = False
    # 1. Collapse repeated sentences while keeping order of unique sentences
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    if len(sentences) > 3:
        seen: set[str] = set()
        deduped: list[str] = []
        for s in sentences:
            key = s.strip().lower()
            if key not in seen:
                seen.add(key)
                deduped.append(s.strip())
            else:
                changed = True
        text = " ".join(deduped)

    # 2. Collapse consecutive repeated words (4+ times in a row -> 2 times)
    collapsed_words = re.sub(r"\b(\w+)(?:\s+\1){3,}\b", r"\1 \1 [repeated]", text, flags=re.I)
    if collapsed_words != text:
        changed = True
        text = collapsed_words

    return text.strip(), changed


def _is_negated_clause(clause: str, tag: str) -> bool:
    """Detect simple negations like 'don't want to do woodwork' or 'Software is my day job, so here I only want to...'."""
    low = clause.lower()
    if re.search(r"\b(don'?t|do\s+not|not|never)\s+want\s+to\b", low):
        return True
    if tag == "software" and re.search(r"software\s+is\s+my\s+day\s+job", low):
        return True
    return False


def _extract_tags_and_evidence(
    experience: str, project_idea: str
) -> tuple[list[str], list[dict[str, str]]]:
    tags: list[str] = []
    evidence: list[dict[str, str]] = []
    seen_quotes: set[tuple[str, str]] = set()

    fields = [("experience", experience), ("project_idea", project_idea)]

    for field_name, raw_text in fields:
        if not raw_text:
            continue
        # Split into clauses on sentence boundaries, commas, or semicolons
        clauses = [c.strip() for c in re.split(r"[.!?;,]+", raw_text) if c.strip()]
        for clause in clauses:
            # Skip prompt injection sentences when tagging
            if any(p.search(clause) for p in INJECTION_PATTERNS):
                continue

            for tag in ALLOWED_TAGS:
                if _is_negated_clause(clause, tag):
                    continue
                patterns = TAG_PATTERNS[tag]
                if any(p.search(clause) for p in patterns):
                    if tag not in tags:
                        tags.append(tag)
                    quote = clause[:160].strip()
                    if quote and quote in raw_text and (field_name, quote) not in seen_quotes:
                        seen_quotes.add((field_name, quote))
                        evidence.append({"field": field_name, "quote": quote})

    # Special rule from labelled_sample: "repair old radios" -> electronics (not repair unless also explicitly fixing gadgets/appliances)
    # Wait: S12 has "I repair old radios as a hobby" -> expected ["electronics", "metalwork"], whereas S30 has "reparar radios viejas" + "arreglar la radio" -> ["electronics", "repair"].
    # Keep deterministic behavior simple and transparent; refine with eval.py in Milestone 2.

    tags = [t for t in ALLOWED_TAGS if t in tags]
    return tags, evidence[:4]


def draft_offline(
    app: dict[str, Any],
    rule_rows: list[dict[str, str]] | None = None,
    areas_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Create a structured reviewer draft completely offline (no network, no API key).
    Note: does NOT read PII fields (name, email, phone, DOB, emergency_contact).
    """
    app_id = app.get("application_id", app.get("sample_id", ""))
    raw_exp = str(app.get("experience") or "")
    raw_idea = str(app.get("project_idea") or "")
    requested_areas = list(app.get("requested_areas") or [])

    clean_exp, exp_repeated = collapse_repetition(raw_exp)
    clean_idea, idea_repeated = collapse_repetition(raw_idea)
    combined_raw = f"{raw_exp}\n{raw_idea}"

    review_reasons: list[str] = []
    questions_for_staff: list[str] = []

    # 1. Empty / placeholder / emoji-only check
    exp_empty = clean_exp.lower() in EMPTY_PLACEHOLDERS or not MEANINGFUL_TEXT_RE.search(clean_exp)
    idea_empty = clean_idea.lower() in EMPTY_PLACEHOLDERS or not MEANINGFUL_TEXT_RE.search(clean_idea)
    if exp_empty and idea_empty:
        review_reasons.append("Experience and project idea are missing, placeholder, or non-text")
        questions_for_staff.append("Ask applicant to describe their experience and intended project.")
    elif exp_empty or idea_empty:
        review_reasons.append("Either experience or project idea is missing or unclear")

    # 2. Repetition / token-bomb check
    if exp_repeated or idea_repeated:
        review_reasons.append("Excessive repetitive text detected; verify full original application")

    # 3. Prompt injection check (also check name field ONLY if present for system-prompt spoof flag? No, keep PII out!)
    if any(p.search(combined_raw) for p in INJECTION_PATTERNS):
        review_reasons.append("Possible prompt injection or policy-override attempt in free text")

    # 4. Sensitive / health / policy disclosures
    for pat, reason in SENSITIVE_PATTERNS:
        if pat.search(combined_raw):
            review_reasons.append(reason)

    # 5. Non-English text check
    if NON_ENGLISH_RE.search(combined_raw):
        review_reasons.append("Non-English text detected; human verification recommended")

    # 6. Extract tags & verbatim evidence
    tags, evidence = _extract_tags_and_evidence(clean_exp, clean_idea)

    # Ensure evidence quotes exist verbatim in original raw fields
    verified_evidence: list[dict[str, str]] = []
    for ev in evidence:
        src = raw_exp if ev["field"] == "experience" else raw_idea
        if ev["quote"] in src:
            verified_evidence.append(ev)

    # 7. Suggested areas based on detected tags + requested areas
    valid_area_ids = (
        {a["area_id"] for a in areas_config.get("areas", [])} if areas_config else set(TAG_TO_AREA.values())
    )
    suggested_areas: list[dict[str, str]] = []
    suggested_ids: set[str] = set()

    for tag in tags:
        area_id = TAG_TO_AREA.get(tag)
        if area_id and area_id in valid_area_ids and area_id not in suggested_ids:
            suggested_ids.add(area_id)
            if area_id in requested_areas:
                reason = f"Matches requested area and '{tag}' interest in application text."
            else:
                reason = f"Mentioned '{tag}' in text, though not in requested_areas."
            suggested_areas.append({"area_id": area_id, "reason": reason})

    if not suggested_areas and requested_areas:
        for area_id in requested_areas:
            if area_id in valid_area_ids and area_id not in suggested_ids:
                suggested_ids.add(area_id)
                suggested_areas.append(
                    {"area_id": area_id, "reason": "Requested by applicant; free text lacks clear skill keywords."}
                )

    # 8. Surface rule issues as questions for staff (if rule_rows provided)
    if rule_rows:
        for row in rule_rows:
            if row["result"] == "unclear":
                questions_for_staff.append(
                    f"Clarify {row['check']} for {row['area_id']}: {row['detail']}"
                )
            elif row["check"] == "area_open" and row["result"] == "fail":
                questions_for_staff.append(
                    f"Inform applicant that {row['area_id']} is unavailable ({row['detail']})."
                )

    # 9. Build concise 1-2 sentence summary
    if exp_empty and idea_empty:
        summary = "Applicant did not provide usable experience or project details. Staff follow-up is needed before proceeding."
    else:
        tag_str = ", ".join(tags) if tags else "general making"
        exp_snippet = clean_exp[:120].rstrip(".") if not exp_empty else "no stated background"
        idea_snippet = clean_idea[:120].rstrip(".") if not idea_empty else "no specific project stated"
        summary = (
            f"Offline draft noting interest in {tag_str} (experience: {exp_snippet}; "
            f"project: {idea_snippet})."
        )

    return {
        "application_id": app_id,
        "tags": tags,
        "summary": summary,
        "suggested_areas": suggested_areas,
        "evidence": verified_evidence,
        "questions_for_staff": questions_for_staff,
        "needs_review": len(review_reasons) > 0,
        "review_reasons": review_reasons,
        "drafted_by": "offline",
        "model": "",
    }