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
