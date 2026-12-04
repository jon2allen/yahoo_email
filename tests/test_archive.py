import mailbox
import os
import subprocess
import sys
from pathlib import Path
import pytest

import client
import database
import yahoo_email_cli

CLI_PATH = str(Path(__file__).resolve().parent.parent / "yahoo_email_cli.py")


class FakeIMAP:
    """Minimal in-memory IMAP mock supporting select, list, uid(fetch/move), and noop."""

    def __init__(self, server_folders, messages_by_folder):
        self.server_folders = list(server_folders)
        # messages_by_folder: {folder: {uid: (flags_str, raw_bytes)}}
        self.messages = {f: dict(m) for f, m in messages_by_folder.items()}
        self.current_folder = None
        self.fetch_calls = []
        self.moved_to_trash = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False

    def list(self):
        items = [f'(\\HasNoChildren) "/" "{f}"'.encode("utf-8") for f in self.server_folders]
        return "OK", items

    def select(self, folder_name):
        if folder_name not in self.server_folders:
            return "NO", [b"Mailbox does not exist"]
        self.current_folder = folder_name
        count = len(self.messages.get(folder_name, {}))
        return "OK", [str(count).encode("utf-8")]

    def uid(self, command, *args):
        cmd = command.lower()
        if cmd == "fetch":
            uids_str = args[0]
            self.fetch_calls.append((self.current_folder, uids_str))
            out = []
            folder_msgs = self.messages.get(self.current_folder, {})
            for u_str in uids_str.split(","):
                u = int(u_str)
                if u in folder_msgs:
                    flags, raw_bytes = folder_msgs[u]
                    env = f"{u} (UID {u} FLAGS ({flags}) RFC822 {{{len(raw_bytes)}}})".encode("utf-8")
                    out.append((env, raw_bytes))
                    out.append(b")")
            return "OK", out
        if cmd == "move":
            uids_str, dest = args[0], args[1]
            folder_msgs = self.messages.get(self.current_folder, {})
            dest_msgs = self.messages.setdefault(dest, {})
            for u_str in uids_str.split(","):
                u = int(u_str)
                if u in folder_msgs:
                    dest_msgs[u] = folder_msgs.pop(u)
                    self.moved_to_trash.append((self.current_folder, u, dest))
            return "OK", [b"Moved"]
        return "BAD", [b"Unsupported command"]

    def noop(self):
        return "OK", [b""]


@pytest.fixture
def archive_env(tmp_path, monkeypatch):
    db_file = tmp_path / "archive_test.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()

    database.upsert_folder("INBOX", 1)
    database.upsert_folder("Sent", 1)
    database.upsert_folder("Trash", 1)

    database.insert_emails(
        [
            {
                "uid": 50,
                "message_id": "<msg-50-inbox@example.com>",
                "folder": "INBOX",
                "sender": "orders@amazon.com",
                "subject": "Your Amazon order",
                "date": "2022-03-10 09:00:00",
                "size": 500,
                "seen": 1,
            },
            {
                "uid": 51,
                "message_id": None,  # Legacy email with no Message-ID header
                "folder": "INBOX",
                "sender": "orders@amazon.com",
                "subject": "Legacy receipt without Message-ID",
                "date": "2022-03-11 10:00:00",
                "size": 450,
                "seen": 0,
            },
            {
                "uid": 50,
                "message_id": "<msg-50-sent@example.com>",
                "folder": "Sent",
                "sender": "me@yahoo.com",
                "subject": "Unrelated sent email with colliding UID 50",
                "date": "2022-03-12 11:00:00",
                "size": 300,
                "seen": 1,
            },
        ]
    )

    raw_50_inbox = (
        b"From: orders@amazon.com\r\n"
        b"To: me@yahoo.com\r\n"
        b"Subject: Your Amazon order\r\n"
        b"Date: Thu, 10 Mar 2022 09:00:00 +0000\r\n"
        b"Message-ID: <msg-50-inbox@example.com>\r\n\r\n"
        b"Order body 50.\r\n"
    )
    raw_51_inbox = (
        b"From: orders@amazon.com\r\n"
        b"To: me@yahoo.com\r\n"
        b"Subject: Legacy receipt without Message-ID\r\n"
        b"Date: Fri, 11 Mar 2022 10:00:00 +0000\r\n\r\n"
        b"Legacy body 51 with no Message-ID.\r\n"
    )
    raw_50_sent = (
        b"From: me@yahoo.com\r\n"
        b"To: friend@example.com\r\n"
        b"Subject: Unrelated sent email with colliding UID 50\r\n"
        b"Date: Sat, 12 Mar 2022 11:00:00 +0000\r\n"
        b"Message-ID: <msg-50-sent@example.com>\r\n\r\n"
        b"Sent body 50.\r\n"
    )

    fake_imap = FakeIMAP(
        server_folders=["INBOX", "Sent", "Trash"],
        messages_by_folder={
            "INBOX": {
                50: ("\\Seen", raw_50_inbox),
                51: ("", raw_51_inbox),
            },
            "Sent": {
                50: ("\\Seen", raw_50_sent),
            },
            "Trash": {},
        },
    )
    monkeypatch.setattr(client, "IMAPConnectionManager", lambda *a, **kw: fake_imap)
    return tmp_path, fake_imap


def test_export_defs_crud_and_explicit_delete(archive_env):
    tmp_path, _ = archive_env
    mbox_path = str(tmp_path / "amazon.mbox")

    created = database.create_export_def(
        name="receipts/amazon",
        output_path=mbox_path,
        where_clause="sender LIKE '%@amazon.com%'",
        batch_size=50,
    )
    assert created["name"] == "receipts/amazon"
    assert created["batch_size"] == 50
    assert created["enabled"] == 1

    defs = database.list_export_defs()
    assert len(defs) == 1
    assert defs[0]["name"] == "receipts/amazon"

    updated = database.update_export_def("receipts/amazon", batch_size=10, enabled=False)
    assert updated["batch_size"] == 10
    assert updated["enabled"] == 0

    assert database.delete_export_def("receipts/amazon") is True
    assert database.get_export_def("receipts/amazon") is None


def test_sql_cross_folder_uid_collision_prevented(archive_env):
    # SQL without 'folder' column and without --folder must fail validation
    with pytest.raises(ValueError, match="both 'folder' and 'uid'"):
        database.validate_archive_selector(sql_query="SELECT uid FROM emails WHERE folder = 'INBOX'")

    # SQL returning (folder, uid) resolves ONLY INBOX uid=50, never Sent uid=50
    res = database.resolve_archive_targets(
        sql_query="SELECT folder, uid FROM emails WHERE folder = 'INBOX' AND uid = 50"
    )
    assert res["uids_by_folder"] == {"INBOX": [50]}


def test_missing_folder_errors_out_and_keeps_archive_definition(archive_env):
    tmp_path, fake_imap = archive_env
    mbox_path = str(tmp_path / "missing_folder.mbox")

    # 1. Folder never synced / missing from local DB
    database.create_export_def(name="missing-local", output_path=mbox_path, folder="DoesNotExist")
    with pytest.raises(LookupError, match="does not exist"):
        yahoo_email_cli.run_archive_def_once("missing-local")
    # Definition must remain in DB until explicitly deleted
    assert database.get_export_def("missing-local") is not None

    # 2. Folder exists in local DB, but was deleted on the Yahoo server
    database.upsert_folder("DeletedOnServer", 1)
    database.create_export_def(name="deleted-remote", output_path=mbox_path, folder="DeletedOnServer")
    with pytest.raises(LookupError, match="does not exist on Yahoo Mail server"):
        yahoo_email_cli.run_archive_def_once("deleted-remote")
    assert database.get_export_def("deleted-remote") is not None


def test_criteria_based_zero_matches_does_not_error(archive_env):
    tmp_path, fake_imap = archive_env
    mbox_path = str(tmp_path / "empty_criteria.mbox")

    database.create_export_def(
        name="no-matches",
        output_path=mbox_path,
        where_clause="sender = 'nobody@nowhere.invalid'",
    )
    exported, skipped = yahoo_email_cli.run_archive_def_once("no-matches")
    assert (exported, skipped) == (0, 0)
    assert len(fake_imap.fetch_calls) == 0

    d = database.get_export_def("no-matches")
    assert d is not None
    assert d["run_count"] == 1


def test_recurring_archive_populates_cache_on_first_run_and_deduplicates(archive_env):
    tmp_path, fake_imap = archive_env
    mbox_path = str(tmp_path / "recurring_amazon.mbox")

    database.create_export_def(
        name="amazon",
        output_path=mbox_path,
        folder="INBOX",
        where_clause="sender LIKE '%amazon.com%'",
    )

    # 1st run: exports both UID 50 (has Message-ID) and UID 51 (no Message-ID -> sha256 fallback)
    exp1, skp1 = yahoo_email_cli.run_archive_def_once("amazon")
    assert (exp1, skp1) == (2, 0)

    d1 = database.get_export_def("amazon", include_cache=True)
    assert d1["run_count"] == 1
    assert d1["msgid_cache"] is not None
    cached_lines = set(d1["msgid_cache"].splitlines())
    assert "<msg-50-inbox@example.com>" in cached_lines
    assert any(k.startswith("sha256:") for k in cached_lines)

    # 2nd run: cache is valid -> UID 50 is pre-skipped in SQLite, UID 51 is skipped via cached sha256
    fake_imap.fetch_calls.clear()
    exp2, skp2 = yahoo_email_cli.run_archive_def_once("amazon")
    assert exp2 == 0
    assert skp2 == 2
    # Only UID 51 (which had NULL message_id in DB) needed RFC822 check; UID 50 was skipped before IMAP!
    assert fake_imap.fetch_calls == [("INBOX", "51")]

    mbox = mailbox.mbox(mbox_path, create=False)
    try:
        assert len(mbox) == 2
    finally:
        mbox.close()

    # Simulate external mtime modification -> cache invalidates cleanly, rebuilds without duplicating
    st = os.stat(mbox_path)
    os.utime(mbox_path, (st.st_atime, st.st_mtime + 10))
    exp3, skp3 = yahoo_email_cli.run_archive_def_once("amazon")
    assert (exp3, skp3) == (0, 2)
    assert database.get_export_def("amazon")["run_count"] == 3


def test_delete_after_moves_to_trash_and_preserves_local_catalog(archive_env):
    tmp_path, fake_imap = archive_env
    mbox_path = str(tmp_path / "purge_archive.mbox")

    database.create_export_def(
        name="2022-orders",
        output_path=mbox_path,
        folder="INBOX",
        where_clause="uid = 50",
        delete_after=True,
    )
    exp, skp = yahoo_email_cli.run_archive_def_once("2022-orders")
    assert (exp, skp) == (1, 0)
    assert ("INBOX", 50, "Trash") in fake_imap.moved_to_trash

    # Original INBOX row was relocated to @archive/2022-orders/INBOX and remains searchable
    assert database.get_email(50, folder="INBOX") is None
    archived_row = database.get_email(50, folder="@archive/2022-orders/INBOX")
    assert archived_row is not None
    assert archived_row["subject"] == "Your Amazon order"

    results = database.search_emails("Amazon")
    assert any(r["folder"] == "@archive/2022-orders/INBOX" and r["uid"] == 50 for r in results)


def test_cli_archive_and_export_def_alias_help():
    for subcmd in ("archive", "export-def"):
        res = subprocess.run([sys.executable, CLI_PATH, subcmd, "--help"], capture_output=True, text=True)
        assert res.returncode == 0
        for action in ("add", "list", "show", "edit", "delete", "run"):
            assert action in res.stdout


def test_mcp_archive_tools(archive_env):
    import mcp_server

    tmp_path, _ = archive_env
    mbox_path = str(tmp_path / "mcp_test.mbox")

    msg = mcp_server.save_archive_def(
        name="mcp-amazon",
        output_path=mbox_path,
        folder="INBOX",
        where_clause="sender LIKE '%amazon.com%'",
    )
    assert "Created archive definition 'mcp-amazon'" in msg

    listing = mcp_server.list_archive_defs()
    assert "mcp-amazon" in listing

    preview = mcp_server.run_archive(name="mcp-amazon", dry_run=True)
    assert "matched=2" in preview

    del_msg = mcp_server.delete_archive_def("mcp-amazon")
    assert "Deleted archive definition 'mcp-amazon'" in del_msg
