#!/usr/bin/env python3
"""Backfill missing `recipient` headers for all folders in yahoo_mail.db."""

import client
import database


def main() -> None:
    database.init_db()
    with database.get_connection() as conn:
        rows = conn.execute(
            "SELECT folder, uid FROM emails "
            "WHERE recipient IS NULL AND folder NOT LIKE '@archive/%' "
            "ORDER BY folder, uid"
        ).fetchall()

    by_folder: dict[str, list[int]] = {}
    for r in rows:
        by_folder.setdefault(r["folder"], []).append(r["uid"])

    if not by_folder:
        print("All emails already have recipient populated (or no emails found).")
        return

    total = sum(len(v) for v in by_folder.values())
    print(f"Backfilling {total} email(s) across {len(by_folder)} folder(s)...")

    with client.IMAPConnectionManager() as mail:
        for folder, uids in by_folder.items():
            status, _ = mail.select(folder)
            if status != "OK":
                print(f"Skipping '{folder}': failed to select folder.")
                continue
            print(f"Folder '{folder}': {len(uids)} email(s)...")
            for i in range(0, len(uids), 200):
                batch = uids[i : i + 200]
                client.fetch_and_save_metadata(mail, folder, batch, cache_atts=False)
                print(f"  {min(i + 200, len(uids))}/{len(uids)}")

    print("Backfill complete.")


if __name__ == "__main__":
    main()
