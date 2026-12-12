#!/usr/bin/env python3
"""Compact yahoo_mail.db by checkpointing WAL and running SQLite VACUUM."""

import os
import sqlite3

import database


def main() -> None:
    db_path = database.get_db_path()
    if not os.path.exists(db_path):
        print(f"Database not found at {db_path}")
        return

    before_mb = os.path.getsize(db_path) / (1024 * 1024)
    print(f"Vacuuming {db_path} (current size: {before_mb:.2f} MB)...")

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("VACUUM")
    finally:
        conn.close()

    after_mb = os.path.getsize(db_path) / (1024 * 1024)
    saved_mb = before_mb - after_mb
    print(f"Done. New size: {after_mb:.2f} MB (saved {saved_mb:.2f} MB).")


if __name__ == "__main__":
    main()
