# Yahoo Mail CLI Client

An offline-first, highly resilient Command Line Interface (CLI) client for Yahoo Mail. It implements local metadata caching in SQLite to bypass Yahoo's strict bandwidth throttling and connection limits, providing fast local listing, full-text searching, and on-demand content caching.

## Features

- **Offline-First Hybrid Caching**: Syncs email headers, sizes, and read flags into a local SQLite database (`yahoo_mail.db`).
- **Resilient Sync Engine**: Automatically recovers from connection timeouts or Yahoo IMAP drops. Uses a 30-attempt auto-retry reconnect loop and resumes exactly where it left off.
- **Rolling Time Window Sync**: Supports synchronization scoped to the past $N$ days (using the `--days` flag), reducing execution time by **up to 97%** by checking only recent changes.
- **Fast Local Search**: Full-text keyword searches across Sender, Subject, and cached Body fields in milliseconds.
- **Remote IMAP Search**: Runs queries directly on the Yahoo server on-demand and caches the metadata for new results on-the-fly.
- **On-Demand Content Fetching**: Downloads and caches full email bodies only when viewed.
- **Mailbox Manipulation**: Fully supports marking as read/unread, moving folders, and deleting emails (moves to Yahoo Trash folder).
- **Database Inspector**: Standalone utility tool to execute ad-hoc SQL queries and view sync statistics.
- **Cron Automation**: Built-in script for background updates, logging directly to `sync.log` with unbuffered logging.

## Project Structure

- `yahoo_email_cli.py`: Main CLI tool mapping user commands to operations.
- `client.py`: IMAP SSL client logic, folder management, sync loop, and keep-alives.
- `database.py`: Local SQLite schema creation, CRUD functions, and search routines.
- `db_inspect.py`: Ad-hoc SQL query tool and caching statistic viewer.
- `cron_sync.sh`: Shell script to run automated background syncs via cron.

## Setup & Configuration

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

## Usage

### 1. Sync Mailbox
Syncs your inbox folder. If the connection fails mid-sync, run it again to resume.
```bash
./yahoo_email_cli.py sync
```
*Optional parameters:*
- `--folder <name>` or `-f <name>`: Sync a specific folder (defaults to `INBOX`). Case-insensitive input for standard folder names (e.g., `inbox` or `Inbox` normalizes to `INBOX`).
- `--all` or `-a`: Sync all folders on the server.
- `--days <number>` or `-d <number>`: Limit sync to emails received in the last $N$ days (highly recommended for fast cron or daily updates).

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
```

### 6. Inspect Database
Check sync stats or run custom SQL commands:
```bash
# View summary stats
./db_inspect.py

# Find emails larger than 10MB
./db_inspect.py "SELECT uid, sender, subject, size FROM emails WHERE size > 10485760"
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
   */15 * * * * /home/jon2allen/github/yahoo_email/cron_sync.sh
   ```
3. Monitor logs in real-time (output is unbuffered):
   ```bash
   tail -f /home/jon2allen/github/yahoo_email/sync.log
   ```

To run a full manual sync through the cron script, you can pass arguments directly to bypass the default 2-day limit:
```bash
# Forces a full sync of all folders
./cron_sync.sh --all
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## MCP Server

`mcp_server.py` exposes the Yahoo Email tools (`list_folders`, `sync_emails`, `list_emails`, `search_emails`, `view_email`, `mark_email`, `move_email`, `delete_email`) over the Model Context Protocol (MCP) using **stdio**, **HTTP**, or **HTTPS** (`streamable-http`).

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
      "args": ["/home/jon2allen/github/yahoo_email/mcp_server.py"]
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
