# Yahoo Mail SQLite Database Schema (`yahoo_mail.db`)

This document describes the SQLite schema managed by [`database.py`](database.py). All tables and columns are created/migrated non-disruptively by `database.init_db()`.

## Tables

### `folders`
Tracks IMAP folders and sync state.

| Column | Type | Constraints / Default | Description |
| :--- | :--- | :--- | :--- |
| `name` | `TEXT` | `PRIMARY KEY` | Folder name (e.g. `INBOX`, `Sent`) |
| `uid_validity` | `INTEGER` | `DEFAULT 0` | IMAP `UIDVALIDITY` |
| `last_synced_at` | `TEXT` | | ISO timestamp of last sync |

### `emails`
Stores cached email metadata, read flags, and on-demand bodies.

| Column | Type | Constraints / Default | Description |
| :--- | :--- | :--- | :--- |
| `uid` | `INTEGER` | `PRIMARY KEY (folder, uid)` | IMAP UID within `folder` |
| `message_id` | `TEXT` | | RFC `Message-ID` header |
| `folder` | `TEXT` | `PRIMARY KEY (folder, uid)`, `REFERENCES folders(name)` | Folder name (or `@archive/<label>/<folder>`) |
| `sender` | `TEXT` | | Decoded `From` header |
| `recipient` | `TEXT` | | Decoded `To` header (`NULL` if absent) |
| `subject` | `TEXT` | | Decoded `Subject` header |
| `date` | `TEXT` | | Normalized `YYYY-MM-DD HH:MM:SS` |
| `size` | `INTEGER` | | Message size in bytes (`RFC822.SIZE`) |
| `seen` | `INTEGER` | `DEFAULT 0` | `1` if `\Seen`, else `0` |
| `body_text` | `TEXT` | | Plain-text body (cached on demand) |
| `body_html` | `TEXT` | | HTML body (cached on demand) |
| `attachments_checked` | `INTEGER` | `DEFAULT 0` | `1` if attachments have been inspected |
| `vector_indexed` | `INTEGER` | `DEFAULT 0` | `1` if indexed in ChromaDB |
| `has_attachments` | `INTEGER` | `DEFAULT 0` | `1` if message has attachments |
| `attachment_count` | `INTEGER` | `DEFAULT 0` | Number of attachments from `BODYSTRUCTURE` |

**Indexes:**
- `idx_emails_folder_date` on `emails(folder, date)`
- `idx_emails_uid` on `emails(uid)`

### `attachments`
Tracks attachment metadata (from `BODYSTRUCTURE` or extraction).

| Column | Type | Constraints / Default | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Row ID |
| `email_uid` | `INTEGER` | `REFERENCES emails(uid)` | Parent email UID |
| `folder` | `TEXT` | | Parent email folder |
| `sender` | `TEXT` | | Parent email sender |
| `filename` | `TEXT` | | Sanitized attachment filename |
| `content_type` | `TEXT` | | MIME content type |
| `filepath` | `TEXT` | | Local path (if extracted) |
| `size` | `INTEGER` | | Attachment size in bytes |
| `part_id` | `TEXT` | | IMAP MIME part ID |

**Index:**
- `idx_attachments_folder_uid` on `attachments(folder, email_uid)`

### `jobs`
Persists background MCP job state (capped at 100 most recent rows).

| Column | Type | Constraints / Default | Description |
| :--- | :--- | :--- | :--- |
| `id` | `TEXT` | `PRIMARY KEY` | Short job ID |
| `type` | `TEXT` | | Job type (`sync`, `bulk_move`, `archive`, `workflow`, etc.) |
| `status` | `TEXT` | | `running`, `completed`, `failed`, `user_cancelled` |
| `total` | `INTEGER` | `DEFAULT 0` | Total items |
| `processed` | `INTEGER` | `DEFAULT 0` | Processed items |
| `succeeded` | `INTEGER` | `DEFAULT 0` | Succeeded items |
| `skipped` | `INTEGER` | `DEFAULT 0` | Skipped items |
| `failed` | `INTEGER` | `DEFAULT 0` | Failed items |
| `current_item` | `TEXT` | | Current item/step description |
| `lines` | `TEXT` | | Progress log lines |
| `error` | `TEXT` | | Error message if failed |
| `started_at` | `REAL` | | Unix timestamp |
| `finished_at` | `REAL` | | Unix timestamp |

### `export_defs`
Stores recurring `.mbox` archive definitions and `Message-ID` deduplication caches.

| Column | Type | Constraints / Default | Description |
| :--- | :--- | :--- | :--- |
| `name` | `TEXT` | `PRIMARY KEY` | Archive definition name |
| `output_path` | `TEXT` | `NOT NULL` | Target `.mbox` file path |
| `folder` | `TEXT` | | Source folder filter |
| `where_clause` | `TEXT` | | Optional SQL `WHERE` filter |
| `sql_query` | `TEXT` | | Optional custom `SELECT uid ...` query |
| `batch_size` | `INTEGER` | `DEFAULT 25` | IMAP fetch batch size |
| `delete_after` | `INTEGER` | `DEFAULT 0` | `1` to move exported emails to Trash |
| `enabled` | `INTEGER` | `DEFAULT 1` | `1` if enabled |
| `run_count` | `INTEGER` | `DEFAULT 0` | Number of runs |
| `last_run_at` | `TEXT` | | ISO timestamp of last run |
| `last_exported_count` | `INTEGER` | `DEFAULT 0` | Emails exported in last run |
| `mbox_size` | `INTEGER` | | Cached `.mbox` file size for cache validation |
| `mbox_mtime` | `REAL` | | Cached `.mbox` mtime for cache validation |
| `msgid_cache` | `TEXT` | | JSON array of exported `Message-ID` / dedup keys |

### `workflows`
Stores named multi-step workflow definitions.

| Column | Type | Constraints / Default | Description |
| :--- | :--- | :--- | :--- |
| `name` | `TEXT` | `PRIMARY KEY` | Workflow name |
| `description` | `TEXT` | `DEFAULT ''` | Optional description |
| `steps_json` | `TEXT` | `NOT NULL` | JSON array of workflow step objects |
| `enabled` | `INTEGER` | `DEFAULT 1` | `1` if enabled |
| `run_count` | `INTEGER` | `DEFAULT 0` | Number of runs |
| `last_run_at` | `TEXT` | | ISO timestamp of last run |
| `last_status` | `TEXT` | | Last execution status |

---

## Schema Changelog

| Date | Commit | Change |
| :--- | :--- | :--- |
| 2026-12-11 | `d555657` | Added `recipient TEXT` column to `emails` (with `ALTER TABLE` migration) |
| 2026-12-06 | `11d5061` | Added `workflows` table |
| 2026-12-04 | `d78fa2f` | Added `export_defs` table for recurring `.mbox` archives |
| 2026-12-02 | `4be6921` | Migrated `emails` primary key from `(uid)` to composite `(folder, uid)` and added `idx_emails_uid` |
| 2026-12-02 | `26132be` | Added `has_attachments`, `attachment_count` to `emails`, `part_id` to `attachments`, and `idx_attachments_folder_uid` |
| 2026-12-01 | `b916e33` | Added `jobs` table and `last_synced_at` to `folders` |
| 2026-07-26 | `094965e` | Added `vector_indexed` to `emails` |
| 2026-06-22 | `d0662f3` | Added `attachments` table and `attachments_checked` to `emails` |
| 2026-06-05 | `5fa061e` | Initial schema (`folders`, `emails`, `idx_emails_folder_date`) |
