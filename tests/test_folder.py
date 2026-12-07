from unittest.mock import MagicMock

import client
import mcp_server


def test_rename_folder_success():
    mail = MagicMock()
    mail.rename.return_value = ("OK", [b"Success"])
    ok, msg = client.rename_folder(mail, "OldName", "NewName")
    assert ok is True
    assert "Renamed folder 'OldName' to 'NewName'" in msg
    mail.rename.assert_called_once_with("OldName", "NewName")


def test_delete_folder_rejects_non_empty():
    mail = MagicMock()
    mail.select.return_value = ("OK", [b"3"])
    ok, msg = client.delete_folder(mail, "Work")
    assert ok is False
    assert "not empty (3 messages)" in msg
    mail.close.assert_called_once()
    mail.delete.assert_not_called()


def test_delete_folder_empty_succeeds():
    mail = MagicMock()
    mail.select.return_value = ("OK", [b"0"])
    mail.delete.return_value = ("OK", [b"Deleted"])
    ok, msg = client.delete_folder(mail, "EmptyFolder")
    assert ok is True
    assert "Deleted folder 'EmptyFolder'" in msg
    mail.close.assert_called_once()
    mail.delete.assert_called_once_with("EmptyFolder")


def test_mcp_folder_tool(monkeypatch):
    fake_mail = MagicMock()
    fake_mail.create.return_value = ("OK", [b"Created"])
    fake_mail.rename.return_value = ("OK", [b"Renamed"])
    fake_mail.select.return_value = ("OK", [b"0"])
    fake_mail.delete.return_value = ("OK", [b"Deleted"])

    class FakeConn:
        def __enter__(self):
            return fake_mail

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(client, "IMAPConnectionManager", lambda: FakeConn())

    assert "Created folder 'Projects'" in mcp_server.folder(action="create", name="Projects")
    assert "Renamed folder 'Projects' to 'Archive2026'" in mcp_server.folder(
        action="rename", name="Projects", new_name="Archive2026"
    )
    assert "Deleted folder 'Archive2026'" in mcp_server.folder(action="delete", name="Archive2026")
    assert "Error: 'new_name' is required" in mcp_server.folder(action="rename", name="Projects")
    assert "Error: Unknown action" in mcp_server.folder(action="purge", name="Projects")


def test_workflow_folder_step_validation_and_execution(monkeypatch):
    import workflows

    assert workflows.validate_steps([{"type": "folder", "action": "create", "name": "Temp"}]) == []
    assert workflows.validate_steps([{"type": "folder", "action": "rename", "name": "Temp"}]) != []
    assert workflows.validate_steps([{"type": "folder", "action": "bogus", "name": "Temp"}]) != []

    fake_mail = MagicMock()
    fake_mail.create.return_value = ("OK", [b"Created"])
    fake_mail.rename.return_value = ("OK", [b"Renamed"])
    fake_mail.select.return_value = ("OK", [b"0"])
    fake_mail.delete.return_value = ("OK", [b"Deleted"])

    class FakeConn:
        def __enter__(self):
            return fake_mail

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(client, "IMAPConnectionManager", lambda: FakeConn())

    runner = workflows.WorkflowRunner(
        steps=[
            {"type": "folder", "action": "create", "name": "Temp"},
            {"type": "folder", "action": "rename", "name": "Temp", "new_name": "Temp2"},
            {"type": "folder", "action": "delete", "name": "Temp2"},
        ]
    )
    out = runner.execute()
    assert "Created folder 'Temp'" in out
    assert "Renamed folder 'Temp' to 'Temp2'" in out
    assert "Deleted folder 'Temp2'" in out
