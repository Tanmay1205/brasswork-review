from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DAY_TO_INDEX = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}
INDEX_TO_DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MINUTES_IN_WEEK = 7 * 24 * 60


def parse_iso_date(value: str | None) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def compute_age(dob: date, on_date: date) -> int:
    years = on_date.year - dob.year
    if (on_date.month, on_date.day) < (dob.month, dob.day):
        years -= 1
    return years


def add_12_months(d: date) -> date:
    target_year = d.year + 1
    last_day = calendar.monthrange(target_year, d.month)[1]
    return date(target_year, d.month, min(d.day, last_day))


def _reference_monday(as_of: date) -> date:
    return as_of - timedelta(days=as_of.weekday())


def _parse_hhmm(value: str) -> tuple[int, int]:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time: {value}")
    h, m = int(parts[0]), int(parts[1])
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m != 0):
        raise ValueError(f"Out of range time: {value}")
    return h, m


def _window_to_target_week_intervals(
    day_str: str,
    from_str: str,
    to_str: str,
    src_tz: ZoneInfo,
    dst_tz: ZoneInfo,
    ref_monday: date,
) -> list[tuple[int, int]]:
    """
    Convert a weekly (day, from, to) window in src_tz into one or two
    [start_min, end_min] intervals in dst_tz relative to ref_monday 00:00.
    Handles midnight end times (e.g., 00:00) and week wrap-around.
    """
    day_key = day_str.strip().lower()[:3]
    if day_key not in DAY_TO_INDEX:
        raise ValueError(f"Unknown day: {day_str}")

    day_offset = DAY_TO_INDEX[day_key]
    fh, fm = _parse_hhmm(from_str)
    th, tm = _parse_hhmm(to_str)

    base_day = ref_monday + timedelta(days=day_offset)
    start_local = datetime(base_day.year, base_day.month, base_day.day, fh, fm, tzinfo=src_tz)

    if th == 24 and tm == 0:
        end_day = base_day + timedelta(days=1)
        end_local = datetime(end_day.year, end_day.month, end_day.day, 0, 0, tzinfo=src_tz)
    else:
        end_local = datetime(base_day.year, base_day.month, base_day.day, th, tm, tzinfo=src_tz)
        if end_local <= start_local:
            end_local = end_local + timedelta(days=1)

    week_origin_dst = datetime(ref_monday.year, ref_monday.month, ref_monday.day, 0, 0, tzinfo=dst_tz)
    start_min = int((start_local.astimezone(dst_tz) - week_origin_dst).total_seconds() // 60)
    end_min = int((end_local.astimezone(dst_tz) - week_origin_dst).total_seconds() // 60)

    duration = end_min - start_min
    start_mod = start_min % MINUTES_IN_WEEK
    end_mod = start_mod + duration

    if end_mod <= MINUTES_IN_WEEK:
        return [(start_mod, end_mod)]
    return [(start_mod, MINUTES_IN_WEEK), (0, end_mod - MINUTES_IN_WEEK)]


def _format_week_minute(minute_of_week: int) -> str:
    m = minute_of_week % MINUTES_IN_WEEK
    day_idx = m // (24 * 60)
    rem = m % (24 * 60)
    return f"{INDEX_TO_DAY[day_idx]} {rem // 60:02d}:{rem % 60:02d}"


def check_age(app: dict[str, Any], area: dict[str, Any], as_of: date) -> tuple[str, str]:
    applicant = app.get("applicant") or {}
    dob = parse_iso_date(applicant.get("date_of_birth"))
    if dob is None:
        return "unclear", "Missing or invalid date_of_birth"

    age_as_of = compute_age(dob, as_of)
    if age_as_of < 0 or age_as_of > 120:
        return "unclear", f"Implausible date_of_birth: {dob.isoformat()}"

    stated_age = applicant.get("stated_age")
    if stated_age is not None:
        try:
            stated_int = int(stated_age)
        except (TypeError, ValueError):
            return "unclear", f"Invalid stated_age value: {stated_age}"

        submitted_dt = datetime.fromisoformat(app["submitted_at"])
        age_at_submit = compute_age(dob, submitted_dt.date())
        if stated_int not in (age_as_of, age_at_submit):
            return (
                "unclear",
                f"Age conflict: DOB ({dob.isoformat()}) gives age {age_as_of} on {as_of.isoformat()}, "
                f"but stated_age is {stated_int}",
            )

    min_age = area["min_age"]
    guardian_below = area["guardian_below"]

    if age_as_of < min_age:
        return "fail", f"Age {age_as_of} is below minimum age {min_age} for {area['area_id']}"

    if age_as_of < guardian_below:
        guardian = app.get("guardian")
        guardian_name = (guardian.get("name") or "").strip() if isinstance(guardian, dict) else ""
        if not guardian_name:
            return (
                "fail",
                f"Age {age_as_of} is under {guardian_below}; named guardian is required for {area['area_id']}",
            )
        return (
            "pass",
            f"Age {age_as_of} meets minimum ({min_age}) with named guardian ({guardian_name})",
        )

    return "pass", f"Age {age_as_of} meets minimum age ({min_age})"


def check_induction(app: dict[str, Any], area: dict[str, Any], as_of: date) -> tuple[str, str]:
    required_ind = area["induction"]
    inductions = app.get("inductions") or []
    matching_dates: list[date] = []
    invalid_entries: list[str] = []

    for item in inductions:
        if not isinstance(item, dict):
            continue
        if item.get("induction") == required_ind:
            dt = parse_iso_date(item.get("completed_on"))
            if dt is None:
                invalid_entries.append(str(item.get("completed_on")))
            else:
                matching_dates.append(dt)

    if matching_dates:
        latest_date = max(matching_dates)
        if latest_date > as_of:
            return (
                "unclear",
                f"Induction {required_ind} has future completion date {latest_date.isoformat()}",
            )
        expiry = add_12_months(latest_date)
        if expiry >= as_of:
            return (
                "pass",
                f"Valid {required_ind} completed on {latest_date.isoformat()} (valid until {expiry.isoformat()})",
            )
        return (
            "fail",
            f"Expired {required_ind} completed on {latest_date.isoformat()} (expired {expiry.isoformat()})",
        )

    if invalid_entries:
        return "unclear", f"Unparseable completion date for {required_ind}: {invalid_entries[0]}"

    return "fail", f"No {required_ind} on record; safety induction needed"


def check_availability(
    app: dict[str, Any], area: dict[str, Any], slot_tz_name: str, as_of: date
) -> tuple[str, str]:
    availability = app.get("availability") or {}
    tz_name = availability.get("timezone")
    windows = availability.get("windows") or []
    notes = (availability.get("notes") or "").strip()

    if not windows:
        if notes:
            return "unclear", f"No structured windows; free-text notes provided: '{notes}'"
        return "unclear", "No availability windows provided"

    if not tz_name or not isinstance(tz_name, str):
        return "unclear", f"Missing applicant timezone; cannot convert windows to {slot_tz_name}"

    try:
        src_tz = ZoneInfo(tz_name.strip())
        dst_tz = ZoneInfo(slot_tz_name)
    except ZoneInfoNotFoundError:
        return "unclear", f"Unknown timezone: {tz_name}"

    ref_monday = _reference_monday(as_of)

    slot_intervals: list[tuple[int, int]] = []
    for day_str, start_s, end_s in area.get("open_slots", []):
        slot_intervals.extend(
            _window_to_target_week_intervals(day_str, start_s, end_s, dst_tz, dst_tz, ref_monday)
        )

    app_intervals: list[tuple[int, int]] = []
    for w in windows:
        if not isinstance(w, dict):
            continue
        try:
            app_intervals.extend(
                _window_to_target_week_intervals(
                    w["day"], w["from"], w["to"], src_tz, dst_tz, ref_monday
                )
            )
        except (KeyError, ValueError) as exc:
            return "unclear", f"Invalid availability window {w}: {exc}"

    best_overlap = 0
    best_span: tuple[int, int] | None = None

    for a_start, a_end in app_intervals:
        for s_start, s_end in slot_intervals:
            ov_start = max(a_start, s_start)
            ov_end = min(a_end, s_end)
            overlap = ov_end - ov_start
            if overlap > best_overlap:
                best_overlap = overlap
                best_span = (ov_start, ov_end)

    if best_overlap >= 60 and best_span is not None:
        span_str = f"{_format_week_minute(best_span[0])}-{_format_week_minute(best_span[1]).split()[1]}"
        return "pass", f"Overlaps open slot by {best_overlap} min ({span_str} {slot_tz_name})"

    return (
        "fail",
        f"Max overlap with {area['area_id']} open slots is {best_overlap} min (< 60 min required)",
    )


def evaluate_application_rules(
    app: dict[str, Any], areas_config: dict[str, Any]
) -> list[dict[str, str]]:
    """
    Evaluate all requested areas for one application.
    Closed or unknown areas produce ONLY the area_open row.
    """
    as_of = parse_iso_date(areas_config["as_of"])
    assert as_of is not None
    slot_tz_name = areas_config["slot_timezone"]
    areas_by_id = {a["area_id"]: a for a in areas_config["areas"]}

    app_id = app["application_id"]
    rows: list[dict[str, str]] = []

    seen_areas: set[str] = set()
    for raw_area_id in app.get("requested_areas", []):
        area_id = raw_area_id.strip()
        if area_id in seen_areas:
            continue
        seen_areas.add(area_id)

        area = areas_by_id.get(area_id)
        if area is None:
            rows.append(
                {
                    "application_id": app_id,
                    "area_id": area_id,
                    "check": "area_open",
                    "result": "fail",
                    "detail": f"Unknown area_id '{area_id}'",
                }
            )
            continue

        if area.get("status") != "open":
            note = area.get("note") or ""
            closed_until = area.get("closed_until")
            extra = f" until {closed_until}" if closed_until else ""
            detail = f"Area is {area.get('status')}{extra}. {note}".strip()
            rows.append(
                {
                    "application_id": app_id,
                    "area_id": area_id,
                    "check": "area_open",
                    "result": "fail",
                    "detail": detail,
                }
            )
            continue

        rows.append(
            {
                "application_id": app_id,
                "area_id": area_id,
                "check": "area_open",
                "result": "pass",
                "detail": f"{area['name']} is open",
            }
        )

        age_res, age_detail = check_age(app, area, as_of)
        rows.append(
            {
                "application_id": app_id,
                "area_id": area_id,
                "check": "age",
                "result": age_res,
                "detail": age_detail,
            }
        )

        ind_res, ind_detail = check_induction(app, area, as_of)
        rows.append(
            {
                "application_id": app_id,
                "area_id": area_id,
                "check": "induction",
                "result": ind_res,
                "detail": ind_detail,
            }
        )

        avail_res, avail_detail = check_availability(app, area, slot_tz_name, as_of)
        rows.append(
            {
                "application_id": app_id,
                "area_id": area_id,
                "check": "availability",
                "result": avail_res,
                "detail": avail_detail,
            }
        )

    return rows