import sqlite3
import pytest

import database


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_yahoo_mail.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()
    with database.get_connection() as conn:
        conn.execute(
            "INSERT INTO emails (uid, folder, sender, subject, date, size, seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (101, "INBOX", "alice@example.com", "Invoice 2021", "2021-05-01 10:00:00", 1024, 1),
        )
        conn.execute(
            "INSERT INTO emails (uid, folder, sender, subject, date, size, seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (102, "INBOX", "bob@example.com", "Newsletter", "2024-01-15 08:30:00", 2048, 0),
        )
        conn.execute(
            "INSERT INTO emails (uid, folder, sender, subject, date, size, seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (103, "Sent", "me@yahoo.com", "Old reply", "2020-02-01 12:00:00", 512, 1),
        )
        conn.commit()
    return db_file


def test_query_emails_where_filters_by_folder_and_date(temp_db):
    rows = database.query_emails_where("INBOX", "date < '2023-01-01'")
    assert len(rows) == 1
    assert rows[0]["uid"] == 101
    assert rows[0]["sender"] == "alice@example.com"


def test_query_emails_where_rejects_injection_tokens(temp_db):
    for bad in ("1=1; DROP TABLE emails", "1=1 -- comment", "1=1 /* comment */"):
        with pytest.raises(ValueError):
            database.query_emails_where("INBOX", bad)


def test_query_emails_where_invalid_column_raises_operational_error(temp_db):
    with pytest.raises(sqlite3.OperationalError):
        database.query_emails_where("INBOX", "nonexistent_col = 'x'")


def test_recipient_column_migration_and_search(temp_db):
    database.insert_emails(
        [
            {
                "uid": 101,
                "message_id": "<101@test>",
                "folder": "Sent",
                "sender": "me@yahoo.com",
                "recipient": "Alice <alice@example.com>, Bob <bob@example.com>",
                "subject": "Project update",
                "date": "2026-12-11 10:00:00",
                "size": 512,
                "seen": 1,
            }
        ]
    )
    rows = database.search_emails("bob@example.com", folder_name="Sent")
    assert len(rows) == 1
    assert rows[0]["uid"] == 101
    assert "Alice" in rows[0]["recipient"]
