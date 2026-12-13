---
name: yahoo-email-cli
description: Best practices for syncing, querying, archiving (mbox), and managing Yahoo Mail via yahoo_email_cli.py and db_inspect.py.
---

# Yahoo Email CLI Skill

Use this guide when operating `yahoo_email_cli.py`, `db_inspect.py`, and `setup.py` from the terminal.

## 1. Setup & Tuning (`yahoo.txt`)
- Run `./setup.py` for interactive setup (creates `yahoo.txt`, initializes `yahoo_mail.db`, optionally configures cron and launches initial sync).
- Optional tuning keys in `yahoo.txt`:
  - `CACHE_ATTACHMENTS=true|false` (disabling `BODYSTRUCTURE` roughly halves full-sync time).
  - `SYNC_BATCH_SIZE=100` (automatically clamped to server `MESSAGELIMIT`).
  - `SYNC_NOOP=true|false` (keep-alive `NOOP` between batches).

## 2. Syncing
- **Full sync (all folders):** `./yahoo_email_cli.py sync -a` (30-attempt auto-retry on IMAP drops, 60s socket timeout).
- **Fast incremental sync:** `./yahoo_email_cli.py sync -f INBOX -d 2` (or any folder).
- **Check DB stats / ad-hoc SQL:** `./db_inspect.py` or `./db_inspect.py "SELECT folder, COUNT(*) FROM emails GROUP BY folder"`.

## 3. Moves & UIDs
- Moving an email in IMAP assigns it a **new UID** in the destination folder.
- `move` and `bulk-move` remove the old `(source_folder, uid)` rows from `yahoo_mail.db`.
- After moving emails, run `./yahoo_email_cli.py sync -f <dest> -d 1` to pull the new destination UIDs into `yahoo_mail.db`.

## 4. Archiving & Ad-Hoc Exports (`export-mbox` / `import-mbox`)
- **By folder:** `./yahoo_email_cli.py export-mbox -f old_inbox -o old_inbox.mbox`
- **By SQL query:** `./yahoo_email_cli.py export-mbox --sql "SELECT uid FROM emails WHERE folder = 'INBOX' AND date < '2024-01-01'" -o pre2024.mbox`
  - Resumable: pre-filters `Message-ID`s already in the `.mbox` file and automatically reconnects if Yahoo throttles `RFC822` fetches.
  - Optional `--delete-after` moves exported emails to `Trash` only after flushing to disk.
  - If emails were recently moved into the source folder, run `sync -f <folder> -d 1` first so the cache has the new UIDs.
- **Restore to Yahoo:** `./yahoo_email_cli.py import-mbox -i old_inbox.mbox -f Restored_Old_Inbox` (creates folder if missing, preserves `Date` and `\Seen`).
## 5. Workflows (`workflow define` / `run`)
- Define reusable JSON pipelines: `./yahoo_email_cli.py workflow define <name> --steps '<json>'` (or `--file steps.json`).
- List or delete: `./yahoo_email_cli.py workflow list` / `workflow delete <name>`.
- Run: `./yahoo_email_cli.py workflow run <name>` (add `--dry-run` to preview). Supported step types: `select`, `move`, `delete`, `sync`, `archive`, `folder` (with optional `when` conditions).
