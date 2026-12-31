import database
import workflows


def test_resolve_select_subject_and_sender_filters(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wf.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()
    database.insert_emails(
        [
            {
                "uid": 1,
                "message_id": "<1@test>",
                "folder": "INBOX",
                "sender": "owner@groups.io",
                "subject": "[SHM] Meeting tonight",
                "date": "2026-12-01",
                "size": 100,
                "seen": 0,
            },
            {
                "uid": 2,
                "message_id": "<2@test>",
                "folder": "INBOX",
                "sender": "friend@example.com",
                "subject": "Re: [SHM] Meeting tonight",
                "date": "2026-12-02",
                "size": 200,
                "seen": 0,
            },
            {
                "uid": 3,
                "message_id": "<3@test>",
                "folder": "INBOX",
                "sender": "owner@groups.io",
                "subject": "Weekly digest",
                "date": "2026-12-03",
                "size": 300,
                "seen": 0,
            },
        ]
    )

    _, uids_subj, _ = workflows._resolve_select({"type": "select", "folder": "INBOX", "subject": "[SHM]"})
    assert sorted(uids_subj) == [1, 2]

    _, uids_both, _ = workflows._resolve_select(
        {"type": "select", "folder": "INBOX", "subject": "[SHM]", "sender": "groups.io"}
    )
    assert uids_both == [1]


def test_mcp_list_workflows_single_by_name(tmp_path, monkeypatch):
    import json
    import mcp_server

    db_file = tmp_path / "test_wf_show.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()
    steps = [{"type": "select", "folder": "INBOX", "subject": "[SHM]"}]
    database.upsert_workflow("shm", json.dumps(steps), description="SHM filter")

    out = mcp_server.list_workflows(name="shm")
    assert json.loads(out) == steps
    assert "not found" in mcp_server.list_workflows(name="missing")


def test_workflow_when_conditions(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    import client

    assert workflows.validate_steps([
        {"type": "select", "folder": "INBOX", "subject": "[SHM]"},
        {"type": "move", "target_folder": "SHM", "when": {"selected_gt": 0}},
    ]) == []
    assert workflows.validate_steps([
        {"type": "move", "target_folder": "SHM", "when": {"bad_key": 1}},
    ]) != []
    assert workflows.validate_steps([
        {"type": "move", "target_folder": "SHM", "when": {"selected_gt": True}},
    ]) != []

    db_file = tmp_path / "test_wf_when.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()

    fake_mail = MagicMock()

    class FakeConn:
        def __enter__(self):
            return fake_mail

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(client, "IMAPConnectionManager", lambda: FakeConn())

    runner = workflows.WorkflowRunner(
        steps=[
            {"type": "select", "folder": "INBOX", "subject": "[SHM]"},
            {"type": "move", "target_folder": "SHM", "when": {"selected_gt": 0}},
            {"type": "sync", "folders": ["SHM"], "days": 1, "when": {"moved_gt": 0}},
        ]
    )
    out = runner.execute()
    assert "step 1 select | ok | folder=INBOX matched=0" in out
    assert "step 2 move | skipped | when={'selected_gt': 0}" in out
    assert "step 3 sync | skipped | when={'moved_gt': 0}" in out


def test_subject_literal_wildcards_and_unicode_case(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wf_lit.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()
    database.insert_emails(
        [
            {
                "uid": 1,
                "message_id": "<1@t>",
                "folder": "INBOX",
                "sender": "a@example.com",
                "subject": "500 off sale",
                "date": "2026-12-10",
                "size": 100,
                "seen": 0,
            },
            {
                "uid": 2,
                "message_id": "<2@t>",
                "folder": "INBOX",
                "sender": "a@example.com",
                "subject": "50% off coupon",
                "date": "2026-12-01",
                "size": 100,
                "seen": 0,
            },
            {
                "uid": 3,
                "message_id": "<3@t>",
                "folder": "INBOX",
                "sender": "a@example.com",
                "subject": "Événement spécial",
                "date": "2026-12-02",
                "size": 100,
                "seen": 0,
            },
        ]
    )

    _, uids_pct, _ = workflows._resolve_select({"type": "select", "folder": "INBOX", "subject": "50% off"})
    assert uids_pct == [2]

    _, uids_uni, _ = workflows._resolve_select({"type": "select", "folder": "INBOX", "subject": "événement"})
    assert uids_uni == [3]


def test_preview_conditional_select_preserves_definite_folder(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wf_prev.db"
    monkeypatch.setattr(database, "get_db_path", lambda: str(db_file))
    database.init_db()
    database.insert_emails(
        [
            {
                "uid": 1,
                "message_id": "<1@t>",
                "folder": "INBOX",
                "sender": "a@example.com",
                "subject": "Keep",
                "date": "2026-12-10",
                "size": 100,
                "seen": 0,
            },
            {
                "uid": 2,
                "message_id": "<2@t>",
                "folder": "Other",
                "sender": "a@example.com",
                "subject": "Other mail",
                "date": "2026-12-10",
                "size": 100,
                "seen": 0,
            },
        ]
    )

    runner = workflows.WorkflowRunner(
        steps=[
            {"type": "select", "folder": "INBOX"},
            {"type": "select", "folder": "Other", "when": {"moved_gt": 0}},
            {"type": "delete"},
        ]
    )
    out = runner.preview()
    assert "1 email(s) from 'INBOX' or 1 email(s) from 'Other' -> Trash" in out


def test_preview_delete_uses_possible_selected_counts(tmp_path, monkeypatch):
    from unittest.mock import MagicMock, call

    import client

    monkeypatch.setattr(database, "get_db_path", lambda: str(tmp_path / "workflow.db"))
    database.init_db()
    connection = MagicMock()
    mail = connection.__enter__.return_value
    monkeypatch.setattr(client, "IMAPConnectionManager", lambda: connection)
    monkeypatch.setattr(client, "list_folders", lambda mail: ["Trash"])
    move = MagicMock(return_value=True)
    monkeypatch.setattr(client, "move_emails_batch", move)

    runner = workflows.WorkflowRunner([
        {"type": "select", "folder": "INBOX", "uids": [1]},
        {"type": "move", "target_folder": "Filed"},
        {"type": "select", "folder": "Other", "uids": [2, 3], "when": {"moved_gt": 0}},
        {"type": "delete", "when": {"selected_gt": 1}},
    ])

    preview = runner.preview()
    assert "4. delete: 2 email(s) from 'Other' -> Trash [conditional, when={'selected_gt': 1}]" in preview
    move.assert_not_called()

    assert "step 4 delete | ok | deleted=2 from Other" in runner.execute()
    assert move.call_args_list == [
        call(mail, "INBOX", [1], "Filed"),
        call(mail, "Other", [2, 3], "Trash"),
    ]
