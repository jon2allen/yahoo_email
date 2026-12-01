import sqlite3
import os

DB_FILE = 'yahoo_mail.db'

def get_db_path():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(script_dir, DB_FILE)

def get_connection():
    db_path = get_db_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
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
            uid INTEGER PRIMARY KEY,
            message_id TEXT,
            folder TEXT REFERENCES folders(name),
            sender TEXT,
            subject TEXT,
            date TEXT,
            size INTEGER,
            seen INTEGER DEFAULT 0,
            body_text TEXT,
            body_html TEXT
        )
        """)
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN attachments_checked INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass
            
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN vector_indexed INTEGER DEFAULT 0")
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
            conn.execute(f"DELETE FROM emails WHERE folder = ? AND uid IN ({placeholders})", [folder_name] + chunk)
        conn.commit()

def insert_emails(emails_data):
    if not emails_data:
        return
    with get_connection() as conn:
        conn.executemany("""
        INSERT INTO emails (uid, message_id, folder, sender, subject, date, size, seen)
        VALUES (:uid, :message_id, :folder, :sender, :subject, :date, :size, :seen)
        ON CONFLICT(uid) DO UPDATE SET
            message_id = excluded.message_id,
            folder = excluded.folder,
            sender = excluded.sender,
            subject = excluded.subject,
            date = excluded.date,
            size = excluded.size,
            seen = excluded.seen
        """, emails_data)
        conn.commit()

def update_email_seen(uid, seen):
    with get_connection() as conn:
        conn.execute("UPDATE emails SET seen = ? WHERE uid = ?", (1 if seen else 0, uid))
        conn.commit()

def update_email_body(uid, body_text, body_html):
    with get_connection() as conn:
        conn.execute("UPDATE emails SET body_text = ?, body_html = ? WHERE uid = ?", (body_text, body_html, uid))
        conn.commit()

def get_email(uid):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM emails WHERE uid = ?", (uid,))
        row = cursor.fetchone()
        return dict(row) if row else None

def list_emails(folder_name=None, limit=50, offset=0):
    query = "SELECT uid, sender, subject, date, size, seen FROM emails"
    params = []
    if folder_name:
        query += " WHERE folder = ?"
        params.append(folder_name)
    query += " ORDER BY uid DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

def search_emails(search_query, folder_name=None, limit=50, offset=0):
    words = search_query.split()
    query = "SELECT uid, sender, subject, date, size, seen FROM emails WHERE 1=1"
    params = []
    
    if folder_name:
        query += " AND folder = ?"
        params.append(folder_name)
        
    for word in words:
        query += " AND (sender LIKE ? OR subject LIKE ? OR body_text LIKE ?)"
        wildcard_word = f"%{word}%"
        params.extend([wildcard_word, wildcard_word, wildcard_word])
        
    query += " ORDER BY uid DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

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


def query_emails_where(folder, where_clause):
    """Run a read-only SQL WHERE filter against the emails table for a folder."""
    if any(tok in where_clause for tok in (";", "--", "/*")):
        raise ValueError("Invalid characters in --where clause (';', '--', '/*' are not allowed).")
    ro_conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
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

