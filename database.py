import sqlite3
import os

DB_FILE = 'yahoo_mail.db'

def get_db_path():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(script_dir, DB_FILE)

def get_connection():
    db_path = get_db_path()
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn

def init_db():
    with get_connection() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS folders (
            name TEXT PRIMARY KEY,
            uid_validity INTEGER DEFAULT 0
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS emails (
            uid INTEGER,
            message_id TEXT,
            folder TEXT REFERENCES folders(name),
            sender TEXT,
            subject TEXT,
            date TEXT,
            size INTEGER,
            seen INTEGER DEFAULT 0,
            body_text TEXT,
            body_html TEXT,
            PRIMARY KEY (folder, uid)
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_folder_date ON emails(folder, date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_uid ON emails(uid)")
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN attachments_checked INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass
            
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN vector_indexed INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE emails ADD COLUMN has_attachments INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE emails ADD COLUMN attachment_count INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass
            
        conn.execute("""
        CREATE TABLE IF NOT EXISTS attachments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email_uid INTEGER REFERENCES emails(uid),
            folder TEXT,
            sender TEXT,
            filename TEXT,
            content_type TEXT,
            filepath TEXT,
            size INTEGER
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_attachments_folder_uid ON attachments(folder, email_uid)")
        try:
            conn.execute("ALTER TABLE attachments ADD COLUMN part_id TEXT")
        except sqlite3.OperationalError:
            pass

        try:
            conn.execute("ALTER TABLE folders ADD COLUMN last_synced_at TEXT")
        except sqlite3.OperationalError:
            pass

        conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            type TEXT,
            status TEXT,
            total INTEGER DEFAULT 0,
            processed INTEGER DEFAULT 0,
            succeeded INTEGER DEFAULT 0,
            skipped INTEGER DEFAULT 0,
            failed INTEGER DEFAULT 0,
            current_item TEXT,
            lines TEXT,
            error TEXT,
            started_at REAL,
            finished_at REAL
        )
        """)
        conn.commit()

def get_folder_uid_validity(folder_name):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT uid_validity FROM folders WHERE name = ?", (folder_name,))
        row = cursor.fetchone()
        return row['uid_validity'] if row else None

def upsert_folder(folder_name, uid_validity):
    with get_connection() as conn:
        conn.execute("""
        INSERT INTO folders (name, uid_validity)
        VALUES (?, ?)
        ON CONFLICT(name) DO UPDATE SET uid_validity = excluded.uid_validity
        """, (folder_name, uid_validity))
        conn.commit()

def clear_folder_emails(folder_name):
    with get_connection() as conn:
        conn.execute("DELETE FROM attachments WHERE folder = ? AND filepath IS NULL", (folder_name,))
        conn.execute("DELETE FROM emails WHERE folder = ?", (folder_name,))
        conn.commit()

def get_local_uids(folder_name):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT uid FROM emails WHERE folder = ?", (folder_name,))
        return {row['uid'] for row in cursor.fetchall()}

def get_local_uids_since_date(folder_name, date_str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT uid FROM emails WHERE folder = ? AND date >= ?", (folder_name, date_str))
        return {row['uid'] for row in cursor.fetchall()}

def get_local_uids_above_uid(folder_name, min_uid):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT uid FROM emails WHERE folder = ? AND uid >= ?", (folder_name, min_uid))
        return {row['uid'] for row in cursor.fetchall()}

def delete_emails_by_uids(folder_name, uids):
    if not uids:
        return
    with get_connection() as conn:
        uids_list = list(uids)
        for i in range(0, len(uids_list), 999):
            chunk = uids_list[i:i+999]
            placeholders = ','.join('?' for _ in chunk)
            conn.execute(f"DELETE FROM attachments WHERE folder = ? AND email_uid IN ({placeholders}) AND filepath IS NULL", [folder_name] + chunk)
            conn.execute(f"DELETE FROM emails WHERE folder = ? AND uid IN ({placeholders})", [folder_name] + chunk)
        conn.commit()

def _insert_emails_on_conn(conn, emails_data):
    if not emails_data:
        return
    for row in emails_data:
        row.setdefault('has_attachments', 0)
        row.setdefault('attachment_count', 0)
    conn.executemany("""
    INSERT INTO emails (uid, message_id, folder, sender, subject, date, size, seen, has_attachments, attachment_count)
    VALUES (:uid, :message_id, :folder, :sender, :subject, :date, :size, :seen, :has_attachments, :attachment_count)
    ON CONFLICT(folder, uid) DO UPDATE SET
        message_id = excluded.message_id,
        sender = excluded.sender,
        subject = excluded.subject,
        date = excluded.date,
        size = excluded.size,
        seen = excluded.seen,
        has_attachments = excluded.has_attachments,
        attachment_count = excluded.attachment_count
    """, emails_data)

def _insert_synced_attachments_on_conn(conn, attachments_rows):
    if not attachments_rows:
        return
    by_folder = {}
    for r in attachments_rows:
        by_folder.setdefault(r['folder'], set()).add(r['email_uid'])
    for folder_name, uid_set in by_folder.items():
        uids = list(uid_set)
        for i in range(0, len(uids), 999):
            chunk = uids[i:i+999]
            placeholders = ','.join('?' for _ in chunk)
            conn.execute(
                f"DELETE FROM attachments WHERE folder = ? AND email_uid IN ({placeholders}) AND filepath IS NULL",
                [folder_name] + chunk,
            )
    conn.executemany("""
    INSERT INTO attachments (email_uid, folder, sender, filename, content_type, filepath, size, part_id)
    VALUES (:email_uid, :folder, :sender, :filename, :content_type, NULL, :size, :part_id)
    """, attachments_rows)

def save_sync_batch(emails_data, attachments_rows=None):
    if not emails_data and not attachments_rows:
        return
    with get_connection() as conn:
        _insert_emails_on_conn(conn, emails_data)
        _insert_synced_attachments_on_conn(conn, attachments_rows)
        conn.commit()

def insert_emails(emails_data):
    if not emails_data:
        return
    with get_connection() as conn:
        _insert_emails_on_conn(conn, emails_data)
        conn.commit()

def insert_synced_attachments(attachments_rows):
    if not attachments_rows:
        return
    with get_connection() as conn:
        _insert_synced_attachments_on_conn(conn, attachments_rows)
        conn.commit()

def update_email_seen(uid, seen, folder=None):
    with get_connection() as conn:
        if folder:
            conn.execute("UPDATE emails SET seen = ? WHERE folder = ? AND uid = ?", (1 if seen else 0, folder, uid))
        else:
            conn.execute("UPDATE emails SET seen = ? WHERE uid = ?", (1 if seen else 0, uid))
        conn.commit()

def update_email_body(uid, body_text, body_html, folder=None):
    with get_connection() as conn:
        if folder:
            conn.execute("UPDATE emails SET body_text = ?, body_html = ? WHERE folder = ? AND uid = ?", (body_text, body_html, folder, uid))
        else:
            conn.execute("UPDATE emails SET body_text = ?, body_html = ? WHERE uid = ?", (body_text, body_html, uid))
        conn.commit()

def get_email(uid, folder=None):
    with get_connection() as conn:
        cursor = conn.cursor()
        if folder:
            cursor.execute("SELECT * FROM emails WHERE folder = ? AND uid = ?", (folder, uid))
        else:
            cursor.execute("SELECT * FROM emails WHERE uid = ?", (uid,))
        row = cursor.fetchone()
        return dict(row) if row else None

def get_email_attachments(uid, folder=None):
    with get_connection() as conn:
        cursor = conn.cursor()
        if folder:
            cursor.execute(
                "SELECT filename, content_type, size, part_id, filepath FROM attachments WHERE folder = ? AND email_uid = ?",
                (folder, uid),
            )
        else:
            cursor.execute(
                "SELECT filename, content_type, size, part_id, filepath FROM attachments WHERE email_uid = ?",
                (uid,),
            )
        return [dict(row) for row in cursor.fetchall()]

def _build_filter_clauses(folder_name=None, unread_only=False, since=None, before=None, from_domain=None, has_attachments=False):
    clauses = ["1=1"]
    params = []
    if folder_name:
        clauses.append("folder = ?")
        params.append(folder_name)
    if unread_only:
        clauses.append("seen = 0")
    if has_attachments:
        clauses.append("has_attachments = 1")
    if since:
        clauses.append("date >= ?")
        params.append(since)
    if before:
        clauses.append("date <= ?")
        params.append(before)
    if from_domain:
        clauses.append("sender LIKE ?")
        params.append(f"%@{from_domain.lstrip('@')}%")
    return clauses, params

def list_emails(folder_name=None, limit=50, offset=0, unread_only=False, since=None, before=None, from_domain=None, has_attachments=False, return_total=False):
    clauses, params = _build_filter_clauses(
        folder_name=folder_name,
        unread_only=unread_only,
        since=since,
        before=before,
        from_domain=from_domain,
        has_attachments=has_attachments,
    )
    where_sql = " AND ".join(clauses)

    with get_connection() as conn:
        cursor = conn.cursor()
        total = None
        if return_total:
            cursor.execute(f"SELECT COUNT(*) FROM emails WHERE {where_sql}", params)
            total = cursor.fetchone()[0]

        query = f"SELECT uid, folder, sender, subject, date, size, seen, attachment_count FROM emails WHERE {where_sql} ORDER BY (date = 'N/A') ASC, date DESC, uid DESC LIMIT ? OFFSET ?"
        cursor.execute(query, params + [limit, offset])
        rows = [dict(row) for row in cursor.fetchall()]
        return (rows, total) if return_total else rows

def search_emails(search_query="", folder_name=None, limit=50, offset=0, since=None, before=None, from_domain=None, has_attachments=False, return_total=False):
    clauses, params = _build_filter_clauses(
        folder_name=folder_name,
        since=since,
        before=before,
        from_domain=from_domain,
        has_attachments=has_attachments,
    )
    for word in (search_query or "").split():
        clauses.append("(sender LIKE ? OR subject LIKE ? OR body_text LIKE ?)")
        wildcard_word = f"%{word}%"
        params.extend([wildcard_word, wildcard_word, wildcard_word])

    where_sql = " AND ".join(clauses)

    with get_connection() as conn:
        cursor = conn.cursor()
        total = None
        if return_total:
            cursor.execute(f"SELECT COUNT(*) FROM emails WHERE {where_sql}", params)
            total = cursor.fetchone()[0]

        query = f"SELECT uid, folder, sender, subject, date, size, seen, attachment_count FROM emails WHERE {where_sql} ORDER BY (date = 'N/A') ASC, date DESC, uid DESC LIMIT ? OFFSET ?"
        cursor.execute(query, params + [limit, offset])
        rows = [dict(row) for row in cursor.fetchall()]
        return (rows, total) if return_total else rows

def insert_attachments(email_uid, folder, sender, attachments_data):
    if not attachments_data:
        return
    with get_connection() as conn:
        conn.executemany("""
        INSERT INTO attachments (email_uid, folder, sender, filename, content_type, filepath, size)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [(email_uid, folder, sender, a['filename'], a['content_type'], a['filepath'], a['size']) for a in attachments_data])
        conn.commit()

def mark_attachments_checked(uid):
    with get_connection() as conn:
        conn.execute("UPDATE emails SET attachments_checked = 1 WHERE uid = ?", (uid,))
        conn.commit()

def get_unvectorized_emails(limit=500):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT uid, folder, sender, subject, date, body_text FROM emails WHERE vector_indexed IS NULL OR vector_indexed = 0 LIMIT ?", (limit,))
        return [dict(row) for row in cursor.fetchall()]

def mark_emails_vector_indexed(uids):
    if not uids:
        return
    with get_connection() as conn:
        uids_list = list(uids)
        for i in range(0, len(uids_list), 999):
            chunk = uids_list[i:i+999]
            placeholders = ','.join('?' for _ in chunk)
            conn.execute(f"UPDATE emails SET vector_indexed = 1 WHERE uid IN ({placeholders})", chunk)
        conn.commit()

def update_folder_last_synced(folder_name, timestamp_str):
    with get_connection() as conn:
        conn.execute("UPDATE folders SET last_synced_at = ? WHERE name = ?", (timestamp_str, folder_name))
        conn.commit()

def get_folder_last_synced(folder_name=None):
    with get_connection() as conn:
        cursor = conn.cursor()
        if folder_name:
            cursor.execute("SELECT last_synced_at FROM folders WHERE name = ?", (folder_name,))
            row = cursor.fetchone()
            return row['last_synced_at'] if row else None
        cursor.execute("SELECT MAX(last_synced_at) as last_synced_at FROM folders")
        row = cursor.fetchone()
        return row['last_synced_at'] if row else None

def create_job(job_id, job_type, total, started_at, max_jobs=100):
    with get_connection() as conn:
        conn.execute("""
        INSERT INTO jobs (id, type, status, total, processed, succeeded, skipped, failed, current_item, lines, error, started_at, finished_at)
        VALUES (?, ?, 'running', ?, 0, 0, 0, 0, NULL, '', NULL, ?, NULL)
        """, (job_id, job_type, total, started_at))
        conn.execute("""
        DELETE FROM jobs WHERE id NOT IN (
            SELECT id FROM jobs ORDER BY started_at DESC LIMIT ?
        )
        """, (max_jobs,))
        conn.commit()

def update_job(job_id, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [job_id]
    with get_connection() as conn:
        conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)
        conn.commit()

def get_job(job_id):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
        row = cursor.fetchone()
        return dict(row) if row else None

def list_jobs(limit=20):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM jobs ORDER BY started_at DESC LIMIT ?", (limit,))
        return [dict(row) for row in cursor.fetchall()]

def run_readonly_sql(sql, limit=100):
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("SQL query cannot be empty.")
    first_word = cleaned.split(None, 1)[0].upper()
    if first_word not in ("SELECT", "WITH", "EXPLAIN"):
        raise ValueError("Only read-only SELECT, WITH, or EXPLAIN queries are allowed.")

    db_path = get_db_path()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only = ON")
        cursor = conn.cursor()
        cursor.execute(cleaned)
        columns = [desc[0] for desc in (cursor.description or [])]
        rows = cursor.fetchmany(limit + 1)
        truncated = len(rows) > limit
        total = None
        if truncated:
            rows = rows[:limit]
            if first_word in ("SELECT", "WITH"):
                try:
                    total = conn.execute(f"SELECT COUNT(*) FROM ({cleaned})").fetchone()[0]
                except Exception:
                    pass
        else:
            total = len(rows)
        return columns, rows, truncated, total
    finally:
        conn.close()


def query_emails_where(folder, where_clause):
    """Run a read-only SQL WHERE filter against the emails table for a folder."""
    if any(tok in where_clause for tok in (";", "--", "/*")):
        raise ValueError("Invalid characters in --where clause (';', '--', '/*' are not allowed).")
    ro_conn = sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True)
    ro_conn.row_factory = sqlite3.Row
    try:
        sql = (
            "SELECT uid, sender, subject, date "
            "FROM emails WHERE folder = ? AND (" + where_clause + ") "
            "ORDER BY uid ASC"
        )
        return [dict(row) for row in ro_conn.execute(sql, (folder,)).fetchall()]
    finally:
        ro_conn.close()

