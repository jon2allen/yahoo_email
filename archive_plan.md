# Design Plan: Safe Archiving & Server Deletion Pipeline

This plan outlines the design for a safe, verified email archiving pipeline. The goal is to download select emails (e.g. sent by you, or older than a specific date) to local disk storage (`email_folders/`) and then safely delete them from the Yahoo IMAP server to free up space, while permanently preserving them in your local catalog database.

---

## 1. Directory Structure Design

To keep emails and their attachments grouped cleanly, we organize them under a root directory `email_folders/`:

```text
email_folders/
└── <folder_name>/
    └── <email_uid>_<sender_email>/
        ├── email.txt          (Plain text body)
        ├── email.html         (HTML body, if present)
        ├── raw_message.eml    (Full raw RFC822 MIME source)
        └── attachments/       (Directory containing all email attachments)
            ├── image.png
            └── invoice.pdf
```

### Components:
- **`<folder_name>`**: Normalized to folder names matching the IMAP server (e.g. `Sent`, `INBOX`, `Archive`).
- **`<email_uid>_<sender_email>`**: A unique directory per email. Prefixing with the IMAP `UID` prevents name collisions (e.g., if a sender sends multiple emails), and extracting the clean sender email (e.g., `sender@example.com`) keeps paths clean.
- **`email.txt` / `email.html`**: The parsed message bodies, written directly to text/HTML files.
- **`raw_message.eml`**: The raw text of the email fetched from Yahoo, allowing any mail client or library to open/reconstruct the original message.
- **`attachments/`**: A subdirectory for all extracted attachments, preserving original filenames.

---

## 2. Tracking the Archive State (State Machine)

To know the exact status of any email, the system uses two database fields in the `emails` table:
1. `local_dir` (TEXT): The folder path on disk where the email and its attachments are saved.
2. `archived` (INTEGER): A flag indicating whether the email has been safely deleted from the server.

This creates a clear 3-state lifecycle for every email:

```mermaid
stateDiagram-v2
    [*] --> CachedOnly : Metadata synced (sync cmd)
    CachedOnly --> Downloaded : Run 'archive' cmd\n- Fetch full RFC822\n- Save to disk\n- Set local_dir
    Downloaded --> VerifiedArchive : - Verify files on disk\n- Delete on Yahoo server\n- Set archived = 1
    VerifiedArchive --> [*]
```

### State Breakdown

| State | `local_dir` Column | `archived` Column | Description |
| :--- | :--- | :--- | :--- |
| **1. Cached Only** | `NULL` | `0` | Email metadata exists in SQLite. Body/attachments are on Yahoo server only. |
| **2. Downloaded** | Path string | `0` | Full body and attachments are saved locally on disk, but the email **still exists on Yahoo server**. |
| **3. Verified Archive** | Path string | `1` | File integrity is verified, and the email has been **permanently deleted from Yahoo server**. |

### Interruption Recovery (Self-Healing)
If the archiving process is interrupted (e.g. network drops in State 2 after downloading but before deleting from the server):
- When the `archive` command is run again, it checks for matching emails where `archived = 0`.
- For emails where `local_dir` is already populated, it **skips the download** and immediately runs the file verification check.
- If verification passes, it immediately proceeds to delete the message on the server and sets `archived = 1`.

---

## 3. Safety and Integrity Checks

To ensure **zero data loss**, deletion from the Yahoo Mail server must only happen after a multi-step verification process:

### Verification Criteria:
1. The directory `email_folders/<folder>/<uid>_<sender>/` exists.
2. `email.txt` or `raw_message.eml` exists and is non-empty.
3. Every attachment registered in the database exists on disk with matching file size.

---

## 4. Database Modifications (`database.py`)

If an email is deleted from the server, a normal `sync` command would typically notice the missing UID and delete it from the local database. To prevent this, we introduce the `archived` check:

### A. Modify Sync Clean-up Logic
In `client.py:sync_folder` or `database.py:delete_emails_by_uids`, we modify the deletion logic to **exclude** archived emails:
```python
# Instead of deleting all UIDs that are not on the server, 
# we ignore any local UIDs that have archived = 1.
def delete_emails_by_uids(folder_name, uids):
    # Only delete UIDs if they are NOT flagged as archived
    ...
    conn.execute("""
        DELETE FROM emails 
        WHERE folder = ? 
          AND archived = 0 
          AND uid IN (...)
    """)
```

---

## 5. Targeted Archiving Filters

We define archive rules using the CLI to select exactly what to download and delete:

```bash
# Archive all emails sent by you in the Sent folder
./yahoo_email_cli.py archive --folder Sent --sender "yourname@yahoo.com"

# Archive emails older than 365 days
./yahoo_email_cli.py archive --older-than 365

# Archive all emails with attachments larger than 5MB
./yahoo_email_cli.py archive --min-size 5242880
```

---

> [!NOTE]
> This is a design plan only. No download, delete, or expunge commands will be executed.
