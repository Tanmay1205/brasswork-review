from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any


APP_ID_RE = re.compile(r'"application_id"\s*:\s*"([^"]+)"')


def strip_invisible(text: str) -> str:
    """Remove invisible formatting/control chars (e.g., zero-width spaces) and normalize."""
    normalized = unicodedata.normalize("NFKC", text)
    cleaned = "".join(ch for ch in normalized if unicodedata.category(ch) not in ("Cf", "Cc"))
    return re.sub(r"\s+", " ", cleaned).strip()


def norm_name(name: str | None) -> str:
    if not name:
        return ""
    return strip_invisible(name).lower()


def norm_email(email: str | None) -> str:
    if not email:
        return ""
    cleaned = strip_invisible(email).lower().replace(" ", "")
    return cleaned


def norm_phone(phone: str | None) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    return digits[-10:] if len(digits) >= 10 else digits


def parse_timestamp(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.strip())
    except ValueError:
        return None


def validate_record(obj: Any) -> str | None:
    """Return error reason if invalid, or None if usable."""
    if not isinstance(obj, dict):
        return "JSON line is not an object"

    app_id = obj.get("application_id")
    if not isinstance(app_id, str) or not app_id.strip():
        return "missing required field: application_id"

    submitted_at = parse_timestamp(obj.get("submitted_at"))
    if submitted_at is None:
        return "missing or invalid submitted_at timestamp"

    applicant = obj.get("applicant")
    if not isinstance(applicant, dict):
        return "missing required object: applicant"

    name = applicant.get("name")
    if not isinstance(name, str) or not strip_invisible(name):
        return "missing required field: applicant.name"

    email = applicant.get("email") or ""
    phone = applicant.get("phone") or ""
    if not (isinstance(email, str) and strip_invisible(email)) and not (
        isinstance(phone, str) and strip_invisible(phone)
    ):
        return "missing contact method: both email and phone are empty"

    areas = obj.get("requested_areas")
    if not isinstance(areas, list) or len(areas) == 0:
        return "missing required field: requested_areas is empty"
    if not all(isinstance(a, str) and a.strip() for a in areas):
        return "invalid requested_areas: contains non-string or empty value"

    return None


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def load_and_deduplicate(
    applications_path: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    """
    Read applications.jsonl safely. Never crashes on malformed lines.

    Returns:
        current_apps: latest valid submission per person
        rejected_rows: list of {line_number, application_id, reason}
        superseded_rows: list of {application_id, replaced_by}
    """
    valid_records: list[tuple[int, datetime, dict[str, Any]]] = []
    rejected_rows: list[dict[str, Any]] = []
    seen_app_ids: set[str] = set()

    with applications_path.open("r", encoding="utf-8") as fh:
        for line_number, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                rejected_rows.append(
                    {"line_number": line_number, "application_id": "", "reason": "empty line"}
                )
                continue

            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                match = APP_ID_RE.search(stripped)
                guessed_id = match.group(1) if match else ""
                rejected_rows.append(
                    {
                        "line_number": line_number,
                        "application_id": guessed_id,
                        "reason": f"malformed JSON: {exc.msg}",
                    }
                )
                continue

            error = validate_record(obj)
            if error:
                app_id = obj.get("application_id", "") if isinstance(obj, dict) else ""
                rejected_rows.append(
                    {
                        "line_number": line_number,
                        "application_id": str(app_id or ""),
                        "reason": error,
                    }
                )
                continue

            app_id = obj["application_id"].strip()
            if app_id in seen_app_ids:
                rejected_rows.append(
                    {
                        "line_number": line_number,
                        "application_id": app_id,
                        "reason": "duplicate application_id",
                    }
                )
                continue

            seen_app_ids.add(app_id)
            ts = parse_timestamp(obj["submitted_at"])
            assert ts is not None
            valid_records.append((line_number, ts, obj))

    # Group submissions belonging to the same person without merging family members
    # sharing an email (e.g., siblings with different names and DOBs).
    n = len(valid_records)
    uf = _UnionFind(n)
    key_index: dict[tuple[str, ...], int] = {}

    for idx, (_, _, rec) in enumerate(valid_records):
        applicant = rec["applicant"]
        n_name = norm_name(applicant.get("name"))
        n_email = norm_email(applicant.get("email"))
        n_phone = norm_phone(applicant.get("phone"))
        dob = strip_invisible(str(applicant.get("date_of_birth") or ""))

        keys: list[tuple[str, ...]] = []
        if dob:
            if n_name:
                keys.append(("name_dob", n_name, dob))
            if n_email:
                keys.append(("email_dob", n_email, dob))
            if n_phone:
                keys.append(("phone_dob", n_phone, dob))
        else:
            if n_name and n_email:
                keys.append(("name_email", n_name, n_email))
            if n_name and n_phone:
                keys.append(("name_phone", n_name, n_phone))

        for k in keys:
            if k in key_index:
                uf.union(idx, key_index[k])
            else:
                key_index[k] = idx

    groups: dict[int, list[tuple[int, datetime, dict[str, Any]]]] = {}
    for idx, item in enumerate(valid_records):
        root = uf.find(idx)
        groups.setdefault(root, []).append(item)

    current_items: list[tuple[int, dict[str, Any]]] = []
    superseded_rows: list[dict[str, str]] = []

    for members in groups.values():
        # Sort by submitted_at ascending, tie-break by line_number ascending
        members.sort(key=lambda x: (x[1], x[0]))
        latest_line, _, latest_rec = members[-1]
        latest_id = latest_rec["application_id"]
        current_items.append((latest_line, latest_rec))

        for _, _, earlier_rec in members[:-1]:
            superseded_rows.append(
                {
                    "application_id": earlier_rec["application_id"],
                    "replaced_by": latest_id,
                }
            )

    # Preserve original file order for deterministic output
    current_items.sort(key=lambda x: x[0])
    current_apps = [rec for _, rec in current_items]

    return current_apps, rejected_rows, superseded_rows