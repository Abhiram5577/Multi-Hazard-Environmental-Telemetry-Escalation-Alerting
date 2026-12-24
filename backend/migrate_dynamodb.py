"""Copy existing SQLite records to the configured DynamoDB tables.

By default, only read the source and target and report the proposed copy.
Use --apply after reviewing the counts. This module never modifies SQLite.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

from backend.adapters.repository import TABLES, NUMERIC_IDS, StorageConflict
from backend.config import DB_PATH

# Copy parents first, preserve all application IDs and existing relationship fields.
ORDER = ("sensors", "application_settings", "users", "river_limits",
         "environmental_readings", "risk_assessments", "incidents", "alerts",
         "confirmation", "episode_events", "health_events", "rejected_packets")


def source_rows(source):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Source database failed integrity check.")
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Source database contains broken foreign keys.")
        return {table: [dict(row) for row in db.execute(f"SELECT * FROM {table}")] for table in ORDER}


def backup_source(source):
    target = source.with_name(source.name + ".dynamodb-" + uuid4().hex[:12] + ".bak")
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(target)) as backup:
            original.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup integrity check failed.")
    return target


def copy_plan(store, rows):
    plan = {}
    for table in ORDER:
        existing = store.read(table, {})
        by_key = {tuple(store.key(table, row).items()): row for row in existing}
        by_id = {row["id"]: row for row in existing} if table in NUMERIC_IDS else {}
        pending = []
        for row in rows[table]:
            try:
                key = tuple(store.key(table, row).items())
            except (sqlite3.IntegrityError, ValueError, TypeError) as exc:
                raise StorageConflict(f"{table}: source contains an unsupported primary key.") from exc
            old = by_key.get(key)
            if old is not None and old != row:
                raise StorageConflict(f"{table}: conflicting existing item. No records were written during preflight.")
            if table in NUMERIC_IDS and row["id"] in by_id and by_id[row["id"]] != row:
                raise StorageConflict(f"{table}: numeric ID collision. No records were written during preflight.")
            if old is None:
                pending.append(row)
        plan[table] = pending
    return plan


def migrate(store, rows, *, apply=False):
    store.validate()
    plan = copy_plan(store, rows)
    counts = {table: {"source":len(rows[table]), "new":len(plan[table]),
                      "already_present":len(rows[table])-len(plan[table])} for table in ORDER}
    if not apply:
        return counts
    for table in ORDER:
        # Bound the transaction to the DynamoDB item limit. Every completed batch
        # is idempotent, allowing the migration to resume after a failed batch.
        for offset in range(0, len(plan[table]), 50):
            with store.transaction(write=True) as db:
                for row in plan[table][offset:offset+50]:
                    keys = {key:row[key] for key, _ in TABLES[table][1]}
                    existing = db.get(table, **keys)
                    if existing is not None:
                        if existing != row:
                            raise StorageConflict(f"{table}: target changed during migration.")
                        continue
                    if table in NUMERIC_IDS:
                        old = db.get(table, id=row["id"])
                        if old is not None and old != row:
                            raise StorageConflict(f"{table}: target ID changed during migration.")
                    db.insert(table, **row)
    verification = copy_plan(store, rows)
    if any(verification.values()):
        raise StorageConflict("Migration verification found missing items. Re-run preflight.")
    return counts


def main():
    from backend.adapters.dynamodb import cloud_store
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DB_PATH, help="SQLite database path")
    parser.add_argument("--apply", action="store_true", help="Copy records after reviewing preflight")
    args = parser.parse_args()
    source = args.source.resolve()
    if not source.is_file():
        parser.exit(1, f"SQLite source does not exist: {source}\n")
    # On apply, the backed-up snapshot is the migration input; live source stays untouched.
    snapshot = backup_source(source) if args.apply else source
    if args.apply:
        print(f"Verified SQLite backup: {snapshot}")
    try:
        totals = migrate(cloud_store(), source_rows(snapshot), apply=args.apply)
    except Exception as exc:
        parser.exit(1, f"Migration stopped: {exc}\n")
    print("TABLE                         SOURCE       NEW   EXISTING")
    for table, counts in totals.items():
        print(f"{table:29} {counts['source']:6} {counts['new']:9} {counts['already_present']:10}")
    print("Copy verified." if args.apply else "Preflight only; no AWS records written. Use --apply to copy.")


if __name__ == "__main__":
    main()
