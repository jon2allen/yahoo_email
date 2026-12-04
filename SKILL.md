---
name: yahoo-email
description: Best practices for querying, syncing, archiving, and managing Yahoo Mail via the yahoo_email MCP server and CLI.
---

# Yahoo Email MCP & CLI Skill

Use this guide when working with the `yahoo_email` MCP server or `yahoo_email_cli.py`.

## 1. Local Cache vs. Remote IMAP
- `list_emails` and `search_emails` query the local SQLite cache (`yahoo_mail.db`) in milliseconds. Check `Last synced:` in the output header (or call `db_info`) before assuming the cache is up to date.
- Emails are uniquely keyed by `(folder, uid)`. Always pass `folder` alongside `uid` to `view_email`, `mark_email`, `move_email`, or `delete_email` if the same UID may exist in multiple folders.

## 2. Searching & Pagination
- **Basic lists & filters:** Use `list_emails` or `search_emails` with `query`, `folder`, `from_domain`, `since`, `before`, `unread_only`, `has_attachments`, `limit` (default `20`), and `offset`.
- **Aggregations & analytics:** Pass `sql` (read-only `SELECT`/`WITH`/`EXPLAIN`) to `search_emails` to get a pipe-delimited table. Available tables: `emails (uid, folder, message_id, sender, subject, date, size, seen, has_attachments, attachment_count)`, `folders (name, uid_validity, last_synced_at)`, `attachments (email_uid, folder, filename, content_type, size, part_id, filepath)`, `jobs`.
  - Example: `SELECT folder, COUNT(*) AS cnt, SUM(size) AS bytes FROM emails GROUP BY folder ORDER BY cnt DESC`
  - Example: `SELECT sender, COUNT(*) AS cnt, SUM(size) AS bytes FROM emails WHERE folder = 'INBOX' GROUP BY sender ORDER BY bytes DESC LIMIT 20`
  - Example: `SELECT e.uid, e.subject, a.filename, a.size FROM emails e JOIN attachments a ON e.folder = a.folder AND e.uid = a.email_uid WHERE a.content_type = 'application/pdf' ORDER BY a.size DESC`
- Always check `Total: N (showing X-Y)` or `Rows: N of M (truncated...)` and paginate with `offset` when needed.

## 3. Background Jobs & Polling
`sync_emails`, `bulk_move_emails`, and `bulk_delete_emails` run asynchronously and return a `job_id` immediately to avoid the 60s MCP timeout:
- Poll `get_job_status(job_id)`:
  - `bulk_move_emails` / `bulk_delete_emails`: poll every **~30 seconds** (longer for large batches).
  - `sync_emails`: poll every **~3 minutes** (prefer `folder="INBOX", days=2` for fast incremental updates).
- Use `list_jobs()` to inspect recent jobs (persisted in SQLite, up to 100 kept) and `cancel_job(job_id)` to stop a running job cleanly (`user_cancelled`).
- Bulk calls are capped at **9,000 UIDs** per call.

## 4. Moves & UIDs
- Moving an email in IMAP assigns it a **new UID** in the destination folder.
- `move_email` and `bulk_move_emails` remove the old `(source_folder, uid)` rows from `yahoo_mail.db`.
- After moving emails, run an incremental sync on the destination folder (`sync_emails(folder="<dest>", days=1)`) to pull the new destination UIDs into the local cache.

## 5. Archiving & Ad-Hoc Exports (`export-mbox` / `import-mbox`)
- **Ad-hoc folder or query export:** Use `./yahoo_email_cli.py export-mbox` with `--folder <name>` or `--sql "SELECT uid FROM emails WHERE ..."` and `-o <path>.mbox`.
  - Resumable: pre-filters `Message-ID`s already in the `.mbox` file and reconnects automatically if Yahoo throttles `RFC822` fetches.
  - Optional `--delete-after` moves exported emails to `Trash` only after flushing to disk.
- **Restore to Yahoo:** `./yahoo_email_cli.py import-mbox -i <path>.mbox -f <target_folder>`.
- **Key differences:**
  - `list_emails` / `search_emails` read **local SQLite metadata** in milliseconds.
  - `export-mbox` streams **full raw `RFC822` messages** from Yahoo IMAP into standard `mbox` format (compatible with `mutt`, Thunderbird, and Apple Mail).
  - If emails were recently moved into a folder, run `sync -f <folder> -d 1` before `export-mbox` so the local cache has the new destination UIDs.

## 6. Safety
- `delete_email` and `bulk_delete_emails` move messages to `Trash` (already-in-Trash items are reported as `skipped` unless the server is started with `--allow-permanent-delete`).
