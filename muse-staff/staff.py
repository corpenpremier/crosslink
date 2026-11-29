#!/usr/bin/env python3
"""Offline Muse Staff ledger. Python standard library and SQLite only."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

KINDS = {"fact", "decision", "commitment", "deadline", "pending"}
STATUSES = {"open", "pending_approval", "in_progress", "done"}
SESSION_STATUSES = {"active", "paused", "closed"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('fact','decision','commitment','deadline','pending')),
  status TEXT NOT NULL CHECK(status IN ('open','pending_approval','in_progress','done')),
  title TEXT NOT NULL,
  detail TEXT NOT NULL,
  goal TEXT,
  due_utc INTEGER,
  source_type TEXT,
  source_ref TEXT,
  owner TEXT,
  visibility TEXT NOT NULL DEFAULT 'all'
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  topic TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('active','paused','closed')),
  last_active TEXT,
  notes TEXT,
  visibility TEXT NOT NULL DEFAULT 'all'
);
CREATE TABLE IF NOT EXISTS handoffs (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  recipient TEXT NOT NULL DEFAULT '',
  completed TEXT NOT NULL,
  next_step TEXT NOT NULL,
  waiting_on TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS vectors (
  record_id INTEGER PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
  dim INTEGER,
  vec BLOB
);
CREATE INDEX IF NOT EXISTS handoffs_session ON handoffs(session_id, id DESC);
"""


def default_db() -> Path:
    configured = os.environ.get("MUSE_STAFF_DB")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".local" / "share" / "muse-staff" / "staff.db"


def utc_now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def parse_due(value: str | None) -> int | None:
    if not value:
        return None
    raw = value.strip()
    if raw.isdigit() or (raw.startswith("-") and raw[1:].isdigit()):
        return int(raw)
    normalized = raw.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.astimezone(timezone.utc).timestamp())


def display_due(value: int | None, zone: str = "UTC") -> str:
    if value is None:
        return ""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(zone)
    except Exception:
        tz = timezone.utc
    return datetime.fromtimestamp(value, timezone.utc).astimezone(tz).isoformat(timespec="seconds")


def connect(path: Path, write: bool = True, initialize: bool = False) -> sqlite3.Connection:
    if not path.exists():
        if not initialize:
            raise SystemExit(f"database does not exist: {path}. Run init first.")
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    if initialize:
        ensure_schema(db)
    return db


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)
    columns = {row[1] for row in db.execute("PRAGMA table_info(records)")}
    additions = {
        "kind": "TEXT",
        "detail": "TEXT",
        "source_type": "TEXT",
        "owner": "TEXT",
        "visibility": "TEXT NOT NULL DEFAULT 'all'",
        "due_utc": "INTEGER",
    }
    for name, definition in additions.items():
        if name not in columns:
            db.execute(f"ALTER TABLE records ADD COLUMN {name} {definition}")
    columns = {row[1] for row in db.execute("PRAGMA table_info(records)")}
    if "type" in columns:
        db.execute("UPDATE records SET kind = type WHERE kind IS NULL")
    if "text" in columns:
        db.execute("UPDATE records SET detail = text WHERE detail IS NULL")
    if "due" in columns:
        for row in db.execute("SELECT id, due FROM records WHERE due_utc IS NULL AND due IS NOT NULL"):
            db.execute("UPDATE records SET due_utc = ? WHERE id = ?", (parse_due(row[1]), row[0]))
    session_columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
    for name, definition in {"title": "TEXT NOT NULL DEFAULT ''", "visibility": "TEXT NOT NULL DEFAULT 'all'", "last_active": "TEXT", "notes": "TEXT"}.items():
        if name not in session_columns:
            db.execute(f"ALTER TABLE sessions ADD COLUMN {name} {definition}")
    handoff_columns = {row[1] for row in db.execute("PRAGMA table_info(handoffs)")}
    if "recipient" not in handoff_columns:
        db.execute("ALTER TABLE handoffs ADD COLUMN recipient TEXT NOT NULL DEFAULT ''")
    if "created_at" not in handoff_columns:
        db.execute(f"ALTER TABLE handoffs ADD COLUMN created_at INTEGER NOT NULL DEFAULT {utc_now()}")
    db.execute("CREATE INDEX IF NOT EXISTS records_due ON records(status, due_utc)")
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(title, detail, goal, source_ref, owner, content='records', content_rowid='id', tokenize='unicode61')")
    db.executescript("""
    CREATE TRIGGER IF NOT EXISTS records_fts_ai AFTER INSERT ON records BEGIN
      INSERT INTO records_fts(rowid,title,detail,goal,source_ref,owner) VALUES (new.id,new.title,new.detail,new.goal,new.source_ref,new.owner);
    END;
    CREATE TRIGGER IF NOT EXISTS records_fts_ad AFTER DELETE ON records BEGIN
      INSERT INTO records_fts(records_fts,rowid,title,detail,goal,source_ref,owner) VALUES ('delete',old.id,old.title,old.detail,old.goal,old.source_ref,old.owner);
    END;
    CREATE TRIGGER IF NOT EXISTS records_fts_au AFTER UPDATE ON records BEGIN
      INSERT INTO records_fts(records_fts,rowid,title,detail,goal,source_ref,owner) VALUES ('delete',old.id,old.title,old.detail,old.goal,old.source_ref,old.owner);
      INSERT INTO records_fts(rowid,title,detail,goal,source_ref,owner) VALUES (new.id,new.title,new.detail,new.goal,new.source_ref,new.owner);
    END;
    """)
    db.execute("INSERT INTO records_fts(records_fts) VALUES ('rebuild')")
    db.commit()


def row_dict(row: sqlite3.Row, zone: str = "UTC") -> dict:
    item = dict(row)
    if "due_utc" in item:
        item["due"] = display_due(item.pop("due_utc"), zone)
    return item


def record_query(db: sqlite3.Connection, args: argparse.Namespace) -> list[dict]:
    clauses = []
    values: list[object] = []
    if getattr(args, "status", None):
        clauses.append("status = ?"); values.append(args.status)
    if getattr(args, "kind", None):
        clauses.append("kind = ?"); values.append(args.kind)
    if getattr(args, "goal", None):
        clauses.append("goal = ?"); values.append(args.goal)
    if getattr(args, "visibility", None):
        clauses.append("visibility = ?"); values.append(args.visibility)
    if getattr(args, "due_before", None):
        clauses.append("due_utc < ?"); values.append(parse_due(args.due_before))
    if getattr(args, "query", None):
        phrase = '"' + args.query.replace('"', '""') + '"'
        clauses.append("(id IN (SELECT rowid FROM records_fts WHERE records_fts MATCH ?) OR instr(title, ?) > 0 OR instr(detail, ?) > 0)")
        values.extend([phrase, args.query, args.query])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    sql = "SELECT id, kind, status, title, detail, goal, due_utc, source_type, source_ref, owner, visibility FROM records" + where + " ORDER BY CASE WHEN due_utc IS NULL THEN 1 ELSE 0 END, due_utc, id"
    return [row_dict(row, getattr(args, "timezone", "UTC")) for row in db.execute(sql, values)]


def print_json(items: object) -> None:
    print(json.dumps(items, ensure_ascii=False, indent=2))


def cmd_init(args: argparse.Namespace) -> None:
    db = connect(args.db, initialize=True)
    db.close()
    print(f"initialized {args.db}")


def cmd_add(args: argparse.Namespace) -> None:
    kind = args.kind or args.type
    detail = args.detail if args.detail is not None else args.text
    if kind not in KINDS:
        raise SystemExit(f"kind must be one of: {', '.join(sorted(KINDS))}")
    if args.status not in STATUSES:
        raise SystemExit(f"status must be one of: {', '.join(sorted(STATUSES))}")
    if not args.title or detail is None:
        raise SystemExit("add requires --title and --detail (or legacy --text)")
    db = connect(args.db)
    cursor = db.execute("INSERT INTO records(kind,status,title,detail,goal,due_utc,source_type,source_ref,owner,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)", (kind, args.status, args.title, detail, args.goal, parse_due(args.due), args.source_type, args.source_ref, args.owner, args.visibility))
    db.commit(); print(cursor.lastrowid)
    db.close()


def cmd_list(args: argparse.Namespace) -> None:
    db = connect(args.db, write=False)
    print_json(record_query(db, args)); db.close()


def cmd_search(args: argparse.Namespace) -> None:
    cmd_list(args)


def cmd_due(args: argparse.Namespace) -> None:
    db = connect(args.db, write=False)
    now = utc_now()
    rows = db.execute("SELECT id,kind,status,title,detail,goal,due_utc,source_type,source_ref,owner,visibility FROM records WHERE status != 'done' AND due_utc IS NOT NULL ORDER BY due_utc,id").fetchall()
    items = [row_dict(row, args.timezone) for row in rows]
    for item in items:
        item["overdue"] = parse_due(item["due"]) < now
    print_json(items); db.close()


def cmd_brief(args: argparse.Namespace) -> None:
    db = connect(args.db, write=False)
    reference = parse_due(args.at) if args.at else utc_now()
    horizon = reference + 7 * 24 * 60 * 60
    rows = db.execute("SELECT id,kind,status,title,detail,goal,due_utc,source_type,source_ref,owner,visibility FROM records WHERE status != 'done' ORDER BY CASE WHEN due_utc IS NULL THEN 1 ELSE 0 END,due_utc,id").fetchall()
    items = [row_dict(row, args.timezone) for row in rows]
    overdue = [x for x in items if x["due"] and parse_due(x["due"]) < reference]
    next_week = [x for x in items if x["due"] and reference <= parse_due(x["due"]) < horizon]
    approval = [x for x in items if x["status"] == "pending_approval"]
    commitments = [x for x in items if x["kind"] == "commitment"]
    sessions = [row_dict(row) for row in db.execute("SELECT id,title,topic,status,last_active,notes,visibility FROM sessions WHERE status != 'closed' ORDER BY id")]
    print_json({"reference": display_due(reference, args.timezone), "overdue": overdue, "next_seven_days": next_week, "awaiting_approval": approval, "open_commitments": commitments, "sessions": sessions, "counts": {"overdue": len(overdue), "next_seven_days": len(next_week), "awaiting_approval": len(approval), "open_commitments": len(commitments), "sessions": len(sessions)}})
    db.close()


def cmd_set_status(args: argparse.Namespace) -> None:
    if args.status not in STATUSES:
        raise SystemExit(f"status must be one of: {', '.join(sorted(STATUSES))}")
    db = connect(args.db)
    old = "" if args.expected_old is None else " AND status = ?"
    values: list[object] = [args.status, args.id]
    if old:
        values.append(args.expected_old)
    cursor = db.execute("UPDATE records SET status = ? WHERE id = ?" + old, values)
    if cursor.rowcount != 1:
        db.rollback(); raise SystemExit("status update matched no record or unexpected old status")
    db.commit(); print(f"updated {args.id}"); db.close()


def cmd_session_register(args: argparse.Namespace) -> None:
    if args.status not in SESSION_STATUSES:
        raise SystemExit(f"session status must be one of: {', '.join(sorted(SESSION_STATUSES))}")
    db = connect(args.db)
    db.execute("INSERT INTO sessions(id,title,topic,status,last_active,notes,visibility) VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,topic=excluded.topic,status=excluded.status,last_active=excluded.last_active,notes=excluded.notes,visibility=excluded.visibility", (args.session_id, args.title, args.topic, args.status, args.last_active, args.notes, args.visibility))
    db.commit(); print(args.session_id); db.close()


def cmd_session_list(args: argparse.Namespace) -> None:
    db = connect(args.db, write=False)
    print_json([dict(row) for row in db.execute("SELECT id,title,topic,status,last_active,notes,visibility FROM sessions WHERE (? IS NULL OR visibility = ?) ORDER BY id", (args.visibility, args.visibility))]); db.close()


def cmd_handoff_add(args: argparse.Namespace) -> None:
    db = connect(args.db)
    if db.execute("SELECT 1 FROM sessions WHERE id = ?", (args.session_id,)).fetchone() is None:
        db.close(); raise SystemExit("session must be registered before adding a handoff")
    cursor = db.execute("INSERT INTO handoffs(session_id,recipient,completed,next_step,waiting_on,created_at) VALUES(?,?,?,?,?,?)", (args.session_id, args.recipient, args.completed, args.next_step, args.waiting_on, utc_now()))
    db.commit(); print(cursor.lastrowid); db.close()


def cmd_handoff_list(args: argparse.Namespace) -> None:
    db = connect(args.db, write=False)
    recipient_filter = " AND recipient = ?" if args.recipient else ""
    if args.session_id:
        values = [args.session_id]
        if args.recipient:
            values.append(args.recipient)
        rows = db.execute("SELECT id,session_id,recipient,completed,next_step,waiting_on,created_at FROM handoffs WHERE session_id = ?" + recipient_filter + " ORDER BY id DESC", values)
    else:
        values = [args.recipient] if args.recipient else []
        rows = db.execute("SELECT id,session_id,recipient,completed,next_step,waiting_on,created_at FROM handoffs" + (" WHERE recipient = ?" if args.recipient else "") + " ORDER BY id DESC", values)
    print_json([dict(row) for row in rows]); db.close()


def cmd_import_jsonl(args: argparse.Namespace) -> None:
    db = connect(args.db)
    path = Path(args.file).expanduser()
    records = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
                kind = value.get("kind", value.get("type")); detail = value.get("detail", value.get("text"))
                if kind not in KINDS or value.get("status") not in STATUSES or not value.get("title") or detail is None:
                    raise ValueError("missing or invalid kind, status, title, or detail")
                records.append((kind, value["status"], value["title"], detail, value.get("goal"), parse_due(value.get("due")), value.get("source_type"), value.get("source_ref"), value.get("owner"), value.get("visibility", "all")))
            except Exception as exc:
                db.rollback(); db.close(); raise SystemExit(f"import line {line_no}: {exc}")
    try:
        db.executemany("INSERT INTO records(kind,status,title,detail,goal,due_utc,source_type,source_ref,owner,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)", records)
        db.commit()
    except Exception:
        db.rollback(); db.close(); raise
    print(f"imported {len(records)} records"); db.close()


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, default=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local Muse Staff SQLite ledger")
    add_common(parser)
    parser.set_defaults(db=default_db())
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init"); add_common(init); init.set_defaults(func=cmd_init)
    add = sub.add_parser("add"); add_common(add); add.add_argument("--kind"); add.add_argument("--type"); add.add_argument("--status", required=True); add.add_argument("--title", required=True); add.add_argument("--detail"); add.add_argument("--text"); add.add_argument("--goal"); add.add_argument("--due"); add.add_argument("--source-type"); add.add_argument("--source-ref"); add.add_argument("--owner"); add.add_argument("--visibility", default="all"); add.set_defaults(func=cmd_add)
    for name, func in (("list", cmd_list), ("search", cmd_search)):
        item = sub.add_parser(name); add_common(item); item.add_argument("--query"); item.add_argument("--status"); item.add_argument("--kind"); item.add_argument("--type", dest="kind"); item.add_argument("--goal"); item.add_argument("--visibility"); item.add_argument("--due-before"); item.add_argument("--timezone", default="UTC"); item.set_defaults(func=func)
    due = sub.add_parser("due"); add_common(due); due.add_argument("--timezone", default="UTC"); due.set_defaults(func=cmd_due)
    brief = sub.add_parser("brief"); add_common(brief); brief.add_argument("--at"); brief.add_argument("--timezone", default="UTC"); brief.set_defaults(func=cmd_brief)
    status = sub.add_parser("set-status"); add_common(status); status.add_argument("--id", type=int, required=True); status.add_argument("--status", required=True); status.add_argument("--expected-old"); status.set_defaults(func=cmd_set_status)
    session = sub.add_parser("session-register"); add_common(session); session.add_argument("--session-id", "--chat-id", dest="session_id", required=True); session.add_argument("--title", default=""); session.add_argument("--topic", required=True); session.add_argument("--status", default="active"); session.add_argument("--last-active"); session.add_argument("--notes", default=""); session.add_argument("--visibility", default="all"); session.set_defaults(func=cmd_session_register)
    sessions = sub.add_parser("session-list"); add_common(sessions); sessions.add_argument("--visibility"); sessions.set_defaults(func=cmd_session_list)
    handoff = sub.add_parser("handoff-add"); add_common(handoff); handoff.add_argument("--session-id", "--chat-id", dest="session_id", required=True); handoff.add_argument("--recipient", default=""); handoff.add_argument("--completed", "--done", dest="completed", required=True); handoff.add_argument("--next-step", "--todo", dest="next_step", required=True); handoff.add_argument("--waiting-on", "--waiting", dest="waiting_on", default=""); handoff.set_defaults(func=cmd_handoff_add)
    handoffs = sub.add_parser("handoff-list"); add_common(handoffs); handoffs.add_argument("--session-id", "--chat-id", dest="session_id"); handoffs.add_argument("--recipient"); handoffs.set_defaults(func=cmd_handoff_list)
    imported = sub.add_parser("import-jsonl"); add_common(imported); imported.add_argument("file"); imported.set_defaults(func=cmd_import_jsonl)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except sqlite3.Error as exc:
        print(f"database error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
