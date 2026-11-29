#!/usr/bin/env python3
"""Explicit, one-time JSONL migration into a Muse Staff database.

The input is treated as data. No automatic semantic classification is performed.
Each input line must contain a complete record or a mapping entry in --mapping.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

import staff


def load_mapping(path: Path | None) -> dict[str, dict]:
    if path is None:
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SystemExit("mapping must be a JSON object keyed by input line number")
    return {str(key): item for key, item in value.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description="One-time explicit JSONL migration")
    parser.add_argument("source", type=Path, help="JSONL file to import")
    parser.add_argument("--db", type=Path, default=staff.default_db())
    parser.add_argument("--mapping", type=Path, help="JSON object mapping 1-based line numbers to complete records")
    args = parser.parse_args()
    db = staff.connect(args.db, initialize=True)
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM records LIMIT 1").fetchone() is not None:
        db.close()
        raise SystemExit("migration refused: records already exist")
    mapping = load_mapping(args.mapping)
    records: list[tuple] = []
    try:
        with args.source.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                raw = json.loads(line)
                mapped = mapping.get(str(line_number), raw)
                values = mapped if isinstance(mapped, list) else [mapped]
                for value in values:
                    kind = value.get("kind", value.get("type"))
                    detail = value.get("detail", value.get("text"))
                    if kind not in staff.KINDS or value.get("status") not in staff.STATUSES or not value.get("title") or detail is None:
                        raise ValueError(f"line {line_number} is incomplete. Supply a complete record or mapping entry")
                    records.append((kind, value["status"], value["title"], detail, value.get("goal"), staff.parse_due(value.get("due")), value.get("source_type"), value.get("source_ref"), value.get("owner"), value.get("visibility", "all")))
        with db:
            db.executemany("INSERT INTO records(kind,status,title,detail,goal,due_utc,source_type,source_ref,owner,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)", records)
    except (OSError, json.JSONDecodeError, ValueError, sqlite3.Error) as exc:
        db.rollback(); db.close()
        raise SystemExit(f"migration failed and was rolled back: {exc}")
    db.close()
    print(f"migrated {len(records)} records from {sum(1 for _ in args.source.open(encoding='utf-8'))} source lines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
