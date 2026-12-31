# Yahoo Mail CLI Client

An offline-first, highly resilient Command Line Interface (CLI) client for Yahoo Mail. It implements local metadata caching in SQLite to bypass Yahoo's strict bandwidth throttling and connection limits, providing fast local listing, full-text searching, and on-demand content caching.

## Features

- **Offline-First Hybrid Caching**: Syncs email headers, sizes, and read flags into a local SQLite database (`yahoo_mail.db`).
- **Resilient Sync Engine**: Automatically recovers from connection timeouts or Yahoo IMAP drops. Uses a 30-attempt auto-retry reconnect loop and resumes exactly where it left off.
- **Rolling Time Window Sync**: Supports synchronization scoped to the past `N` days (using the `--days` flag), reducing execution time by **up to 97%** by checking only recent changes.
- **Fast Local Search**: Full-text keyword searches across Sender, Subject, and cached Body fields in milliseconds.
- **Remote IMAP Search**: Runs queries directly on the Yahoo server on-demand and caches the metadata for new results on-the-fly.
- **On-Demand Content Fetching**: Downloads and caches full email bodies only when viewed.
- **Mailbox Manipulation**: Fully supports marking as read/unread, moving folders, and deleting emails (moves to Yahoo Trash folder).
- **Database Inspector**: Standalone utility tool to execute ad-hoc SQL queries and view sync statistics.
- **Cron Automation**: Built-in script for background updates, logging directly to `sync.log` with unbuffered logging.

## Project Structure

- `yahoo_email_cli.py`: Main CLI tool mapping user commands to operations.
- `client.py`: IMAP/SMTP client logic, folder management, mbox export/import, and sync loop.
- `database.py`: Local SQLite schema creation, CRUD functions, jobs, archive defs, and search routines (see [schema.md](schema.md)).
- `mcp_server.py`: FastMCP server exposing Yahoo Mail tools over stdio or HTTPS.
- `workflows.py`: State-machine workflow engine (`select`, `move`, `delete`, `sync`, `archive`, `folder`).
- `semantic_search.py`: Optional ChromaDB vector indexing and semantic search.
- `email_stats.py`: Email size/frequency statistics helper.
- `db_inspect.py`: Ad-hoc SQL query tool and caching statistic viewer.
- `backfill_recipients.py`: One-off utility to backfill missing `recipient` (`To`) headers for existing DB rows.
- `vacuum_db.py`: Compact `yahoo_mail.db` by checkpointing WAL and running SQLite `VACUUM`.
- `setup.py`: Interactive setup wizard for credentials, DB init, and cron.
- `cron_sync.sh`: Shell script to run automated background syncs via cron.
- `pyproject.toml`: Package metadata and dependencies (`mcp`, `transitions`, `markdown`; optional `[semantic]`).
- `SKILL.md`, `skill_cli.md`, `skill_mcp.md`: Agent skill guides for CLI and MCP usage.

## Setup & Configuration

### Installation

Requires Python 3.10+ (supported on **Linux** and **macOS**; **Windows** is untested). Install from PyPI or editable from a local clone:

```bash
pip install yahoo-email
# Or from source:
pip install -e .
# Optional semantic search support (ChromaDB):
pip install -e ".[semantic]"
```

### Quick Setup (Interactive)

Run `setup.py` to configure credentials, initialize the database, optionally set up cron resyncs, and launch the initial background sync:

```text
$ ./setup.py
Enter your Yahoo email address (@yahoo.com): alex.doe@yahoo.com
Enter your Yahoo App Password: 
Saved credentials to /home/alex/yahoo_email/yahoo.txt (server: export.imap.mail.yahoo.com).
Database initialized.

Set up automatic cron resyncs (every 24h for all folders + hourly INBOX at :15)? [y/N]: y
Updated crontab with:
  0 2 * * * cd /home/alex/yahoo_email && ./yahoo_email_cli.py sync -a >> /home/alex/yahoo_email/sync_all.log 2>&1
  15 * * * * cd /home/alex/yahoo_email && ./yahoo_email_cli.py sync -f INBOX -d 2 >> /home/alex/yahoo_email/sync_inbox.log 2>&1

WARNING: Accounts with 100,000+ emails can take ~1 hour for the initial sync.
         Full resyncs can take 30+ minutes.
Start full background sync now? [y/N]: N
Skipping initial sync.

--- Manual Sync & Status Instructions ---
  Full sync (all folders):      cd /home/alex/yahoo_email && ./yahoo_email_cli.py sync -a
  Incremental INBOX sync (2d):  cd /home/alex/yahoo_email && ./yahoo_email_cli.py sync -f INBOX -d 2
  Check DB sync status:         cd /home/alex/yahoo_email && ./db_inspect.py
  Background sync log:          /home/alex/yahoo_email/sync.log
```

### Manual Setup

1. **Clone/Copy Files**: Ensure all files are in a dedicated directory.
2. **Create Credentials File**: Create a `yahoo.txt` file in the same directory containing:
   - Line 1: Your Yahoo email address
   - Line 2: Your Yahoo App Password (generate this under Yahoo Account Info -> Security)
   - Line 3: Yahoo IMAP server address (`export.imap.mail.yahoo.com`)

Example `yahoo.txt`:
```text
yourname@yahoo.com
your-app-password-here
export.imap.mail.yahoo.com
```
Protect your credentials file:
```bash
chmod 600 yahoo.txt
```

> **Note (Yahoo IMAP Folder Limits):**
> - Standard `imap.mail.yahoo.com` caps each folder at the most recent **10,000** messages.
> - `export.imap.mail.yahoo.com` raises this cap to the most recent **100,000** messages per folder.
> - If a folder exceeds 100,000 emails, older messages beyond the cap will not be returned by IMAP. To sync them, move older emails into subfolders (e.g., by year) in Yahoo Webmail so each folder stays under 100,000 messages.
>
> References: [GoldFynch](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQECkn16STQEZE91QYZbBergWHTZPkSX4ZPECL4isPUtBacDX2ccCGCD7PwUiZRU1LsPc6ARseoko7UnICsafLzdy7QJIK5WW9Su-dQdgFEIRBIR_7v6MeGxikNJpQOMjpf0EbqLDrd-TjZIXuSO1BUMDfCkgRZKmD00Bieo_NyljLajI49llOp6N3CTmgqO2b91l2XFXuOM5q61oLo3ax7Led_E-C18i0U8C5a-0uMdPmDyfj2qyKIPhadNU1Eu-hvsaivHTjWnnogJ9A==) | [Mozilla Support](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQE-CBB_iWDneNjw09-oduyKsO1d6nMR75MFYk25X5v97I1K82xzb2_TytcweHD94J3WNcwvjANimVqQkJYaIAtWKH4WEXb8ShM2SJVc4NbYAvaOx8Nt4xkw5xVJcqMVgN1_Mg99iNa6UuvjQwQa) | [Stack Overflow](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFFJeY7GpjAqY5Lgt6zQnCCJdcc2E0Y1A3iMWYZq4OTPfo61ujIh-GUYjCah4girjdWTpWIFFS5srfTwP87irOrRJWFRgML0-PVnlLoW3Fp84yw9rgeKgow4BPezPJuyv6lAxT_986VcibJnEPx3X1usnyKO0tRgnGRVgjZ6qDbRliydVSirbuTzMC7bjoTC37M7SPkInCbRd9O30w3yvYLS3N7KB3kniY-Cc1miX1SyQw=)

3. **Initialize Database**:
   ```bash
   ./yahoo_email_cli.py init
   ```
   *(Safe to run on an existing `yahoo_mail.db` - it only creates missing tables/columns to bring the database up to the current schema without overwriting existing data. If upgrading an older DB and you want `recipient` populated for previously synced emails, run `python backfill_recipients.py`.)*

To reclaim disk space after large deletes or bulk moves (**all MCP servers and batch/cron jobs must be stopped** before running):
```text
$ python vacuum_db.py
Vacuuming /path/to/yahoo_email/yahoo_mail.db (current size: 74.96 MB)...
Done. New size: 67.50 MB (saved 7.45 MB).
```

## Usage

### 1. Sync Mailbox
Syncs your inbox folder. If the connection fails mid-sync, run it again to resume.
```bash
./yahoo_email_cli.py sync
```
*Optional parameters:*
- `--folder <name>` or `-f <name>`: Sync a specific folder (defaults to `INBOX`). Case-insensitive input for standard folder names (e.g., `inbox` or `Inbox` normalizes to `INBOX`).
- `--all` or `-a`: Sync all folders on the server.
- `--days <number>` or `-d <number>`: Limit sync to emails received in the last `N` days (highly recommended for fast cron or daily updates).

*Examples:*
```bash
# Full sync of INBOX
./yahoo_email_cli.py sync

# Fast rolling sync of only the past 48 hours
./yahoo_email_cli.py sync --days 2
```

### 2. List Cached Emails
Lists messages stored in the local cache.
```bash
./yahoo_email_cli.py list
```
*Optional parameters:*
- `--limit <number>` or `-l <number>`: Defaults to 50.
- `--offset <number>` or `-o <number>`: Starting index for pagination.
- `--folder <name>` or `-f <name>`: Folder to list (defaults to `INBOX`).

### 3. Search Emails
```bash
# Search local DB for emails containing "invoice"
./yahoo_email_cli.py search "invoice"

# Search Yahoo IMAP server directly and sync missing metadata
./yahoo_email_cli.py search "tax return" --remote
```

### 4. View Email Details and Body
Fetches and displays the full text of the email. Automatically caches it locally on the first run.
```bash
./yahoo_email_cli.py view <UID>
```

### 5. Manipulate Emails
```bash
# Mark as read or unread
./yahoo_email_cli.py mark <UID> read
./yahoo_email_cli.py mark <UID> unread

# Move to another folder
./yahoo_email_cli.py move <UID> "Archive"

# Delete email (moves to Trash)
./yahoo_email_cli.py delete <UID>

# Bulk move emails matching a SQL WHERE clause (capped at 9,000 per run unless --batch)
./yahoo_email_cli.py bulk-move --where "date < '2023-01-01'" --to "Archive" --dry-run
./yahoo_email_cli.py bulk-move -f INBOX --where "sender LIKE '%@old-domain.com'" --to "Archive" --batch --batch-delay 5 -y

# List server folders or create a new folder
./yahoo_email_cli.py folders
./yahoo_email_cli.py create-folder "Projects"

# Import an .mbox file into a server folder
./yahoo_email_cli.py import-mbox backup.mbox "Archive"
```

`bulk-move` selects emails by a SQL `WHERE` clause against the local DB. By default it caps at 9,000 emails per run; `--batch` processes all matches in 9,000-email chunks with an optional `--batch-delay` (seconds) pause between chunks. `--dry-run` previews the match count and a sample without moving anything.

### 6. Ad Hoc & Recurring Archives (`.mbox`)

#### Ad Hoc Export (`export-mbox`)
Export a one-off `.mbox` slice without storing recurring state in SQLite:
```bash
# Preview matching count and date range first
./yahoo_email_cli.py export-mbox -o ~/backups/2021.mbox -f INBOX --where "date < '2022-01-01'" --dry-run

# Export a full folder or SQL selection
./yahoo_email_cli.py export-mbox -o ~/backups/sent.mbox -f Sent
./yahoo_email_cli.py export-mbox -o ~/backups/large.mbox --sql "SELECT folder, uid FROM emails WHERE size > 5242880"
```

#### Recurring Archives (`archive` / `export-def`)
Save named archive rules in SQLite. On the 1st run, `archive run` populates a validated `Message-ID` cache (`mbox_size` + `mbox_mtime`) so subsequent incremental runs skip already-archived emails in milliseconds:
```bash
# Create recurring archive definitions
./yahoo_email_cli.py archive add amazon-receipts -o ~/archives/amazon.mbox --where "sender LIKE '%@amazon.com%'"
./yahoo_email_cli.py archive add old-inbox -o ~/archives/old_inbox.mbox -f Old_Inbox --delete-after

# Inspect and manage definitions (definitions are kept until explicitly deleted)
./yahoo_email_cli.py archive list
./yahoo_email_cli.py archive show amazon-receipts
./yahoo_email_cli.py archive edit amazon-receipts --batch-size 50

# Run one definition or all enabled definitions (ideal for cron)
./yahoo_email_cli.py archive run amazon-receipts --dry-run
./yahoo_email_cli.py archive run amazon-receipts
./yahoo_email_cli.py archive run --all

# Explicitly delete a definition (leaves the .mbox file on disk untouched)
./yahoo_email_cli.py archive delete amazon-receipts
```
- If a definition specifies `--folder` and that folder does not exist, `archive run` errors out while keeping the definition intact (use `archive edit <name> --disable` or `archive delete <name>` to stop running it).
- If you trash emails in a folder manually, the `.mbox` file and `msgid_cache` remain intact; future `archive run` calls simply export `0` new emails as long as the folder still exists.
- Criteria-based definitions (`--where` or `--sql`) that match `0` new emails complete cleanly without error.
- Purging `.mbox` export files is a manual OS-level operation (`rm /path/to/file.mbox`); neither the CLI nor the MCP server deletes `.mbox` files from disk.
- With `--delete-after`, exported emails are verified on disk (`flush` + `fsync`), moved to Yahoo `Trash`, and preserved in local search under `@archive/<name>/<source_folder>`.

### 7. Inspect Database
Check sync stats or run custom SQL commands:
```bash
# View summary stats
./db_inspect.py

# Find emails larger than 10MB
./db_inspect.py "SELECT uid, sender, subject, size FROM emails WHERE size > 10485760"
```

### 8. Workflows (`workflow`)
Chain `select`, `move`, `delete`, `sync`, and `archive` steps into reusable JSON pipelines powered by `transitions`:
```bash
# Define a workflow
./yahoo_email_cli.py workflow define wells_fargo_move \
  --steps '[{"type":"sync","folders":["INBOX","Wells"],"days":2},{"type":"select","folder":"INBOX","from_domain":"wellsfargo.com"},{"type":"move","target_folder":"Wells"},{"type":"sync","folders":["INBOX","Wells"],"days":2}]' \
  --description "Move Wells Fargo emails to Wells"

# List saved workflows
./yahoo_email_cli.py workflow list

# Preview (dry-run by default) and execute
./yahoo_email_cli.py workflow run wells_fargo_move
./yahoo_email_cli.py workflow run wells_fargo_move --dry-run
./yahoo_email_cli.py workflow run wells_fargo_move
```

---

## Cron Integration

To keep your local database updated automatically in the background, you can schedule the `cron_sync.sh` script:

1. Open your crontab config:
   ```bash
   crontab -e
   ```
2. Append a line to run the synchronization script. By default, the script executes a fast rolling sync of the past 2 days (`--days 2`) across all folders:
   ```cron
   # Run sync every 15 minutes
   */15 * * * * /path/to/yahoo_email/cron_sync.sh
   ```
3. Monitor logs in real-time (output is unbuffered):
   ```bash
   tail -f /path/to/yahoo_email/sync.log
   ```

To run a full manual sync through the cron script, you can pass arguments directly to bypass the default 2-day limit:
```bash
# Forces a full sync of all folders
./cron_sync.sh --all
```

## MCP Server

`mcp_server.py` exposes the Yahoo Email tools over the Model Context Protocol (MCP) using **stdio** (default), **HTTP**, or **HTTPS** (`streamable-http`), and supports both `mcp` 1.x (`FastMCP`) and `mcp` 2.x (`MCPServer`).

### Available MCP Tools

| Tool | Description |
| :--- | :--- |
| `list_folders` | List all folders on the Yahoo Mail server. |
| `db_info` | Show server version (`0.6.2`) and local SQLite database stats (path, size, folders with `UIDVALIDITY` & `Last synced`, read/unread/cached counts, per-folder counts & sizes). Ask your MCP client to run `db_info` to check the active server version. |
| `sync_emails` | Start a background job to sync the local SQLite DB with Yahoo Mail (defaults to `INBOX`; supports `all_folders=True` and incremental `days=N`). Returns a `job_id` for polling. |
| `list_emails` | List cached emails from the local DB (newest first, compact `uid \| date \| size \| read/unread \| sender \| subject` format) with `folder`, `limit`, `offset`, `unread_only`, `since`, `before`, `from_domain`, total count, and cache age. |
| `search_emails` | Search cached emails using keyword/filter parameters (`query`, `folder`, `from_domain`, `since`, `before`, `limit`, `offset`) or pass a read-only `sql` (`SELECT`/`WITH`/`EXPLAIN`) query for aggregations/custom queries returning a pipe-delimited table. |
| `view_email` | View full details and body of an email by `uid` (fetches from server if not cached or `force_remote=True`; supports `download_attachments=True` and `attachment_dir`, defaulting to `~/Downloads/yahoo_attachments` or temp). |
| `folder` | Manage IMAP folders (`action="create" \| "rename" \| "delete"`, `name`, `new_name`). `delete` checks that the folder is empty first. |
| `save_draft` | Save an email draft to Yahoo's Draft folder (`to`, `subject`, `body`, optional `cc`, `body_format="plain"\|"markdown"\|"html"`). |
| `send_email` | Send an email via Yahoo SMTP (`to`, `subject`, `body`, optional `cc`, `body_format="plain"\|"markdown"\|"html"`, gated by `confirm_token`). |
| `mark_email` | Mark an email as read (`read=True`) or unread (`read=False`). |
| `move_email` | Move an email by `uid` to `target_folder`. |
| `delete_email` | Delete an email by `uid` (moves to Trash; permanent delete requires `--allow-permanent-delete`). |
| `bulk_delete_emails` | Start a background job to delete multiple emails by `uids` (reports already-in-Trash items as `skipped` and surfaces IMAP errors). Returns a `job_id` for polling. |
| `bulk_move_emails` | Start a background job to move multiple emails by an explicit `uids` list to `target_folder`. Capped at 9,000 emails per call (unlike the CLI `bulk-move`, which selects by SQL `WHERE` and can batch beyond 9,000). Returns a `job_id` for polling. |
| `export_mbox_adhoc` | Export emails ad hoc to a standard `.mbox` file (`folder`, `where_clause`, or `sql_query`; supports `dry_run=True` and `delete_after=True`). Runs as a cancellable background job. |
| `list_archive_defs` | List saved recurring archive definitions, run counts, and `Message-ID` cache status. |
| `save_archive_def` | Create or update a named recurring archive definition in SQLite. |
| `delete_archive_def` | Explicitly delete a saved recurring archive definition (leaves `.mbox` files untouched). |
| `run_archive` | Run a named recurring archive definition (`name`) or all enabled definitions (`run_all=True`) as a background job (or preview synchronously with `dry_run=True`). |
| `get_job_status` | Check status, progress, ETA, current item, and per-item results of a background job (`sync_emails`, `bulk_delete_emails`, `bulk_move_emails`, `export_mbox_adhoc`, `run_archive`). |
| `list_jobs` | List recent background jobs (persisted in SQLite, up to 100 kept). |
| `cancel_job` | Request clean cancellation of a running background job (marks status as `user_cancelled` in SQLite with the last successful operation). |
| `define_workflow` | Save or update a named multi-step workflow (`select`, `move`, `delete`, `sync`, `archive`, `folder`). |
| `list_workflows` | List saved workflows and their last run status. |
| `delete_workflow` | Delete a saved workflow definition by name. |
| `run_workflow` | Run a saved workflow or ad-hoc `steps` list (`dry_run=True` by default; `dry_run=False` runs in background). |

> **Note on Moves & UIDs:** Moving an email in IMAP assigns it a **new UID** in the destination folder. `move_email` and `bulk_move_emails` remove the old `(source_folder, uid)` rows from the local SQLite cache; run a quick incremental sync on the destination folder (`./yahoo_email_cli.py sync -f <folder> -d 1` or `sync_emails(folder="<folder>", days=1)`) to pull the new destination UIDs into the local cache.

### Stdio Transport (Default)
```bash
./mcp_server.py
```

Example `mcp_config.json` entry:
```json
{
  "mcpServers": {
    "yahoo_email": {
      "command": "/usr/bin/python3",
      "args": ["/path/to/yahoo_email/mcp_server.py"]
    }
  }
}
```

### HTTPS Transport
Requires an SSL certificate and private key:
```bash
./mcp_server.py --transport https --host 0.0.0.0 --port 8443 \
  --ssl-certfile /path/to/cert.pem --ssl-keyfile /path/to/key.pem
```

Example `mcp_config.json` entry:
```json
{
  "mcpServers": {
    "yahoo_email": {
      "url": "https://your-host:8443/mcp"
    }
  }
}
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
