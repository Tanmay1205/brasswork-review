from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from brasswork.drafter import draft_offline
from brasswork.ingest import load_and_deduplicate
from brasswork.rules import evaluate_application_rules


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run_pipeline(input_dir: Path, output_dir: Path, offline: bool = False) -> dict[str, int]:
    load_dotenv()

    apps_path = input_dir / "applications.jsonl"
    areas_path = input_dir / "areas.json"

    if not apps_path.exists():
        raise FileNotFoundError(f"Missing required input file: {apps_path}")
    if not areas_path.exists():
        raise FileNotFoundError(f"Missing required input file: {areas_path}")

    output_dir.mkdir(parents=True, exist_ok=True)

    with areas_path.open("r", encoding="utf-8") as fh:
        areas_config = json.load(fh)

    current_apps, rejected_rows, superseded_rows = load_and_deduplicate(apps_path)

    all_rule_rows: list[dict[str, str]] = []
    drafts: list[dict[str, Any]] = []

    for app in current_apps:
        app_rule_rows = evaluate_application_rules(app, areas_config)
        all_rule_rows.extend(app_rule_rows)

        if offline:
            draft = draft_offline(app, rule_rows=app_rule_rows, areas_config=areas_config)
        else:
            raise NotImplementedError(
                "Online LLM mode will be added in the next milestone; run with --offline for v0.1."
            )
        drafts.append(draft)

    write_csv(
        output_dir / "rejected.csv",
        ["line_number", "application_id", "reason"],
        rejected_rows,
    )
    write_csv(
        output_dir / "superseded.csv",
        ["application_id", "replaced_by"],
        superseded_rows,
    )
    write_csv(
        output_dir / "rule_checks.csv",
        ["application_id", "area_id", "check", "result", "detail"],
        all_rule_rows,
    )

    drafts_path = output_dir / "drafts.jsonl"
    with drafts_path.open("w", encoding="utf-8") as fh:
        for d in drafts:
            fh.write(json.dumps(d, ensure_ascii=False) + "\n")

    return {
        "current": len(current_apps),
        "rejected": len(rejected_rows),
        "superseded": len(superseded_rows),
        "rule_checks": len(all_rule_rows),
        "drafts": len(drafts),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m brasswork",
        description="Brasswork Makerspace application review pipeline.",
    )
    parser.add_argument("--input", required=True, type=Path, help="Input data folder")
    parser.add_argument("--output", required=True, type=Path, help="Output folder")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run without network calls or API keys using offline drafting",
    )
    args = parser.parse_args(argv)

    counts = run_pipeline(args.input, args.output, offline=args.offline)
    print(
        f"Done -> current: {counts['current']} | rejected: {counts['rejected']} | "
        f"superseded: {counts['superseded']} | rule_checks: {counts['rule_checks']} | "
        f"drafts: {counts['drafts']}"
    )
    return 0