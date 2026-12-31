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
    conn.create_function(
        "PY_CONTAINS",
        2,
        lambda text, needle: bool(text and needle and str(needle).lower() in str(text).lower()),
    )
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
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN recipient TEXT")
        except sqlite3.OperationalError:
            pass

        # Migrate legacy `emails` table with single-column PK (uid) to composite PK (folder, uid)
        pk_cols = [
            row["name"]
            for row in conn.execute("PRAGMA table_info(emails)").fetchall()
            if row["pk"] > 0
        ]
        if pk_cols and set(pk_cols) != {"folder", "uid"}:
            conn.execute("""
            CREATE TABLE emails_new (
                uid INTEGER,
                message_id TEXT,
                folder TEXT REFERENCES folders(name),
                sender TEXT,
                recipient TEXT,
                subject TEXT,
                date TEXT,
                size INTEGER,
                seen INTEGER DEFAULT 0,
                body_text TEXT,
                body_html TEXT,
                attachments_checked INTEGER DEFAULT 0,
                vector_indexed INTEGER DEFAULT 0,
                has_attachments INTEGER DEFAULT 0,
                attachment_count INTEGER DEFAULT 0,
                PRIMARY KEY (folder, uid)
            )
            """)
            conn.execute("""
            INSERT OR IGNORE INTO emails_new (
                uid, message_id, folder, sender, recipient, subject, date, size, seen,
                body_text, body_html, attachments_checked, vector_indexed,
                has_attachments, attachment_count
            )
            SELECT
                uid, message_id, folder, sender, recipient, subject, date, size, seen,
                body_text, body_html, attachments_checked, vector_indexed,
                has_attachments, attachment_count
            FROM emails
            """)
            conn.execute("DROP TABLE emails")
            conn.execute("ALTER TABLE emails_new RENAME TO emails")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_folder_date ON emails(folder, date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_uid ON emails(uid)")
            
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
        conn.execute("""
        CREATE TABLE IF NOT EXISTS export_defs (
            name TEXT PRIMARY KEY,
            output_path TEXT NOT NULL,
            folder TEXT,
            where_clause TEXT,
            sql_query TEXT,
            batch_size INTEGER DEFAULT 25,
            delete_after INTEGER DEFAULT 0,
            enabled INTEGER DEFAULT 1,
            run_count INTEGER DEFAULT 0,
            last_run_at TEXT,
            last_exported_count INTEGER DEFAULT 0,
            mbox_size INTEGER,
            mbox_mtime REAL,
            msgid_cache TEXT
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS workflows (
            name TEXT PRIMARY KEY,
            description TEXT DEFAULT '',
            steps_json TEXT NOT NULL,
            enabled INTEGER DEFAULT 1,
            run_count INTEGER DEFAULT 0,
            last_run_at TEXT,
            last_status TEXT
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
        row.setdefault('recipient', None)
        row.setdefault('has_attachments', 0)
        row.setdefault('attachment_count', 0)
    conn.executemany("""
    INSERT INTO emails (uid, message_id, folder, sender, recipient, subject, date, size, seen, has_attachments, attachment_count)
    VALUES (:uid, :message_id, :folder, :sender, :recipient, :subject, :date, :size, :seen, :has_attachments, :attachment_count)
    ON CONFLICT(folder, uid) DO UPDATE SET
        message_id = excluded.message_id,
        sender = excluded.sender,
        recipient = excluded.recipient,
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

        query = f"SELECT uid, folder, sender, recipient, subject, date, size, seen, attachment_count FROM emails WHERE {where_sql} ORDER BY (date = 'N/A') ASC, date DESC, uid DESC LIMIT ? OFFSET ?"
        cursor.execute(query, params + [limit, offset])
        rows = [dict(row) for row in cursor.fetchall()]
        return (rows, total) if return_total else rows

def search_emails(search_query="", folder_name=None, limit=50, offset=0, since=None, before=None, from_domain=None, has_attachments=False, return_total=False, subject_filter=None, sender_filter=None):
    clauses, params = _build_filter_clauses(
        folder_name=folder_name,
        since=since,
        before=before,
        from_domain=from_domain,
        has_attachments=has_attachments,
    )
    for word in (search_query or "").split():
        clauses.append("(sender LIKE ? OR recipient LIKE ? OR subject LIKE ? OR body_text LIKE ?)")
        wildcard_word = f"%{word}%"
        params.extend([wildcard_word, wildcard_word, wildcard_word, wildcard_word])
    if subject_filter:
        clauses.append("PY_CONTAINS(subject, ?)")
        params.append(str(subject_filter))
    if sender_filter:
        clauses.append("PY_CONTAINS(sender, ?)")
        params.append(str(sender_filter))

    where_sql = " AND ".join(clauses)

    with get_connection() as conn:
        cursor = conn.cursor()
        total = None
        if return_total:
            cursor.execute(f"SELECT COUNT(*) FROM emails WHERE {where_sql}", params)
            total = cursor.fetchone()[0]

        query = f"SELECT uid, folder, sender, recipient, subject, date, size, seen, attachment_count FROM emails WHERE {where_sql} ORDER BY (date = 'N/A') ASC, date DESC, uid DESC LIMIT ? OFFSET ?"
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


def _normalize_folder(folder):
    if folder is None:
        return None
    folder = folder.strip()
    if not folder:
        return None
    return "INBOX" if folder.upper() == "INBOX" else folder


def folder_exists_in_db(folder_name):
    target = _normalize_folder(folder_name)
    if not target:
        return False
    with get_connection() as conn:
        row = conn.execute("SELECT 1 FROM folders WHERE name = ?", (target,)).fetchone()
        if row:
            return True
        row = conn.execute("SELECT 1 FROM emails WHERE folder = ? LIMIT 1", (target,)).fetchone()
        return row is not None


def validate_archive_selector(folder=None, where_clause=None, sql_query=None):
    """Validate archive selector syntax and safety on a read-only connection."""
    folder = _normalize_folder(folder)
    where_clause = (where_clause or "").strip() or None
    sql_query = (sql_query or "").strip().rstrip(";").strip() or None

    if not folder and not where_clause and not sql_query:
        raise ValueError("Provide at least one selector: --folder, --where, or --sql.")
    if where_clause and sql_query:
        raise ValueError("Cannot combine --where and --sql; use one or the other.")

    if where_clause:
        if any(tok in where_clause for tok in (";", "--", "/*")):
            raise ValueError("Invalid characters in --where clause (';', '--', '/*' are not allowed).")
        ro_conn = sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True)
        try:
            ro_conn.execute("PRAGMA query_only = ON")
            ro_conn.execute(f"EXPLAIN QUERY PLAN SELECT uid FROM emails WHERE ({where_clause})")
        finally:
            ro_conn.close()

    if sql_query:
        if any(tok in sql_query for tok in (";", "--", "/*")):
            raise ValueError("Invalid characters in --sql query (';', '--', '/*' are not allowed).")
        first_word = sql_query.split(None, 1)[0].upper()
        if first_word not in ("SELECT", "WITH"):
            raise ValueError("Only read-only SELECT or WITH queries are allowed in --sql.")
        ro_conn = sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True)
        try:
            ro_conn.execute("PRAGMA query_only = ON")
            cur = ro_conn.execute(f"SELECT * FROM ({sql_query}) LIMIT 0")
            cols = [d[0].lower() for d in (cur.description or [])]
            if "uid" not in cols:
                raise ValueError("SQL query must return a 'uid' column.")
            if not folder and "folder" not in cols:
                raise ValueError(
                    "SQL query must return both 'folder' and 'uid' columns (or specify --folder alongside --sql)."
                )
        finally:
            ro_conn.close()

    return folder, where_clause, sql_query


def create_export_def(
    name,
    output_path,
    folder=None,
    where_clause=None,
    sql_query=None,
    batch_size=25,
    delete_after=False,
    enabled=True,
):
    name = (name or "").strip()
    if not name:
        raise ValueError("Archive definition name cannot be empty.")
    output_path = (output_path or "").strip()
    if not output_path:
        raise ValueError("output_path cannot be empty.")
    if batch_size is None or int(batch_size) < 1:
        raise ValueError("batch_size must be >= 1.")

    folder, where_clause, sql_query = validate_archive_selector(folder, where_clause, sql_query)
    abs_output = os.path.abspath(os.path.expanduser(output_path))

    with get_connection() as conn:
        existing = conn.execute("SELECT 1 FROM export_defs WHERE name = ?", (name,)).fetchone()
        if existing:
            raise ValueError(f"Archive definition '{name}' already exists.")
        conn.execute(
            """
            INSERT INTO export_defs (
                name, output_path, folder, where_clause, sql_query,
                batch_size, delete_after, enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                abs_output,
                folder,
                where_clause,
                sql_query,
                int(batch_size),
                1 if delete_after else 0,
                1 if enabled else 0,
            ),
        )
        conn.commit()
    return get_export_def(name, include_cache=False)


def get_export_def(name, include_cache=True):
    cols = "*" if include_cache else (
        "name, output_path, folder, where_clause, sql_query, batch_size, "
        "delete_after, enabled, run_count, last_run_at, last_exported_count, "
        "mbox_size, mbox_mtime, "
        "CASE WHEN msgid_cache IS NOT NULL THEN 1 ELSE 0 END AS has_cache"
    )
    with get_connection() as conn:
        row = conn.execute(f"SELECT {cols} FROM export_defs WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None


def list_export_defs(only_enabled=False):
    sql = (
        "SELECT name, output_path, folder, where_clause, sql_query, batch_size, "
        "delete_after, enabled, run_count, last_run_at, last_exported_count, "
        "mbox_size, mbox_mtime, "
        "CASE WHEN msgid_cache IS NOT NULL THEN 1 ELSE 0 END AS has_cache "
        "FROM export_defs"
    )
    if only_enabled:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY name ASC"
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(sql).fetchall()]


def update_export_def(name, **fields):
    current = get_export_def(name, include_cache=False)
    if not current:
        raise LookupError(f"Archive definition '{name}' not found.")

    allowed = {"output_path", "folder", "where_clause", "sql_query", "batch_size", "delete_after", "enabled"}
    unknown = set(fields.keys()) - allowed
    if unknown:
        raise ValueError(f"Unsupported update field(s): {', '.join(sorted(unknown))}")

    new_folder = _normalize_folder(fields["folder"]) if "folder" in fields else current["folder"]
    new_where = fields["where_clause"] if "where_clause" in fields else current["where_clause"]
    new_sql = fields["sql_query"] if "sql_query" in fields else current["sql_query"]
    new_folder, new_where, new_sql = validate_archive_selector(new_folder, new_where, new_sql)

    updates = {
        "folder": new_folder,
        "where_clause": new_where,
        "sql_query": new_sql,
    }
    if "output_path" in fields:
        out = (fields["output_path"] or "").strip()
        if not out:
            raise ValueError("output_path cannot be empty.")
        abs_out = os.path.abspath(os.path.expanduser(out))
        updates["output_path"] = abs_out
        if abs_out != current["output_path"]:
            updates["mbox_size"] = None
            updates["mbox_mtime"] = None
            updates["msgid_cache"] = None
    if "batch_size" in fields:
        if int(fields["batch_size"]) < 1:
            raise ValueError("batch_size must be >= 1.")
        updates["batch_size"] = int(fields["batch_size"])
    if "delete_after" in fields:
        updates["delete_after"] = 1 if fields["delete_after"] else 0
    if "enabled" in fields:
        updates["enabled"] = 1 if fields["enabled"] else 0

    col_sql = ", ".join(f"{k} = ?" for k in updates)
    with get_connection() as conn:
        conn.execute(f"UPDATE export_defs SET {col_sql} WHERE name = ?", list(updates.values()) + [name])
        conn.commit()
    return get_export_def(name, include_cache=False)


def delete_export_def(name):
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM export_defs WHERE name = ?", (name,))
        conn.commit()
        return cur.rowcount > 0


def load_validated_msgid_cache(def_row):
    """Return (known_msg_ids_or_None, cache_hit_bool) validated against mbox size & mtime."""
    output_path = def_row["output_path"]
    if not os.path.exists(output_path):
        return set(), True

    try:
        st = os.stat(output_path)
    except OSError:
        return None, False

    cached_text = def_row.get("msgid_cache")
    rec_size = def_row.get("mbox_size")
    rec_mtime = def_row.get("mbox_mtime")
    if (
        cached_text is not None
        and rec_size is not None
        and rec_mtime is not None
        and st.st_size == rec_size
        and abs(st.st_mtime - rec_mtime) < 1e-3
    ):
        ids = {line for line in cached_text.splitlines() if line}
        return ids, True

    return None, False


def record_export_def_run(name, exported_count, output_path, msgid_set=None, ran_at=None):
    if ran_at is None:
        import datetime
        ran_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    mbox_size = None
    mbox_mtime = None
    if output_path and os.path.exists(output_path):
        st = os.stat(output_path)
        mbox_size = st.st_size
        mbox_mtime = st.st_mtime

    with get_connection() as conn:
        if msgid_set is not None:
            serialized = "\n".join(sorted(msgid_set))
            conn.execute(
                """
                UPDATE export_defs
                SET run_count = run_count + 1,
                    last_run_at = ?,
                    last_exported_count = ?,
                    mbox_size = ?,
                    mbox_mtime = ?,
                    msgid_cache = ?
                WHERE name = ?
                """,
                (ran_at, int(exported_count), mbox_size, mbox_mtime, serialized, name),
            )
        else:
            conn.execute(
                """
                UPDATE export_defs
                SET run_count = run_count + 1,
                    last_run_at = ?,
                    last_exported_count = ?
                WHERE name = ?
                """,
                (ran_at, int(exported_count), name),
            )
        conn.commit()


def resolve_archive_targets(folder=None, where_clause=None, sql_query=None, known_msg_ids=None):
    """Resolve matching emails for an archive/export run.

    Rules:
    - If `folder` is specified and does not exist in local DB, raises LookupError.
    - If criteria-based (`where_clause` or `sql_query`) and 0 rows match, returns empty without error.
    - Excludes virtual `@archive/%` folders unless explicitly targeted.
    - Pre-skips rows whose `message_id` is already in `known_msg_ids` (when provided).
    """
    folder, where_clause, sql_query = validate_archive_selector(folder, where_clause, sql_query)

    if folder and not folder_exists_in_db(folder):
        raise LookupError(f"Folder '{folder}' does not exist in local database (run sync first or check folder name).")

    ro_conn = sqlite3.connect(f"file:{get_db_path()}?mode=ro", uri=True)
    ro_conn.row_factory = sqlite3.Row
    try:
        ro_conn.execute("PRAGMA query_only = ON")
        matched_rows = []

        if sql_query:
            cur = ro_conn.execute(sql_query)
            col_names = [d[0].lower() for d in (cur.description or [])]
            uid_idx = col_names.index("uid")
            folder_idx = col_names.index("folder") if "folder" in col_names else None
            raw = cur.fetchall()

            pairs_by_folder = {}
            for r in raw:
                f_val = _normalize_folder(r[folder_idx]) if folder_idx is not None else folder
                if not f_val:
                    continue
                pairs_by_folder.setdefault(f_val, []).append(int(r[uid_idx]))

            for f_val, f_uids in pairs_by_folder.items():
                for i in range(0, len(f_uids), 998):
                    chunk = f_uids[i:i + 998]
                    placeholders = ",".join("?" for _ in chunk)
                    q = (
                        f"SELECT folder, uid, message_id, sender, subject, date "
                        f"FROM emails WHERE folder = ? AND uid IN ({placeholders}) ORDER BY uid ASC"
                    )
                    matched_rows.extend(dict(x) for x in ro_conn.execute(q, [f_val] + chunk).fetchall())
        elif where_clause:
            if folder:
                q = (
                    f"SELECT folder, uid, message_id, sender, subject, date "
                    f"FROM emails WHERE folder = ? AND ({where_clause}) ORDER BY date ASC, uid ASC"
                )
                matched_rows = [dict(x) for x in ro_conn.execute(q, (folder,)).fetchall()]
            else:
                q = (
                    f"SELECT folder, uid, message_id, sender, subject, date "
                    f"FROM emails WHERE folder NOT LIKE '@archive/%' AND ({where_clause}) "
                    f"ORDER BY date ASC, folder ASC, uid ASC"
                )
                matched_rows = [dict(x) for x in ro_conn.execute(q).fetchall()]
        else:
            q = (
                "SELECT folder, uid, message_id, sender, subject, date "
                "FROM emails WHERE folder = ? ORDER BY uid ASC"
            )
            matched_rows = [dict(x) for x in ro_conn.execute(q, (folder,)).fetchall()]
    finally:
        ro_conn.close()

    uids_by_folder = {}
    pre_skipped = 0
    for row in matched_rows:
        mid = (row.get("message_id") or "").strip()
        if known_msg_ids is not None and mid and mid in known_msg_ids:
            pre_skipped += 1
            continue
        uids_by_folder.setdefault(row["folder"], []).append(row["uid"])

    return {
        "uids_by_folder": uids_by_folder,
        "matched_total": len(matched_rows),
        "to_fetch_total": sum(len(v) for v in uids_by_folder.values()),
        "pre_skipped": pre_skipped,
        "oldest": matched_rows[0] if matched_rows else None,
        "newest": matched_rows[-1] if matched_rows else None,
        "is_criteria_based": bool(where_clause or sql_query),
        "folder": folder,
    }


def mark_emails_archived(source_folder, uids, archive_label):
    """Relocate archived & server-deleted emails in SQLite to a virtual @archive folder."""
    if not uids:
        return
    clean_label = (archive_label or "default").strip().strip("/")
    virtual_folder = f"@archive/{clean_label}/{source_folder}"
    uid_list = [int(u) for u in uids]

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO folders (name, uid_validity) VALUES (?, 0) ON CONFLICT(name) DO NOTHING",
            (virtual_folder,),
        )
        for i in range(0, len(uid_list), 998):
            chunk = uid_list[i:i + 998]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(
                f"UPDATE OR REPLACE emails SET folder = ? WHERE folder = ? AND uid IN ({placeholders})",
                [virtual_folder, source_folder] + chunk,
            )
            conn.execute(
                f"UPDATE attachments SET folder = ? WHERE folder = ? AND email_uid IN ({placeholders})",
                [virtual_folder, source_folder] + chunk,
            )
        conn.commit()


def upsert_workflow(name, steps_json, description=""):
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO workflows (name, description, steps_json)
            VALUES (?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                description = excluded.description,
                steps_json = excluded.steps_json
            """,
            (name, description or "", steps_json),
        )
        conn.commit()


def get_workflow(name):
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM workflows WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None


def list_workflows():
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM workflows ORDER BY name ASC").fetchall()
        return [dict(r) for r in rows]


def delete_workflow(name):
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM workflows WHERE name = ?", (name,))
        conn.commit()
        return cur.rowcount > 0


def record_workflow_run(name, status):
    import datetime
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE workflows
            SET run_count = run_count + 1, last_run_at = ?, last_status = ?
            WHERE name = ?
            """,
            (now_str, status, name),
        )
        conn.commit()

