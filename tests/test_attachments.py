from email.message import EmailMessage
from unittest.mock import MagicMock

import client


def test_default_attachment_dir_downloads_or_temp(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    downloads = fake_home / "Downloads"
    downloads.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))

    assert client.get_default_attachment_dir() == str(downloads / "yahoo_attachments")

    downloads.rmdir()
    assert client.get_default_attachment_dir().endswith("yahoo_attachments")


def test_fetch_email_attachments_saves_file(tmp_path):
    msg = EmailMessage()
    msg["From"] = "alice@example.com"
    msg["To"] = "bob@example.com"
    msg["Subject"] = "Doc"
    msg.set_content("See attached.")
    msg.add_attachment(b"hello world", maintype="text", subtype="plain", filename="note.txt")

    mail = MagicMock()
    mail.select.return_value = ("OK", [b"1"])
    mail.uid.return_value = ("OK", [(b"1 (RFC822 {100})", msg.as_bytes())])

    saved = client.fetch_email_attachments(mail, "INBOX", "42", output_dir=str(tmp_path))
    assert len(saved) == 1
    assert saved[0]["filename"] == "note.txt"
    assert saved[0]["filepath"].startswith(str(tmp_path))
    with open(saved[0]["filepath"], "rb") as f:
        assert f.read() == b"hello world"
