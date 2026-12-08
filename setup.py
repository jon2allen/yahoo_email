#!/usr/bin/env python3
"""Interactive setup script for Yahoo Email CLI & MCP."""

import getpass
import os
import signal
import subprocess
import sys
import time

import database

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
IMAP_SERVER = "export.imap.mail.yahoo.com"


def print_manual_sync_instructions() -> None:
    print("\n--- Manual Sync & Status Instructions ---")
    print(f"  Full sync (all folders):      cd {SCRIPT_DIR} && ./yahoo_email_cli.py sync -a")
    print(f"  Incremental INBOX sync (2d):  cd {SCRIPT_DIR} && ./yahoo_email_cli.py sync -f INBOX -d 2")
    print(f"  Check DB sync status:         cd {SCRIPT_DIR} && ./db_inspect.py")
    print(f"  Background sync log:          {os.path.join(SCRIPT_DIR, 'sync.log')}")


def setup_credentials() -> None:
    email_addr = input("Enter your Yahoo email address (@yahoo.com): ").strip()
    if not email_addr.lower().endswith("@yahoo.com"):
        print("Error: This tool is for Yahoo Mail (@yahoo.com) accounts only.")
        sys.exit(1)

    app_password = getpass.getpass("Enter your Yahoo App Password: ").strip()

    att_ans = input("Cache attachment metadata during sync? (Note: this can roughly double sync time) [y/N]: ").strip().lower()
    cache_atts = "true" if att_ans in ("y", "yes") else "false"

    creds_path = os.path.join(SCRIPT_DIR, "yahoo.txt")
    with open(creds_path, "w", encoding="utf-8") as f:
        f.write(
            f"{email_addr}\n{app_password}\n{IMAP_SERVER}\n"
            f"CACHE_ATTACHMENTS={cache_atts}\nSYNC_BATCH_SIZE=100\nSYNC_NOOP=true\n"
        )
    print(f"Saved credentials to {creds_path} (server: {IMAP_SERVER}, CACHE_ATTACHMENTS={cache_atts}).")


def setup_cron() -> None:
    if os.name == "nt":
        print("Cron setup is Unix-only; use Windows Task Scheduler on Windows.")
        return
    ans = input("\nSet up automatic cron resyncs (every 24h for all folders + hourly INBOX at :15)? [y/N]: ").strip().lower()
    if ans not in ("y", "yes"):
        print("Skipping cron setup.")
        return

    all_job = f"0 2 * * * cd {SCRIPT_DIR} && ./yahoo_email_cli.py sync -a >> {SCRIPT_DIR}/sync_all.log 2>&1"
    inbox_job = f"15 * * * * cd {SCRIPT_DIR} && ./yahoo_email_cli.py sync -f INBOX -d 2 >> {SCRIPT_DIR}/sync_inbox.log 2>&1"

    res = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    existing = res.stdout.splitlines() if res.returncode == 0 else []

    added = []
    for job in (all_job, inbox_job):
        if job not in existing:
            existing.append(job)
            added.append(job)

    if added:
        new_crontab = "\n".join(existing) + "\n"
        proc = subprocess.run(["crontab", "-"], input=new_crontab, text=True, capture_output=True)
        if proc.returncode == 0:
            print("Updated crontab with:")
            for j in added:
                print(f"  {j}")
        else:
            print(f"Failed to update crontab: {proc.stderr}")
    else:
        print("Cron jobs are already configured.")


def get_db_counts() -> tuple[int, str]:
    with database.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        row = conn.execute("SELECT folder, COUNT(*) as cnt FROM emails GROUP BY folder ORDER BY cnt DESC LIMIT 1").fetchone()
        top_folder = f"{row['folder']} ({row['cnt']:,})" if row else "none"
        return total, top_folder


def run_background_sync() -> None:
    print("\nWARNING: Accounts with 100,000+ emails can take ~1 hour for the initial sync.")
    print("         Full resyncs can take 30+ minutes.")
    ans = input("Start full background sync now? [y/N]: ").strip().lower()
    if ans not in ("y", "yes"):
        print("Skipping initial sync.")
        print_manual_sync_instructions()
        return

    log_path = os.path.join(SCRIPT_DIR, "sync.log")
    log_file = open(log_path, "a", encoding="utf-8")
    popen_kwargs = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    proc = subprocess.Popen(
        [sys.executable, os.path.join(SCRIPT_DIR, "yahoo_email_cli.py"), "sync", "-a"],
        cwd=SCRIPT_DIR,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        **popen_kwargs,
    )
    print(f"Background sync started (PID {proc.pid}). Logging to {log_path}.")
    print("Monitoring progress via db_inspect.py (press Ctrl+C to exit monitoring; sync will keep running)...\n")

    prev_total, _ = get_db_counts()
    prev_time = time.time()

    while proc.poll() is None:
        time.sleep(10)
        cur_total, top_folder = get_db_counts()
        now = time.time()
        dt = max(now - prev_time, 0.1)
        rate = (cur_total - prev_total) / dt
        print(f"  Cached emails: {cur_total:,} | Top folder: {top_folder} | Speed: {rate:.1f} emails/sec")
        prev_total = cur_total
        prev_time = now

    print("\nBackground sync finished!")
    subprocess.run([sys.executable, os.path.join(SCRIPT_DIR, "db_inspect.py")], cwd=SCRIPT_DIR)


def main() -> None:
    try:
        setup_credentials()
        database.init_db()
        print("Database initialized.")
        setup_cron()
        run_background_sync()
    except KeyboardInterrupt:
        print("\n\nSetup interrupted (Ctrl+C). Any background sync already started will continue running.")
        print_manual_sync_instructions()
        sys.exit(0)


if __name__ == "__main__":
    main()
